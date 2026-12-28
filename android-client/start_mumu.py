"""Start the local Cocos client on the imported MuMu instance."""

import argparse
import json
import socket
import subprocess
import sys
import time
import zlib
from pathlib import Path
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
CLIENT = "127.0.0.1:18401"
SERVER = ("127.0.0.1", 18411)


def service_ready():
    request = Request(f"http://{SERVER[0]}:{SERVER[1]}/game.php/api/client/get_version",
                      headers={"Host": CLIENT})
    with urlopen(request, timeout=3) as response:
        config = json.loads(zlib.decompress(response.read()))
    return config["data"]["res_url"] == f"http://{CLIENT}/2006/android/"


def ensure_service():
    try:
        with socket.create_connection(SERVER, timeout=2):
            pass
    except (ConnectionRefusedError, TimeoutError):
        process = subprocess.Popen(
            [sys.executable, "local_server/server.py", "--cocos", "--port", "18411",
             "--client-port", "18401"], cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(60):
            if process.poll() is not None:
                raise RuntimeError("本地 Cocos 服务启动失败，请检查 Python 依赖与资源目录")
            try:
                with socket.create_connection(SERVER, timeout=1):
                    break
            except (ConnectionRefusedError, TimeoutError):
                time.sleep(0.5)
    if not service_ready():
        raise RuntimeError("18411 端口的服务未返回贤良版资源地址")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="先打开 MuMu 实例 2，再运行此脚本")
    parser.add_argument("--device", default="127.0.0.1:16448", help="MuMu 副本的 ADB 地址")
    args = parser.parse_args()
    device = ["adb", "-s", args.device]
    try:
        subprocess.run(["adb", "connect", args.device], check=True)
        subprocess.run([*device, "get-state"], check=True)
        ensure_service()
        subprocess.run([*device, "reverse", "tcp:18401", "tcp:18411"], check=True)
        subprocess.run([*device, "shell", "am", "start", "-W", "-n",
                        "local.xianliang.cocos/com.xgame.cqgame.AppActivity"], check=True)
    except (OSError, ValueError, KeyError, zlib.error, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"启动失败：{exc}")
