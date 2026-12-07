"""shell 模块：编码、超时、流式输出。"""
from __future__ import annotations

import sys
import unittest

from lmdeploy.shell import CommandResult, Runner, decode_bytes, human_seconds


class DecodeTest(unittest.TestCase):
    def test_utf8(self):
        self.assertEqual(decode_bytes("中文".encode("utf-8")), "中文")

    def test_gb18030_fallback(self):
        self.assertEqual(decode_bytes("中文".encode("gb18030")), "中文")

    def test_none_and_str(self):
        self.assertEqual(decode_bytes(None), "")
        self.assertEqual(decode_bytes("abc"), "abc")


class CommandResultTest(unittest.TestCase):
    def test_output_merges_streams(self):
        result = CommandResult(["x"], 1, "out", "err")
        self.assertEqual(result.output, "out\nerr")
        self.assertFalse(result.ok)

    def test_tail(self):
        result = CommandResult(["x"], 0, "\n".join(f"line{i}" for i in range(10)))
        self.assertTrue(result.ok)
        self.assertEqual(result.tail(2).splitlines(), ["line8", "line9"])

    def test_human_seconds(self):
        self.assertEqual(human_seconds(0.4), "400 ms")
        self.assertIn("分", human_seconds(125))


class RunnerTest(unittest.TestCase):
    def test_captures_utf8_output(self):
        result = Runner().run([sys.executable, "-c", "print('你好，世界')"], timeout=60)
        self.assertTrue(result.ok, result.output)
        self.assertIn("你好，世界", result.stdout)

    def test_missing_binary(self):
        result = Runner().run(["definitely-not-a-real-binary-xyz"], timeout=10)
        self.assertEqual(result.returncode, 127)
        self.assertFalse(result.ok)

    def test_timeout_is_reported_not_raised(self):
        result = Runner().run([sys.executable, "-c", "import time; time.sleep(9)"], timeout=1.0)
        self.assertTrue(result.timed_out)
        self.assertLess(result.seconds, 6)

    def test_streaming_lines(self):
        collected: list[str] = []
        result = Runner().run(
            [sys.executable, "-c", "print('a'); print('b')"],
            timeout=60,
            on_line=collected.append,
        )
        self.assertTrue(result.ok)
        self.assertIn("a", collected)
        self.assertIn("b", collected)

    def test_exit_code_propagates(self):
        result = Runner().run([sys.executable, "-c", "raise SystemExit(3)"], timeout=60)
        self.assertEqual(result.returncode, 3)


if __name__ == "__main__":
    unittest.main()
