"""The single MuMu device used for project testing."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path


DEVICE_NAME = "贤良版烈焰觉醒测试"
GAME_PORT = 18413
CLIENT_PORT = 18401
ADMIN_PORT = 18394
PACKAGE = "local.xianliang.cocos"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def mumu_home():
    if os.name != "nt":
        return None
    import winreg
    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MuMuPlayer"
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as item:
                return Path(winreg.QueryValueEx(item, "InstallLocation")[0])
        except OSError:
            continue
    return None


def find_manager():
    binary = shutil.which("MuMuManager")
    if binary:
        return Path(binary)
    home = mumu_home()
    if home:
        binary = home / "nx_main/MuMuManager.exe"
        if binary.is_file():
            return binary
    raise RuntimeError("未找到 MuMuManager，请核对 MuMu 安装")


def run_manager(*arguments):
    result = subprocess.run([str(find_manager()), *arguments], check=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=10, creationflags=NO_WINDOW)
    return result.stdout.decode("utf-8-sig")


def select_device(info):
    matches = [device for device in info.values() if device.get("name") == DEVICE_NAME]
    if len(matches) != 1:
        raise RuntimeError(f"需要唯一的 MuMu 设备「{DEVICE_NAME}」，请核对设备名称")
    return matches[0]


def test_device(*, launch=False):
    device = select_device(json.loads(run_manager("info", "-v", "all")))
    if not device.get("is_android_started") and launch:
        run_manager("control", "-v", str(device["index"]), "launch")
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            device = select_device(json.loads(run_manager("info", "-v", "all")))
            if device.get("is_android_started"):
                break
            time.sleep(1)
    if not device.get("is_android_started"):
        raise RuntimeError(f"MuMu 设备「{DEVICE_NAME}」尚未启动")
    host = device.get("adb_host_ip")
    port = device.get("adb_port")
    if host != "127.0.0.1" or not isinstance(port, int) or not 1 <= port <= 65535:
        raise RuntimeError("指定测试设备的 ADB 地址无效")
    return {"name": DEVICE_NAME, "index": str(device["index"]), "serial": f"{host}:{port}"}
