import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import Chat, { markdownComponents } from '../components/Chat';
import { useSession } from 'next-auth/react';
import { ThemeProvider } from '@mui/material/styles';
import theme from '../styles/theme';

jest.mock('next-auth/react');
jest.mock('react-markdown', () => (props: any) => <span>{props.children}</span>);

global.fetch = jest.fn();
window.HTMLElement.prototype.scrollIntoView = jest.fn();

global.TextEncoder = require('util').TextEncoder;
global.TextDecoder = require('util').TextDecoder;

global.URL.createObjectURL = jest.fn(() => 'mock-url');
global.URL.revokeObjectURL = jest.fn();

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

const mockPersonas = [
    {
        name: 'Rick',
        description: 'Rick Sanchez',
        avatar: '/avatars/rick.png',
        title: 'Test Rickbot Title',
        overview: 'Smartest man',
        welcome: 'Whatever',
        prompt_question: 'What do you want?',
    },
];

const makeStreamResponse = (chunks: string[]) => {
    const read = jest.fn();
    chunks.forEach((chunk) => {
        read.mockResolvedValueOnce({ done: false, value: new TextEncoder().encode(chunk) });
    });
    read.mockResolvedValueOnce({ done: true });
    return {
        ok: true,
        status: 200,
        headers: new Headers(),
        body: { getReader: () => ({ read }) },
    };
};

const setupDefaultFetch = (chatHandler?: () => Promise<any>) => {
    (global.fetch as jest.Mock).mockImplementation(async (url: string) => {
        if (url === '/api/backend/personas') {
            return {
                ok: true,
                status: 200,
                json: async () => mockPersonas,
            };
        }
        if (url === '/api/backend/chat_stream') {
            return chatHandler ? chatHandler() : makeStreamResponse(['data: {"chunk": "Hello"}\n\n']);
        }
        throw new Error(`Unexpected fetch URL: ${url}`);
    });
};

const waitForBotResponse = async (expected = 'Hello') => {
    await waitFor(() => {
        expect(screen.getByText(expected)).toBeInTheDocument();
    });
    await waitFor(() => {
        expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    });
};

const renderChatAndWait = async (useTheme = false) => {
    const result = render(
        useTheme ? (
            <ThemeProvider theme={theme}>
                <Chat />
            </ThemeProvider>
        ) : (
            <Chat />
        )
    );
    await waitFor(() => {
        expect(screen.getByText('Test Rickbot Title')).toBeInTheDocument();
    });
    return result;
};

describe('Chat', () => {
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
        setupDefaultFetch();
    });

    it('routes /personas and /chat_stream through the BFF proxy without exposing tokens in browser headers', async () => {
        await renderChatAndWait();

        expect(global.fetch).toHaveBeenCalledWith(
            '/api/backend/personas',
            expect.objectContaining({ signal: expect.any(AbortSignal) })
        );

        const input = screen.getByPlaceholderText('What do you want?');
        fireEvent.change(input, { target: { value: 'Hi' } });
        fireEvent.click(screen.getByText('Send'));

        await waitFor(() => {
            expect(global.fetch).toHaveBeenCalledWith(
                '/api/backend/chat_stream',
                expect.objectContaining({
                    method: 'POST',
                    body: expect.any(FormData),
                })
            );
        });

        const chatCall = (global.fetch as jest.Mock).mock.calls.find((c) => c[0] === '/api/backend/chat_stream');
        expect(chatCall[1].headers).toBeUndefined();

        await waitForBotResponse();
    });

    it('clears messages and session_id when Clear Chat is clicked', async () => {
        await renderChatAndWait();

        const input = screen.getByPlaceholderText('What do you want?');
        fireEvent.change(input, { target: { value: 'Hi' } });
        fireEvent.click(screen.getByText('Send'));

        await waitFor(() => {
            expect(screen.getByText('Hi')).toBeInTheDocument();
        });

        fireEvent.click(screen.getByTitle('Start New Chat'));
        expect(screen.queryByText('Hi')).not.toBeInTheDocument();
    });

    it('displays tool usage status when tool_call event is received', async () => {
        const readMock = jest
            .fn()
            .mockResolvedValueOnce({
                done: false,
                value: new TextEncoder().encode('data: {"tool_call": {"name": "SearchAgent"}}\n\n'),
            })
            .mockImplementationOnce(async () => {
                await sleep(50);
                return {
                    done: false,
                    value: new TextEncoder().encode('data: {"tool_response": {"name": "google_search"}}\n\n'),
                };
            })
            .mockImplementationOnce(async () => {
                await sleep(50);
                return { done: false, value: new TextEncoder().encode('data: {"chunk": "Searching..."}\n\n') };
            })
            .mockResolvedValueOnce({ done: true });

        setupDefaultFetch(async () => ({
            ok: true,
            status: 200,
            headers: new Headers(),
            body: { getReader: () => ({ read: readMock }) },
        }));

        await renderChatAndWait();
        fireEvent.change(screen.getByPlaceholderText('What do you want?'), {
            target: { value: 'Search something' },
        });
        fireEvent.click(screen.getByText('Send'));

        await waitFor(
            () => {
                expect(screen.getByText(/Google Search/i)).toBeInTheDocument();
            },
            { timeout: 2000 }
        );

        await waitFor(() => {
            expect(screen.getByText('Searching...')).toBeInTheDocument();
        });
    });

    it('displays RagAgent status when RagAgent tool_call is received', async () => {
        const readMock = jest
            .fn()
            .mockResolvedValueOnce({
                done: false,
                value: new TextEncoder().encode('data: {"tool_call": {"name": "RagAgent"}}\n\n'),
            })
            .mockImplementationOnce(async () => {
                await sleep(50);
                return {
                    done: false,
                    value: new TextEncoder().encode('data: {"chunk": "Based on my files..."}\n\n'),
                };
            })
            .mockResolvedValueOnce({ done: true });

        setupDefaultFetch(async () => ({
            ok: true,
            status: 200,
            headers: new Headers(),
            body: { getReader: () => ({ read: readMock }) },
        }));

        await renderChatAndWait();
        fireEvent.change(screen.getByPlaceholderText('What do you want?'), {
            target: { value: 'What is in your knowledge base?' },
        });
        fireEvent.click(screen.getByText('Send'));

        await waitFor(() => {
            expect(screen.getByText(/Knowledge Base/i)).toBeInTheDocument();
        });
        await waitFor(() => {
            expect(screen.getByText(/Based on my files/i)).toBeInTheDocument();
        });
    });

    it('surfaces HTTP 429 rate limit errors visibly instead of blank bot messages', async () => {
        setupDefaultFetch(async () => ({
            ok: false,
            status: 429,
            headers: new Headers({ 'Retry-After': '45' }),
            json: async () => ({ detail: 'Rate limit exceeded' }),
        }));

        await renderChatAndWait();
        fireEvent.change(screen.getByPlaceholderText('What do you want?'), { target: { value: 'Spam' } });
        fireEvent.click(screen.getByText('Send'));

        await waitFor(() => {
            expect(screen.getByText(/Rate limit exceeded\. Please wait 45 seconds/i)).toBeInTheDocument();
        });
    });

    it('surfaces SSE data.error payloads and handles CRLF split chunks cleanly', async () => {
        const errSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
        setupDefaultFetch(async () =>
            makeStreamResponse([': heartbeat\r\n\r\ndata: {"err', 'or": "Backend boom"}\r\n\r\n'])
        );

        await renderChatAndWait();
        fireEvent.change(screen.getByPlaceholderText('What do you want?'), { target: { value: 'Fail' } });
        fireEvent.click(screen.getByText('Send'));

        await waitFor(() => {
            expect(screen.getByText(/Backend boom/i)).toBeInTheDocument();
        });
        errSpy.mockRestore();
    });

    it('keeps Send disabled and ignores Enter while streaming', async () => {
        let resolveSecondRead!: (v: any) => void;
        const readMock = jest
            .fn()
            .mockResolvedValueOnce({
                done: false,
                value: new TextEncoder().encode('data: {"chunk": "Partial"}\n\n'),
            })
            .mockImplementationOnce(
                () =>
                    new Promise((resolve) => {
                        resolveSecondRead = resolve;
                    })
            );

        setupDefaultFetch(async () => ({
            ok: true,
            status: 200,
            headers: new Headers(),
            body: { getReader: () => ({ read: readMock }) },
        }));

        await renderChatAndWait();
        const input = screen.getByPlaceholderText('What do you want?');
        fireEvent.change(input, { target: { value: 'First' } });
        fireEvent.click(screen.getByText('Send'));

        await waitFor(() => {
            expect(screen.getByText('Partial')).toBeInTheDocument();
        });

        expect(screen.getByRole('button', { name: /Send/i })).toBeDisabled();
        fireEvent.change(input, { target: { value: 'Second' } });
        fireEvent.keyDown(input, { key: 'Enter' });

        const chatCalls = (global.fetch as jest.Mock).mock.calls.filter((c) => c[0] === '/api/backend/chat_stream');
        expect(chatCalls).toHaveLength(1);

        resolveSecondRead({ done: true });
        await waitForBotResponse('Partial');
    });

    it('handles multi-file upload and renders them inline', async () => {
        const { container } = await renderChatAndWait();

        const input = container.querySelector('input[type="file"]') as HTMLInputElement;
        const file1 = new File(['hello'], 'hello.png', { type: 'image/png' });
        const file2 = new File(['world'], 'world.mp4', { type: 'video/mp4' });

        fireEvent.change(input, { target: { files: [file1, file2] } });

        await waitFor(() => {
            expect(screen.getByText('hello.png')).toBeInTheDocument();
            expect(screen.getByText('world.mp4')).toBeInTheDocument();
        });

        fireEvent.click(screen.getByText('Send'));

        await waitFor(() => {
            const images = screen.getAllByRole('img');
            expect(images.some((img) => img.getAttribute('src') === 'mock-url')).toBeTruthy();
        });

        await waitForBotResponse();
    });

    it('renders the Meeseeks Box icon for the New Chat button with a Badge', async () => {
        await renderChatAndWait();
        const icon = screen.getByTestId('meeseeks-box-icon');
        expect(icon).toBeInTheDocument();
        expect(icon).toHaveAttribute('src', '/meeseeks.webp');
        expect(screen.getByText('+')).toBeInTheDocument();
        expect(screen.getByTitle('Start New Chat')).toBeInTheDocument();
    });

    it('renders the Portal Gun icon for the Send button and triggers animation', async () => {
        await renderChatAndWait();
        const icon = screen.getByTestId('portal-gun-icon');
        expect(icon).toBeInTheDocument();
        expect(icon).toHaveAttribute('src', '/portal_gun_trans.png');

        fireEvent.change(screen.getByPlaceholderText('What do you want?'), { target: { value: 'Hi' } });
        fireEvent.click(screen.getByText('Send'));
        await waitForBotResponse();
    });

    it('applies the Portal Green primary color to key elements', async () => {
        const { container } = await renderChatAndWait(true);
        const title = screen.getByRole('heading', { name: /Rickbot/i, level: 4 });
        expect(title).toHaveStyle({ color: 'rgb(57, 255, 20)' });

        const rootBox = container.firstChild;
        expect(rootBox).toHaveStyle({ backgroundImage: 'url(/galaxy_bg.png)' });
    });

    describe('user avatar display', () => {
        const sendMessage = async (message: string) => {
            fireEvent.change(screen.getByPlaceholderText('What do you want?'), { target: { value: message } });
            fireEvent.click(screen.getByText('Send'));
            await waitFor(() => {
                expect(screen.getByText(message)).toBeInTheDocument();
            });
            await waitForBotResponse();
            return screen.getByText(message).closest('li');
        };

        test.each([
            {
                case: 'session with avatar',
                session: {
                    data: { user: { id: 'u1', name: 'Test User', image: '/avatars/user-avatar.png' }, provider: 'mock' },
                    status: 'authenticated',
                },
                message: 'Message with Avatar',
                expectedAvatar: '/avatars/user-avatar.png',
            },
            {
                case: 'session without avatar',
                session: {
                    data: { user: { id: 'u2', name: 'Test User' }, provider: 'mock' },
                    status: 'authenticated',
                },
                message: 'Message with Fallback',
                expectedAvatar: '/avatars/morty.png',
            },
        ])('it should display correct avatar for $case', async ({ session, message, expectedAvatar }) => {
            (useSession as jest.Mock).mockReturnValue(session);
            await renderChatAndWait();
            const messageItem = await sendMessage(message);
            const avatarInMessage = within(messageItem!).getByRole('img');
            expect(avatarInMessage).toHaveAttribute('src', expectedAvatar);
        });
    });

    describe('markdownComponents', () => {
        it('renders paragraphs and external links safely', () => {
            const Paragraph = markdownComponents.p;
            const Anchor = markdownComponents.a;
            render(
                <div>
                    <Paragraph>Hello paragraph</Paragraph>
                    <Anchor href="https://example.com">Visit site</Anchor>
                </div>
            );

            const paragraph = screen.getByText('Hello paragraph');
            expect(paragraph.tagName).toBe('P');

            const link = screen.getByRole('link', { name: 'Visit site' });
            expect(link).toHaveAttribute('href', 'https://example.com');
            expect(link).toHaveAttribute('target', '_blank');
            expect(link).toHaveAttribute('rel', 'noopener noreferrer');
        });
    });
});
