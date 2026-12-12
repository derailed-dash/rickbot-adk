import { render, screen } from '@testing-library/react';
import Chat from '../components/Chat';
import { ThemeProvider } from '@mui/material/styles';
import theme from '../styles/theme';
import { useSession } from 'next-auth/react';

jest.mock('next-auth/react');
jest.mock('react-markdown', () => (props: any) => <span>{props.children}</span>);
jest.mock('../components/AuthButton', () => () => <div>AuthButton</div>);

global.fetch = jest.fn();
window.HTMLElement.prototype.scrollIntoView = jest.fn();

describe('Chat Component Overrides', () => {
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
        (global.fetch as jest.Mock).mockResolvedValue({
            ok: true,
            status: 200,
            json: async () => [
                {
                    name: 'Rick',
                    description: 'Rick Sanchez',
                    avatar: '/avatars/rick.png',
                    title: 'Override Test Title',
                    overview: 'Smartest man',
                    welcome: 'Whatever',
                    prompt_question: 'What do you want?',
                },
            ],
        });
    });

    it('applies the correct black border to the Persona Profile', async () => {
        render(
            <ThemeProvider theme={theme}>
                <Chat />
            </ThemeProvider>
        );

        const profileTitle = await screen.findByText('Override Test Title');
        const paperElement = profileTitle.closest('.MuiPaper-root');

        expect(paperElement).toBeInTheDocument();
        expect(paperElement).toHaveStyle('border-color: #000000');
    });
});
