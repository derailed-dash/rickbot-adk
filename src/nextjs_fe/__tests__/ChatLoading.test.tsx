import { render, screen, waitFor, act } from '@testing-library/react';
import Chat from '../components/Chat';
import { useSession } from 'next-auth/react';

jest.mock('next-auth/react');
jest.mock('react-markdown', () => (props: any) => <span>{props.children}</span>);
global.fetch = jest.fn();
window.HTMLElement.prototype.scrollIntoView = jest.fn();

describe('Chat Loading State', () => {
    const mockSession = {
        data: { user: { id: 'u1', name: 'Test User' }, provider: 'mock' },
        status: 'authenticated',
    };

    beforeEach(() => {
        jest.clearAllMocks();
        jest.useFakeTimers();
        (useSession as jest.Mock).mockReturnValue(mockSession);
        jest.spyOn(console, 'error').mockImplementation(() => {});
    });

    afterEach(() => {
        jest.useRealTimers();
        (console.error as jest.Mock).mockRestore();
    });

    it('shows custom loading waiting for backend and retries with backoff until successful', async () => {
        (global.fetch as jest.Mock)
            .mockRejectedValueOnce(new Error('Backend not ready'))
            .mockRejectedValueOnce(new Error('Backend still not ready'))
            .mockResolvedValue({
                ok: true,
                status: 200,
                json: async () => [
                    {
                        name: 'Rick',
                        description: 'Rick Sanchez',
                        avatar: '/avatars/rick.png',
                        title: 'Test Rickbot',
                        overview: 'Smartest man',
                        welcome: 'Dub dub',
                        prompt_question: 'What?',
                    },
                ],
            });

        render(<Chat />);

        expect(screen.getByText(/Heating up the portal gun/i)).toBeInTheDocument();

        // Advance through retry 1 (2000ms) and retry 2 (4000ms)
        await act(async () => {
            await jest.advanceTimersByTimeAsync(2000);
        });
        await act(async () => {
            await jest.advanceTimersByTimeAsync(4000);
        });

        await waitFor(() => {
            expect(screen.getByText('Test Rickbot')).toBeInTheDocument();
        });

        expect(global.fetch).toHaveBeenCalledTimes(3);
    });
});
