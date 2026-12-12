#!/bin/bash
set -euo pipefail

FASTAPI_PID=""
NEXT_PID=""
SHUTTING_DOWN=0

cleanup() {
    if [[ "$SHUTTING_DOWN" -eq 1 ]]; then
        return
    fi
    SHUTTING_DOWN=1
    echo "Shutting down unified container..."
    if [[ -n "$NEXT_PID" ]] && kill -0 "$NEXT_PID" 2>/dev/null; then
        kill -TERM "$NEXT_PID" 2>/dev/null || true
    fi
    if [[ -n "$FASTAPI_PID" ]] && kill -0 "$FASTAPI_PID" 2>/dev/null; then
        kill -TERM "$FASTAPI_PID" 2>/dev/null || true
    fi
    wait 2>/dev/null || true
}
trap 'cleanup; exit 0' SIGTERM SIGINT

# Start FastAPI on loopback only (Next.js proxies /api/backend/* -> 127.0.0.1:8000)
echo "Starting FastAPI backend on 127.0.0.1:8000..."
uvicorn src.main:app --host 127.0.0.1 --port 8000 &
FASTAPI_PID=$!

# Wait for FastAPI to become ready using a single Python process (avoids fork churn during cold start)
echo "Waiting for FastAPI to be ready..."
if ! python3 - "$FASTAPI_PID" <<'PY'
import os
import sys
import time
import urllib.request

pid = int(sys.argv[1])
deadline = time.monotonic() + 60.0
while time.monotonic() < deadline:
    try:
        os.kill(pid, 0)
    except OSError:
        print("Error: FastAPI backend exited prematurely.", file=sys.stderr)
        sys.exit(2)
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/", timeout=1):
            print("FastAPI is ready!")
            sys.exit(0)
    except OSError:
        time.sleep(0.25)

print("Error: FastAPI backend failed to become ready within 60 seconds.", file=sys.stderr)
sys.exit(1)
PY
then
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
