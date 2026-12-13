jest.mock('next-auth', () => jest.fn(() => jest.fn()));
jest.mock('next-auth/providers/google', () => jest.fn((cfg) => ({ id: 'google', ...cfg })));
jest.mock('next-auth/providers/github', () => jest.fn((cfg) => ({ id: 'github', ...cfg })));
jest.mock('next-auth/providers/credentials', () => jest.fn((cfg) => ({ id: 'mock', ...cfg })));

import { authOptions, refreshGoogleToken } from '../pages/api/auth/[...nextauth]';

global.fetch = jest.fn();

describe('NextAuth callbacks & token hardening', () => {
    beforeEach(() => {
        jest.clearAllMocks();
    });

    it('session callback omits raw accessToken and idToken from browser-visible session', async () => {
        const sessionCb = authOptions.callbacks?.session;
        expect(sessionCb).toBeDefined();

        const result = (await sessionCb!({
            session: {
                user: { name: 'Dazbo', email: 'dazbo@example.com' },
                expires: '2099-01-01T00:00:00.000Z',
            },
            token: {
                sub: 'sub-123',
                accessToken: 'gho_secret_token',
                idToken: 'eyJ_secret_jwt',
                provider: 'google',
            },
            user: {} as any,
            newSession: undefined,
            trigger: 'update',
        })) as import('next-auth').Session;

        expect((result as any).accessToken).toBeUndefined();
        expect((result as any).idToken).toBeUndefined();
        expect(result.provider).toBe('google');
        expect(result.user?.id).toBe('sub-123');
    });

    it('refreshGoogleToken updates tokens on success and flags RefreshTokenError when missing refreshToken', async () => {
        const missing = await refreshGoogleToken({ sub: 'u1', provider: 'google' });
        expect(missing.error).toBe('RefreshTokenError');

        (global.fetch as jest.Mock).mockResolvedValueOnce({
            ok: true,
            status: 200,
            json: async () => ({
                access_token: 'new-access',
                id_token: 'new-id',
                expires_in: 3600,
            }),
        });

        const refreshed = await refreshGoogleToken({
            sub: 'u1',
            provider: 'google',
            refreshToken: 'refresh-xyz',
            idToken: 'old-id',
        });

        expect(refreshed.error).toBeUndefined();
        expect(refreshed.idToken).toBe('new-id');
        expect(refreshed.accessToken).toBe('new-access');
    });
});
