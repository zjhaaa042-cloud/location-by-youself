"""env 模块：应用元信息解析、工具链发现、体检。"""
from __future__ import annotations

import unittest
from pathlib import Path

from lmdeploy.env import (
    AppMeta,
    _pad,
    discover,
    format_doctor,
    parse_app_meta,
    run_doctor,
)

from .support import PROJECT_DIR, StubRunner


class AppMetaTest(unittest.TestCase):
    def test_reads_real_gradle(self):
        meta = parse_app_meta(PROJECT_DIR)
        self.assertEqual(meta.application_id, "com.example.locationmocker")
        self.assertEqual(meta.min_sdk, 26)
        self.assertEqual(meta.compile_sdk, 36)
        self.assertEqual(meta.main_activity, ".MainActivity")
        self.assertEqual(meta.launch_component, "com.example.locationmocker/.MainActivity")

    def test_fallback_when_missing(self):
        meta = parse_app_meta(Path("Z:/nowhere"))
        self.assertIsInstance(meta, AppMeta)
        self.assertEqual(meta.application_id, "com.example.locationmocker")

    def test_pad_handles_cjk(self):
        self.assertGreater(len(_pad("项目结构", 14)), len(_pad("abc", 14)) - 10)
        self.assertTrue(_pad("a", 6).startswith("a"))


class DiscoverTest(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = Path(tempfile.mkdtemp(prefix="lmdeploy-env-"))
        project = self.tmp / "proj"
        (project / "app").mkdir(parents=True)
        (project / "settings.gradle").write_text("rootProject.name='x'", encoding="utf-8")
        (project / "app" / "build.gradle").write_text("android { }", encoding="utf-8")
        (project / "gradlew.bat").write_text("@echo off", encoding="utf-8")
        self.project = project

        self.jdk = self.tmp / "jdk-17"
        (self.jdk / "bin").mkdir(parents=True)
        (self.jdk / "bin" / "java.exe").write_text("", encoding="utf-8")

        self.sdk = self.tmp / "sdk"
        (self.sdk / "platforms" / "android-36").mkdir(parents=True)
        (self.sdk / "platform-tools").mkdir(parents=True)
        (self.sdk / "platform-tools" / "adb.exe").write_text("", encoding="utf-8")
        (self.sdk / "build-tools" / "35.0.0").mkdir(parents=True)
        (self.sdk / "build-tools" / "36.0.0").mkdir(parents=True)
        (self.sdk / "build-tools" / "36.0.0" / "aapt2.exe").write_text("", encoding="utf-8")

    def test_overrides_win(self):
        chain = discover(
            self.project,
            overrides={"java_home": str(self.jdk), "sdk_root": str(self.sdk)},
            env={},
        )
        self.assertEqual(chain.java_home, self.jdk)
        self.assertEqual(chain.sdk_root, self.sdk)
        self.assertEqual(chain.adb, self.sdk / "platform-tools" / "adb.exe")
        self.assertEqual(chain.build_tools.name, "36.0.0")
        self.assertEqual(chain.aapt2.name, "aapt2.exe")
        self.assertEqual(chain.gradlew, self.project / "gradlew.bat")
        self.assertIn("java", chain.provenance)

    def test_env_precedence_beats_scan(self):
        chain = discover(self.project, overrides={}, env={"JAVA_HOME": str(self.jdk)})
        self.assertEqual(chain.java_home, self.jdk)

    def test_build_env(self):
        chain = discover(self.project, overrides={"java_home": str(self.jdk), "sdk_root": str(self.sdk)},
                         env={})
        env = chain.build_env()
        self.assertEqual(env["JAVA_HOME"], str(self.jdk))
        self.assertEqual(env["ANDROID_HOME"], str(self.sdk))
        self.assertIn("platform-tools", env["PATH"])

    def test_latest_build_tools(self):
        chain = discover(self.project, overrides={"sdk_root": str(self.sdk)}, env={})
        self.assertEqual(chain.build_tools.name, "36.0.0")


class DoctorTest(unittest.TestCase):
    def test_doctor_reports_missing_sdk_as_failure(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp(prefix="lmdeploy-doctor-"))
        project = tmp / "proj"
        (project / "app").mkdir(parents=True)
        (project / "settings.gradle").write_text("x", encoding="utf-8")
        (project / "app" / "build.gradle").write_text("x", encoding="utf-8")
        empty = tmp / "no-tools"
        empty.mkdir()
        # 只允许扫描空目录，避免本机真实 SDK 影响断言
        chain = discover(project, overrides={}, env={"LM_TOOL_ROOTS": str(empty)})
        report = run_doctor(chain, StubRunner(), parse_app_meta(project))
        ids = {check.check_id: check for check in report.checks}
        self.assertIn("sdk", ids)
        self.assertEqual(ids["sdk"].status, "fail")
        self.assertFalse(report.ok)
        self.assertIn("✗", format_doctor(report))


if __name__ == "__main__":
    unittest.main()
