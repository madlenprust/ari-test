# Ubuntu Alpha Deploy

This is the minimal alpha deployment flow for running Ari as an always-on user service on Ubuntu.

The default assumption is a mostly clean Ubuntu machine. Ari should not require the user to preinstall Python tooling, OCR helpers, or systemd user units by hand.

## What this setup runs

- `ari-telegram.service`
  Handles Telegram long polling and user commands.
- `ari-worker.service`
  Executes queued jobs and sends final Telegram results.
- `ari-watchdog.service`
  Monitors stale jobs and keeps heartbeat visibility.

In this alpha layout, Telegram accepts jobs, the worker executes and resumes them, and the watchdog stays lightweight. Telegram keeps both `inline_execution` and `resume_jobs` disabled to avoid duplicate execution flows.

The installer now also pulls OCR and document helpers for Telegram knowledge ingest:

- `tesseract-ocr`
- `tesseract-ocr-rus`
- `poppler-utils`

## Install

For a mostly clean Ubuntu machine, the simplest path is now the bootstrap script:

```bash
curl -fsSL https://raw.githubusercontent.com/madlenprust/Ari/main/deploy/ubuntu/bootstrap-alpha.sh | bash
```

It installs minimal bootstrap packages, clones or updates the repository into `~/Ari`, and then launches the normal Ari installer.

If the repository is already present locally, you can still run the installer directly from the repository root:

From the repository root:

```bash
chmod +x deploy/ubuntu/install-alpha.sh
./deploy/ubuntu/install-alpha.sh
```

The installer:

- can be launched with just one command and opens an interactive setup wizard if values are missing
- creates a virtual environment under `~/.local/share/ari-agent/venv`
- installs missing Ubuntu prerequisites needed by Ari itself
- installs `dbus-user-session` so `systemctl --user` is more likely to work on a fresh Ubuntu setup
- installs Ari in editable mode
- creates `~/.config/ari-agent/ari.env` if it does not exist
- lets the user choose `connect Telegram now` or `skip for now`
- asks for the Telegram bot token and admin chat id only when Telegram setup is chosen
- can offer provider presets during setup
- renders the user systemd service files into `~/.config/systemd/user/`
- reloads the user systemd daemon
- starts the services automatically by default

Important default:

- provider setup is now optional and skipped by default during the first interactive install
- no API key is requested unless the user explicitly chooses a provider preset
- for a fully quiet first pass you can run `./deploy/ubuntu/install-alpha.sh --no-telegram --no-providers`

If the install is running on a fresh Ubuntu server over SSH, `systemctl --user` may still be unavailable in the current shell even after dependencies are installed. In that case the installer now finishes cleanly, keeps all generated files, and prints the exact commands to run after reconnecting or after the first full login session.

If Telegram is skipped, Ari still installs locally and can be used through the CLI right away. In that path the installer enables only the worker/watchdog services, and Telegram can be connected later with:

```bash
ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker
```

In that no-Telegram path, `./deploy/ubuntu/smoke-test.sh` now automatically skips `ari-telegram.service` checks and focuses on the local worker/watchdog runtime.

The wizard can also offer lingering during setup. If you skipped it, enable it once:

```bash
sudo loginctl enable-linger "$USER"
```

## Configure

The recommended path now is:

```bash
./deploy/ubuntu/install-alpha.sh
```

If you prefer to pre-seed values without the wizard, you can still use flags or direct CLI commands such as:

```bash
./deploy/ubuntu/install-alpha.sh --provider gemini-free --gemini-api-key <key>
ari telegram-connect <bot-token> --admin-chat-id <chat-id> --auto-execute --background-worker
```

The final values are stored in:

```bash
~/.config/ari-agent/ari.env
```

The installer also creates a CLI shim at:

```bash
~/.local/bin/ari
```

If `ari` is still not visible in your current shell, run it through that path directly or add `~/.local/bin` to `PATH`.

## Start

The installer starts the services automatically unless you passed `--no-start`.

## Inspect

```bash
systemctl --user status ari-telegram.service
systemctl --user status ari-worker.service
systemctl --user status ari-watchdog.service
journalctl --user -u ari-telegram.service -n 100 --no-pager
journalctl --user -u ari-worker.service -n 100 --no-pager
journalctl --user -u ari-watchdog.service -n 100 --no-pager
```

If Telegram was not connected yet, inspect only `ari-worker.service` and `ari-watchdog.service` until you run `ari telegram-connect` or `ari setup`.

`ari doctor` now also checks:

- whether `~/.config/ari-agent/ari.env` exists
- whether the user systemd unit files exist
- whether lingering looks enabled
- whether the three Ari user services look active, enabled, inactive, or missing

## Current alpha limitation

Pause and stop commands now try to interrupt a shell command that is already running. If that does not succeed, they still take effect at the next safe step boundary.
