"""Check that the parser process and its limits work on this computer.

Run from the backend folder: python -m scripts.isolation_check [report file]
The Windows launcher runs it after the isolation code changes. Exit code:
0 every check passed; 2 parsing works but a limit is not enforced;
1 parsing in a child process does not work (the launcher then turns it off).
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

from workers.parsers import isolation


def _allocate_and_hold(mb: int) -> int:
    data = bytearray(mb * 1024 * 1024)
    time.sleep(10)
    return len(data)


def _try_allocate(mb: int) -> str:
    try:
        bytearray(mb * 1024 * 1024)
    except MemoryError:
        return "capped"
    return "uncapped"


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _expect_limit(*args, **kwargs) -> None:
    try:
        isolation.run_isolated(*args, **kwargs)
    except isolation.ParserLimitExceeded:
        return
    raise AssertionError("sınır uygulanmadı")


def _check_process() -> None:
    assert isolation.run_isolated(os.getpid, timeout=60) != os.getpid(), "ayrı süreç kullanılmadı"


def _check_memory_watch() -> None:
    _expect_limit(_allocate_and_hold, 300, memory_mb=200, timeout=60)


def _check_memory_cap() -> None:
    # The job object refuses one allocation far over the limit, before the watch can see it.
    assert isolation.run_isolated(_try_allocate, 600, memory_mb=200, timeout=60) == "capped", "üst sınır uygulanmadı"


def _check_time() -> None:
    _expect_limit(_sleep, 30, timeout=2)


def _check_pdf() -> None:
    import pymupdf
    from workers.parsers.pymupdf_parser import parse_file

    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "deneme.pdf")
        document = pymupdf.open()
        document.new_page().insert_text((72, 72), "Deneme metni")
        document.save(path)
        document.close()
        assert isolation.run_isolated(parse_file, path, None, timeout=60), "PDF'den metin okunamadı"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    lines = [f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {sys.platform}  Python {sys.version.split()[0]}"]
    code = 0
    if not isolation.PARSER_ISOLATION:
        lines.append("PARSER_ISOLATION kapalı; denenecek bir şey yok.")
    else:
        # (name, check, exit code when it fails)
        checks = [("ayrı süreç", _check_process, 1), ("PDF okuma", _check_pdf, 1),
                  ("bellek sınırı", _check_memory_watch, 2), ("süre sınırı", _check_time, 2)]
        if os.name == "nt":
            checks.append(("bellek üst sınırı (Job Object)", _check_memory_cap, 2))
        for name, check, failure in checks:
            started = time.monotonic()
            try:
                check()
                lines.append(f"TAMAM  {name} ({time.monotonic() - started:.1f} sn)")
            except Exception:
                code = 1 if 1 in (code, failure) else 2
                lines.append(f"HATA   {name}\n{traceback.format_exc()}")
    report = "\n".join(lines) + "\n"
    if args:
        Path(args[0]).write_text(report, encoding="utf-8")
    else:
        print(report, end="")
    return code


if __name__ == "__main__":
    # Run under the real module name: the child cannot load functions of "__main__".
    from scripts import isolation_check

    sys.exit(isolation_check.main())
