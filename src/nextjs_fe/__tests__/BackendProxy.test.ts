jest.mock('next-auth/jwt', () => ({
    getToken: jest.fn(),
    encode: jest.fn(async () => 're-encoded-session-jwt'),
}));
jest.mock('../pages/api/auth/[...nextauth]', () => ({
    refreshGoogleToken: jest.fn(),
}));

import type { NextApiRequest, NextApiResponse } from 'next';
import { getToken } from 'next-auth/jwt';
import { refreshGoogleToken } from '../pages/api/auth/[...nextauth]';
import handler from '../pages/api/backend/[...path]';

global.fetch = jest.fn();

const createMocks = (overrides: Partial<NextApiRequest> = {}) => {
    const req = {
        method: 'GET',
        query: { path: ['personas'] },
        headers: {},
        ...overrides,
    } as unknown as NextApiRequest;

    const headers: Record<string, string> = {};
    const chunks: Buffer[] = [];
    const res = {
        statusCode: 200,
        headersSent: false,
        writableEnded: false,
        status: jest.fn(function (this: any, code: number) {
            this.statusCode = code;
            return this;
        }),
        json: jest.fn(function (this: any, body: unknown) {
            this.body = body;
            this.writableEnded = true;
            return this;
        }),
        setHeader: jest.fn((k: string, v: string) => {
            headers[k.toLowerCase()] = v;
        }),
        flushHeaders: jest.fn(function (this: any) {
            this.headersSent = true;
        }),
        write: jest.fn((chunk: Buffer) => {
            chunks.push(chunk);
        }),
        end: jest.fn(function (this: any) {
            this.writableEnded = true;
        }),
        on: jest.fn(),
    } as unknown as NextApiResponse & { statusCode: number; body?: unknown };

    return { req, res, headers, chunks };
};

describe('BFF Backend Proxy (/api/backend/[...path])', () => {
    beforeEach(() => {
        jest.clearAllMocks();
    });

    it('rejects disallowed paths and traversal attempts with 400', async () => {
        const { req: req1, res: res1 } = createMocks({ query: { path: ['admin'] } });
        await handler(req1, res1);
        expect(res1.status).toHaveBeenCalledWith(400);

        const { req: req2, res: res2 } = createMocks({ query: { path: ['artifacts', '..'] } });
        await handler(req2, res2);
        expect(res2.status).toHaveBeenCalledWith(400);
    });

    it('returns 401 when unauthenticated or when token has RefreshTokenError', async () => {
        (getToken as jest.Mock).mockResolvedValueOnce(null);
        const { req: req1, res: res1 } = createMocks();
        await handler(req1, res1);
        expect(res1.status).toHaveBeenCalledWith(401);

        (getToken as jest.Mock).mockResolvedValueOnce({ error: 'RefreshTokenError' });
        const { req: req2, res: res2 } = createMocks();
        await handler(req2, res2);
        expect(res2.status).toHaveBeenCalledWith(401);
    });

    it('attaches Bearer token from HTTP-only JWT and streams upstream response', async () => {
        (getToken as jest.Mock).mockResolvedValueOnce({
            idToken: 'secret-jwt-token',
            provider: 'mock',
        });

        const read = jest
            .fn()
            .mockResolvedValueOnce({ done: false, value: new Uint8Array(Buffer.from('[{"name":"Rick"}]')) })
            .mockResolvedValueOnce({ done: true });
        const cancel = jest.fn().mockResolvedValue(undefined);

        (global.fetch as jest.Mock).mockResolvedValueOnce({
            status: 200,
            headers: new Headers({
                'content-type': 'application/json',
                'content-encoding': 'gzip',
                'content-length': '42',
            }),
            body: { getReader: () => ({ read, cancel }) },
        });

        const { req, res, headers, chunks } = createMocks();
        await handler(req, res);

        expect(global.fetch).toHaveBeenCalledWith(
            'http://127.0.0.1:8000/personas',
            expect.objectContaining({
                method: 'GET',
                headers: expect.objectContaining({
                    Authorization: 'Bearer secret-jwt-token',
                }),
            })
        );
        expect(res.status).toHaveBeenCalledWith(200);
        expect(headers['content-encoding']).toBeUndefined();
        expect(headers['content-length']).toBeUndefined();
        expect(Buffer.concat(chunks).toString()).toBe('[{"name":"Rick"}]');
        expect(cancel).toHaveBeenCalled();
    });

    it('refreshes expired Google ID tokens before forwarding upstream', async () => {
        (getToken as jest.Mock).mockResolvedValueOnce({
            provider: 'google',
            idToken: 'expired-id-token',
            refreshToken: 'valid-refresh',
            expiresAt: Math.floor(Date.now() / 1000) - 10,
        });
        (refreshGoogleToken as jest.Mock).mockResolvedValueOnce({
            provider: 'google',
            idToken: 'fresh-id-token',
            refreshToken: 'valid-refresh',
            expiresAt: Math.floor(Date.now() / 1000) + 3600,
        });
        (global.fetch as jest.Mock).mockResolvedValueOnce({
            status: 200,
            headers: new Headers(),
            body: null,
        });

        process.env.NEXTAUTH_SECRET = 'test-secret';
        const { req, res, headers } = createMocks();
        await handler(req, res);

        expect(refreshGoogleToken).toHaveBeenCalled();
        expect(headers['set-cookie']).toContain('next-auth.session-token=re-encoded-session-jwt');
        expect(global.fetch).toHaveBeenCalledWith(
            'http://127.0.0.1:8000/personas',
            expect.objectContaining({
                headers: expect.objectContaining({
                    Authorization: 'Bearer fresh-id-token',
                }),
            })
        );
        expect(res.status).toHaveBeenCalledWith(200);
    });
});
