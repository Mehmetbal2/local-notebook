"""The parser process as Windows runs it: result on stdout, job object structures.

The stdout channel is plain file descriptor work, so it is tested on every system.
"""
import ctypes
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from scripts import isolation_check
from utils import win_job
from workers.parsers import isolation


def _noisy() -> str:
    print("ayrıştırıcının çıktısı")
    sys.stdout.flush()
    os.write(1, b"ham bayt\n")
    return "sonuç"


def _print_and_fail() -> None:
    print("önce çıktı")
    raise ValueError("bozuk dosya")


def _big_result(mb: int) -> bytes:
    return b"x" * (mb * 1024 * 1024)


def _allocate_and_hold(mb: int) -> int:
    data = bytearray(mb * 1024 * 1024)
    time.sleep(5)
    return len(data)


class JobStructures(unittest.TestCase):
    @unittest.skipUnless(ctypes.sizeof(ctypes.c_void_p) == 8, "sizes of the 64-bit structures")
    def test_sizes_match_the_windows_headers(self):
        self.assertEqual(ctypes.sizeof(win_job._ExtendedLimits), 144)
        self.assertEqual(ctypes.sizeof(win_job._MemoryCounters), 72)


class StdoutChannel(unittest.TestCase):
    def setUp(self):
        for name in ("USE_STDOUT_CHANNEL", "PARSER_ISOLATION"):
            patcher = mock.patch.object(isolation, name, True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_parser_output_does_not_get_into_the_result(self):
        self.assertEqual(isolation.run_isolated(_noisy), "sonuç")

    def test_errors_come_back(self):
        with self.assertRaises(ValueError):
            isolation.run_isolated(_print_and_fail)

    def test_a_large_result_comes_back(self):
        self.assertEqual(len(isolation.run_isolated(_big_result, 30)), 30 * 1024 * 1024)

    def test_memory_and_time_limits(self):
        with self.assertRaises(isolation.ParserLimitExceeded):
            isolation.run_isolated(_allocate_and_hold, 300, memory_mb=200, timeout=60)
        with self.assertRaises(isolation.ParserLimitExceeded):
            isolation.run_isolated(time.sleep, 30, timeout=1)

    def test_the_launcher_check_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / "report.log"
            code = isolation_check.main([str(report)])
            self.assertEqual(code, 0, report.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
