"""Run a document parser in a child process with a memory and time limit.

Parsing libraries (MuPDF, EbookLib, BeautifulSoup) expand compressed input in
memory, and a crafted file can always find one more way to make them expand
far more than its size suggests. The size checks in front of each parser stop
the known ways; this is the backstop for the rest: the parser runs in its own
process, which is killed when its memory (resident set) or running time passes
the limit, so the backend process and the other users are unaffected.
"""
from __future__ import annotations

import asyncio
import logging
import os
import pickle
import signal
import subprocess
import sys
import threading
import time
import traceback
from typing import Any, BinaryIO, Callable, Optional
from utils import win_job
from utils.errors import UserFacingError

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


PARSER_MAX_MEMORY_MB = _env_int("PARSER_MAX_MEMORY_MB", 2048)
PARSER_TIMEOUT_SECONDS = _env_int("PARSER_TIMEOUT_SECONDS", 1800)
# Set PARSER_ISOLATION=0 to parse in the backend process (debugging only).
PARSER_ISOLATION = os.getenv("PARSER_ISOLATION", "1").strip().lower() not in ("0", "false", "no", "off")

_POLL_SECONDS = 0.1
# Windows cannot hand an extra pipe to a child (no pass_fds): the result comes back on its stdout.
USE_STDOUT_CHANNEL = os.name == "nt"
# Exit codes of a Windows process that ran out of memory (STATUS_NO_MEMORY, STATUS_COMMITMENT_LIMIT).
_WINDOWS_OUT_OF_MEMORY = (0xC0000017, 0xC000012D)


class ParserLimitExceeded(UserFacingError):
    """The parser process went over its memory or time limit; the message is user-facing."""


class ParserStopped(Exception):
    """The job that started the parser process was cancelled."""


def _rss_bytes(pid: int) -> Optional[int]:
    """Resident memory of a process, or None when it cannot be read."""
    try:
        with open(f"/proc/{pid}/status", "rb") as status:
            for line in status:
                if line.startswith(b"VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    try:
        import psutil  # optional

        return psutil.Process(pid).memory_info().rss
    except Exception:
        pass
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
        return int(out.stdout.strip()) * 1024 if out.stdout.strip() else None
    except Exception:
        return None


def _claim_stdout() -> int:
    """Keep the original stdout for the result and point fd 1 at stderr,
    so that nothing the parser prints lands in the middle of the result."""
    sys.stdout.flush()
    result_fd = os.dup(1)
    try:
        os.dup2(2, 1)
    except OSError:  # no usable stderr
        sink = os.open(os.devnull, os.O_WRONLY)
        os.dup2(sink, 1)
        os.close(sink)
    if os.name == "nt":
        import msvcrt

        msvcrt.setmode(result_fd, os.O_BINARY)
    return result_fd


def _child_main() -> None:
    """Entry point of the child: read (func, args, memory) from stdin, write the outcome to the result pipe."""
    result_fd = _claim_stdout() if sys.argv[1] == "stdout" else int(sys.argv[1])
    func, args, memory_bytes = pickle.loads(sys.stdin.buffer.read())
    try:
        import resource

        # A hard cap where the system enforces it (Linux). The parent watches the
        # resident size as well, because macOS ignores RLIMIT_AS.
        cap = memory_bytes * 4
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass
    try:
        outcome = ("ok", func(*args))
    except MemoryError:
        outcome = ("memory", None)
    except BaseException as exc:  # sent back and raised in the parent
        logger.debug("isolated parser failed: %s", traceback.format_exc())
        outcome = ("error", (type(exc).__module__, type(exc).__name__, str(exc)))
    with os.fdopen(result_fd, "wb") as out:
        pickle.dump(outcome, out, protocol=pickle.HIGHEST_PROTOCOL)


def _rebuild_error(module: str, name: str, message: str) -> BaseException:
    """The parser's exception type when it is a built-in or one of ours, else RuntimeError."""
    if module == "builtins" or module.startswith(("workers.", "utils.")):
        try:
            cls = getattr(sys.modules.get(module) or __import__(module, fromlist=[name]), name)
            if isinstance(cls, type) and issubclass(cls, Exception):
                return cls(message)
        except Exception:
            pass
    return RuntimeError(message)


def _start_child() -> tuple[subprocess.Popen, BinaryIO]:
    """Start the child process; return it with the stream its result arrives on."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p and os.path.isdir(p))
    command = [sys.executable, "-c", "from workers.parsers.isolation import _child_main; _child_main()"]

    if USE_STDOUT_CHANNEL:
        if os.name == "nt":
            env["PYTHONIOENCODING"] = "utf-8"
            # In a virtual environment python.exe is only a launcher that starts the real
            # interpreter as a second process. Start that one directly (as multiprocessing
            # does), so that the limits and kill() act on the process that parses.
            base = getattr(sys, "_base_executable", None)
            if base and os.path.normcase(base) != os.path.normcase(sys.executable):
                command[0] = base
                env["__PYVENV_LAUNCHER__"] = sys.executable
        process = subprocess.Popen(
            command + ["stdout"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=env,
            cwd=os.getcwd(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return process, process.stdout

    read_fd, write_fd = os.pipe()
    try:
        process = subprocess.Popen(
            command + [str(write_fd)],
            stdin=subprocess.PIPE,
            pass_fds=(write_fd,),
            env=env,
            cwd=os.getcwd(),
        )
    except BaseException:
        os.close(read_fd)
        raise
    finally:
        os.close(write_fd)
    return process, os.fdopen(read_fd, "rb")


def run_isolated(
    func: Callable[..., Any],
    *args: Any,
    memory_mb: Optional[int] = None,
    timeout: Optional[float] = None,
    stop: Optional[threading.Event] = None,
) -> Any:
    """Call `func(*args)` in a child process and return its result.

    `func` must be a module-level function and its arguments and result
    picklable. Exceptions raised by `func` are raised here again (as the same
    class for built-in and this project's own exceptions, RuntimeError
    otherwise). When the child passes the memory or time limit it is killed and
    ParserLimitExceeded is raised. Setting `stop` from another thread kills the
    child too (ParserStopped); coroutines use run_isolated_async instead.

    The child is a fresh interpreter started with `-c`, so nothing of the
    backend's own entry module runs in it.
    """
    from utils.i18n import msg as ui_msg

    if not PARSER_ISOLATION:
        return func(*args)
    memory_bytes = (memory_mb or PARSER_MAX_MEMORY_MB) * 1024 * 1024
    limit_seconds = timeout or PARSER_TIMEOUT_SECONDS
    deadline = time.monotonic() + limit_seconds
    payload = pickle.dumps((func, args, memory_bytes), protocol=pickle.HIGHEST_PROTOCOL)

    process, result_stream = _start_child()
    # The child waits for its input, so the Windows cap is in place before it parses anything.
    # Like RLIMIT_AS above it is a backstop with headroom; the loop below enforces the limit.
    job = win_job.limit_process(int(process._handle), memory_bytes * 2) if os.name == "nt" else None

    received: dict = {}

    def read_result() -> None:
        with result_stream as source:
            received["data"] = source.read()

    def write_input() -> None:
        try:
            process.stdin.write(payload)
            process.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    reader = threading.Thread(target=read_result, daemon=True)
    writer = threading.Thread(target=write_input, daemon=True)
    reader.start()
    writer.start()

    reason = None
    while True:
        reader.join(_POLL_SECONDS)
        if not reader.is_alive():
            break
        if stop is not None and stop.is_set():
            reason = "stopped"
            break
        rss = win_job.working_set(int(process._handle)) if os.name == "nt" else _rss_bytes(process.pid)
        if rss is not None and rss > memory_bytes:
            reason = "memory"
            break
        if time.monotonic() > deadline:
            reason = "time"
            break
    if process.poll() is None:
        if reason is None:
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                pass
        if process.poll() is None:
            process.kill()
    process.wait()
    reader.join(5)
    if job:
        win_job.close_job(job)

    if reason is None:
        data = received.get("data") or b""
        if data:
            status, result = pickle.loads(data)
            if status == "ok":
                return result
            if status == "error":
                raise _rebuild_error(*result)
            reason = "memory"
        elif process.returncode in (-getattr(signal, "SIGKILL", 9), 137, *_WINDOWS_OUT_OF_MEMORY):
            reason = "memory"  # killed by the system, usually for memory
        else:
            logger.warning("Parser process exited with code %s and no result", process.returncode)
            raise UserFacingError(ui_msg("parser_failed", code=process.returncode))
    if reason == "stopped":
        logger.info("Parser process stopped: its job was cancelled (%s)", getattr(func, "__name__", func))
        raise ParserStopped("cancelled")
    logger.warning("Parser process stopped: %s limit (%s)", reason, getattr(func, "__name__", func))
    if reason == "time":
        raise ParserLimitExceeded(ui_msg("parser_time_limit", limit=max(1, int(limit_seconds) // 60)))
    raise ParserLimitExceeded(ui_msg("parser_memory_limit", limit=memory_bytes // (1024 * 1024)))


async def run_isolated_async(
    func: Callable[..., Any],
    *args: Any,
    memory_mb: Optional[int] = None,
    timeout: Optional[float] = None,
) -> Any:
    """run_isolated for coroutines: cancelling the caller stops the child process.

    `asyncio.to_thread` alone goes on after a cancellation. The parser then kept its memory
    and processor for up to the full time limit while the queue already started the next
    job, so stopping and restarting a large document piled up processes. Here the caller
    ends only after the child is gone, which also keeps its place in the queue taken.
    """
    stop = threading.Event()
    work = asyncio.ensure_future(
        asyncio.to_thread(run_isolated, func, *args, memory_mb=memory_mb, timeout=timeout, stop=stop)
    )
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        stop.set()
        await asyncio.wait({work}, timeout=15)
        if work.done() and not work.cancelled():
            work.exception()  # already handled: the job was cancelled
        raise
