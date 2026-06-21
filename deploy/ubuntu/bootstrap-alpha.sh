#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${ARI_BOOTSTRAP_REPO_URL:-https://github.com/madlenprust/Ari.git}"
BRANCH="${ARI_BOOTSTRAP_BRANCH:-main}"
REPO_DIR="${ARI_BOOTSTRAP_REPO_DIR:-${HOME}/Ari}"

usage() {
  cat <<EOF
Usage:
  bash deploy/ubuntu/bootstrap-alpha.sh [install-alpha args...]

What it does on a mostly clean Ubuntu machine:
  - installs git, curl, ca-certificates, and python3 when missing
  - clones or updates the Ari repository into ${REPO_DIR}
  - runs deploy/ubuntu/install-alpha.sh with the same flags you passed here

Environment overrides:
  ARI_BOOTSTRAP_REPO_URL   Default: ${REPO_URL}
  ARI_BOOTSTRAP_BRANCH     Default: ${BRANCH}
  ARI_BOOTSTRAP_REPO_DIR   Default: ${REPO_DIR}

Examples:
  bash deploy/ubuntu/bootstrap-alpha.sh
  bash deploy/ubuntu/bootstrap-alpha.sh --no-telegram --no-providers
  bash deploy/ubuntu/bootstrap-alpha.sh --provider ollama-local
  bash deploy/ubuntu/bootstrap-alpha.sh --provider gemini-free --gemini-api-key <key>
  curl -fsSL https://raw.githubusercontent.com/madlenprust/Ari/main/deploy/ubuntu/bootstrap-alpha.sh | bash -s -- --provider openrouter-free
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

ensure_bootstrap_prereqs() {
  if ! command -v apt-get >/dev/null 2>&1; then
    return
  fi
  local packages=()
  if ! command -v git >/dev/null 2>&1; then
    packages+=("git")
  fi
  if ! command -v curl >/dev/null 2>&1; then
    packages+=("curl")
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    packages+=("python3")
  fi
  if [[ ! -e /etc/ssl/certs/ca-certificates.crt ]]; then
    packages+=("ca-certificates")
  fi
  if [[ "${#packages[@]}" -gt 0 ]]; then
    echo "Installing bootstrap prerequisites..."
    run_privileged apt-get update
    run_privileged apt-get install -y "${packages[@]}"
  fi
}

sync_repo() {
  mkdir -p "$(dirname "${REPO_DIR}")"
  if [[ -d "${REPO_DIR}/.git" ]]; then
    echo "Updating Ari repository in ${REPO_DIR}..."
    git -C "${REPO_DIR}" fetch origin "${BRANCH}"
    git -C "${REPO_DIR}" checkout "${BRANCH}"
    git -C "${REPO_DIR}" pull --ff-only origin "${BRANCH}"
    return
  fi
  if [[ -e "${REPO_DIR}" && ! -d "${REPO_DIR}/.git" ]]; then
    echo "Target path exists but is not an Ari git repo: ${REPO_DIR}" >&2
    exit 1
  fi
  echo "Cloning Ari into ${REPO_DIR}..."
  git clone --branch "${BRANCH}" "${REPO_URL}" "${REPO_DIR}"
}

main() {
  if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    usage
    exit 0
  fi

  ensure_bootstrap_prereqs
  sync_repo

  cd "${REPO_DIR}"
  chmod +x deploy/ubuntu/install-alpha.sh
  exec ./deploy/ubuntu/install-alpha.sh "$@"
}

main "$@"
