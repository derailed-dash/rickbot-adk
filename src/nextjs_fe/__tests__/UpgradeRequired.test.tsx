import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import Chat from '../components/Chat';
import { useSession } from 'next-auth/react';
import { ThemeProvider } from '@mui/material/styles';
import theme from '../styles/theme';

jest.mock('next-auth/react');
jest.mock('react-markdown', () => (props: any) => <span>{props.children}</span>);
global.fetch = jest.fn();
window.HTMLElement.prototype.scrollIntoView = jest.fn();

global.TextEncoder = require('util').TextEncoder;
global.TextDecoder = require('util').TextDecoder;

describe('Upgrade Required', () => {
    const mockSession = {
        data: {
            user: { id: 'u1', name: 'Test User' },
            provider: 'mock',
        },
        status: 'authenticated',
    };

    beforeEach(() => {
        jest.clearAllMocks();
        (useSession as jest.Mock).mockReturnValue(mockSession);
    });

    it('displays an upgrade required message when backend returns 403 UPGRADE_REQUIRED', async () => {
        (global.fetch as jest.Mock).mockImplementation(async (url: string) => {
            if (url === '/api/backend/personas') {
                return {
                    ok: true,
                    status: 200,
                    json: async () => [
                        {
                            name: 'Rick',
                            description: 'Rick Sanchez',
                            avatar: '/avatars/rick.png',
                            title: 'Standard Rickbot Title',
                            overview: 'Smartest man',
                            welcome: 'Whatever',
                            prompt_question: 'What do you want?',
                        },
                        {
                            name: 'SupporterRick',
                            description: 'Supporter Only Rick',
                            avatar: '/avatars/rick.png',
                            title: 'Supporter Rickbot Title',
                            overview: 'Supporter only',
                            welcome: 'Welcome Supporter',
                            prompt_question: 'What do you want, Supporter?',
                        },
                    ],
                };
            }
            return {
                ok: false,
                status: 403,
                json: async () => ({
                    error_code: 'UPGRADE_REQUIRED',
                    detail: "Upgrade Required: Access to the 'SupporterRick' persona is restricted to Supporters.",
                    required_role: 'supporter',
                    personality: 'SupporterRick',
                }),
            };
        });

        render(
            <ThemeProvider theme={theme}>
                <Chat />
            </ThemeProvider>
        );

        await waitFor(() => expect(screen.getByText('Standard Rickbot Title')).toBeInTheDocument());

        const select = screen.getByRole('combobox', { name: /Personality/i });
        fireEvent.mouseDown(select);

        const supporterOption = await screen.findByText('SupporterRick');
        fireEvent.click(supporterOption);

        await waitFor(() => expect(screen.getByText('Supporter Rickbot Title')).toBeInTheDocument());

        const input = screen.getByPlaceholderText('What do you want, Supporter?');
        fireEvent.change(input, { target: { value: 'Hello' } });
        fireEvent.click(screen.getByText('Send'));

        await waitFor(() => {
            expect(screen.getByRole('heading', { name: /Upgrade Required/i })).toBeInTheDocument();
            expect(screen.getByText(/restricted to Supporters/i)).toBeInTheDocument();
        });

        expect(screen.getByRole('button', { name: /Close/i })).toBeInTheDocument();
    });
});
