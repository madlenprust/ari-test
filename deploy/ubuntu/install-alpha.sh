#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
VENV_DIR="${HOME}/.local/share/ari-agent/venv"
DATA_DIR="${HOME}/.local/share/ari-agent/data"
CONFIG_DIR="${HOME}/.config/ari-agent"
SYSTEMD_USER_DIR="${HOME}/.config/systemd/user"
LOCAL_BIN_DIR="${HOME}/.local/bin"

BOT_TOKEN=""
ADMIN_CHAT_ID=""
GEMINI_API_KEY=""
OPENAI_API_KEY=""
OPENROUTER_API_KEY=""
PLANNER_BACKEND=""
CONNECT_TELEGRAM=""
START_SERVICES=true
SKIP_VERIFY=false
ENABLE_LINGER=""
SKIP_PROVIDER_SETUP=false
PROVIDERS=()

usage() {
  cat <<EOF
Usage:
  ./deploy/ubuntu/install-alpha.sh

Default behavior:
  - installs missing Ubuntu prerequisites for Ari
  - creates the Ari virtualenv
  - launches a setup wizard if settings are missing
  - writes ari.env and runtime config
  - enables and starts Ari services automatically

Optional overrides:
  --bot-token <token>
  --admin-chat-id <id>
  --telegram                     Force Telegram setup during install
  --no-telegram                  Skip Telegram setup for now
  --no-providers                 Install Ari without asking for provider presets
  --provider <preset>              Repeatable. Supported: ollama-local, gemini-free, openrouter-free, openai-premium
  --gemini-api-key <key>
  --openrouter-api-key <key>
  --openai-api-key <key>
  --planner-backend <heuristic|llm|auto>
  --skip-verify
  --start                          Explicitly keep auto-start enabled
  --no-start                       Install and configure, but do not start services
  --enable-linger                  Force enable lingering after setup
  --disable-linger                 Skip lingering even if the wizard would ask for it
  -h, --help

Examples:
  ./deploy/ubuntu/install-alpha.sh
  ./deploy/ubuntu/install-alpha.sh --bot-token 123:abc --admin-chat-id 208118 --provider gemini-free
EOF
}

print_banner() {
  local banner_file="${REPO_DIR}/deploy/ubuntu/banner.ansi"
  if [[ -f "${banner_file}" ]]; then
    cat "${banner_file}"
    printf 'Linux-first autonomous agent setup\n'
    return
  fi
  cat <<'EOF'
ARI
Linux-first autonomous agent setup
EOF
}

run_privileged() {
  if [[ "$(id -u)" -eq 0 ]]; then
    "$@"
    return
  fi
  if command -v sudo >/dev/null 2>&1; then
    sudo "$@"
    return
  fi
  echo "Missing sudo. Please install sudo or run this script as root." >&2
  exit 1
}

package_installed() {
  local package_name="$1"
  if ! command -v dpkg >/dev/null 2>&1; then
    return 1
  fi
  dpkg -s "${package_name}" >/dev/null 2>&1
}

ensure_ubuntu_prereqs() {
  if ! command -v apt-get >/dev/null 2>&1; then
    return
  fi
  local packages=()
  if ! command -v python3 >/dev/null 2>&1; then
    packages+=("python3")
  fi
  if ! command -v git >/dev/null 2>&1; then
    packages+=("git")
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    packages+=("systemd")
  fi
  if ! command -v loginctl >/dev/null 2>&1; then
    packages+=("systemd")
  fi
  if ! command -v python3 >/dev/null 2>&1 || ! python3 - <<'PY' >/dev/null 2>&1
import venv
PY
  then
    packages+=("python3-venv")
  fi
  if ! command -v python3 >/dev/null 2>&1 || ! python3 -m pip --version >/dev/null 2>&1; then
    packages+=("python3-pip")
  fi
  if ! command -v curl >/dev/null 2>&1; then
    packages+=("curl")
  fi
  if [[ ! -e /etc/ssl/certs/ca-certificates.crt ]]; then
    packages+=("ca-certificates")
  fi
  if ! command -v tesseract >/dev/null 2>&1; then
    packages+=("tesseract-ocr" "tesseract-ocr-rus")
  fi
  if ! command -v pdftoppm >/dev/null 2>&1; then
    packages+=("poppler-utils")
  fi
  if ! package_installed "dbus-user-session"; then
    packages+=("dbus-user-session")
  fi

  if [[ "${#packages[@]}" -gt 0 ]]; then
    echo "Installing Ubuntu prerequisites for Ari..."
    run_privileged apt-get update
    run_privileged apt-get install -y "${packages[@]}"
  fi
}

user_systemd_ready() {
  if ! command -v systemctl >/dev/null 2>&1; then
    return 1
  fi
  systemctl --user show-environment >/dev/null 2>&1
}

print_user_systemd_help() {
  local services="$*"
  cat <<'EOF'
User systemd is not reachable in this shell yet.

This is common on a fresh Ubuntu server when the install runs through SSH before a full user session is ready.

What to do next:
1. Keep the generated files and env as-is.
2. If you want always-on mode, run:
   sudo loginctl enable-linger "$USER"
3. Log out and log back in once, or reconnect your SSH session.
4. Then start Ari manually:
   systemctl --user daemon-reload
EOF
  printf '   systemctl --user enable --now %s\n' "${services}"
  cat <<'EOF'
5. Verify:
   ./deploy/ubuntu/smoke-test.sh
EOF
}

upsert_env() {
  local key="$1"
  local value="$2"
  local file="${CONFIG_DIR}/ari.env"
  local escaped="${value//\\/\\\\}"
  escaped="${escaped//&/\\&}"
  escaped="${escaped//|/\\|}"
  if grep -q "^${key}=" "${file}" 2>/dev/null; then
    sed -i.bak "s|^${key}=.*$|${key}=${escaped}|" "${file}"
    rm -f "${file}.bak"
  else
    printf '%s=%s\n' "${key}" "${value}" >> "${file}"
  fi
}

in_array() {
  local needle="$1"
  shift
  local item
  for item in "$@"; do
    if [[ "${item}" == "${needle}" ]]; then
      return 0
    fi
  done
  return 1
}

add_provider_once() {
  local preset="$1"
  if ! in_array "${preset}" "${PROVIDERS[@]}"; then
    PROVIDERS+=("${preset}")
  fi
}

require_tty_for_missing() {
  local field="$1"
  if [[ ! -t 0 ]]; then
    echo "Missing ${field}. Re-run interactively or pass it as a flag." >&2
    exit 1
  fi
}

prompt_text() {
  local label="$1"
  local default_value="${2:-}"
  local answer=""
  if [[ -n "${default_value}" ]]; then
    read -r -p "${label} [${default_value}]: " answer
    if [[ -z "${answer}" ]]; then
      answer="${default_value}"
    fi
  else
    read -r -p "${label}: " answer
  fi
  printf '%s' "${answer}"
}

prompt_secret() {
  local label="$1"
  local answer=""
  read -r -s -p "${label}: " answer
  printf '\n' >&2
  printf '%s' "${answer}"
}

prompt_yes_no() {
  local label="$1"
  local default_value="${2:-y}"
  local suffix="[Y/n]"
  if [[ "${default_value}" == "n" ]]; then
    suffix="[y/N]"
  fi
  local answer=""
  read -r -p "${label} ${suffix} " answer
  answer="$(printf '%s' "${answer}" | tr '[:upper:]' '[:lower:]')"
  if [[ -z "${answer}" ]]; then
    answer="${default_value}"
  fi
  [[ "${answer}" == "y" || "${answer}" == "yes" ]]
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --bot-token)
      BOT_TOKEN="${2:-}"
      CONNECT_TELEGRAM="true"
      shift 2
      ;;
    --admin-chat-id)
      ADMIN_CHAT_ID="${2:-}"
      CONNECT_TELEGRAM="true"
      shift 2
      ;;
    --telegram)
      CONNECT_TELEGRAM="true"
      shift
      ;;
    --no-telegram)
      CONNECT_TELEGRAM="false"
      shift
      ;;
    --provider)
      add_provider_once "${2:-}"
      shift 2
      ;;
    --no-providers)
      SKIP_PROVIDER_SETUP=true
      PROVIDERS=()
      shift
      ;;
    --openrouter-api-key)
      OPENROUTER_API_KEY="${2:-}"
      shift 2
      ;;
    --gemini-api-key)
      GEMINI_API_KEY="${2:-}"
      shift 2
      ;;
    --openai-api-key)
      OPENAI_API_KEY="${2:-}"
      shift 2
      ;;
    --planner-backend)
      PLANNER_BACKEND="${2:-}"
      shift 2
      ;;
    --skip-verify)
      SKIP_VERIFY=true
      shift
      ;;
    --start)
      START_SERVICES=true
      shift
      ;;
    --no-start)
      START_SERVICES=false
      shift
      ;;
    --enable-linger)
      ENABLE_LINGER="true"
      shift
      ;;
    --disable-linger)
      ENABLE_LINGER="false"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [[ "${#PROVIDERS[@]}" -gt 0 ]]; then
  for preset in "${PROVIDERS[@]}"; do
    case "${preset}" in
      ollama-local|gemini-free|openrouter-free|openai-premium)
        ;;
      *)
        echo "Error: unsupported provider preset '${preset}'." >&2
        exit 1
        ;;
    esac
  done
fi

ensure_ubuntu_prereqs

mkdir -p "${VENV_DIR%/*}" "${DATA_DIR}" "${CONFIG_DIR}" "${SYSTEMD_USER_DIR}"
mkdir -p "${LOCAL_BIN_DIR}"

python3 -m venv "${VENV_DIR}"
"${VENV_DIR}/bin/pip" install --upgrade pip setuptools wheel
"${VENV_DIR}/bin/pip" install -e "${REPO_DIR}"
ln -sf "${VENV_DIR}/bin/ari" "${LOCAL_BIN_DIR}/ari"
cd "${REPO_DIR}"

if [[ ! -f "${CONFIG_DIR}/ari.env" ]]; then
  sed \
    -e "s|__ARI_DATA_DIR__|${DATA_DIR}|g" \
    "${REPO_DIR}/deploy/ubuntu/ari.env.example" \
    > "${CONFIG_DIR}/ari.env"
fi

print_banner
echo

if [[ -n "${BOT_TOKEN}" ]]; then
  CONNECT_TELEGRAM="true"
fi

if [[ -z "${CONNECT_TELEGRAM}" && -t 0 ]]; then
  if prompt_yes_no "Connect Telegram now?" "y"; then
    CONNECT_TELEGRAM="true"
  else
    CONNECT_TELEGRAM="false"
  fi
fi

if [[ -z "${CONNECT_TELEGRAM}" ]]; then
  CONNECT_TELEGRAM="false"
fi

if [[ "${CONNECT_TELEGRAM}" == "true" ]]; then
  if [[ -z "${BOT_TOKEN}" ]]; then
    require_tty_for_missing "Telegram bot token"
    while [[ -z "${BOT_TOKEN}" ]]; do
      BOT_TOKEN="$(prompt_secret "Telegram bot token")"
    done
  fi

  if [[ -z "${ADMIN_CHAT_ID}" ]]; then
    require_tty_for_missing "Telegram admin chat id"
    while [[ -z "${ADMIN_CHAT_ID}" ]]; do
      ADMIN_CHAT_ID="$(prompt_text "Telegram admin chat id")"
    done
  fi
fi

if [[ "${SKIP_PROVIDER_SETUP}" != true && "${#PROVIDERS[@]}" -eq 0 && -t 0 ]]; then
  if prompt_yes_no "Configure provider presets now?" "n"; then
    if prompt_yes_no "Add local Ollama preset if Ollama is already installed on this machine?" "n"; then
      add_provider_once "ollama-local"
    fi
    if prompt_yes_no "Add free Gemini preset?" "n"; then
      add_provider_once "gemini-free"
      if [[ -z "${GEMINI_API_KEY}" ]]; then
        GEMINI_API_KEY="$(prompt_secret "Gemini API key (leave empty if you will add it later)")"
      fi
    fi
    if prompt_yes_no "Add free OpenRouter preset?" "n"; then
      add_provider_once "openrouter-free"
      if [[ -z "${OPENROUTER_API_KEY}" ]]; then
        OPENROUTER_API_KEY="$(prompt_secret "OpenRouter API key (leave empty if you will add it later)")"
      fi
    fi
    if prompt_yes_no "Add premium OpenAI preset?" "n"; then
      add_provider_once "openai-premium"
      if [[ -z "${OPENAI_API_KEY}" ]]; then
        OPENAI_API_KEY="$(prompt_secret "OpenAI API key (leave empty if you will add it later)")"
      fi
    fi
  fi
fi

if [[ -z "${PLANNER_BACKEND}" ]]; then
  if [[ "${#PROVIDERS[@]}" -gt 0 ]]; then
    PLANNER_BACKEND="llm"
  else
    PLANNER_BACKEND="heuristic"
  fi
fi

if [[ -z "${ENABLE_LINGER}" && -t 0 ]]; then
  if prompt_yes_no "Enable always-on mode after logout (systemd lingering)?" "y"; then
    ENABLE_LINGER="true"
  else
    ENABLE_LINGER="false"
  fi
fi
if [[ -z "${ENABLE_LINGER}" ]]; then
  ENABLE_LINGER="false"
fi

upsert_env "ARI_AGENT_DATA_DIR" "${DATA_DIR}"
upsert_env "ARI_TELEGRAM_AUTO_EXECUTE" "true"
upsert_env "ARI_TELEGRAM_INLINE_EXECUTION" "false"
upsert_env "ARI_TELEGRAM_RESUME_JOBS" "false"
upsert_env "ARI_TELEGRAM_STATUS_MESSAGE" "true"
upsert_env "ARI_AGENT_PLANNER_BACKEND" "${PLANNER_BACKEND}"
if [[ "${CONNECT_TELEGRAM}" == "true" ]]; then
  upsert_env "ARI_TELEGRAM_BOT_TOKEN" "${BOT_TOKEN}"
  upsert_env "ARI_TELEGRAM_ADMIN_CHAT_ID" "${ADMIN_CHAT_ID}"
fi

if [[ -n "${OPENROUTER_API_KEY}" ]]; then
  upsert_env "OPENROUTER_API_KEY" "${OPENROUTER_API_KEY}"
fi
if [[ -n "${GEMINI_API_KEY}" ]]; then
  upsert_env "GEMINI_API_KEY" "${GEMINI_API_KEY}"
fi
if [[ -n "${OPENAI_API_KEY}" ]]; then
  upsert_env "OPENAI_API_KEY" "${OPENAI_API_KEY}"
fi

export ARI_AGENT_DATA_DIR="${DATA_DIR}"
export ARI_AGENT_PLANNER_BACKEND="${PLANNER_BACKEND}"
if [[ "${CONNECT_TELEGRAM}" == "true" ]]; then
  export ARI_TELEGRAM_BOT_TOKEN="${BOT_TOKEN}"
  export ARI_TELEGRAM_ADMIN_CHAT_ID="${ADMIN_CHAT_ID}"
fi
if [[ -n "${OPENROUTER_API_KEY}" ]]; then
  export OPENROUTER_API_KEY="${OPENROUTER_API_KEY}"
fi
if [[ -n "${GEMINI_API_KEY}" ]]; then
  export GEMINI_API_KEY="${GEMINI_API_KEY}"
fi
if [[ -n "${OPENAI_API_KEY}" ]]; then
  export OPENAI_API_KEY="${OPENAI_API_KEY}"
fi

"${VENV_DIR}/bin/ari" init

if [[ "${CONNECT_TELEGRAM}" == "true" ]]; then
  TELEGRAM_ARGS=("${VENV_DIR}/bin/ari" "telegram-connect" "${BOT_TOKEN}" "--admin-chat-id" "${ADMIN_CHAT_ID}" "--auto-execute" "--background-worker")
  if [[ "${SKIP_VERIFY}" == true ]]; then
    TELEGRAM_ARGS+=("--skip-verify")
  fi
  "${TELEGRAM_ARGS[@]}"
fi

if [[ "${#PROVIDERS[@]}" -gt 0 ]]; then
  for preset in "${PROVIDERS[@]}"; do
    "${VENV_DIR}/bin/ari" provider-bootstrap "${preset}"
  done
fi

PRIMARY_PROVIDER=""
PRIMARY_MODEL=""
SIMPLE_PROVIDER=""
SIMPLE_MODEL=""

if [[ "${#PROVIDERS[@]}" -gt 0 ]]; then
  if in_array "openai-premium" "${PROVIDERS[@]}"; then
    PRIMARY_PROVIDER="openai"
    PRIMARY_MODEL="gpt-5"
  elif in_array "gemini-free" "${PROVIDERS[@]}"; then
    PRIMARY_PROVIDER="gemini"
    PRIMARY_MODEL="gemini-3.5-flash"
  elif in_array "openrouter-free" "${PROVIDERS[@]}"; then
    PRIMARY_PROVIDER="openrouter"
    PRIMARY_MODEL="openai/gpt-4o-mini"
  elif in_array "ollama-local" "${PROVIDERS[@]}"; then
    PRIMARY_PROVIDER="ollama"
    PRIMARY_MODEL="gemma3:4b"
  fi

  if in_array "ollama-local" "${PROVIDERS[@]}"; then
    SIMPLE_PROVIDER="ollama"
    SIMPLE_MODEL="gemma3:4b"
  elif in_array "gemini-free" "${PROVIDERS[@]}"; then
    SIMPLE_PROVIDER="gemini"
    SIMPLE_MODEL="gemini-3.5-flash"
  elif in_array "openrouter-free" "${PROVIDERS[@]}"; then
    SIMPLE_PROVIDER="openrouter"
    SIMPLE_MODEL="openai/gpt-4o-mini"
  elif in_array "openai-premium" "${PROVIDERS[@]}"; then
    SIMPLE_PROVIDER="openai"
    SIMPLE_MODEL="gpt-5"
  fi
fi

if [[ -n "${PRIMARY_PROVIDER}" && -n "${PRIMARY_MODEL}" ]]; then
  "${VENV_DIR}/bin/ari" provider-primary "${PRIMARY_PROVIDER}" "${PRIMARY_MODEL}"
fi
if [[ -n "${SIMPLE_PROVIDER}" && -n "${SIMPLE_MODEL}" ]]; then
  "${VENV_DIR}/bin/ari" provider-simple "${SIMPLE_PROVIDER}" "${SIMPLE_MODEL}"
fi

sed \
  -e "s|__ARI_REPO_DIR__|${REPO_DIR}|g" \
  -e "s|__ARI_VENV_DIR__|${VENV_DIR}|g" \
  "${REPO_DIR}/deploy/systemd/user/ari-telegram.service.template" \
  > "${SYSTEMD_USER_DIR}/ari-telegram.service"

sed \
  -e "s|__ARI_REPO_DIR__|${REPO_DIR}|g" \
  -e "s|__ARI_VENV_DIR__|${VENV_DIR}|g" \
  "${REPO_DIR}/deploy/systemd/user/ari-worker.service.template" \
  > "${SYSTEMD_USER_DIR}/ari-worker.service"

sed \
  -e "s|__ARI_REPO_DIR__|${REPO_DIR}|g" \
  -e "s|__ARI_VENV_DIR__|${VENV_DIR}|g" \
  "${REPO_DIR}/deploy/systemd/user/ari-watchdog.service.template" \
  > "${SYSTEMD_USER_DIR}/ari-watchdog.service"

if [[ "${ENABLE_LINGER}" == "true" ]]; then
  run_privileged loginctl enable-linger "${USER}"
fi

USER_SYSTEMD_READY=false
ENABLED_SERVICES=("ari-worker.service" "ari-watchdog.service")
if [[ "${CONNECT_TELEGRAM}" == "true" ]]; then
  ENABLED_SERVICES=("ari-telegram.service" "${ENABLED_SERVICES[@]}")
fi
if user_systemd_ready; then
  USER_SYSTEMD_READY=true
  systemctl --user daemon-reload
  if [[ "${START_SERVICES}" == true ]]; then
    systemctl --user enable --now "${ENABLED_SERVICES[@]}"
  fi
else
  echo
  echo "Warning: user systemd is not ready in this shell, so Ari services were not started yet."
  print_user_systemd_help "${ENABLED_SERVICES[@]}"
fi

cat <<EOF

Ari install is complete.

Saved:
- env: ${CONFIG_DIR}/ari.env
- data: ${DATA_DIR}
- planner backend: ${PLANNER_BACKEND}
- telegram configured now: ${CONNECT_TELEGRAM}
- providers: $(if [[ "${#PROVIDERS[@]}" -gt 0 ]]; then printf '%s' "${PROVIDERS[*]}"; else printf 'none'; fi)
- primary model: ${PRIMARY_PROVIDER:-none}/${PRIMARY_MODEL:-none}
- simple model: ${SIMPLE_PROVIDER:-none}/${SIMPLE_MODEL:-none}
- auto-start: ${START_SERVICES}
- lingering: ${ENABLE_LINGER}
- user systemd ready now: ${USER_SYSTEMD_READY}
- enabled services: ${ENABLED_SERVICES[*]}
- cli shim: ${LOCAL_BIN_DIR}/ari

Useful checks:
- ./deploy/ubuntu/smoke-test.sh
- ari doctor
- ari first-run
- ari support-bundle
EOF

if [[ "${CONNECT_TELEGRAM}" == "true" ]]; then
  cat <<EOF
- ari support-bundle --send-telegram
- systemctl --user status ari-telegram.service ari-worker.service ari-watchdog.service
EOF
else
  cat <<EOF
- systemctl --user status ari-worker.service ari-watchdog.service
- ari setup
- ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker
EOF
fi

if [[ ":$PATH:" != *":${LOCAL_BIN_DIR}:"* ]]; then
  echo
  echo "Note: ${LOCAL_BIN_DIR} is not on PATH in this shell."
  echo "You can still run Ari with ${LOCAL_BIN_DIR}/ari"
  echo "or add it once with:"
  echo "  export PATH=\"${LOCAL_BIN_DIR}:\$PATH\""
fi
