#!/usr/bin/env bash
set -euo pipefail

JOURNAL_LINES=40
SEND_TELEGRAM=0
OUTPUT_DIR=""
ARI_BIN="${ARI_BIN:-}"
ARI_ENV_FILE="${ARI_ENV_FILE:-${HOME}/.config/ari-agent/ari.env}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --send-telegram)
      SEND_TELEGRAM=1
      shift
      ;;
    --journal-lines)
      JOURNAL_LINES="${2:-}"
      shift 2
      ;;
    --output-dir)
      OUTPUT_DIR="${2:-}"
      shift 2
      ;;
    -h|--help)
      cat <<'EOF'
Usage: ./deploy/ubuntu/smoke-test.sh [--send-telegram] [--journal-lines N] [--output-dir PATH]

Runs the practical Ubuntu alpha smoke test:
- ari doctor
- ari first-run
- ari provider-doctor
- systemd service status
- recent journal logs
- support bundle creation

Options:
  --send-telegram     Send the support bundle to the configured Telegram admin chat.
  --journal-lines N   Number of journal lines to capture per service. Default: 40
  --output-dir PATH   Directory for the support bundle zip.

Environment:
  ARI_BIN            Optional explicit path to the Ari CLI binary.
  ARI_ENV_FILE       Optional explicit path to the Ari env file to source before checks.
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if [[ -f "${ARI_ENV_FILE}" ]]; then
  set -a
  # shellcheck disable=SC1090
  . "${ARI_ENV_FILE}"
  set +a
fi

if [[ -z "${ARI_BIN}" ]]; then
  if command -v ari >/dev/null 2>&1; then
    ARI_BIN="$(command -v ari)"
  elif [[ -x "${HOME}/.local/bin/ari" ]]; then
    ARI_BIN="${HOME}/.local/bin/ari"
  elif [[ -x "${HOME}/.local/share/ari-agent/venv/bin/ari" ]]; then
    ARI_BIN="${HOME}/.local/share/ari-agent/venv/bin/ari"
  else
    echo "The 'ari' command is not available in PATH and no local Ari install was found." >&2
    exit 1
  fi
fi

telegram_configured() {
  if [[ -n "${ARI_TELEGRAM_BOT_TOKEN:-}" ]] && [[ "${ARI_TELEGRAM_BOT_TOKEN}" != REPLACE_WITH_* ]]; then
    return 0
  fi
  local data_dir="${ARI_AGENT_DATA_DIR:-${HOME}/.local/share/ari-agent/data}"
  local runtime_path="${data_dir}/runtime.json"
  if [[ ! -f "${runtime_path}" ]]; then
    return 1
  fi
  python3 - "${runtime_path}" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
try:
    payload = json.loads(path.read_text(encoding="utf-8"))
except Exception:
    raise SystemExit(1)
telegram = payload.get("telegram", {})
token = ""
if isinstance(telegram, dict):
    token = str(telegram.get("bot_token", "") or "").strip()
if token.startswith("REPLACE_WITH_"):
    token = ""
raise SystemExit(0 if token else 1)
PY
}

print_section() {
  printf '\n== %s ==\n' "$1"
}

safe_run() {
  "$@" || true
}

safe_run_if_available() {
  local command_name="$1"
  shift
  if ! command -v "${command_name}" >/dev/null 2>&1; then
    echo "${command_name} is not available in this shell. Skipping."
    return 0
  fi
  safe_run "${command_name}" "$@"
}

TELEGRAM_CONFIGURED=0
if telegram_configured; then
  TELEGRAM_CONFIGURED=1
fi

if [[ "$SEND_TELEGRAM" -eq 1 && "$TELEGRAM_CONFIGURED" -ne 1 ]]; then
  echo "Telegram is not configured yet, so --send-telegram cannot be used in this install." >&2
  exit 1
fi

print_section "Ari doctor"
"${ARI_BIN}" doctor

print_section "First-run summary"
"${ARI_BIN}" first-run

print_section "Provider doctor"
"${ARI_BIN}" provider-doctor

print_section "User services"
if [[ "$TELEGRAM_CONFIGURED" -eq 1 ]]; then
  safe_run_if_available systemctl --user --no-pager --full status ari-telegram.service ari-worker.service ari-watchdog.service
else
  safe_run_if_available systemctl --user --no-pager --full status ari-worker.service ari-watchdog.service
fi

if [[ "$TELEGRAM_CONFIGURED" -eq 1 ]]; then
  print_section "Recent telegram log"
  safe_run_if_available journalctl --user -u ari-telegram.service -n "$JOURNAL_LINES" --no-pager
else
  print_section "Telegram transport"
  echo "Telegram is not configured yet. Skipping ari-telegram.service checks in this smoke pass."
fi

print_section "Recent worker log"
safe_run_if_available journalctl --user -u ari-worker.service -n "$JOURNAL_LINES" --no-pager

print_section "Recent watchdog log"
safe_run_if_available journalctl --user -u ari-watchdog.service -n "$JOURNAL_LINES" --no-pager

SUPPORT_ARGS=(support-bundle --journal-lines "$JOURNAL_LINES")
if [[ -n "$OUTPUT_DIR" ]]; then
  SUPPORT_ARGS+=(--output-dir "$OUTPUT_DIR")
fi
if [[ "$SEND_TELEGRAM" -eq 1 ]]; then
  SUPPORT_ARGS+=(--send-telegram)
fi

print_section "Support bundle"
"${ARI_BIN}" "${SUPPORT_ARGS[@]}"

echo
echo "Smoke test finished."
