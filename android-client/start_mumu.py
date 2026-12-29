"""Start the local Cocos client on the imported MuMu instance."""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import zlib
from pathlib import Path
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "local_server"))
from test_environment import CLIENT_PORT, DEVICE_NAME, GAME_PORT, PACKAGE, test_device

CLIENT = "127.0.0.1:18401"
SERVER = ("127.0.0.1", GAME_PORT)


def installed_native_assets():
    roots = [ROOT]
    if ROOT.parent.name == ".publish":
        roots.append(ROOT.parent.parent)
    for root in roots:
        assets = root / "MuMu-209018"
        if ((assets / "hotupdate-asset/assets/main/index.f2812.js").is_file()
                and (assets / "gamecaches-209018.zip").is_file()):
            return assets
    return None


def find_adb(explicit):
    if explicit:
        return explicit
    binary = shutil.which("adb")
    if binary:
        return binary
    if os.name == "nt":
        import winreg
        key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MuMuPlayer"
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as item:
                    home = Path(winreg.QueryValueEx(item, "InstallLocation")[0])
                binary = home / "nx_main" / "adb.exe"
                if binary.is_file():
                    return str(binary)
            except OSError:
                continue
    raise RuntimeError("未找到 adb，请使用 --adb 指定 MuMu 的 adb.exe")


def service_ready(server=SERVER, version="2.0.1.2"):
    request = Request(f"http://{server[0]}:{server[1]}/game.php/api/client/get_version",
                      headers={"Host": CLIENT})
    with urlopen(request, timeout=3) as response:
        config = json.loads(zlib.decompress(response.read()))
    return (config["data"]["res_url"] == f"http://{CLIENT}/2006/android/"
            and config["data"]["code_version"] == version)


def ensure_service(server=SERVER, native_assets=None):
    version = "2.0.3.8" if native_assets is not None else "2.0.1.2"
    try:
        with socket.create_connection(server, timeout=2):
            pass
    except (ConnectionRefusedError, TimeoutError):
        command = [sys.executable, "local_server/server.py", "--cocos", "--port", str(server[1]),
                   "--client-port", "18401"]
        if native_assets is not None:
            command.extend(["--native-assets", str(native_assets.resolve())])
        process = subprocess.Popen(command, cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
        # A first start can index tens of thousands of exported cache entries.
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("本地 Cocos 服务启动失败，请检查 Python 依赖与资源目录")
            try:
                if service_ready(server, version):
                    return
            except OSError:
                pass
            time.sleep(1)
        raise RuntimeError("本地资源服务在 180 秒内未就绪")
    if not service_ready(server, version):
        raise RuntimeError(f"{server[1]} 端口没有返回本次所选版本的资源地址")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=f"启动指定测试设备「{DEVICE_NAME}」")
    parser.add_argument("--device", help="核对指定测试设备的 ADB 地址，不能指向其他设备")
    parser.add_argument("--adb", help="adb 可执行文件路径")
    versions = parser.add_mutually_exclusive_group()
    versions.add_argument("--native-assets", type=Path, help="用完整的 MuMu-209018 目录启动原版热更新")
    versions.add_argument("--base-client", action="store_true", help="为仍在使用 100588 的测试副本启动基础服")
    args = parser.parse_args()
    try:
        notes = (ROOT / "开发笔记.md").read_text("utf8")
        print(f"已读取开发笔记，共 {len(notes.splitlines())} 行")
        selected = test_device(launch=True)
        if args.device and args.device != selected["serial"]:
            raise RuntimeError(f"所有测试请使用「{DEVICE_NAME}」，当前地址为 {selected['serial']}")
        print(f"测试设备：{selected['name']}，实例 {selected['index']}，{selected['serial']}")
        adb = find_adb(args.adb)
        device = [adb, "-s", selected["serial"]]
        subprocess.run([adb, "connect", selected["serial"]], check=True)
        subprocess.run([*device, "get-state"], check=True)
        native_assets = None if args.base_client else (args.native_assets or installed_native_assets())
        if native_assets is None and not args.base_client:
            raise RuntimeError("完整资源尚未就位。若需运行基础客户端，请显式传入 --base-client")
        server = SERVER
        ensure_service(server, native_assets)
        subprocess.run([*device, "reverse", "tcp:18401", f"tcp:{server[1]}"], check=True)
        routes = subprocess.run([*device, "reverse", "--list"], check=True,
                                stdout=subprocess.PIPE, text=True).stdout
        if f"tcp:{CLIENT_PORT} tcp:{server[1]}" not in routes:
            raise RuntimeError("模拟器端口转发未生效")
        import start_admin
        start_admin.ensure_admin()
        subprocess.run([*device, "shell", "am", "start", "-W", "-n",
                        f"{PACKAGE}/com.xgame.cqgame.AppActivity"], check=True)
    except (OSError, ValueError, KeyError, zlib.error, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"启动失败：{exc}")
