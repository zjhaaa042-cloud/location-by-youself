"""端到端：用假 adb 跑完整部署链路（安装→授权→模拟位置→启动→验证→报告）。"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from lmdeploy.deployer import DeployOptions, Deployment, verify_devices
from lmdeploy.env import Toolchain
from lmdeploy.shell import Runner
from lmdeploy.steps import StepResult

from .support import FAKE_ADB, RecordingRunner, write_fake_state

MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:label="LocationMocker">
        <activity
            android:name=".MainActivity"
            android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
"""

GRADLE = """
android {
    namespace = 'com.example.locationmocker'
    compileSdk = 36
    defaultConfig {
        applicationId = 'com.example.locationmocker'
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = '1.0.0'
    }
}
"""


class E2ETestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lm-e2e-"))
        self.project = self.tmp / "proj"
        (self.project / "app" / "src" / "main").mkdir(parents=True)
        (self.project / "settings.gradle").write_text("rootProject.name='x'", encoding="utf-8")
        (self.project / "app" / "build.gradle").write_text(GRADLE, encoding="utf-8")
        (self.project / "app" / "src" / "main" / "AndroidManifest.xml").write_text(
            MANIFEST, encoding="utf-8"
        )
        self.apk = self.tmp / "app-debug.apk"
        self.apk.write_bytes(b"PK\x03\x04fake")
        self.state = write_fake_state(self.tmp / "state.json")
        self._old_env = os.environ.get("FAKE_ADB_STATE")
        os.environ["FAKE_ADB_STATE"] = str(self.state)
        self.runner = RecordingRunner()
        self.toolchain = Toolchain(project_root=self.project, adb=FAKE_ADB)

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop("FAKE_ADB_STATE", None)
        else:
            os.environ["FAKE_ADB_STATE"] = self._old_env

    def make_deployment(self, **overrides) -> Deployment:
        options = DeployOptions(
            apk=self.apk,
            build=False,
            report_dir=self.tmp / "reports",
            **overrides,
        )

        class TestDeployment(Deployment):
            def _step_preflight(self):  # 跳过真实 JDK/SDK 检查，只验证设备侧链路
                return StepResult("preflight", "环境体检", "ok", "测试模式：跳过主机环境检查")

        return TestDeployment(self.toolchain, options, runner=self.runner)


class HappyPathTest(E2ETestCase):
    def test_full_deploy(self):
        deployment = self.make_deployment()
        result = deployment.run()
        self.assertTrue(result.ok, result.summary() + "\n" + "\n".join(
            f"{s.step_id}/{s.status}/{s.message}" for s in result.steps))
        statuses = {(step.step_id, step.status) for step in result.steps}
        for expected in ("install", "permissions", "mock", "launch", "verify"):
            self.assertIn((expected, "ok"), statuses)
        self.assertEqual(len(result.devices), 1)

        # 报告
        self.assertIsNotNone(result.json_report)
        data = json.loads(result.json_report.read_text(encoding="utf-8"))
        self.assertEqual(data["conclusion"], "success")
        self.assertEqual(data["app"]["application_id"], "com.example.locationmocker")
        self.assertEqual(data["devices"][0]["serial"], "FAKE123456789")
        self.assertTrue(result.markdown_report.is_file())

        # 截图
        self.assertTrue(result.screenshots)
        shot = next(iter(result.screenshots.values()))
        self.assertTrue(shot.is_file())
        self.assertEqual(shot.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

        # 真的调用了这些 adb 子命令
        joined = [" ".join(call) for call in self.runner.calls]
        self.assertTrue(any("install -r -t -g" in line for line in joined))
        self.assertTrue(any("appops set" in line for line in joined))
        self.assertTrue(any("am start" in line for line in joined))

    def test_verify_devices(self):
        results = verify_devices(self.toolchain, self.runner, screenshot=False)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].ok, results[0].message)

    def test_second_deploy_skips_install_for_same_build(self):
        """同一构建重复部署时不该再触发一次安装（国产 ROM 会弹确认框卡住）。"""
        first = self.make_deployment().run()
        self.assertTrue(first.ok, first.summary())
        installs_after_first = self._install_calls()

        second = self.make_deployment().run()
        self.assertTrue(second.ok, second.summary())
        step = next(s for s in second.steps if s.step_id == "install")
        self.assertIn("跳过", step.message)
        self.assertEqual(self._install_calls(), installs_after_first)

    def test_reinstall_option_forces_install(self):
        self.make_deployment().run()
        installs_after_first = self._install_calls()
        result = self.make_deployment(reinstall=True).run()
        self.assertTrue(result.ok, result.summary())
        step = next(s for s in result.steps if s.step_id == "install")
        self.assertNotIn("跳过", step.message)
        self.assertGreater(self._install_calls(), installs_after_first)

    def _install_calls(self) -> int:
        return sum(1 for call in self.runner.calls if " install " in f" {' '.join(call)} ")


class FailurePathTest(E2ETestCase):
    def test_install_failure_is_reported_with_hint(self):
        write_fake_state(self.state, fail_install="INSTALL_FAILED_USER_RESTRICTED")
        deployment = self.make_deployment()
        result = deployment.run()
        self.assertFalse(result.ok)
        install_step = next(step for step in result.steps if step.step_id == "install")
        self.assertEqual(install_step.status, "failed")
        self.assertTrue(any("USB 安装" in hint for hint in install_step.hints))
        data = json.loads(result.json_report.read_text(encoding="utf-8"))
        self.assertEqual(data["conclusion"], "failed")

    def test_too_old_device_blocks_install(self):
        write_fake_state(self.state, sdk=23, release="6.0")
        deployment = self.make_deployment()
        result = deployment.run()
        self.assertFalse(result.ok)
        info_step = next(step for step in result.steps if step.step_id == "info")
        self.assertEqual(info_step.status, "failed")
        # 设备检查失败后不应继续安装
        install_step = next(step for step in result.steps if step.step_id == "install")
        self.assertEqual(install_step.status, "skipped")

    def test_crash_after_launch_fails_verification(self):
        write_fake_state(self.state, crash="java.lang.IllegalStateException: boom")
        deployment = self.make_deployment()
        result = deployment.run()
        verify_step = next(step for step in result.steps if step.step_id == "verify")
        self.assertEqual(verify_step.status, "failed")
        self.assertIn("崩溃", verify_step.message)

    def test_no_device(self):
        write_fake_state(self.state, devices=[])
        deployment = self.make_deployment()
        result = deployment.run()
        self.assertFalse(result.ok)
        devices_step = next(step for step in result.steps if step.step_id == "devices")
        self.assertEqual(devices_step.status, "failed")
        self.assertTrue(devices_step.hints)


if __name__ == "__main__":
    unittest.main()
