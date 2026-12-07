"""adb 解析与容错：设备列表、安装失败原因、appops、授权。"""
from __future__ import annotations

import unittest
from pathlib import Path

from lmdeploy.adb import Adb, _appops_state, _failure_reason, parse_devices
from lmdeploy.shell import CommandResult

from .support import StubRunner

ADB = Path("C:/Android/platform-tools/adb.exe")


def make_adb(handler) -> tuple[Adb, StubRunner]:
    runner = StubRunner(handler)
    return Adb(ADB, runner), runner


class ParseDevicesTest(unittest.TestCase):
    def test_ready_and_broken_devices(self):
        output = (
            "List of devices attached\n"
            "R58M12345AB\tdevice product:beyond1lte model:SM_G973F device:beyond1lte transport_id:3\n"
            "emulator-5554\tdevice\n"
            "9A0X\tunauthorized\n"
            "bad1\toffline\n"
            "\n"
        )
        devices = parse_devices(output)
        self.assertEqual(len(devices), 4)
        self.assertEqual(devices[0].model, "SM G973F")
        self.assertTrue(devices[0].ready)
        self.assertFalse(devices[2].ready)
        self.assertEqual(devices[2].state, "unauthorized")

    def test_empty_output(self):
        self.assertEqual(parse_devices(""), [])


class AdbBehaviourTest(unittest.TestCase):
    def test_install_success(self):
        adb, runner = make_adb(lambda argv: CommandResult(argv, 0, "Performing Streamed Install\nSuccess\n"))
        outcome = adb.install("S1", Path("app-debug.apk"))
        self.assertTrue(outcome.ok)
        self.assertIn("install", " ".join(runner.calls[0]))
        self.assertIn("-r", runner.calls[0])
        self.assertIn("-t", runner.calls[0])

    def test_install_failure_hint(self):
        adb, _ = make_adb(
            lambda argv: CommandResult(argv, 1, "", "Failure [INSTALL_FAILED_USER_RESTRICTED]")
        )
        outcome = adb.install("S1", Path("app.apk"))
        self.assertFalse(outcome.ok)
        self.assertIn("USB 安装", outcome.hint)

    def test_failure_reason_parser(self):
        self.assertEqual(_failure_reason("Failure [INSTALL_FAILED_OLDER_SDK]"), "INSTALL_FAILED_OLDER_SDK")
        self.assertEqual(_failure_reason("nothing"), "")

    def test_grant_skips_non_runtime_permission(self):
        adb, _ = make_adb(
            lambda argv: CommandResult(
                argv, 1, "", "java.lang.SecurityException: Permission is not a changeable permission type"
            )
        )
        outcome = adb.grant("S1", "pkg", "android.permission.POST_NOTIFICATIONS")
        self.assertTrue(outcome.ok)
        self.assertIn("跳过", outcome.message)

    def test_grant_success_is_silent(self):
        adb, _ = make_adb(lambda argv: CommandResult(argv, 0, "", ""))
        self.assertTrue(adb.grant("S1", "pkg", "android.permission.ACCESS_FINE_LOCATION").ok)

    def test_mock_app_allow(self):
        adb, _ = make_adb(lambda argv: CommandResult(argv, 0, "android:mock_location: allow"))
        outcome = adb.set_mock_app("S1", "com.example.locationmocker")
        self.assertTrue(outcome.ok)

    def test_mock_app_denied_needs_manual_step(self):
        adb, _ = make_adb(lambda argv: CommandResult(argv, 0, "android:mock_location: deny"))
        outcome = adb.set_mock_app("S1", "com.example.locationmocker")
        self.assertFalse(outcome.ok)
        self.assertIn("开发者选项", outcome.hint)

    def test_appops_state_parser(self):
        self.assertEqual(_appops_state("android:mock_location: allow"), "allow")
        self.assertEqual(_appops_state("No operations."), "unknown")

    def test_appops_state_vivo_uppercase(self):
        # iQOO Z5（Android 13）真机实测输出格式
        self.assertEqual(_appops_state("MOCK_LOCATION: allow"), "allow")
        self.assertEqual(_appops_state("MOCK_LOCATION: deny"), "deny")
        self.assertEqual(_appops_state("MO: mock_location\nMOCK_LOCATION: default"), "default")

    def test_mock_app_vivo_format_counted_as_success(self):
        adb, _ = make_adb(lambda argv: CommandResult(argv, 0, "MOCK_LOCATION: allow"))
        outcome = adb.set_mock_app("S1", "com.example.locationmocker")
        self.assertTrue(outcome.ok)
        self.assertIn("已设为", outcome.message)

    def test_launch_success_and_failure(self):
        adb, _ = make_adb(lambda argv: CommandResult(argv, 0, "Status: ok\nLaunchState: COLD"))
        self.assertTrue(adb.launch("S1", "pkg/.MainActivity").ok)

        adb2, _ = make_adb(lambda argv: CommandResult(argv, 1, "Error: Activity not found"))
        self.assertFalse(adb2.launch("S1", "pkg/.Missing").ok)

    def test_pid_of_uses_pidof(self):
        adb, runner = make_adb(lambda argv: CommandResult(argv, 0, "4321\n"))
        self.assertEqual(adb.pid_of("S1", "com.example.locationmocker"), "4321")
        self.assertIn("pidof", " ".join(runner.calls[0]))

    def test_crash_tail_detects_fatal(self):
        crash = (
            "--------- beginning of crash\n"
            "E/AndroidRuntime: FATAL EXCEPTION: main\n"
            "    Process: com.example.locationmocker, PID: 123\n"
            "    java.lang.IllegalStateException: boom\n"
        )
        adb, _ = make_adb(lambda argv: CommandResult(argv, 0, crash))
        self.assertIn("FATAL EXCEPTION", adb.crash_tail("S1", "com.example.locationmocker"))

    def test_crash_tail_clean(self):
        adb, _ = make_adb(lambda argv: CommandResult(argv, 0, "I/ok: all good"))
        self.assertEqual(adb.crash_tail("S1", "pkg"), "")

    def test_install_timeout(self):
        adb, _ = make_adb(lambda argv: CommandResult(argv, 124, timed_out=True))
        outcome = adb.install("S1", Path("a.apk"))
        self.assertFalse(outcome.ok)
        self.assertIn("超时", outcome.message)

    def test_install_timeout_points_to_install_dialog(self):
        """真机实测：手机停在安装确认界面时 adb 会一直挂到超时。"""
        def handler(argv):
            joined = " ".join(argv)
            if "dumpsys activity" in joined:
                return CommandResult(argv, 0,
                    "    topResumedActivity=ActivityRecord{ebf8da7 u0 "
                    "com.android.packageinstaller/.PackageInterceptActivity} t6227 d0}", "")
            if "dumpsys window" in joined:
                return CommandResult(argv, 0, "isKeyguardShowing=false mDreamingLockscreen=false", "")
            return CommandResult(argv, 124, timed_out=True)

        adb, _ = make_adb(handler)
        outcome = adb.install("S1", Path("a.apk"))
        self.assertFalse(outcome.ok)
        self.assertIn("继续安装", outcome.hint)

    def test_install_timeout_points_to_locked_screen(self):
        def handler(argv):
            joined = " ".join(argv)
            if "dumpsys activity" in joined:
                return CommandResult(argv, 0, "")
            if "dumpsys window" in joined:
                return CommandResult(argv, 0, "isKeyguardShowing=true", "")
            return CommandResult(argv, 124, timed_out=True)

        adb, _ = make_adb(handler)
        outcome = adb.install("S1", Path("a.apk"))
        self.assertIn("锁", outcome.hint)

    def test_foreground_activity_parsed(self):
        adb, _ = make_adb(lambda argv: CommandResult(
            argv, 0,
            "  topResumedActivity=ActivityRecord{1b48fec u0 com.example.locationmocker/.MainActivity} t6226 d0}"))
        self.assertEqual(adb.foreground_activity("S1"), "com.example.locationmocker/.MainActivity")

    def test_pair_success(self):
        adb, runner = make_adb(
            lambda argv: CommandResult(argv, 0, "Successfully paired to 192.168.1.5:37831 [guid=adb-XX]")
        )
        outcome = adb.pair("192.168.1.5:37831", "123456")
        self.assertTrue(outcome.ok)
        self.assertIn("pair", " ".join(runner.calls[0]))

    def test_pair_failure_has_hint(self):
        adb, _ = make_adb(
            lambda argv: CommandResult(argv, 1, "Failed: Wrong password or connection was dropped.")
        )
        outcome = adb.pair("192.168.1.5:37831", "000000")
        self.assertFalse(outcome.ok)
        self.assertIn("配对码", outcome.hint)


if __name__ == "__main__":
    unittest.main()
