#!/usr/bin/env bash
# fm-remote-bridge.sh - start the LAN mobile bridge and print the connect banner.
#
# This is the launcher the /firstmate-claude-remote and /firstmate-codex-remote
# skills call. It owns the runtime infrastructure the Node bridge
# (bin/fm-remote-bridge.mjs) should not: TLS cert, pairing token, LAN IP
# discovery, the human-facing connect banner, and the optional caffeinate
# keep-awake. Design: data/mobile-bridge-m7/report.md (Option A). Usage:
# docs/remote-bridge.md.
#
# Usage:
#   fm-remote-bridge.sh --agent claude|codex [options]
# Options:
#   --agent <claude|codex>   which session transcript/format to stream (default claude)
#   --target <t>             injection target: a task id, "session:window", or "%pane".
#                            Default: the current tmux pane (the session this runs in).
#   --transcript <path>      explicit session JSONL to stream (default: auto-resolve)
#   --port <n>               HTTPS port (default 8787)
#   --host <ip>              bind address (default: detected LAN IP; falls back to 127.0.0.1)
#   --no-caffeinate          do not offer/start caffeinate keep-awake
#   --print-only             resolve+print the connect banner and exit (no server)
#
# The pairing token and self-signed TLS cert are generated once and cached under
# $FM_HOME/state/remote-bridge/ (0700), reused across restarts. mkcert is used
# when installed (locally-trusted, no per-phone cert warning); otherwise openssl
# produces a self-signed cert the captain accepts once on the phone.
set -eu

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FM_ROOT="${FM_ROOT_OVERRIDE:-$(cd "$SCRIPT_DIR/.." && pwd)}"
FM_HOME="${FM_HOME:-$FM_ROOT}"
WEB_DIR="$FM_ROOT/web/remote"
BRIDGE_JS="$SCRIPT_DIR/fm-remote-bridge.mjs"
FM_SEND="$SCRIPT_DIR/fm-send.sh"

AGENT=claude
TARGET=""
TRANSCRIPT=""
PORT=8787
HOST=""
CAFFEINATE=1
PRINT_ONLY=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --agent) AGENT=${2:?}; shift 2 ;;
    --target) TARGET=${2:?}; shift 2 ;;
    --transcript) TRANSCRIPT=${2:?}; shift 2 ;;
    --port) PORT=${2:?}; shift 2 ;;
    --host) HOST=${2:?}; shift 2 ;;
    --no-caffeinate) CAFFEINATE=0; shift ;;
    --print-only) PRINT_ONLY=1; shift ;;
    -h|--help) sed -n '2,30p' "$0"; exit 0 ;;
    *) echo "fm-remote-bridge.sh: unknown argument: $1" >&2; exit 2 ;;
  esac
done

case "$AGENT" in
  claude|codex) ;;
  *) echo "fm-remote-bridge.sh: --agent must be claude or codex" >&2; exit 2 ;;
esac

command -v node >/dev/null 2>&1 || { echo "fm-remote-bridge.sh: node is required" >&2; exit 1; }
[ -f "$BRIDGE_JS" ] || { echo "fm-remote-bridge.sh: missing $BRIDGE_JS" >&2; exit 1; }
[ -d "$WEB_DIR" ] || { echo "fm-remote-bridge.sh: missing web assets $WEB_DIR" >&2; exit 1; }

STATE_DIR="$FM_HOME/state/remote-bridge"
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR" 2>/dev/null || true

# --- pairing token (generate once, reuse) -----------------------------------
TOKEN_FILE="$STATE_DIR/token"
if [ ! -s "$TOKEN_FILE" ]; then
  # A short, readable secret code: 4 groups of hex from a CSPRNG.
  token=$(node -e 'const c=require("node:crypto");const h=c.randomBytes(8).toString("hex");console.log(h.match(/.{1,4}/g).join("-"))')
  umask 077
  printf '%s\n' "$token" > "$TOKEN_FILE"
fi
TOKEN=$(cat "$TOKEN_FILE")

# --- LAN IP discovery -------------------------------------------------------
detect_lan_ip() {
  local ip=""
  local iface
  for iface in en0 en1 en2; do
    ip=$(ipconfig getifaddr "$iface" 2>/dev/null) && [ -n "$ip" ] && { printf '%s\n' "$ip"; return 0; }
  done
  # Linux / generic fallback.
  ip=$(hostname -I 2>/dev/null | awk '{print $1}')
  [ -n "$ip" ] && { printf '%s\n' "$ip"; return 0; }
  return 1
}

if [ -z "$HOST" ]; then
  HOST=$(detect_lan_ip) || HOST="127.0.0.1"
fi

# --- TLS cert (mkcert if present, else openssl self-signed) -----------------
CERT_FILE="$STATE_DIR/cert.pem"
KEY_FILE="$STATE_DIR/key.pem"
CERT_HOST_FILE="$STATE_DIR/cert-host"
CERT_HOST_PREV=""
[ -f "$CERT_HOST_FILE" ] && CERT_HOST_PREV=$(cat "$CERT_HOST_FILE")

if [ ! -s "$CERT_FILE" ] || [ ! -s "$KEY_FILE" ] || [ "$CERT_HOST_PREV" != "$HOST" ]; then
  umask 077
  if command -v mkcert >/dev/null 2>&1; then
    mkcert -cert-file "$CERT_FILE" -key-file "$KEY_FILE" "$HOST" localhost 127.0.0.1 >/dev/null 2>&1 \
      || { echo "fm-remote-bridge.sh: mkcert failed" >&2; exit 1; }
    CERT_KIND="mkcert (locally-trusted)"
  elif command -v openssl >/dev/null 2>&1; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
      -keyout "$KEY_FILE" -out "$CERT_FILE" \
      -subj "/CN=firstmate-remote-bridge" \
      -addext "subjectAltName=IP:$HOST,DNS:localhost,IP:127.0.0.1" >/dev/null 2>&1 \
      || { echo "fm-remote-bridge.sh: openssl cert generation failed" >&2; exit 1; }
    CERT_KIND="openssl self-signed (accept once on the phone)"
  else
    echo "fm-remote-bridge.sh: need mkcert or openssl to make a TLS cert" >&2
    exit 1
  fi
  printf '%s\n' "$HOST" > "$CERT_HOST_FILE"
else
  if command -v mkcert >/dev/null 2>&1; then
    CERT_KIND="mkcert (locally-trusted, cached)"
  else
    CERT_KIND="openssl self-signed, cached (accept once on the phone)"
  fi
fi

# --- injection target: default to the current tmux pane ---------------------
if [ -z "$TARGET" ] && [ -n "${TMUX:-}" ] && command -v tmux >/dev/null 2>&1; then
  TARGET=$(tmux display-message -p '#{session_name}:#{window_index}' 2>/dev/null || true)
fi

# --- transcript cwd (for Claude auto-resolve) -------------------------------
CWD=""
if [ -z "$TRANSCRIPT" ] && [ "$AGENT" = claude ]; then
  if [ -n "${TMUX:-}" ] && [ -n "$TARGET" ] && command -v tmux >/dev/null 2>&1; then
    CWD=$(tmux display-message -p -t "$TARGET" '#{pane_current_path}' 2>/dev/null || true)
  fi
  [ -n "$CWD" ] || CWD=$PWD
fi

URL="https://$HOST:$PORT/?token=$TOKEN"

print_banner() {
  echo ""
  echo "  firstmate remote bridge - $AGENT session"
  echo "  ------------------------------------------------"
  echo "  Open on your phone (same Wi-Fi):"
  echo "      $URL"
  echo "  Secret code:   $TOKEN"
  echo "  TLS:           $CERT_KIND"
  [ -n "$TARGET" ] && echo "  Injects into:  $TARGET"
  [ -n "$TRANSCRIPT" ] && echo "  Transcript:    $TRANSCRIPT"
  echo ""
  echo "  On the phone: accept the certificate if prompted, enter the secret code,"
  echo "  then grant microphone permission to dictate. The command box always works"
  echo "  without the mic."
  if command -v qrencode >/dev/null 2>&1; then
    echo ""
    qrencode -t ANSIUTF8 "$URL" 2>/dev/null || true
  fi
  echo ""
}

print_banner

if [ "$PRINT_ONLY" -eq 1 ]; then
  exit 0
fi

# --- assemble bridge args ---------------------------------------------------
set -- --agent "$AGENT" --host "$HOST" --port "$PORT" \
  --cert "$CERT_FILE" --key "$KEY_FILE" --token "$TOKEN" \
  --web-dir "$WEB_DIR" --fm-send "$FM_SEND" --fm-home "$FM_HOME"
[ -n "$TARGET" ] && set -- "$@" --target "$TARGET"
[ -n "$TRANSCRIPT" ] && set -- "$@" --transcript "$TRANSCRIPT"
[ -n "$CWD" ] && set -- "$@" --cwd "$CWD"

# --- keep-awake: caffeinate tied to this bridge process ---------------------
# caffeinate -is -w <pid> holds idle+closed-lid(AC) sleep off only while the
# bridge runs, then auto-releases (report section 4). Amphetamine is the manual
# alternative for lid-closed-on-battery; that case is called out in the docs.
CAFFEINATE_PID=""
cleanup() {
  [ -n "$CAFFEINATE_PID" ] && kill "$CAFFEINATE_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

if [ "$CAFFEINATE" -eq 1 ] && command -v caffeinate >/dev/null 2>&1; then
  node "$BRIDGE_JS" "$@" &
  BRIDGE_PID=$!
  caffeinate -is -w "$BRIDGE_PID" &
  CAFFEINATE_PID=$!
  echo "  keep-awake: caffeinate -is bound to bridge pid $BRIDGE_PID"
  wait "$BRIDGE_PID"
else
  exec node "$BRIDGE_JS" "$@"
fi
