import React, { useState, useEffect, useRef } from 'react';
import { useSession, signIn, signOut } from 'next-auth/react';
import {
    Alert,
    Box,
    Chip,
    TextField,
    Button,
    List,
    ListItem,
    ListItemText,
    ListItemAvatar,
    Avatar,
    Typography,
    Paper,
    IconButton,
    LinearProgress,
    Dialog,
    DialogTitle,
    DialogContent,
    DialogActions,
} from '@mui/material';
import AttachFileIcon from '@mui/icons-material/AttachFile';
import ReactMarkdown from 'react-markdown';
import Link from 'next/link';
import PortalAnimation from './PortalAnimation';
import Header from './Header';
import Thinking from './Thinking';
import { Personality, Message, ToolCall } from '../types/chat';

const MAX_UPLOAD_FILES = 10;
const MAX_UPLOAD_FILE_BYTES = 10 * 1024 * 1024; // 10 MiB per file
const MAX_PERSONA_RETRIES = 5;
const STREAM_TIMEOUT_MS = 100_000;

const initialPersonalities: Personality[] = [
    {
        name: 'Rick',
        description: 'Rick Sanchez',
        avatar: '/avatars/rick.png',
        title: "I'm Rickbot! Wubba Lubba Dub Dub!",
        overview: "I'm Rick Sanchez. The smartest man in the universe. Cynical and sarcastic. People are dumb.",
        welcome: "Ask me something. Or don't. Whatever.",
        prompt_question: 'What do you want?',
    },
];

const nextMessageId = (): string => {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
        return crypto.randomUUID();
    }
    return `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
};

export const markdownComponents = {
    p: ({ children }: { children?: React.ReactNode }) => (
        <Typography component="p" variant="body2" sx={{ mb: 1, '&:last-child': { mb: 0 } }}>
            {children}
        </Typography>
    ),
    a: ({ href, children }: { href?: string; children?: React.ReactNode }) => (
        <a href={href} target="_blank" rel="noopener noreferrer" style={{ color: '#39ff14' }}>
            {children}
        </a>
    ),
};

interface AttachmentItemProps {
    file: File;
}

const AttachmentItem: React.FC<AttachmentItemProps> = ({ file }) => {
    const [objectUrl, setObjectUrl] = useState<string | null>(null);
    const isMedia = Boolean(file && (file.type.startsWith('image/') || file.type.startsWith('video/')));

    useEffect(() => {
        if (!file || !isMedia) {
            setObjectUrl(null);
            return;
        }
        const url = URL.createObjectURL(file);
        setObjectUrl(url);

        return () => {
            URL.revokeObjectURL(url);
        };
    }, [file, isMedia]);

    if (isMedia) {
        if (!objectUrl) return null;
        if (file.type.startsWith('image/')) {
            return (
                <Box
                    component="img"
                    src={objectUrl}
                    alt={file.name}
                    sx={{ maxWidth: '100%', maxHeight: '300px', borderRadius: 1, display: 'block' }}
                />
            );
        }
        return (
            <Box
                component="video"
                src={objectUrl}
                controls
                sx={{ maxWidth: '100%', maxHeight: '300px', borderRadius: 1, display: 'block' }}
            />
        );
    }

    return (
        <Paper
            variant="outlined"
            sx={{ p: 1, display: 'flex', alignItems: 'center', gap: 1, bgcolor: 'rgba(255,255,255,0.05)' }}
        >
            <AttachFileIcon fontSize="small" />
            <Typography variant="caption">{file.name}</Typography>
        </Paper>
    );
};

export default function Chat() {
    const { data: session, status } = useSession();
    const [messages, setMessages] = useState<Message[]>([]);
    const [personalities, setPersonalities] = useState<Personality[]>(initialPersonalities);
    const [inputValue, setInputValue] = useState('');
    const [selectedPersonality, setSelectedPersonality] = useState<Personality>(initialPersonalities[0]);
    const [sessionId, setSessionId] = useState<string | null>(null);
    const [loading, setLoading] = useState(false);
    const [botAction, setBotAction] = useState<string | null>(null);
    const [activeTool, setActiveTool] = useState<{ name: string; status: 'running' | 'completed' } | null>(null);
    const [files, setFiles] = useState<File[]>([]);
    const [uploadError, setUploadError] = useState<string | null>(null);
    const messagesEndRef = useRef<null | HTMLDivElement>(null);
    const portalTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
    const streamControllerRef = useRef<AbortController | null>(null);
    const streamAbortReasonRef = useRef<'timeout' | 'clear' | 'unmount' | null>(null);
    const [streamingText, setStreamingText] = useState('');
    const [showPortal, setShowPortal] = useState(false);
    const [backendReady, setBackendReady] = useState(false);
    const [upgradeRequired, setUpgradeRequired] = useState(false);
    const [upgradeInfo, setUpgradeInfo] = useState<{
        detail: string;
        personality: string;
        required_role: string;
    } | null>(null);

    const sessionKey = session
        ? `${session.provider ?? ''}:${session.user?.id ?? session.user?.email ?? 'authenticated'}`
        : null;
    const sessionError = session?.error;

    useEffect(() => {
        if (sessionError === 'RefreshTokenError') {
            signOut();
        }
    }, [sessionError]);

    useEffect(() => {
        messagesEndRef.current?.scrollIntoView({ behavior: streamingText ? 'auto' : 'smooth' });
    }, [messages, streamingText, botAction]);

    useEffect(() => {
        return () => {
            if (portalTimerRef.current) {
                clearTimeout(portalTimerRef.current);
            }
            if (streamControllerRef.current) {
                streamAbortReasonRef.current = 'unmount';
                streamControllerRef.current.abort();
                streamControllerRef.current = null;
            }
        };
    }, []);

    useEffect(() => {
        if (!sessionKey) return;

        let isMounted = true;
        let retryTimeout: ReturnType<typeof setTimeout> | undefined;
        let attempt = 0;
        const controller = new AbortController();

        const fetchPersonalities = async () => {
            try {
                const response = await fetch('/api/backend/personas', {
                    signal: controller.signal,
                });

                if (response.status === 401) {
                    if (isMounted) signOut();
                    return;
                }

                if (!response.ok) {
                    throw new Error(`HTTP ${response.status}`);
                }

                const data = await response.json();
                if (isMounted) {
                    if (Array.isArray(data) && data.length > 0) {
                        setPersonalities(data);
                        setSelectedPersonality((prev) => {
                            const updated = data.find((p: Personality) => p.name === prev.name);
                            return updated || data[0];
                        });
                    }
                    setBackendReady(true);
                }
            } catch (error: unknown) {
                if (!isMounted || controller.signal.aborted) return;
                console.error('Failed to fetch personalities:', error);
                attempt += 1;
                if (attempt <= MAX_PERSONA_RETRIES) {
                    const delay = Math.min(2000 * 2 ** (attempt - 1), 10_000);
                    retryTimeout = setTimeout(fetchPersonalities, delay);
                } else {
                    setBackendReady(true);
                }
            }
        };

        fetchPersonalities();
        return () => {
            isMounted = false;
            controller.abort();
            if (retryTimeout) clearTimeout(retryTimeout);
        };
    }, [sessionKey]);

    const handleSendMessage = async () => {
        if (loading || (!inputValue.trim() && files.length === 0)) return;

        const newMessage: Message = {
            id: nextMessageId(),
            text: inputValue,
            sender: 'user',
            attachments: files.length > 0 ? [...files] : [],
        };

        setMessages((prev) => [...prev, newMessage]);
        setInputValue('');
        setFiles([]);
        setUploadError(null);
        setLoading(true);
        setStreamingText('');
        setBotAction('Thinking...');
        setActiveTool(null);
        setShowPortal(true);
        if (portalTimerRef.current) clearTimeout(portalTimerRef.current);
        portalTimerRef.current = setTimeout(
            () => setShowPortal(false),
            process.env.NODE_ENV === 'test' ? 10 : 1000
        );

        const controller = new AbortController();
        streamControllerRef.current = controller;
        streamAbortReasonRef.current = null;
        const timeoutId = setTimeout(() => {
            streamAbortReasonRef.current = 'timeout';
            controller.abort();
        }, STREAM_TIMEOUT_MS);

        try {
            const formData = new FormData();
            formData.append('prompt', newMessage.text);
            formData.append('personality', selectedPersonality.name);
            if (sessionId) {
                formData.append('session_id', sessionId);
            }
            if (newMessage.attachments) {
                newMessage.attachments.forEach((f) => {
                    formData.append('files', f);
                });
            }

            const response = await fetch('/api/backend/chat_stream', {
                method: 'POST',
                body: formData,
                signal: controller.signal,
            });

            if (response.status === 401) {
                console.warn('Auth failure detected in handleSendMessage. Signing out.');
                signOut();
                return;
            }

            if (response.status === 403) {
                try {
                    const errorData = await response.json();
                    if (errorData.error_code === 'UPGRADE_REQUIRED') {
                        setUpgradeInfo(errorData);
                        setUpgradeRequired(true);
                        return;
                    }
                } catch (e) {
                    console.error('Failed to parse 403 error response', e);
                }
                setMessages((prev) => [
                    ...prev,
                    {
                        id: nextMessageId(),
                        text: 'Access denied for this request.',
                        sender: 'bot',
                        personality: selectedPersonality.name,
                    },
                ]);
                return;
            }

            if (!response.ok) {
                let errorDetail = `Request failed (HTTP ${response.status}).`;
                if (response.status === 429) {
                    const retryAfter = response.headers.get('Retry-After');
                    errorDetail = retryAfter
                        ? `Rate limit exceeded. Please wait ${retryAfter} seconds and try again.`
                        : 'Rate limit exceeded. Please wait a moment and try again.';
                } else {
                    try {
                        const errJson = await response.json();
                        if (errJson?.detail) {
                            errorDetail = String(errJson.detail);
                        }
                    } catch {
                        // Keep default HTTP status message
                    }
                }
                setMessages((prev) => [
                    ...prev,
                    {
                        id: nextMessageId(),
                        text: errorDetail,
                        sender: 'bot',
                        personality: selectedPersonality.name,
                    },
                ]);
                return;
            }

            if (!response.body) {
                setMessages((prev) => [
                    ...prev,
                    {
                        id: nextMessageId(),
                        text: 'Sorry, the response stream was empty.',
                        sender: 'bot',
                        personality: selectedPersonality.name,
                    },
                ]);
                return;
            }

            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let accumulatedText = '';
            let streamError: string | null = null;
            let currentSessionId = sessionId;
            let isResponding = false;
            let buffer = '';

            const processEventBlock = (block: string) => {
                const lines = block.split(/\r?\n/);
                for (const rawLine of lines) {
                    const line = rawLine.trim();
                    if (!line || line.startsWith(':')) continue;
                    if (!line.startsWith('data:')) continue;
                    const payload = line.slice(5).trim();
                    if (!payload || payload === '[DONE]') continue;

                    try {
                        const data = JSON.parse(payload);
                        if (data.session_id && !currentSessionId) {
                            currentSessionId = data.session_id;
                            setSessionId(data.session_id);
                        }
                        if (data.tool_call) {
                            const toolCall = data.tool_call as ToolCall;
                            isResponding = false;
                            setBotAction(`Using tool: ${toolCall.name}...`);
                            setActiveTool({ name: toolCall.name, status: 'running' });
                        }
                        if (data.tool_response) {
                            setActiveTool((prev) => (prev ? { ...prev, status: 'completed' } : null));
                        }
                        if (data.agent_transfer) {
                            isResponding = false;
                            setBotAction(`Transferring to agent: ${data.agent_transfer}...`);
                            setActiveTool(null);
                        }
                        if (data.chunk) {
                            if (!isResponding) {
                                isResponding = true;
                                setBotAction('Responding...');
                            }
                            accumulatedText += data.chunk;
                            setStreamingText(accumulatedText);
                            setActiveTool(null);
                        }
                        if (data.done) {
                            setBotAction(null);
                        }
                        if (data.error) {
                            console.error('Backend error:', data.error);
                            streamError = String(data.error);
                        }
                    } catch (e) {
                        console.error('JSON parse error:', e, 'Line:', line);
                    }
                }
            };

            while (true) {
                const { done, value } = await reader.read();
                if (done) break;

                buffer += decoder.decode(value, { stream: true });
                const parts = buffer.split(/\r?\n\r?\n/);
                buffer = parts.pop() || '';

                for (const part of parts) {
                    processEventBlock(part);
                }
            }

            buffer += decoder.decode();
            if (buffer.trim()) {
                processEventBlock(buffer);
            }

            const finalText = accumulatedText
                ? streamError
                    ? `${accumulatedText}\n\n_Stream interrupted: ${streamError}_`
                    : accumulatedText
                : streamError
                    ? `Sorry, an error occurred: ${streamError}`
                    : 'Sorry, I received an empty response.';

            if (controller.signal.aborted) {
                return;
            }

            setMessages((prev) => [
                ...prev,
                {
                    id: nextMessageId(),
                    text: finalText,
                    sender: 'bot',
                    personality: selectedPersonality.name,
                },
            ]);
            setStreamingText('');
        } catch (error: unknown) {
            const abortReason = streamAbortReasonRef.current;
            if (abortReason === 'clear' || abortReason === 'unmount') {
                return;
            }
            console.error('Error sending message:', error);
            const isTimeout = abortReason === 'timeout' || (error instanceof Error && error.name === 'AbortError');
            setMessages((prev) => [
                ...prev,
                {
                    id: nextMessageId(),
                    text: isTimeout
                        ? 'Sorry, the request timed out. Please try again.'
                        : 'Sorry, I encountered an error.',
                    sender: 'bot',
                    personality: selectedPersonality.name,
                },
            ]);
        } finally {
            clearTimeout(timeoutId);
            if (streamControllerRef.current === controller) {
                streamControllerRef.current = null;
            }
            setLoading(false);
            setBotAction(null);
            setActiveTool(null);
        }
    };

    const handleClearChat = () => {
        if (streamControllerRef.current) {
            streamAbortReasonRef.current = 'clear';
            streamControllerRef.current.abort();
            streamControllerRef.current = null;
        }
        setMessages([]);
        setSessionId(null);
        setStreamingText('');
        setBotAction(null);
        setActiveTool(null);
        setLoading(false);
        setUploadError(null);
    };

    const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
        if (!event.target.files) return;
        const incoming = Array.from(event.target.files);
        event.target.value = '';

        const oversized = incoming.find((f) => f.size > MAX_UPLOAD_FILE_BYTES);
        if (oversized) {
            setUploadError(`"${oversized.name}" exceeds the 10 MB per-file limit.`);
            return;
        }

        if (files.length + incoming.length > MAX_UPLOAD_FILES) {
            setUploadError(`You can attach up to ${MAX_UPLOAD_FILES} files per message.`);
            return;
        }

        setUploadError(null);
        setFiles((prev) => [...prev, ...incoming]);
    };

    const handleRemoveFile = (index: number) => {
        setFiles((prev) => prev.filter((_, i) => i !== index));
    };

    if (status === 'loading') {
        return (
            <Box
                sx={{
                    display: 'flex',
                    justifyContent: 'center',
                    alignItems: 'center',
                    height: '100vh',
                    bgcolor: '#121212',
                }}
            >
                <LinearProgress sx={{ width: '50%' }} />
            </Box>
        );
    }

    if (!session) {
        return (
            <Box
                sx={{
                    height: '100vh',
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'center',
                    alignItems: 'center',
                    p: 2,
                    backgroundImage: 'url(/galaxy_bg.png)',
                    backgroundRepeat: 'repeat',
                    backgroundPosition: 'center',
                    backgroundSize: 'auto',
                    backgroundColor: 'rgba(0,0,0,0.8)',
                    backgroundBlendMode: 'overlay',
                    color: 'white',
                }}
            >
                <Typography variant="h3" color="primary" gutterBottom>
                    Rickbot
                </Typography>
                <Typography variant="h6" gutterBottom sx={{ mb: 4 }}>
                    Wubba Lubba Dub Dub! Sign in to start chatting.
                </Typography>
                <Button variant="contained" color="primary" size="large" onClick={() => signIn()} sx={{ mb: 4 }}>
                    Sign In
                </Button>
                <Link href="/privacy" style={{ textDecoration: 'none' }}>
                    <Typography
                        component="span"
                        variant="body2"
                        color="primary"
                        sx={{ cursor: 'pointer', '&:hover': { textDecoration: 'underline' } }}
                    >
                        Privacy Policy
                    </Typography>
                </Link>
            </Box>
        );
    }

    if (!backendReady && session) {
        return (
            <Box
                sx={{
                    height: '100vh',
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'center',
                    alignItems: 'center',
                    bgcolor: '#121212',
                    color: 'primary.main',
                    p: 3,
                    textAlign: 'center',
                    backgroundImage: 'url(/galaxy_bg.png)',
                    backgroundBlendMode: 'darken',
                    backgroundColor: 'rgba(0,0,0,0.95)',
                }}
            >
                <Box
                    component="img"
                    src="/portal_gun_trans.png"
                    alt="Portal Gun"
                    sx={{
                        width: 200,
                        mb: 4,
                        animation: 'pulse 2s infinite ease-in-out',
                        '@keyframes pulse': {
                            '0%': { transform: 'scale(1)', filter: 'drop-shadow(0 0 10px rgba(57, 255, 20, 0.5))' },
                            '50%': { transform: 'scale(1.1)', filter: 'drop-shadow(0 0 30px rgba(57, 255, 20, 0.8))' },
                            '100%': { transform: 'scale(1)', filter: 'drop-shadow(0 0 10px rgba(57, 255, 20, 0.5))' },
                        },
                    }}
                />
                <Typography variant="h4" sx={{ mb: 2, fontWeight: 'bold' }}>
                    Heating up the portal gun...
                </Typography>
                <Typography variant="body1" color="text.secondary">
                    Talking to the backend. Please wait while we calibrate the interdimensional fluid.
                </Typography>
            </Box>
        );
    }

    return (
        <Box
            sx={{
                height: '100vh',
                display: 'flex',
                flexDirection: 'column',
                maxWidth: 'md',
                margin: '0 auto',
                p: 2,
                backgroundImage: 'url(/galaxy_bg.png)',
                backgroundRepeat: 'repeat',
                backgroundPosition: 'center',
                backgroundSize: 'auto',
                backgroundColor: 'rgba(0,0,0,0.85)',
                backgroundBlendMode: 'darken',
            }}
        >
            <Header
                personalities={personalities}
                selectedPersonality={selectedPersonality}
                onPersonalityChange={(p) => setSelectedPersonality(p)}
                onClearChat={handleClearChat}
            />

            {/* Persona Profile Area */}
            <Paper elevation={3} sx={{ p: 2, mb: 2, bgcolor: '#000000', borderLeft: '4px solid', borderColor: '#000000' }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
                    <Avatar src={selectedPersonality.avatar} sx={{ width: 64, height: 64 }} />
                    <Box>
                        <Typography variant="h6" color="primary.main" sx={{ fontWeight: 'bold' }}>
                            {selectedPersonality.title}
                        </Typography>
                        <Typography variant="body2" color="text.primary" sx={{ mb: 0.5 }}>
                            {selectedPersonality.overview}
                        </Typography>
                        <Typography
                            variant="caption"
                            color="secondary.main"
                            sx={{ fontStyle: 'italic', fontWeight: 'bold', textShadow: '0 0 5px rgba(255, 64, 255, 0.5)' }}
                        >
                            {selectedPersonality.welcome}
                        </Typography>
                    </Box>
                </Box>
            </Paper>

            <Paper elevation={3} sx={{ flexGrow: 1, overflow: 'auto', p: 2, mb: 2, bgcolor: 'rgba(0,0,0,0.9)' }}>
                <List>
                    {messages.map((msg) => (
                        <ListItem key={msg.id} alignItems="flex-start">
                            <ListItemAvatar>
                                <Avatar
                                    src={
                                        msg.sender === 'user'
                                            ? session?.user?.image || '/avatars/morty.png'
                                            : `/avatars/${(msg.personality || selectedPersonality.name).toLowerCase()}.png`
                                    }
                                />
                            </ListItemAvatar>
                            <ListItemText
                                primary={
                                    <Box
                                        component="span"
                                        sx={{
                                            fontWeight: 'bold',
                                            color: msg.sender === 'user' ? 'secondary.main' : 'primary.main',
                                            textShadow:
                                                msg.sender === 'user' ? '0 0 5px rgba(255, 64, 255, 0.5)' : 'none',
                                        }}
                                    >
                                        {msg.sender === 'user' ? 'You' : msg.personality}
                                    </Box>
                                }
                                slotProps={{ secondary: { component: 'div' } }}
                                secondary={
                                    <Box sx={{ color: 'text.primary' }}>
                                        {msg.attachments && msg.attachments.length > 0 && (
                                            <Box sx={{ mb: 1, display: 'flex', gap: 1, flexWrap: 'wrap' }}>
                                                {msg.attachments.map((att, i) => {
                                                    if (!(att instanceof File)) return null;
                                                    return <AttachmentItem key={`${att.name}-${att.size}-${i}`} file={att} />;
                                                })}
                                            </Box>
                                        )}
                                        <ReactMarkdown components={markdownComponents}>{msg.text}</ReactMarkdown>
                                    </Box>
                                }
                            />
                        </ListItem>
                    ))}
                    {loading && (
                        <ListItem alignItems="flex-start">
                            <ListItemAvatar>
                                <Avatar src={`/avatars/${selectedPersonality.name.toLowerCase()}.png`} />
                            </ListItemAvatar>
                            <ListItemText
                                primary={
                                    <Box component="span" sx={{ fontWeight: 'bold', color: 'primary.main' }}>
                                        {selectedPersonality.name}
                                    </Box>
                                }
                                slotProps={{ secondary: { component: 'div' } }}
                                secondary={
                                    <Box sx={{ color: 'text.primary' }}>
                                        <Thinking action={botAction} activeTool={activeTool} />
                                        {streamingText && (
                                            <ReactMarkdown components={markdownComponents}>
                                                {streamingText}
                                            </ReactMarkdown>
                                        )}
                                    </Box>
                                }
                            />
                        </ListItem>
                    )}
                    {loading && !streamingText && <LinearProgress color="secondary" />}
                    <div ref={messagesEndRef} />
                </List>
            </Paper>

            {uploadError && (
                <Alert severity="warning" onClose={() => setUploadError(null)} sx={{ mb: 1 }}>
                    {uploadError}
                </Alert>
            )}

            <Box sx={{ display: 'flex', alignItems: 'center' }}>
                <input
                    accept="image/*,video/*,application/pdf,text/plain"
                    style={{ display: 'none' }}
                    id="raised-button-file"
                    type="file"
                    multiple
                    onChange={handleFileChange}
                />
                <label htmlFor="raised-button-file">
                    <IconButton color="primary" aria-label="upload picture" component="span" disabled={loading}>
                        <AttachFileIcon />
                    </IconButton>
                </label>
                {files.length > 0 && (
                    <Box sx={{ mr: 1, display: 'flex', gap: 0.5, flexWrap: 'wrap', maxWidth: '240px' }}>
                        {files.map((f, i) => (
                            <Chip
                                key={`${f.name}-${f.size}-${i}`}
                                label={f.name}
                                size="small"
                                onDelete={() => handleRemoveFile(i)}
                                sx={{ bgcolor: 'rgba(255,255,255,0.1)', color: 'white' }}
                            />
                        ))}
                    </Box>
                )}
                <TextField
                    fullWidth
                    variant="outlined"
                    placeholder={selectedPersonality.prompt_question}
                    value={inputValue}
                    onChange={(e) => setInputValue(e.target.value)}
                    onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey && !loading && !e.nativeEvent.isComposing) {
                            e.preventDefault();
                            handleSendMessage();
                        }
                    }}
                    sx={{
                        mr: 1,
                        bgcolor: 'background.paper',
                        '& .MuiOutlinedInput-root': {
                            height: 56,
                        },
                    }}
                />
                <Button
                    variant="contained"
                    onClick={handleSendMessage}
                    disabled={loading}
                    sx={{
                        height: 56,
                        minWidth: '120px',
                        pl: 3,
                        bgcolor: '#000000',
                        color: '#fff',
                        border: '2px solid #000000',
                        '&:hover': {
                            bgcolor: '#111',
                            borderColor: 'secondary.main',
                        },
                        display: 'flex',
                        alignItems: 'center',
                        gap: 1,
                    }}
                >
                    Send
                    <Box
                        component="img"
                        src="/portal_gun_trans.png"
                        alt=""
                        sx={{ height: 40 }}
                        data-testid="portal-gun-icon"
                    />
                </Button>
            </Box>

            {/* Swirling Portal Animation Overlay */}
            <PortalAnimation show={showPortal} />

            <Box sx={{ display: 'flex', justifyContent: 'center', mt: 1 }}>
                <Link href="/privacy" style={{ textDecoration: 'none' }}>
                    <Typography
                        component="span"
                        variant="caption"
                        color="primary"
                        sx={{ cursor: 'pointer', '&:hover': { textDecoration: 'underline' } }}
                    >
                        Privacy Policy
                    </Typography>
                </Link>
            </Box>

            {/* Upgrade Required Modal */}
            <Dialog
                open={upgradeRequired}
                onClose={() => setUpgradeRequired(false)}
                slotProps={{
                    paper: {
                        sx: {
                            bgcolor: '#1a1a1a',
                            color: 'white',
                            border: '2px solid',
                            borderColor: 'primary.main',
                            borderRadius: 2,
                        },
                    },
                }}
            >
                <DialogTitle sx={{ color: 'primary.main', fontWeight: 'bold', display: 'flex', alignItems: 'center', gap: 1 }}>
                    <Box component="img" src="/portal_gun_trans.png" alt="" sx={{ height: 32 }} />
                    Upgrade Required
                </DialogTitle>
                <DialogContent>
                    <Typography variant="body1" sx={{ mb: 2 }}>
                        {upgradeInfo?.detail || 'This persona is restricted to Supporters.'}
                    </Typography>
                    <Typography variant="body2" color="text.secondary">
                        Become a Supporter to unlock all interdimensional personalities and help keep Rickbot alive!
                    </Typography>
                </DialogContent>
                <DialogActions sx={{ p: 2 }}>
                    <Button onClick={() => setUpgradeRequired(false)} variant="outlined" color="secondary">
                        Close
                    </Button>
                    <Button
                        variant="contained"
                        color="primary"
                        onClick={() => {
                            window.alert('One-time purchase flow coming soon! Wubba Lubba Dub Dub!');
                            setUpgradeRequired(false);
                        }}
                    >
                        Upgrade Now
                    </Button>
                </DialogActions>
            </Dialog>
        </Box>
    );
}
