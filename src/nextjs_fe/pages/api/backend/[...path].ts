import type { NextApiRequest, NextApiResponse } from "next";
import { encode, getToken } from "next-auth/jwt";
import { Readable } from "node:stream";
import { refreshGoogleToken } from "../auth/[...nextauth]";

export const config = {
  api: {
    bodyParser: false,
    responseLimit: false,
  },
};

const ALLOWED_ROOT_SEGMENTS = new Set(["personas", "chat", "chat_stream", "artifacts"]);
const TOKEN_REFRESH_BUFFER_SECONDS = 60;

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  const pathParam = req.query.path;
  const segments = Array.isArray(pathParam) ? pathParam : pathParam ? [pathParam] : [];

  if (
    segments.length === 0 ||
    !ALLOWED_ROOT_SEGMENTS.has(segments[0]) ||
    segments.some((s) => s === "." || s === ".." || s.includes("/") || s.includes("\\"))
  ) {
    res.status(400).json({ detail: "Invalid backend path" });
    return;
  }

  let token = await getToken({ req, secret: process.env.NEXTAUTH_SECRET });
  if (!token || token.error === "RefreshTokenError") {
    res.status(401).json({ detail: "Authentication required" });
    return;
  }

  // getToken() only decodes the cookie and does not invoke NextAuth's jwt callback;
  // refresh expired/expiring Google ID tokens directly and persist the updated cookie.
  if (
    token.provider === "google" &&
    typeof token.expiresAt === "number" &&
    Date.now() / 1000 >= token.expiresAt - TOKEN_REFRESH_BUFFER_SECONDS
  ) {
    token = await refreshGoogleToken(token);
    if (token.error === "RefreshTokenError") {
      res.status(401).json({ detail: "Session expired; please sign in again" });
      return;
    }
    const secret = process.env.NEXTAUTH_SECRET;
    if (secret) {
      const encoded = await encode({ token, secret });
      const isSecure =
        Boolean(req.cookies?.["__Secure-next-auth.session-token"]) ||
        req.headers["x-forwarded-proto"] === "https";
      const cookieName = isSecure ? "__Secure-next-auth.session-token" : "next-auth.session-token";
      const cookieFlags = `Path=/; HttpOnly; SameSite=Lax${isSecure ? "; Secure" : ""}`;
      res.setHeader("Set-Cookie", `${cookieName}=${encoded}; ${cookieFlags}`);
    }
  }

  const bearer = token.idToken || token.accessToken;
  if (!bearer) {
    res.status(401).json({ detail: "Missing backend credentials" });
    return;
  }

  const backendBase = (process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");
  const targetUrl = `${backendBase}/${segments.map(encodeURIComponent).join("/")}`;

  const forwardHeaders: Record<string, string> = {
    Authorization: `Bearer ${bearer}`,
  };
  if (typeof req.headers["content-type"] === "string") {
    forwardHeaders["content-type"] = req.headers["content-type"];
  }
  if (typeof req.headers["accept"] === "string") {
    forwardHeaders["accept"] = req.headers["accept"];
  }

  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  const abortController = new AbortController();
  res.on("close", () => {
    if (!res.writableEnded) {
      abortController.abort();
    }
  });

  try {
    const upstream = await fetch(targetUrl, {
      method: req.method,
      headers: forwardHeaders,
      body: hasBody ? (Readable.toWeb(req) as unknown as BodyInit) : undefined,
      signal: abortController.signal,
      ...(hasBody ? { duplex: "half" } : {}),
    } as RequestInit);

    res.status(upstream.status);
    const hasContentEncoding = upstream.headers.has("content-encoding");
    upstream.headers.forEach((value, key) => {
      const lower = key.toLowerCase();
      if (
        lower === "transfer-encoding" ||
        lower === "connection" ||
        lower === "content-encoding" ||
        (hasContentEncoding && lower === "content-length")
      ) {
        return;
      }
      res.setHeader(key, value);
    });

    if (!upstream.body) {
      res.end();
      return;
    }

    res.flushHeaders();
    const flushableRes = res as NextApiResponse & { flush?: () => void };
    const reader = upstream.body.getReader();
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        res.write(Buffer.from(value));
        flushableRes.flush?.();
      }
    } finally {
      await reader.cancel().catch(() => {});
    }
    res.end();
  } catch (error: unknown) {
    if (abortController.signal.aborted) {
      return;
    }
    console.error("BFF proxy error:", error);
    if (!res.headersSent) {
      res.status(502).json({ detail: "Backend service unavailable" });
    } else {
      res.end();
    }
  }
}
