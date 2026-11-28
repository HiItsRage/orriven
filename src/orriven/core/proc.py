"""Cross-platform async subprocess execution (safe under Windows SelectorEventLoop)."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

INTERNAL_PY_EVAL_FLAG = "--_internal-py-eval"
INTERNAL_PY_FILE_FLAG = "--_internal-py-file"


def build_python_exec_command(
    *,
    script_path: Path | None = None,
    code: str | None = None,
    script_args: list[str] | None = None,
) -> list[str]:
    """Build an isolated Python invocation safe in both venvs and frozen bundles."""
    if getattr(sys, "frozen", False):
        if script_path is not None:
            return [sys.executable, INTERNAL_PY_FILE_FLAG, str(script_path), *(script_args or [])]
        if code is not None:
            return [sys.executable, INTERNAL_PY_EVAL_FLAG, code]
        raise ValueError("Either script_path or code must be provided.")
    if script_path is not None:
        return [sys.executable, "-I", str(script_path), *(script_args or [])]
    if code is not None:
        return [sys.executable, "-I", "-c", code]
    raise ValueError("Either script_path or code must be provided.")


@dataclass(frozen=True)
class SubprocessResult:
    """Normalized subprocess completion record."""

    returncode: int
    stdout: bytes
    stderr: bytes
    timed_out: bool = False


async def run_subprocess(
    command: list[str] | str,
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    shell: bool = False,
    timeout: float | None = None,
) -> SubprocessResult:
    """Run a subprocess asynchronously with thread fallback on NotImplementedError."""
    cwd_str = str(cwd) if cwd else None
    try:
        if shell:
            cmd_str = command if isinstance(command, str) else " ".join(command)
            proc = await asyncio.create_subprocess_shell(
                cmd_str,
                cwd=cwd_str,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        else:
            args = list(command) if not isinstance(command, str) else [command]
            proc = await asyncio.create_subprocess_exec(
                *args,
                cwd=cwd_str,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            return SubprocessResult(
                returncode=proc.returncode or 0,
                stdout=out_b,
                stderr=err_b,
            )
        except TimeoutError:
            proc.kill()
            return SubprocessResult(returncode=-1, stdout=b"", stderr=b"", timed_out=True)
    except NotImplementedError:
        # Windows SelectorEventLoop (used by uvicorn --reload) lacks asyncio subprocess support.
        def _run_sync() -> SubprocessResult:
            try:
                completed = subprocess.run(
                    command,
                    cwd=cwd_str,
                    env=env,
                    shell=shell,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=timeout,
                    check=False,
                )
                return SubprocessResult(
                    returncode=completed.returncode,
                    stdout=completed.stdout,
                    stderr=completed.stderr,
                )
            except subprocess.TimeoutExpired:
                return SubprocessResult(
                    returncode=-1, stdout=b"", stderr=b"", timed_out=True
                )

        return await asyncio.to_thread(_run_sync)
