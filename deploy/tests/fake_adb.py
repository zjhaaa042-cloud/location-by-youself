"""一个假的 adb，用来在没有真机的情况下验证整条部署链路。

行为由环境变量 ``FAKE_ADB_STATE`` 指向的 JSON 文件控制，缺省值见 ``default_state()``。
它只实现部署流程会用到的子命令，输出格式尽量贴近真机。
"""
from __future__ import annotations

import json
import os
import sys

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000002000100ffff03000006000557bfabd40000000049454e44ae426082"
)

DEFAULT_STATE = {
    "devices": [{"serial": "FAKE123456789", "state": "device", "model": "Pixel_7"}],
    "installed": False,
    "fail_install": "",
    "mock_state": "allow",
    "crash": "",
    "pid": "12345",
    "sdk": 34,
    "release": "14",
    "abi": "arm64-v8a",
    "version_code": 1,
}


def load_state() -> dict:
    path = os.environ.get("FAKE_ADB_STATE", "")
    state = dict(DEFAULT_STATE)
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                state.update(json.load(handle))
        except (OSError, json.JSONDecodeError):
            pass
    return state


def save_state(state: dict) -> None:
    path = os.environ.get("FAKE_ADB_STATE", "")
    if not path:
        return
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False)


def main(argv: list[str]) -> int:
    serial = ""
    args = list(argv)
    while args and args[0] in ("-s", "-t", "-H", "-P"):
        option = args.pop(0)
        value = args.pop(0) if args else ""
        if option == "-s":
            serial = value
    if not args:
        print("fake adb: 缺少子命令", file=sys.stderr)
        return 1

    command = args[0]
    rest = args[1:]
    state = load_state()

    if command == "version":
        print("Android Debug Bridge version 1.0.41-fake")
        return 0
    if command in ("start-server", "kill-server"):
        return 0
    if command == "connect":
        print(f"connected to {rest[0] if rest else 'unknown'}")
        return 0
    if command == "disconnect":
        print("disconnected")
        return 0
    if command == "devices":
        print("List of devices attached")
        for device in state["devices"]:
            if device.get("state", "device") != "device":
                print(f"{device['serial']}\t{device.get('state')}")
                continue
            print(
                f"{device['serial']}\tdevice product:{device.get('product', 'panther')} "
                f"model:{device.get('model', 'Pixel_7')} device:panther transport_id:1"
            )
        print("")
        return 0
    if command == "install":
        if state.get("fail_install"):
            print(f"Failure [{state['fail_install']}]", file=sys.stderr)
            return 1
        print("Performing Streamed Install")
        print("Success")
        state["installed"] = True
        save_state(state)
        return 0
    if command == "uninstall":
        if state.get("installed"):
            state["installed"] = False
            save_state(state)
            print("Success")
        else:
            print("Failure [DELETE_FAILED_INTERNAL_ERROR]", file=sys.stderr)
            return 1
        return 0
    if command == "exec-out":
        sys.stdout.buffer.write(PNG)
        sys.stdout.buffer.flush()
        return 0
    if command == "shell":
        return _shell(" ".join(rest), state)
    if command == "get-state":
        print("device")
        return 0
    print(f"fake adb: 不支持的命令 {command}", file=sys.stderr)
    return 1


def _shell(script: str, state: dict) -> int:
    lowered = script.lower()
    if "getprop" in lowered:
        props = {
            "ro.product.model": state.get("model", "Pixel_7"),
            "ro.product.brand": "google",
            "ro.build.version.release": str(state.get("release", "14")),
            "ro.build.version.sdk": str(state.get("sdk", 34)),
            "ro.product.cpu.abi": state.get("abi", "arm64-v8a"),
        }
        for key in ("ro.product.model", "ro.product.brand", "ro.build.version.release",
                    "ro.build.version.sdk", "ro.product.cpu.abi"):
            if key in lowered:
                print(props[key])
        return 0
    if "pm path" in lowered:
        if state.get("installed"):
            print("package:/data/app/~~abc==/com.example.locationmocker/base.apk")
            return 0
        return 1
    if "pm grant" in lowered:
        if "POST_NOTIFICATIONS" in script and state.get("sdk", 34) < 33:
            print("Exception occurred while executing 'grant': java.lang.SecurityException", file=sys.stderr)
            return 1
        return 0
    if "appops set" in lowered:
        state["mock_state"] = "allow"
        return 0
    if "appops get" in lowered:
        print(f"android:mock_location: {state.get('mock_state', 'allow')}")
        return 0
    if "settings put" in lowered:
        return 0
    if "am start" in lowered:
        print("Starting: Intent { cmp=com.example.locationmocker/.MainActivity }")
        print("Status: ok")
        print("LaunchState: COLD")
        return 0
    if "pidof" in lowered:
        print(state.get("pid", ""))
        return 0
    if "logcat" in lowered:
        if "-c" in lowered or "-t" in lowered:
            crash = state.get("crash", "")
            if crash and "-d" in lowered:
                print(f"E/AndroidRuntime: FATAL EXCEPTION: main\n{crash}")
            return 0
        return 0
    if "dumpsys package" in lowered:
        print("Packages:")
        print(f"  Package [com.example.locationmocker] (abc):")
        print(f"    versionCode={state.get('version_code', 1)} minSdk=26 targetSdk=36")
        return 0
    if "dumpsys activity" in lowered:
        return 0
    if "wm size" in lowered:
        print("Physical size: 1080x2400")
        return 0
    if "ps -A" in script:
        print("USER PID PPID NAME")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
