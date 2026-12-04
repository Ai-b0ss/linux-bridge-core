#!/usr/bin/env bash
set -euo pipefail

# One-command installer for FF Linux Bridge v3 + GitHub Issues Transport (VPN-free)
# Protocol-compatible with ff-win-github-comment-v5 (Yan Bridge / Brother Bridge architecture)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/ff-linux-bridge"
GH_DIR="$CONFIG_DIR/github-transport"
SECRET_FILE="$CONFIG_DIR/rpc-secret.txt"
ENV_FILE="$CONFIG_DIR/bridge.env"
GH_ENV_FILE="$GH_DIR/github-transport.env"
GH_CONFIG_FILE="$GH_DIR/github_transport_config.json"
TOKEN_FILE="$GH_DIR/github-token.txt"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

REPO_SLUG="${FF_GH_REPOSITORY:-}"
INBOX_ISSUE="${FF_GH_INBOX_ISSUE:-1}"
DEVICE_NAME="${FF_DEVICE_NAME:-$(hostname | tr -cd 'A-Za-z0-9_.-' | cut -c1-64)}"
ALLOWED_SENDERS="${FF_GH_ALLOWED_SENDERS:-Ai-b0ss}"
PORT="${FF_LINUX_PORT:-39073}"
POLL_SECONDS="${FF_GH_POLL_SECONDS:-1.0}"
GH_TOKEN_ARG="${GH_TOKEN:-}"
TOKEN_FILE_ARG=""
NO_SYSTEMD="0"

usage() {
  cat <<'EOF'
Usage: ./install-github-transport.sh --repo OWNER/REPO [options]

Options:
  --repo OWNER/REPO         Private GitHub support repository (required)
  --issue N                 Inbox issue number (default: 1)
  --device NAME             Device identifier (default: hostname)
  --allowed-senders CSV     Comma-separated allowed GitHub senders (default: Ai-b0ss)
  --port PORT               Local FF Linux Bridge RPC port (default: 39073)
  --poll SECONDS            GitHub polling interval in seconds (default: 1.0)
  --token TOKEN             GitHub PAT (saved with chmod 600; optional if gh auth is logged in)
  --token-file PATH         Existing file containing GitHub PAT
  --no-systemd              Start daemons in background via nohup instead of systemd --user
  -h, --help                Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) REPO_SLUG="$2"; shift 2 ;;
    --issue) INBOX_ISSUE="$2"; shift 2 ;;
    --device) DEVICE_NAME="$2"; shift 2 ;;
    --allowed-senders) ALLOWED_SENDERS="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --poll) POLL_SECONDS="$2"; shift 2 ;;
    --token) GH_TOKEN_ARG="$2"; shift 2 ;;
    --token-file) TOKEN_FILE_ARG="$2"; shift 2 ;;
    --no-systemd) NO_SYSTEMD="1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ -z "$REPO_SLUG" ]]; then
  echo "ERROR: --repo OWNER/REPO is required." >&2
  usage
  exit 2
fi

echo "[ff-linux-gh] Step 1/4: Installing local FF Linux Bridge v3 RPC server (port $PORT)..."
FF_LINUX_PORT="$PORT" FF_DEVICE_NAME="$DEVICE_NAME" bash "$SCRIPT_DIR/install.sh"

mkdir -p "$GH_DIR"
chmod 700 "$CONFIG_DIR" "$GH_DIR"

echo "[ff-linux-gh] Step 2/4: Checking GitHub authentication..."
if [[ -n "$TOKEN_FILE_ARG" ]]; then
  cp "$TOKEN_FILE_ARG" "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
  echo "  OK: Copied GitHub token to $TOKEN_FILE (mode 0600)"
elif [[ -n "$GH_TOKEN_ARG" ]]; then
  printf '%s\n' "$GH_TOKEN_ARG" > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
  echo "  OK: Saved GitHub token to $TOKEN_FILE (mode 0600)"
elif [[ -s "$TOKEN_FILE" ]]; then
  chmod 600 "$TOKEN_FILE"
  echo "  OK: Reusing existing token file $TOKEN_FILE"
elif command -v gh >/dev/null 2>&1 && gh auth token >/dev/null 2>&1; then
  echo "  OK: Using authenticated gh CLI session ($(gh api user --jq .login 2>/dev/null || echo 'verified'))"
else
  echo "ERROR: No GitHub token found. Either run 'gh auth login' first or pass --token <PAT>." >&2
  exit 1
fi

echo "[ff-linux-gh] Step 3/4: Writing GitHub transport config ($GH_CONFIG_FILE)..."
python3 - "$GH_CONFIG_FILE" "$REPO_SLUG" "$INBOX_ISSUE" "$DEVICE_NAME" "$ALLOWED_SENDERS" "$PORT" "$SECRET_FILE" "$TOKEN_FILE" <<'PY'
import json, sys, shutil
from datetime import datetime, timezone
from pathlib import Path

cfg_path, repo, issue, device, senders_csv, port, secret_file, token_file = sys.argv[1:]
senders = [s.strip() for s in senders_csv.split(",") if s.strip()]
cfg = {
    "schema": "ff-win-github-transport-config-v2",
    "repository": repo,
    "inbox_issue": int(issue),
    "device": device,
    "allowed_senders": senders or ["Ai-b0ss"],
    "branch": "main",
    "results_branch": "ff-transport-results",
    "rotation_comments": 1000,
    "rpc_url": f"http://127.0.0.1:{port}/rpc",
    "rpc_secret_file": secret_file,
    "gh_path": shutil.which("gh") or "gh",
    "installed_at": datetime.now(timezone.utc).isoformat(),
}
if Path(token_file).is_file():
    cfg["token_file"] = token_file
Path(cfg_path).write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY
chmod 600 "$GH_CONFIG_FILE"

cat > "$GH_ENV_FILE" <<EOF
FF_BRIDGE_ROOT=$CONFIG_DIR
FF_GH_HOME=$GH_DIR
FF_RPC_SECRET_FILE=$SECRET_FILE
FF_V3_RPC_URL=http://127.0.0.1:$PORT/rpc
FF_GH_POLL_SECONDS=$POLL_SECONDS
EOF
chmod 600 "$GH_ENV_FILE"

echo "[ff-linux-gh] Step 4/4: Starting FF Linux GitHub Transport daemon..."
if [[ "$NO_SYSTEMD" != "1" ]] && command -v systemctl >/dev/null 2>&1 && systemctl --user status >/dev/null 2>&1; then
  mkdir -p "$SYSTEMD_USER_DIR"
  sed "s|__BRIDGE_DIR__|$SCRIPT_DIR|g; s|__ENV_FILE__|$GH_ENV_FILE|g" \
    "$SCRIPT_DIR/systemd/ff-linux-github-transport.service" > "$SYSTEMD_USER_DIR/ff-linux-github-transport.service"
  systemctl --user daemon-reload
  systemctl --user enable --now ff-linux-github-transport.service
  if command -v loginctl >/dev/null 2>&1; then
    loginctl enable-linger "$USER" >/dev/null 2>&1 || true
  fi
  echo "  OK: systemd user service active: ff-linux-github-transport.service"
else
  echo "  NOTE: Starting both daemons in background via nohup (systemd --user disabled or unavailable)."
  if ! curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    nohup env PYTHONPATH="$SCRIPT_DIR" FF_LINUX_PORT="$PORT" FF_DEVICE_NAME="$DEVICE_NAME" FF_RPC_SECRET_FILE="$SECRET_FILE" \
      python3 -m ff_linux_bridge.server > "$CONFIG_DIR/bridge.log" 2>&1 &
    sleep 1
  fi
  nohup env PYTHONPATH="$SCRIPT_DIR" FF_BRIDGE_ROOT="$CONFIG_DIR" FF_GH_HOME="$GH_DIR" \
    FF_RPC_SECRET_FILE="$SECRET_FILE" FF_V3_RPC_URL="http://127.0.0.1:$PORT/rpc" FF_GH_POLL_SECONDS="$POLL_SECONDS" \
    python3 -m github_transport.ff_linux_github_comment_daemon > "$GH_DIR/daemon.log" 2>&1 &
  echo "  OK: Background daemon started (logs: $GH_DIR/daemon.log)"
fi

sleep 2
echo ""
echo "=== Verification ==="
curl -fsS "http://127.0.0.1:$PORT/health" && echo "" || echo "WARN: Local RPC /health did not respond yet"
if [[ -f "$GH_DIR/comment_transport_health.json" ]]; then
  echo "GitHub Transport Health:"
  cat "$GH_DIR/comment_transport_health.json"
  echo ""
else
  echo "NOTE: Health file will appear after first poll cycle: $GH_DIR/comment_transport_health.json"
fi
echo ""
echo "Ready! Device '$DEVICE_NAME' is listening on $REPO_SLUG Issue #$INBOX_ISSUE."
