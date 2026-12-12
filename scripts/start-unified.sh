#!/bin/bash
set -euo pipefail

FASTAPI_PID=""
NEXT_PID=""
READY_PID=""
SHUTTING_DOWN=0

cleanup() {
    if [[ "$SHUTTING_DOWN" -eq 1 ]]; then
        return
    fi
    SHUTTING_DOWN=1
    echo "Shutting down unified container..."
    if [[ -n "$READY_PID" ]] && kill -0 "$READY_PID" 2>/dev/null; then
        kill -TERM "$READY_PID" 2>/dev/null || true
    fi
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

# Wait for FastAPI to become ready using a single backgrounded Python process
# (avoids fork churn during cold start while keeping PID 1 responsive to SIGTERM/SIGINT)
echo "Waiting for FastAPI to be ready..."
python3 - "$FASTAPI_PID" <<'PY' &
import http.client
import os
import sys
import time
import urllib.request


def is_process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as status_file:
            for line in status_file:
                if line.startswith("State:"):
                    return not line.split(":", 1)[1].lstrip().startswith(("Z", "X"))
    except OSError:
        # Process vanished between kill(0) and open(), or /proc is unavailable.
        try:
            os.kill(pid, 0)
        except OSError:
            return False
    return True


pid = int(sys.argv[1])
deadline = time.monotonic() + 60.0
while time.monotonic() < deadline:
    if not is_process_alive(pid):
        print("Error: FastAPI backend exited prematurely.", file=sys.stderr)
        sys.exit(2)
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/", timeout=1):
            print("FastAPI is ready!")
            sys.exit(0)
    except (OSError, http.client.HTTPException):
        time.sleep(0.25)

print("Error: FastAPI backend failed to become ready within 60 seconds.", file=sys.stderr)
sys.exit(1)
PY
READY_PID=$!

if ! wait "$READY_PID"; then
    READY_PID=""
    cleanup
    exit 1
fi
READY_PID=""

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
