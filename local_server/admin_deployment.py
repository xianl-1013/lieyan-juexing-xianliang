"""Deployment boundary for local services, AMP and future hosting providers."""

import argparse
import asyncio
import ipaddress
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import aiohttp
import psutil
from test_environment import CLIENT_PORT, GAME_PORT


ROOT = Path(__file__).resolve().parents[1]
GAME_SCRIPT = ROOT / "local_server/server.py"
LOG_DIR = ROOT / "local_server/data/admin-logs"
TEMPLATES = {
    "cocos-base": {"name": "原版 Cocos 基础服", "port": GAME_PORT, "client_port": CLIENT_PORT,
                   "arguments": ["--cocos", "--port", str(GAME_PORT), "--client-port", str(CLIENT_PORT)]},
    "cocos-native": {"name": "原版 209018 完整资源服", "port": GAME_PORT, "client_port": CLIENT_PORT,
                     "arguments": ["--cocos", "--port", str(GAME_PORT), "--client-port", str(CLIENT_PORT),
                                   "--native-assets", str(ROOT / "MuMu-209018")]},
}


class DeploymentProvider(Protocol):
    """Backend boundary for local, AMP and future Pterodactyl deployments."""

    id: str

    async def list_instances(self) -> list[dict]: ...

    async def control(self, instance_id: str, action: str) -> dict: ...

    async def logs(self, instance_id: str | None = None) -> dict: ...


def process_record(process):
    """Only admit this repository's exact server.py entry point."""
    with process.oneshot():
        command = process.cmdline()
        cwd = Path(process.cwd()).resolve()
        script_index = next((i for i, value in enumerate(command[1:], 1)
                             if Path(value).name == "server.py"), None)
        if script_index is None:
            return None
        script = Path(command[script_index])
        if not script.is_absolute():
            script = cwd / script
        if script.resolve() != GAME_SCRIPT.resolve():
            return None
        parser = argparse.ArgumentParser(add_help=False, exit_on_error=False)
        parser.add_argument("--port", type=int, default=18390)
        parser.add_argument("--client-port", type=int)
        parser.add_argument("--db", default=str(ROOT / "local_server/data/world.sqlite3"))
        parser.add_argument("--cocos", action="store_true")
        parser.add_argument("--native-assets")
        options, _ = parser.parse_known_args(command[script_index + 1:])
        database = Path(options.db)
        if not database.is_absolute():
            database = cwd / database
        created = process.create_time()
        ports = sorted({c.laddr.port for c in process.net_connections(kind="tcp")
                        if c.status == psutil.CONN_LISTEN})
        return {"id": f"{process.pid}-{int(created * 1000)}", "pid": process.pid,
                "created": created, "ports": ports, "port": options.port,
                "client_port": options.client_port or options.port, "database": str(database.resolve()),
                "kind": "Cocos 原版" if options.cocos else "Web",
                "resource_version": "1.0.209018.1022" if options.native_assets else "1.0.100588" if options.cocos else "Web",
                "native_assets": options.native_assets,
                "status": "running" if options.port in ports else "starting",
                "command": command, "cpu": process.cpu_times().user,
                "memory": process.memory_info().rss}


class LocalDeployment:
    id = "local"

    def __init__(self, game_db=ROOT / "local_server/data/world.sqlite3"):
        self.lock = asyncio.Lock()
        self.children = {}
        self.game_db = Path(game_db).resolve()

    def _scan_instances(self):
        rows = []
        for process in psutil.process_iter(["name"]):
            if "python" not in (process.info["name"] or "").lower():
                continue
            try:
                record = process_record(process)
                if record:
                    rows.append(record)
            except (psutil.Error, OSError, ValueError, argparse.ArgumentError):
                continue
        return sorted(rows, key=lambda item: item["port"])

    async def list_instances(self):
        return await asyncio.to_thread(self._scan_instances)

    def target(self, instance_id):
        record = next((r for r in self._scan_instances() if r["id"] == instance_id), None)
        if record is None:
            raise ValueError("该进程已退出或身份已变化，请刷新")
        return record

    async def control(self, instance_id, action):
        async with self.lock:
            record = await asyncio.to_thread(self.target, instance_id)
            process = psutil.Process(record["pid"])
            if abs(process.create_time() - record["created"]) > .001:
                raise ValueError("进程身份已变化")
            if action != "stop":
                raise ValueError("该操作不受支持")
            process.terminate()
            try:
                await asyncio.to_thread(process.wait, 10)
            except psutil.TimeoutExpired:
                raise RuntimeError("进程尚未退出，请刷新状态后核对")
            child = self.children.pop(record["pid"], None)
            if child is not None:
                await asyncio.to_thread(child.wait, 2)
            return {"message": f"已停止端口 {record['port']} 的服务"}

    async def start(self, template_id):
        template = TEMPLATES.get(template_id)
        if template is None:
            raise ValueError("启动模板不存在")
        async with self.lock:
            instances = await self.list_instances()
            for row in instances:
                if row["port"] == template["port"]:
                    expected_kind = "Cocos 原版" if "--cocos" in template["arguments"] else "Web"
                    if (row["kind"], row["client_port"], row["database"]) != (
                            expected_kind, template["client_port"], str(self.game_db)):
                        raise ValueError("该端口的服务与启动模板或存档不一致，请先核对")
                    if bool(row["native_assets"]) != ("--native-assets" in template["arguments"]):
                        raise ValueError("该端口的资源版本与模板不一致，请先停止当前实例再切换")
                    return {"message": "服务已在运行", "pid": row["pid"], "existing": True}
            if any(row["database"] == str(self.game_db) for row in instances):
                raise ValueError("这份存档已有游戏服务运行，请使用现有实例或先停止它")
            # Check all listeners, including programs outside the repository.
            connections = await asyncio.to_thread(psutil.net_connections, "tcp")
            if any(c.status == psutil.CONN_LISTEN and c.laddr.port == template["port"] for c in connections):
                raise ValueError("端口已被其他程序占用")
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            path = LOG_DIR / f"{template_id}-{time.time_ns()}.log"
            with path.open("xb") as output:
                process = subprocess.Popen(
                    [sys.executable, "-u", str(GAME_SCRIPT), *template["arguments"], "--db", str(self.game_db)],
                    cwd=ROOT, stdout=output, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            self.children[process.pid] = process
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"服务启动失败，请查看 {path.name}")
                rows = await self.list_instances()
                row = next((r for r in rows if r["pid"] == process.pid and r["status"] == "running"), None)
                if row:
                    return {"message": f"{template['name']} 已启动", "pid": process.pid}
                await asyncio.sleep(.5)
            raise RuntimeError("服务仍在启动，请刷新进程列表并查看启动日志")

    def _read_logs(self, name=None):
        files = sorted(LOG_DIR.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True) if LOG_DIR.exists() else []
        names = [p.name for p in files[:50]]
        if name is None:
            name = names[0] if names else None
        if name is None:
            return {"files": [], "name": None, "text": "后台尚未启动过服务。历史进程的控制台输出没有归档。"}
        if name not in names:
            raise ValueError("日志文件不存在")
        with (LOG_DIR / name).open("rb") as stream:
            stream.seek(max(0, stream.seek(0, 2) - 65536))
            content = stream.read().decode("utf-8", errors="replace")
        return {"files": names, "name": name, "text": content}

    async def logs(self, instance_id=None):
        return await asyncio.to_thread(self._read_logs, instance_id)


def validate_amp_url(value):
    if not isinstance(value, str):
        raise ValueError("请输入 AMP 地址")
    parsed = urlsplit(value)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.hostname:
        raise ValueError("AMP 地址应只包含协议、主机、端口和可选路径")
    if parsed.scheme not in ("http", "https"):
        raise ValueError("AMP 地址需要 http 或 https")
    if parsed.scheme == "http":
        try:
            local = ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            local = parsed.hostname == "localhost"
        if not local:
            raise ValueError("远程 AMP 连接需要 HTTPS")
    return value.rstrip("/")


class AMPDeployment:
    id = "amp"

    def __init__(self, config, session):
        self.config = config
        self.session = session
        self.token = config.get("token")
        self.lock = asyncio.Lock()
        self.instances = {}

    async def call(self, method, body):
        headers = {"Authorization": "Bearer " + self.token} if self.token else {}
        url = self.config["url"] + "/API/" + method
        async with self.session.post(url, json=body, headers=headers, allow_redirects=False) as response:
            if response.status != 200:
                raise RuntimeError(f"AMP 接口返回 HTTP {response.status}")
            value = await response.json(content_type=None)
        if not isinstance(value, (list, dict, bool)):
            raise RuntimeError("AMP 接口返回了不支持的响应格式")
        if isinstance(value, dict) and ("Title" in value and "Message" in value):
            raise RuntimeError("AMP 接口拒绝请求，请核对版本、权限或会话")
        return value

    async def authenticate(self):
        if self.token:
            return
        value = await self.call("Core/Login", {
            "username": self.config["username"], "password": self.config["password"],
            "token": "", "rememberMe": False})
        if not isinstance(value, dict) or not value.get("success"):
            raise RuntimeError("AMP 登录失败，请核对管理账号和双重验证配置")
        self.token = value.get("sessionID")
        if not self.token:
            raise RuntimeError("AMP 未返回会话，请核对 API 版本")

    async def list_instances(self):
        async with self.lock:
            await self.authenticate()
            groups = await self.call("ADSModule/GetInstances", {})
            if not isinstance(groups, list):
                raise RuntimeError("AMP 实例响应格式不匹配，需按已安装版本调整适配")
            instances = {}
            for group in groups:
                if not isinstance(group, dict):
                    raise RuntimeError("AMP 实例分组格式不匹配")
                for row in group.get("AvailableInstances", []):
                    identity = row.get("InstanceID")
                    if identity:
                        instances[identity] = {
                            "id": identity, "name": row.get("FriendlyName") or row.get("InstanceName") or identity,
                            "instance_name": row.get("InstanceName"),
                            "running": bool(row.get("Running")), "module": row.get("Module", ""),
                            "endpoint": row.get("AMPURL", "")}
            self.instances = instances
            return list(instances.values())

    async def control(self, instance_id, action):
        if action not in ("start", "stop", "restart"):
            raise ValueError("实例操作无效")
        await self.list_instances()
        if instance_id not in self.instances:
            raise ValueError("AMP 实例不存在")
        name = self.instances[instance_id]["instance_name"]
        if not name:
            raise RuntimeError("AMP 未返回实例内部名称，请核对 API 版本")
        # Power the game application through the instance proxy. ADS start/stop methods
        # control the AMP management instance itself and have a different lifetime.
        prefix = "ADSModule/Servers/" + instance_id + "/API/Core/"
        if not self.instances[instance_id]["running"]:
            if action != "start":
                raise ValueError("AMP 管理实例尚未运行")
            result = await self.call("ADSModule/StartInstance", {"InstanceName": name})
            if result is False or isinstance(result, dict) and (
                    result.get("success") is False or result.get("Success") is False):
                raise RuntimeError("AMP 管理实例启动失败")
            return {"message": "AMP 管理实例正在启动，就绪后再次点击启动游戏"}
        methods = {"start": "Start", "stop": "Stop", "restart": "Restart"}
        result = await self.call(prefix + methods[action], {})
        if result is False or isinstance(result, dict) and (
                result.get("success") is False or result.get("Success") is False):
            raise RuntimeError("AMP 未接受实例操作")
        return {"message": "AMP 已接收操作，请刷新查看实际状态"}

    async def logs(self, instance_id=None):
        if instance_id is None:
            raise ValueError("请选择 AMP 实例")
        await self.list_instances()
        if instance_id not in self.instances:
            raise ValueError("AMP 实例不存在")
        await self.call("ADSModule/Servers/" + instance_id + "/API/Core/GetStatus", {})
        result = await self.call("ADSModule/Servers/" + instance_id + "/API/Core/GetUpdates", {})
        return result
