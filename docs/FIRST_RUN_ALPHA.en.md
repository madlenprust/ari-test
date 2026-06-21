# First Alpha Run

This is the first practical launch checklist for Ari on Ubuntu.

If Telegram was skipped during install, use this document only after you connect Telegram. Before that, the local checks are still `ari doctor`, `ari provider-doctor`, and a simple CLI task through `ari run ...`.
`./deploy/ubuntu/smoke-test.sh` is still useful before Telegram setup: it now auto-skips Telegram-only checks and validates the local worker/watchdog path.

## Goal

Confirm that Ari can:

- receive a Telegram task
- show progress
- execute a simple task
- recover state through the watchdog
- explain blockers with `/why`
- show a short runtime health summary through `/doctor`

## Before you start

Make sure these are already done:

- `deploy/ubuntu/install-alpha.sh`
- `~/.config/ari-agent/ari.env` has a real Telegram token and admin chat id
- all services are started:

```bash
systemctl --user enable --now ari-telegram.service ari-worker.service ari-watchdog.service
```

If the installer said that user systemd was not reachable yet, log in again once and rerun the command above before starting the alpha checks.

## First checks

Run:

```bash
ari doctor
ari first-run
./deploy/ubuntu/smoke-test.sh
```

Optional when you want a ready-to-send debug archive:

```bash
./deploy/ubuntu/smoke-test.sh --send-telegram
```

Healthy alpha signs:

- Telegram token is configured
- admin chat id is configured
- autonomous execution is enabled
- Telegram inline execution is disabled when worker mode is active
- Telegram resume is disabled when worker mode is active
- lingering is enabled for the user if this is meant to be an always-on runtime
- the three Ari user services are visible to `ari doctor`
- no obvious service crash in the logs
- `./deploy/ubuntu/smoke-test.sh` creates a support bundle you can send for debugging
- `ari doctor` shows concrete next steps when something is not ready yet

## Task set for the first live run

### Test 1: greeting

Send:

```text
привет
```

Expected:

- simple answer
- no heavy progress workflow

### Test 2: simple workflow task

Send:

```text
исследуй проект и найди где находится entrypoint CLI
```

Expected:

- progress reaction/message appears
- for longer background work Ari keeps one editable status message instead of spamming new ones
- answer returns with the correct file or path

### Test 3: blocker explanation

Send a task with a missing secret or placeholder.

Expected:

- Ari stops cleanly
- `/status` shows the blocked state and whether the process still looks alive from heartbeat freshness
- `/why` explains what is missing and what to send
- `/first_run` can be called from Telegram to re-check the alpha checklist without opening a terminal
- `/provider_doctor` can be called from Telegram to inspect provider readiness remotely

### Test 4: pause and resume

Send a longer task, then use:

```text
/doctor
/status
/why
/pause
/status
/resume
```

Expected:

- `/doctor` shows a short runtime summary and the main warnings
- `/status` and `/why` report state without stopping the task
- pause is accepted
- status reflects the new state
- resume returns the job to queue

### Test 5: stop

While a task is active:

```text
/stop
```

Expected:

- stop is accepted
- if a shell command is currently running, Ari tries to interrupt it
- if interruption is not possible, the task still does not continue after the next safe boundary

## What counts as alpha success

- Ari does not silently die
- Ari returns to the user on real blockers
- Ari can be inspected with `/status` and `/why`
- watchdog and Telegram do not fight over the same recovery flow
- Telegram stays responsive while the worker handles longer tasks

## Known alpha limitation

`/pause` and `/stop` do not forcibly kill a command that is already in the middle of execution inside the same worker process. They take effect at safe step boundaries.
