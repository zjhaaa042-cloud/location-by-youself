"""命令行集成：通过子进程真实调用 ``python -m lmdeploy``。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from .support import FAKE_ADB, PROJECT_DIR, run_module, write_fake_state


class DevicesCommandTest(unittest.TestCase):
    def test_devices_json_with_fake_adb(self):
        tmp = Path(tempfile.mkdtemp(prefix="lm-cli-"))
        state = write_fake_state(tmp / "state.json")
        proc = run_module(
            ["devices", "--json"],
            env_extra={"LM_ADB": str(FAKE_ADB), "FAKE_ADB_STATE": str(state)},
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        devices = json.loads(proc.stdout)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["serial"], "FAKE123456789")
        self.assertEqual(devices[0]["sdk"], 34)

    def test_devices_human_output(self):
        tmp = Path(tempfile.mkdtemp(prefix="lm-cli-"))
        state = write_fake_state(tmp / "state.json")
        proc = run_module(
            ["devices"],
            env_extra={"LM_ADB": str(FAKE_ADB), "FAKE_ADB_STATE": str(state)},
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("FAKE123456789", proc.stdout)


class DoctorCommandTest(unittest.TestCase):
    def test_missing_project_fails_with_json(self):
        empty = Path(tempfile.mkdtemp(prefix="lm-cli-empty-"))
        proc = run_module(["doctor", "--json", "--project", str(empty)])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        checks = {item["id"]: item for item in payload["checks"]}
        self.assertEqual(checks["project"]["status"], "fail")

    def test_doctor_on_real_project(self):
        proc = run_module(["doctor", "--project", str(PROJECT_DIR)])
        self.assertIn("结论", proc.stdout)
        self.assertIn("JDK", proc.stdout)


class DeployCommandTest(unittest.TestCase):
    def _fake_project(self) -> Path:
        """造一个"看起来像 Android 工程"的目录，配合假 adb 跑通 CLI 部署。"""
        root = Path(tempfile.mkdtemp(prefix="lm-cli-proj-"))
        (root / "app" / "src" / "main").mkdir(parents=True)
        (root / "settings.gradle").write_text("rootProject.name='x'", encoding="utf-8")
        (root / "gradlew.bat").write_text("@echo off", encoding="utf-8")
        (root / "app" / "build.gradle").write_text(
            "android { defaultConfig { applicationId = 'com.example.locationmocker' } }",
            encoding="utf-8",
        )
        (root / "app" / "src" / "main" / "AndroidManifest.xml").write_text(
            '<manifest><application><activity android:name=".MainActivity">'
            '<intent-filter><action android:name="android.intent.action.MAIN"/>'
            "<category android:name=\"android.intent.category.LAUNCHER\"/></intent-filter>"
            "</activity></application></manifest>",
            encoding="utf-8",
        )
        sdk = root / "sdk"
        (sdk / "platforms" / "android-36").mkdir(parents=True)
        (sdk / "build-tools" / "36.0.0").mkdir(parents=True)
        (sdk / "platform-tools").mkdir(parents=True)
        jdk = root / "jdk"
        (jdk / "bin").mkdir(parents=True)
        (jdk / "bin" / "java.exe").write_bytes(b"")  # 假 java：执行失败 → 体检记 warn
        apk = root / "app-debug.apk"
        apk.write_bytes(b"PK\x03\x04fake-apk")
        return root

    def test_deploy_with_fake_adb(self):
        project = self._fake_project()
        state = write_fake_state(project / "state.json")
        proc = run_module(
            [
                "deploy",
                "--project", str(project),
                "--sdk-root", str(project / "sdk"),
                "--java-home", str(project / "jdk"),
                "--apk", str(project / "app-debug.apk"),
                "--json",
            ],
            env_extra={"LM_ADB": str(FAKE_ADB), "FAKE_ADB_STATE": str(state)},
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"], payload)
        self.assertEqual(payload["devices"], ["FAKE123456789"])
        self.assertTrue(Path(payload["report"]).is_file())


class HelpTest(unittest.TestCase):
    def test_help_lists_commands(self):
        proc = run_module(["--help"])
        self.assertEqual(proc.returncode, 0)
        for command in ("doctor", "build", "deploy", "devices", "verify", "uninstall", "pair"):
            self.assertIn(command, proc.stdout)


if __name__ == "__main__":
    unittest.main()
