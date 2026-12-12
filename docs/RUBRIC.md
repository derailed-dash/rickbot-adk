# Rickbot-ADK — Three-Tier Verification Rubric

This rubric defines the binary (`B1`–`B10`) acceptance invariants for `rickbot-adk`, evaluated across Dazbo's 3-tier verification funnel (`tiered-rubric-loop`):

1. **Tier 1 (Deterministic — `$0`, local)**: `make check` (`codespell`, `ruff`, `mypy --no-incremental`, Python unit tests, Next.js Jest tests).
2. **Tier 1.5 (Calibrated Probabilistic — `gemini-decision-1`, 0 output tokens)**: `make rubric` (invokes `eval_rubric.py --spec docs/RUBRIC.md --json`).
3. **Tier 2 (Stateless Semantic Critic)**: Fresh read-only subagent for grey-zone escalations and final `[arch]` / `[security]` sign-off.

## Binary Assertions (`B1`–`B10`)

| ID | Falsifiable Condition | Verification Target |
| :--- | :--- | :--- |
| `B1 [det]` | Static checks (`codespell`, `ruff`, `mypy --no-incremental`), Python unit tests, and Next.js Jest tests all exit `0` | `make check` |
| `B2 [security]` | `get_rate_limit_key` reads `request.scope["user"]` and keys authenticated requests by `provider:id` rather than falling back to `127.0.0.1` | `src/rickbot_utils/rate_limit.py, src/rickbot_agent/auth_middleware.py, src/tests/unit/test_rate_limit.py` |
| `B3 [security]` | Firestore errors in `get_required_role` and `get_user_role` propagate and fail closed with HTTP `503`, and unknown personalities return HTTP `400` | `src/rickbot_agent/services.py, src/main.py, src/tests/unit/test_access_control_dependency.py` |
| `B4 [security]` | `_process_files` enforces streaming file size/count/MIME limits and filename sanitisation, and `/artifacts/{filename}` sets `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff` | `src/main.py, src/tests/unit/test_api_artifacts_and_uploads.py` |
| `B5 [security]` | NextAuth `session` callback omits raw `accessToken` and `idToken`, and `/api/backend/[...path]` attaches `Authorization: Bearer` server-side with Google token refresh persistence | `src/nextjs_fe/pages/api/auth/[...nextauth].ts, src/nextjs_fe/pages/api/backend/[...path].ts, src/nextjs_fe/__tests__/BackendProxy.test.ts` |
| `B6 [arch]` | All ADK agents use `Gemini(..., use_interactions_api=True)` with `gemini-4-hydrogen` default (`gemini-4-neon` override for `Dazbo`), `ThinkingConfig`, and `GenerateContentConfig` omits deprecated `temperature` | `src/rickbot_agent/agent.py, src/rickbot_utils/config.py, src/rickbot_agent/data/personalities.yaml, src/tests/unit/test_agent_gemini4_config.py` |
| `B7 [arch]` | FastAPI `/chat` and `/chat_stream` wrap `runner.run_async` in `asyncio.timeout`, filter `getattr(part, "thought", False) is True`, and offload blocking auth/Firestore I/O via `asyncio.to_thread` | `src/main.py, src/rickbot_agent/auth_middleware.py` |
| `B8 [arch]` | `Chat.tsx` renders HTTP `429`/`5xx` and mid-stream SSE `data.error`, parses CRLF split chunks with `TextDecoder` flush, disables Send/Enter while loading, and aborts in-flight streams on clear/unmount | `src/nextjs_fe/components/Chat.tsx, src/nextjs_fe/__tests__/Chat.test.tsx` |
| `B9 [docs]` | `README.md`, `GEMINI.md`, `docs/design.md`, and `docs/containers.md` contain no Mermaid/ASCII diagrams, no `file:///` URIs, and no retired Google Cloud AI product names | `README.md, GEMINI.md, docs/design.md, docs/containers.md` |
| `B10 [mech]` | No `.env.enc` or plaintext secret files are tracked in Git, and `scripts/setup-env.sh` hydrates local `.env` and `src/nextjs_fe/.env.local` from GCP Secret Manager | `scripts/setup-env.sh, .gitignore` |
