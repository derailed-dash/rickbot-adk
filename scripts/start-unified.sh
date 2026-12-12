#!/bin/bash
set -euo pipefail

FASTAPI_PID=""
NEXT_PID=""

cleanup() {
    echo "Shutting down unified container..."
    if [[ -n "$NEXT_PID" ]] && kill -0 "$NEXT_PID" 2>/dev/null; then
        kill -TERM "$NEXT_PID" 2>/dev/null || true
    fi
    if [[ -n "$FASTAPI_PID" ]] && kill -0 "$FASTAPI_PID" 2>/dev/null; then
        kill -TERM "$FASTAPI_PID" 2>/dev/null || true
    fi
    wait 2>/dev/null || true
}
trap cleanup SIGTERM SIGINT

# Start FastAPI on loopback only (Next.js proxies /api/* -> 127.0.0.1:8000)
echo "Starting FastAPI backend on 127.0.0.1:8000..."
PORT=8000 fastapi run src/main.py --port 8000 --host 127.0.0.1 &
FASTAPI_PID=$!

# Wait for FastAPI to become ready; fail fast if it crashes or times out
echo "Waiting for FastAPI to be ready..."
READY=0
for i in {1..30}; do
    if ! kill -0 "$FASTAPI_PID" 2>/dev/null; then
        echo "Error: FastAPI backend exited prematurely." >&2
        exit 1
    fi
    if python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/', timeout=2)" >/dev/null 2>&1; then
        echo "FastAPI is ready!"
        READY=1
        break
    fi
    echo "Waiting... ($i)"
    sleep 2
done

if [[ "$READY" -ne 1 ]]; then
    echo "Error: FastAPI backend failed to become ready within 60 seconds." >&2
    cleanup
    exit 1
fi

# Start Next.js on port 8080 and exit if either process terminates
echo "Starting Next.js frontend on port 8080..."
export PORT=8080
export HOSTNAME=0.0.0.0
node server.js &
NEXT_PID=$!

EXIT_CODE=0
wait -n "$FASTAPI_PID" "$NEXT_PID" || EXIT_CODE=$?
echo "A managed process exited with status ${EXIT_CODE}; terminating container." >&2
cleanup
exit "$EXIT_CODE"
