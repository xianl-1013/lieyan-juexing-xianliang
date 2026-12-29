"""Local web administration entry point. Read 开发笔记.md before running."""

import argparse
import asyncio
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

import aiohttp
from aiohttp import web

from admin_deployment import AMPDeployment, LocalDeployment, ROOT, TEMPLATES, validate_amp_url
from admin_store import AdminStore
from test_environment import DEVICE_NAME, test_device


STATIC = Path(__file__).resolve().parent / "admin_web"
COOKIE = "xianliang_admin"
LOGGER = logging.getLogger(__name__)
IDENTITY = web.RequestKey("admin_identity", dict)
BACKUP_ID = web.RequestKey("backup_id", str)
ORIGINAL_APK_SHA256 = "835ef67dc2f0a66f8c41e5cd561d6aa89541a3ebc00bd810647bcadb26f2aaec"


def resource_status(instances=()):
    native = ROOT / "MuMu-209018"
    required = {
        "完整热更新主脚本": native / "hotupdate-asset/assets/main/index.f2812.js",
        "完整原生缓存 ZIP": native / "gamecaches-209018.zip",
        "基础 APK 资源": ROOT / "原烈焰觉醒/assets/project.manifest",
        "区服资源清单": native / "remote/bundle.manifest",
    }
    original = ROOT / "贤良版-原客户端.apk"
    active = next((row for row in instances if row.get("mumu")), None)
    if active is None:
        active = next(iter(instances), {})
    version = active.get("resource_version", "未运行")
    native_active = version == "1.0.209018.1022"
    report_path = native / "offline-restored/summary.json"
    report = json.loads(report_path.read_text("utf8")) if report_path.is_file() else None
    return {
        "android": {"status": "recorded", "label": "原版客户端 " + version,
                    "protocol": "2.0.3.8" if native_active else "2.0.1.2",
                    "apk_present": original.is_file(),
                    "expected_sha256": ORIGINAL_APK_SHA256},
        "ios": {"status": "pending", "label": "尚未完成原版构建验证"},
        "web": {"status": "partial", "label": "本地网页可用，原版三端一致性待验收"},
        "resources": [{"name": name, "path": str(path), "present": path.is_file()} for name, path in required.items()],
        "native_update": "209018 完整资源服务运行中" if native_active else "完整资源模式尚未运行",
        "native_active": native_active,
        "audit": {key: report[key] for key in ("version", "android_astc_missing", "missing", "available")
                  if key in report} if report else None,
    }


def mumu_status():
    from shutil import which
    adb = which("adb")
    if adb is None:
        return {"connected": False, "message": "未找到 ADB", "routes": []}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        selected = test_device()
        device = selected["serial"]
        subprocess.run([adb, "connect", device], capture_output=True, timeout=5,
                       creationflags=flags, check=True)
        devices = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=5,
                                 creationflags=flags, check=True).stdout
        connected = any(line.split()[:2] == [device, "device"] for line in devices.splitlines())
        if not connected:
            return {"connected": False, "message": f"「{DEVICE_NAME}」未连接", "routes": []}
        routes = subprocess.run([adb, "-s", device, "reverse", "--list"],
                                capture_output=True, text=True, timeout=5, check=True,
                                creationflags=flags).stdout.splitlines()
        package = subprocess.run(
            [adb, "-s", device, "shell", "pm", "path", "local.xianliang.cocos"],
            capture_output=True, text=True, timeout=5, check=True, creationflags=flags).stdout
        match = re.search(r"^package:(/[^\r\n]+/base\.apk)\s*$", package, re.MULTILINE)
        digest = None
        if match:
            output = subprocess.run(
                [adb, "-s", device, "shell", "sha256sum", match[1]],
                capture_output=True, text=True, timeout=12, check=True, creationflags=flags).stdout
            candidate = output.split()[0] if output.split() else ""
            if re.fullmatch(r"[0-9a-f]{64}", candidate):
                digest = candidate
        return {"connected": True, "message": f"「{DEVICE_NAME}」已连接", "routes": routes,
                "device": selected,
                "apk_sha256": digest, "original_apk_verified": digest == ORIGINAL_APK_SHA256}
    except (subprocess.SubprocessError, OSError, RuntimeError, ValueError):
        return {"connected": False, "message": "ADB 检查失败，请核对模拟器状态", "routes": []}


def revision():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, timeout=4, check=True,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return "未识别"


def create_app(store, *, host="127.0.0.1", port=18394, amp_config=None):
    base = f"http://{host}:{port}"
    local = LocalDeployment(store.game_db)
    state = {"amp": None, "amp_error": None, "amp_checked": False}
    failed_logins = {}
    setup_key_path = store.path.parent / "setup-key.txt"
    if not store.initialized():
        if setup_key_path.exists():
            setup_key = setup_key_path.read_text("utf8").strip()
        else:
            setup_key = secrets.token_urlsafe(24)
            with setup_key_path.open("x", encoding="utf8") as stream:
                stream.write(setup_key + "\n")
        print(f"首次设置密钥保存在 {setup_key_path}", flush=True)
    else:
        setup_key = None

    @web.middleware
    async def protection(request, handler):
        if request.host != f"{host}:{port}":
            raise web.HTTPForbidden()
        if request.headers.get("Origin", base) != base:
            raise web.HTTPForbidden()
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            raise web.HTTPForbidden()
        public = {"/", "/admin.css", "/admin.js", "/api/session", "/api/setup", "/api/login"}
        if request.path not in public:
            identity = store.session(request.cookies.get(COOKIE, ""))
            if identity is None:
                return web.json_response({"error": "请先登录管理后台"}, status=401)
            request[IDENTITY] = identity
            if request.method != "GET" and not hmac.compare_digest(
                    request.headers.get("X-CSRF-Token", ""), identity["csrf"]):
                raise web.HTTPForbidden()
        try:
            response = await handler(request)
        except (json.JSONDecodeError, UnicodeDecodeError):
            response = web.json_response({"error": "请求需要有效的 JSON 对象"}, status=400)
        except (ValueError, sqlite3.IntegrityError) as error:
            response = web.json_response({"error": str(error)}, status=400)
        except (RuntimeError, aiohttp.ClientError, asyncio.TimeoutError, OSError) as error:
            LOGGER.warning("管理操作失败 %s %s", request.path, type(error).__name__)
            message = str(error) if isinstance(error, RuntimeError) else "连接或文件操作失败，请核对配置和服务状态"
            response = web.json_response({"error": message}, status=502)
        response.headers.update({
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; style-src 'self'; script-src 'self'; "
                                       "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
                                       "form-action 'self'; base-uri 'none'",
            "Referrer-Policy": "no-referrer"})
        return response

    async def static(request):
        names = {"/": "index.html", "/admin.css": "admin.css", "/admin.js": "admin.js"}
        return web.FileResponse(STATIC / names[request.path])

    async def session(request):
        identity = store.session(request.cookies.get(COOKIE, ""))
        return web.json_response({"initialized": store.initialized(), "admin": identity})

    async def body(request):
        value = await request.json()
        if not isinstance(value, dict):
            raise ValueError("请求内容无效")
        return value

    async def authenticate(request):
        # Bound expensive password verification and failed attempts on the local entry point.
        now = time.monotonic()
        attempts = [t for t in failed_logins.get(request.remote, []) if now - t < 60]
        if len(attempts) >= 8:
            return web.json_response({"error": "尝试次数较多，请一分钟后重试"}, status=429)
        failed_logins[request.remote] = [*attempts, now]
        data = await body(request)
        if request.path == "/api/setup":
            candidate = data.get("setup_key")
            if setup_key is None or not isinstance(candidate, str) or not secrets.compare_digest(candidate, setup_key):
                raise ValueError("首次设置密钥无效")
            await asyncio.to_thread(store.setup, data.get("name"), data.get("password"))
        elif not store.initialized():
            raise ValueError("请先建立管理员")
        token, identity = await asyncio.to_thread(store.login, data.get("name"), data.get("password"))
        failed_logins.pop(request.remote, None)
        response = web.json_response({"admin": identity})
        response.set_cookie(COOKIE, token, httponly=True, samesite="Strict", max_age=28800, path="/")
        return response

    async def logout(request):
        store.logout(request.cookies.get(COOKIE, ""))
        response = web.json_response({"ok": True})
        response.del_cookie(COOKIE, path="/")
        return response

    async def overview(request):
        instances, counts, mumu = await asyncio.gather(
            local.list_instances(), asyncio.to_thread(store.player_counts),
            asyncio.to_thread(mumu_status))
        routes = mumu["routes"]
        for row in instances:
            row["mumu"] = any(f"tcp:18401 tcp:{row['port']}" in route for route in routes)
            row.pop("command", None)
        databases = {row["database"] for row in instances}
        return web.json_response({
            "revision": revision(), "time": time.time(), "database": str(store.game_db),
            "database_size": store.game_db.stat().st_size if store.game_db.exists() else 0,
            "instances": instances, "instance_count": len(instances),
            "database_count": len(databases), "accounts": counts["accounts"],
            "roles": counts["roles"], "backups": len(store.backups()),
            "templates": [{"id": key, **{k: v for k, v in value.items() if k != "arguments"}}
                          for key, value in TEMPLATES.items()],
            "realm": {"name": "贤良测试服", "id": 1, "mode": "单测试环境", "scheduled_open": False,
                      "interval_hours": 2, "merge_available": False},
            "mumu": mumu, "versions": resource_status(instances),
            "providers": {
                "local": {"connected": True},
                "amp": {"configured": bool(amp_config), "connected": state["amp_checked"],
                        "url": amp_config.get("url") if amp_config else None,
                        "error": state["amp_error"], "sso": False},
                "pterodactyl": {"connected": False, "status": "已保留部署适配边界，尚未接入"}
            },
        })

    async def players(request):
        return web.json_response(await asyncio.to_thread(store.players, request.query.get("q", "")))

    async def history(request):
        return web.json_response({"operations": store.history()})

    async def backups(request):
        return web.json_response({"backups": store.backups()})

    async def operation(request, action, target, callback):
        data = await body(request)
        request_id = data.get("request_id")
        previous = store.begin(request_id, request[IDENTITY]["name"], action, target)
        if previous:
            result = {"status": previous["status"], **json.loads(previous["result"])}
            if previous["status"] in ("failed", "unknown"):
                return web.json_response({**result, "error": result.get("message", "请核对实际状态后重试")},
                                         status=409)
            return web.json_response(result, status=202 if previous["status"] == "running" else 200)
        try:
            result = await callback()
        except Exception as error:
            message = str(error) if isinstance(error, (RuntimeError, ValueError)) else "操作失败，请核对实际状态"
            store.finish(request_id, "failed", {"message": message})
            raise
        store.finish(request_id, "done", result)
        return web.json_response({"status": "done", **result})

    async def start(request):
        template = request.match_info["template"]
        return await operation(request, "local.start", template, lambda: local.start(template))

    async def stop(request):
        instance = request.match_info["instance"]
        return await operation(request, "local.stop", instance, lambda: local.control(instance, "stop"))

    async def backup(request):
        async def execute():
            return await asyncio.to_thread(store.backup, request[BACKUP_ID])
        # Parse once so the operation uses the same request ID for its backup file.
        data = await body(request)
        request[BACKUP_ID] = data.get("request_id")
        return await operation(request, "database.backup", "world", execute)

    async def logs(request):
        return web.json_response(await local.logs(request.query.get("name")))

    async def amp_instances(request):
        if state["amp"] is None:
            return web.json_response({"configured": False, "instances": []})
        try:
            rows = await state["amp"].list_instances()
            state["amp_checked"], state["amp_error"] = True, None
        except Exception:
            state["amp_checked"] = False
            state["amp_error"] = "AMP 连接失败，请核对地址、API 版本和认证配置"
            raise RuntimeError(state["amp_error"]) from None
        return web.json_response({"configured": True, "instances": rows})

    async def amp_action(request):
        if state["amp"] is None:
            raise ValueError("AMP 尚未配置")
        identity, action = request.match_info["instance"], request.match_info["action"]
        return await operation(request, "amp." + action, identity, lambda: state["amp"].control(identity, action))

    async def amp_logs(request):
        if state["amp"] is None:
            raise ValueError("AMP 尚未配置")
        result = await state["amp"].logs(request.match_info["instance"])
        return web.json_response({"result": result})

    async def notes(request):
        return web.json_response({"text": (ROOT / "开发笔记.md").read_text("utf8")})

    async def lifecycle(app):
        store.recover_operations()
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as client:
            if amp_config:
                state["amp"] = AMPDeployment(amp_config, client)
            yield
        # Game child processes intentionally have an independent lifetime.

    app = web.Application(middlewares=[protection], client_max_size=8192)
    app.cleanup_ctx.append(lifecycle)
    app.router.add_get("/", static)
    app.router.add_get("/admin.css", static)
    app.router.add_get("/admin.js", static)
    app.router.add_get("/api/session", session)
    app.router.add_post("/api/setup", authenticate)
    app.router.add_post("/api/login", authenticate)
    app.router.add_post("/api/logout", logout)
    app.router.add_get("/api/overview", overview)
    app.router.add_get("/api/players", players)
    app.router.add_get("/api/operations", history)
    app.router.add_get("/api/backups", backups)
    app.router.add_post("/api/backups", backup)
    app.router.add_get("/api/logs", logs)
    app.router.add_post("/api/local/templates/{template}/start", start)
    app.router.add_post("/api/local/instances/{instance}/stop", stop)
    app.router.add_get("/api/amp/instances", amp_instances)
    app.router.add_post("/api/amp/instances/{instance}/{action:start|stop|restart}", amp_action)
    app.router.add_get("/api/amp/instances/{instance}/logs", amp_logs)
    app.router.add_get("/api/notes", notes)
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="烈焰觉醒贤良版 Web 管理后台")
    parser.add_argument("--port", type=int, default=18394)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "local_server/data/admin")
    parser.add_argument("--db", type=Path, default=ROOT / "local_server/data/world.sqlite3")
    parser.add_argument("--amp-config", type=Path, help="AMP 服务端配置 JSON，保存在 local_server/data/admin 内")
    args = parser.parse_args()
    notes = (ROOT / "开发笔记.md").read_text("utf8")
    print(f"已读取开发笔记，共 {len(notes.splitlines())} 行。运行入口与遗留事项请核对该文件。", flush=True)
    configuration = None
    if args.amp_config:
        configuration = json.loads(args.amp_config.read_text("utf8"))
        configuration["url"] = validate_amp_url(configuration.get("url"))
        if not configuration.get("token") and not (configuration.get("username") and configuration.get("password")):
            parser.error("AMP 配置需要 token 或 username、password")
    logging.basicConfig(level=logging.INFO)
    store = AdminStore(args.data_dir / "admin.sqlite3", args.db)
    web.run_app(create_app(store, port=args.port, amp_config=configuration),
                host="127.0.0.1", port=args.port, access_log=None)
