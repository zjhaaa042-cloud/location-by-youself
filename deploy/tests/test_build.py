"""build 模块：找 APK、中文路径参数、失败诊断。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lmdeploy.build import Builder, BuildResult, _diagnose, _needs_path_override, inspect_apk
from lmdeploy.env import Toolchain
from lmdeploy.shell import CommandResult

from .support import StubRunner


def make_project(root: Path) -> Path:
    (root / "app" / "build.gradle").parent.mkdir(parents=True, exist_ok=True)
    (root / "app" / "build.gradle").write_text("android { }", encoding="utf-8")
    (root / "gradlew.bat").write_text("@echo off", encoding="utf-8")
    return root


def make_outputs(root: Path, variant: str = "debug") -> Path:
    out = root / "app" / "build" / "outputs" / "apk" / variant
    out.mkdir(parents=True, exist_ok=True)
    (out / "app-debug.apk").write_bytes(b"PK\x03\x04fake-apk")
    return out


class FindApkTest(unittest.TestCase):
    def test_prefers_named_apk(self):
        root = make_project(Path(tempfile.mkdtemp(prefix="lm-build-")))
        out = make_outputs(root)
        (out / "app-debug-unaligned.apk").write_bytes(b"newer")
        chain = Toolchain(project_root=root, gradlew=root / "gradlew.bat")
        builder = Builder(chain, StubRunner())
        self.assertEqual(builder.find_apk("debug").name, "app-debug.apk")

    def test_missing_outputs(self):
        root = make_project(Path(tempfile.mkdtemp(prefix="lm-build-")))
        chain = Toolchain(project_root=root, gradlew=root / "gradlew.bat")
        self.assertIsNone(Builder(chain, StubRunner()).find_apk("debug"))


class PathOverrideTest(unittest.TestCase):
    def test_ascii_path_no_flag(self):
        self.assertFalse(_needs_path_override(Path("C:/work/project")))

    def test_cjk_path_needs_flag(self):
        tmp = Path(tempfile.mkdtemp(prefix="lm-build-")) / "中文项目"
        tmp.mkdir()
        self.assertTrue(_needs_path_override(tmp))


class BuildRunTest(unittest.TestCase):
    def test_successful_build_reports_apk(self):
        root = make_project(Path(tempfile.mkdtemp(prefix="lm-build-")))
        make_outputs(root)
        chain = Toolchain(project_root=root, gradlew=root / "gradlew.bat")
        runner = StubRunner(lambda argv: CommandResult(argv, 0, "BUILD SUCCESSFUL in 3s"))
        result = Builder(chain, runner, log_dir=root / "logs").build("debug")
        self.assertTrue(result.ok, result.summary())
        self.assertIsNotNone(result.apk)
        self.assertGreater(result.apk.size_bytes, 0)
        self.assertEqual(len(result.apk.sha256), 64)
        self.assertIn(":app:assembleDebug", " ".join(runner.calls[0]))
        self.assertTrue(result.log_path.is_file())

    def test_cjk_path_adds_override_property(self):
        tmp = Path(tempfile.mkdtemp(prefix="lm-build-")) / "中文项目"
        root = make_project(tmp)
        make_outputs(root)
        chain = Toolchain(project_root=root, gradlew=root / "gradlew.bat")
        runner = StubRunner(lambda argv: CommandResult(argv, 0, "BUILD SUCCESSFUL"))
        Builder(chain, runner, log_dir=root / "logs").build("debug")
        self.assertIn("-Pandroid.overridePathCheck=true", runner.calls[0])

    def test_failed_build_returns_hints(self):
        root = make_project(Path(tempfile.mkdtemp(prefix="lm-build-")))
        chain = Toolchain(project_root=root, gradlew=root / "gradlew.bat")
        output = "FAILURE: Build failed\n* What went wrong:\nSDK location not found. Define a valid SDK location"
        runner = StubRunner(lambda argv: CommandResult(argv, 1, output))
        result = Builder(chain, runner, log_dir=root / "logs").build("debug")
        self.assertFalse(result.ok)
        self.assertIsNone(result.apk)
        self.assertTrue(any("SDK" in hint for hint in result.hints), result.hints)

    def test_missing_gradlew(self):
        root = make_project(Path(tempfile.mkdtemp(prefix="lm-build-")))
        chain = Toolchain(project_root=root, gradlew=None)
        result = Builder(chain, StubRunner()).build("debug")
        self.assertFalse(result.ok)
        self.assertTrue(result.hints)


class DiagnoseTest(unittest.TestCase):
    def test_known_patterns(self):
        hints = _diagnose("SDK location not found. Define a valid SDK location with an ANDROID_HOME")
        self.assertTrue(hints)

    def test_compile_error_line_kept(self):
        hints = _diagnose("e: file:///app/Foo.kt:12:3 Unresolved reference: bar")
        self.assertTrue(any("Unresolved reference" in hint for hint in hints))

    def test_unknown_output_has_no_hint(self):
        self.assertEqual(_diagnose("all good"), [])


class InspectApkTest(unittest.TestCase):
    def test_sha_and_size(self):
        root = make_project(Path(tempfile.mkdtemp(prefix="lm-build-")))
        apk = make_outputs(root) / "app-debug.apk"
        info = inspect_apk(apk, Toolchain(project_root=root))
        self.assertEqual(info.size_bytes, apk.stat().st_size)
        self.assertEqual(len(info.sha256), 64)
        self.assertAlmostEqual(info.size_mb, apk.stat().st_size / (1024 ** 2), places=3)


if __name__ == "__main__":
    unittest.main()
