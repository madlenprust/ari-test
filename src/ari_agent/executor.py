from __future__ import annotations

import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


SAFE_COMMANDS = {
    "ls",
    "pwd",
    "find",
    "rg",
    "cat",
    "sed",
    "head",
    "tail",
    "wc",
    "stat",
    "git",
    "python3",
    "pytest",
    "make",
}

DANGEROUS_TOKENS = {"rm", "shutdown", "reboot", "mkfs", ":(){", "dd", "chmod 777"}


@dataclass
class CommandResult:
    command: str
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class ExecutionInterrupted(RuntimeError):
    def __init__(self, signal: str) -> None:
        self.signal = signal
        super().__init__("Command interrupted by {0} request".format(signal))


class LinuxExecutor:
    def __init__(self, workspace_root: Path, timeout_sec: int = 20) -> None:
        self.workspace_root = workspace_root
        self.timeout_sec = timeout_sec

    def run(
        self,
        command: str,
        interruption_check: Optional[Callable[[], str]] = None,
        poll_interval_sec: float = 0.2,
    ) -> CommandResult:
        parts = self._validate(command)
        process = subprocess.Popen(
            parts,
            cwd=self.workspace_root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + max(1, int(self.timeout_sec))

        while True:
            if interruption_check:
                signal = str(interruption_check() or "").strip().lower()
                if signal in {"pause", "stop"}:
                    self._terminate_process(process)
                    raise ExecutionInterrupted(signal)
            returncode = process.poll()
            if returncode is not None:
                stdout, stderr = process.communicate()
                return CommandResult(
                    command=command,
                    returncode=returncode,
                    stdout=stdout.strip(),
                    stderr=stderr.strip(),
                )
            if time.monotonic() >= deadline:
                self._terminate_process(process)
                raise subprocess.TimeoutExpired(command, self.timeout_sec)
            time.sleep(max(0.05, float(poll_interval_sec)))

    def _validate(self, command: str) -> list:
        lowered = command.lower()
        for token in DANGEROUS_TOKENS:
            if token in lowered:
                raise ValueError("Command rejected by safety policy: {0}".format(token))

        parts = shlex.split(command)
        if not parts:
            raise ValueError("Command is empty")
        if parts[0] not in SAFE_COMMANDS:
            raise ValueError(
                "Command '{0}' is not in the current allowlist".format(parts[0])
            )
        return parts

    @staticmethod
    def format_observation(result: CommandResult) -> str:
        chunks = []
        if result.stdout:
            chunks.append("stdout: {0}".format(result.stdout[:500]))
        if result.stderr:
            chunks.append("stderr: {0}".format(result.stderr[:500]))
        if not chunks:
            chunks.append("command completed without output")
        chunks.append("exit={0}".format(result.returncode))
        return " | ".join(chunks)

    @staticmethod
    def _terminate_process(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            try:
                process.communicate(timeout=0.1)
            except Exception:  # noqa: BLE001
                pass
            return
        process.terminate()
        try:
            process.communicate(timeout=1.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=1.0)
