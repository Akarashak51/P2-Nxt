"""The only module that touches the operating system.

Safety model:
  * Commands are a closed table of (binary, fixed argv). Callers pass an id,
    never a string to execute, so neither a user nor a model can inject anything.
  * No shell. Binaries are resolved from root-owned directories, not $PATH.
  * The child gets a minimal environment, a timeout and an output size limit.
  * Only one command may be elevated (dmidecode, memory tables only).
"""

from __future__ import annotations

import glob as globlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Optional

TRUSTED_DIRS = ("/usr/sbin", "/usr/bin", "/sbin", "/bin", "/run/current-system/sw/bin")
TIMEOUT_SECONDS = 5
MAX_OUTPUT_CHARS = 512 * 1024


@dataclass(frozen=True)
class Command:
    binary: str
    args: tuple[str, ...]
    privileged: bool = False


COMMANDS: dict[str, Command] = {
    "lscpu": Command("lscpu", ("-J",)),
    "lsblk": Command("lsblk", ("-J", "-b", "-d", "-o", "NAME,TYPE,SIZE,MODEL,ROTA,TRAN,RM")),
    "lspci": Command("lspci", ("-vmm", "-k")),
    "nvidia_smi": Command(
        "nvidia-smi",
        ("--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"),
    ),
    "dmidecode_memory": Command("dmidecode", ("-t", "memory"), privileged=True),
}


@dataclass(frozen=True)
class CommandResult:
    ok: bool
    stdout: str = ""
    reason: str = ""  # not_installed | permission_denied | timeout | failed


class Host:
    """Read-only view of the running machine."""

    is_demo = False

    def find_binary(self, command_id: str) -> Optional[str]:
        name = COMMANDS[command_id].binary
        for directory in TRUSTED_DIRS:
            path = os.path.join(directory, name)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    def run(self, command_id: str) -> CommandResult:
        command = COMMANDS[command_id]  # KeyError == programming error
        path = self.find_binary(command_id)
        if path is None:
            return CommandResult(False, reason="not_installed")

        argv = [path, *command.args]
        if command.privileged and os.geteuid() != 0:
            sudo = next((p for p in ("/usr/bin/sudo", "/bin/sudo") if os.path.exists(p)), None)
            if sudo is None:
                return CommandResult(False, reason="permission_denied")
            argv = [sudo, "-n", *argv]  # -n: fail instead of prompting for a password

        try:
            done = subprocess.run(
                argv,
                shell=False,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=TIMEOUT_SECONDS,
                env={"LC_ALL": "C", "PATH": ":".join(TRUSTED_DIRS)},
            )
        except subprocess.TimeoutExpired:
            return CommandResult(False, reason="timeout")
        except OSError:
            return CommandResult(False, reason="failed")

        if done.returncode != 0:
            denied = command.privileged and (
                done.stderr.startswith("sudo:") or "Permission denied" in done.stderr
            )
            return CommandResult(False, reason="permission_denied" if denied else "failed")
        if len(done.stdout) > MAX_OUTPUT_CHARS:
            return CommandResult(False, reason="failed")
        return CommandResult(True, stdout=done.stdout)

    def read(self, path: str) -> Optional[str]:
        """Return stripped file contents, or None if missing or unreadable."""
        try:
            with open(path, "r", errors="replace") as handle:
                return handle.read(MAX_OUTPUT_CHARS).strip()
        except OSError:
            return None

    def glob(self, pattern: str) -> list[str]:
        return sorted(globlib.glob(pattern))

    def link_name(self, path: str) -> Optional[str]:
        """Basename of a symlink target (used for sysfs driver links)."""
        return os.path.basename(os.path.realpath(path)) if os.path.exists(path) else None

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def disk_usage(self, mountpoint: str) -> Optional[tuple[int, int, int]]:
        try:
            usage = shutil.disk_usage(mountpoint)
        except OSError:
            return None
        return usage.total, usage.used, usage.free
