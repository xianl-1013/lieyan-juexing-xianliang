"""Open the project administration page, starting exactly one local listener."""

import json
import os
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
PORT = 18394
URL = f"http://127.0.0.1:{PORT}"


def ready():
    try:
        with urlopen(URL + "/api/session", timeout=2) as response:
            value = json.load(response)
        return "initialized" in value and "admin" in value
    except (OSError, ValueError):
        return False


def ensure_admin():
    if not ready():
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", PORT))
        except OSError:
            raise RuntimeError(f"{PORT} 端口已有监听但后台未就绪，请核对运行状态") from None
        directory = ROOT / "local_server/data/admin"
        directory.mkdir(parents=True, exist_ok=True)
        log = directory / f"admin-{time.time_ns()}.log"
        with log.open("xb") as output:
            process = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "local_server/admin.py")],
                cwd=ROOT, stdout=output, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not ready():
            if process.poll() is not None:
                raise RuntimeError(f"后台启动失败，请查看 {log}")
            time.sleep(.3)
        if not ready():
            raise RuntimeError(f"后台尚未就绪，请查看 {log}")
    return URL


if __name__ == "__main__":
    try:
        notes = (ROOT / "开发笔记.md").read_text("utf8")
        print(f"已读取开发笔记，共 {len(notes.splitlines())} 行")
        ensure_admin()
        webbrowser.open(URL)
        print(f"管理后台已就绪 {URL}")
    except (OSError, RuntimeError) as error:
        sys.exit(str(error))
