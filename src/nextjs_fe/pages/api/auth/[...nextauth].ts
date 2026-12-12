import NextAuth, { NextAuthOptions } from "next-auth";
import { JWT } from "next-auth/jwt";
import GoogleProvider from "next-auth/providers/google";
import GitHubProvider from "next-auth/providers/github";
import CredentialsProvider from "next-auth/providers/credentials";

const GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token";
const TOKEN_REFRESH_BUFFER_SECONDS = 60;

export async function refreshGoogleToken(token: JWT): Promise<JWT> {
  if (!token.refreshToken) {
    return { ...token, error: "RefreshTokenError" };
  }

  try {
    const response = await fetch(GOOGLE_TOKEN_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        client_id: process.env.GOOGLE_CLIENT_ID || "",
        client_secret: process.env.GOOGLE_CLIENT_SECRET || "",
        grant_type: "refresh_token",
        refresh_token: token.refreshToken,
      }),
    });

    const refreshed = await response.json();
    if (!response.ok) {
      throw new Error(refreshed?.error_description || refreshed?.error || `HTTP ${response.status}`);
    }

    return {
      ...token,
      accessToken: refreshed.access_token ?? token.accessToken,
      idToken: refreshed.id_token ?? token.idToken,
      expiresAt: Math.floor(Date.now() / 1000) + Number(refreshed.expires_in ?? 3600),
      refreshToken: refreshed.refresh_token ?? token.refreshToken,
      error: undefined,
    };
  } catch (error) {
    console.error("Failed to refresh Google OAuth token:", error);
    return { ...token, error: "RefreshTokenError" };
  }
}

const providers: NextAuthOptions["providers"] = [
  GoogleProvider({
    clientId: process.env.GOOGLE_CLIENT_ID || "",
    clientSecret: process.env.GOOGLE_CLIENT_SECRET || "",
    authorization: {
      params: {
        access_type: "offline",
        prompt: "consent",
      },
    },
  }),
  GitHubProvider({
    clientId: process.env.GITHUB_CLIENT_ID || "",
    clientSecret: process.env.GITHUB_CLIENT_SECRET || "",
  }),
];

// Conditionally add Mock Provider (server-only ALLOW_MOCK_AUTH runtime var; never NEXT_PUBLIC_*)
const allowMockAuth =
  process.env.NODE_ENV === "development" || process.env.ALLOW_MOCK_AUTH === "true";

if (allowMockAuth) {
  providers.push(
    CredentialsProvider({
      id: "mock",
      name: "Mock Login",
      credentials: {
        username: { label: "Username", type: "text", placeholder: "mockuser" },
      },
      async authorize(credentials) {
        const sanitize = (v: string) => v.replaceAll(":", "_");
        const mockEmail = sanitize(process.env.MOCK_AUTH_USER || "mock@example.com");
        const rawName = sanitize(credentials?.username || "Mock User");
        const mockId = sanitize(credentials?.username || "mock-123");
        return {
          id: mockId.startsWith("mock-") ? mockId : `mock-${mockId}`,
          name: rawName,
          email: mockEmail,
          image: "/avatars/dazbo.png",
        };
      },
    })
  );
}

export const authOptions: NextAuthOptions = {
  providers,
  callbacks: {
    async jwt({ token, account, user }) {
      // Initial sign-in
      if (account) {
        token.accessToken = account.access_token;
        token.refreshToken = account.refresh_token;
        token.expiresAt = account.expires_at;
        token.provider = account.provider;
        token.error = undefined;

        if (account.provider === "mock" && user) {
          const cleanId = user.id.replace("mock-", "");
          token.idToken = `mock:${cleanId}:${user.email}:${user.name}`;
        } else {
          token.idToken = account.id_token;
        }
        return token;
      }

      // Refresh expired/expiring Google ID token transparently
      if (
        token.provider === "google" &&
        typeof token.expiresAt === "number" &&
        Date.now() / 1000 >= token.expiresAt - TOKEN_REFRESH_BUFFER_SECONDS
      ) {
        return refreshGoogleToken(token);
      }

      return token;
    },
    async session({ session, token }) {
      // Never expose raw accessToken or idToken to the browser; BFF routes read them from the HTTP-only JWT.
      session.provider = token.provider;
      session.error = token.error;
      if (session.user) {
        session.user.id = token.sub;
      }
      return session;
    },
  },
  secret: process.env.NEXTAUTH_SECRET,
};

export default NextAuth(authOptions);
