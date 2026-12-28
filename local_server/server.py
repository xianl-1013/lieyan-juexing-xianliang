"""Loopback-only development service for the recovered 209018 project."""

import argparse
import zlib
import hashlib
import sqlite3
import struct
from contextlib import closing
import asyncio
import re
import secrets
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from protocol import Protocol, original_request, invocation_reply, string
from resources import Resources
from world import SERVER_NAME, VERSION, World


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "MuMu-209018"
ACCOUNT = "local_test"
API = "/game.php/api"
ORIGINAL_VERSION = "2.0.1.2"


def application(port, db, *, cocos=False, cache_directory=None):
    address = f"127.0.0.1:{port}"
    base = f"http://{address}"
    world = World(ROOT, db, address)
    protocol = Protocol(ROOT)
    modules = (HERE / "modules.js").read_text("utf8")
    if cocos:
        original = Protocol(HERE.parent)
        if cache_directory is None and (ROOT / "gamecaches/cacheList.json").is_file():
            cache_directory = ROOT / "gamecaches"
        resources = Resources(HERE.parent / "原烈焰觉醒" / "assets", packaged=True,
                              cache_directory=cache_directory, startup_root=ROOT / "remote")
    else:
        resources = Resources(ROOT)
    sessions = {}
    accounts = {}
    native_sessions = {}
    gamebox_grants = {}
    game_identities = {}
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS accounts(name TEXT PRIMARY KEY, salt BLOB NOT NULL, verifier BLOB NOT NULL)")

    def check_password(name, password, register):
        if not re.fullmatch(r"[a-z0-9_]{3,24}", name) or name == ACCOUNT:
            raise ValueError("新版账号限 3 到 24 位字母、数字或下划线")
        if not 8 <= len(password) <= 128:
            raise ValueError("新版密码限 8 到 128 个字符")
        with closing(sqlite3.connect(db)) as conn, conn:
            row = conn.execute("SELECT salt,verifier FROM accounts WHERE name=?", (name,)).fetchone()
            salt = secrets.token_bytes(16) if register or not row else row[0]
            verifier = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
            if register:
                try:
                    conn.execute("INSERT INTO accounts VALUES(?,?,?)", (name, salt, verifier))
                except sqlite3.IntegrityError:
                    raise ValueError("账号已存在") from None
            elif not row or not secrets.compare_digest(verifier, row[1]):
                raise ValueError("账号或密码有误")

    def identity(request):
        token = request.cookies.get("local_profile")
        if not token:
            return ACCOUNT
        profile = accounts.get(token)
        if not profile or profile[1] <= time.monotonic():
            raise web.HTTPUnauthorized()
        return profile[0]

    async def authenticate(request):
        body = await request.json()
        if not isinstance(body, dict) or body.get("mode") not in ("login","guest","register"):
            raise web.HTTPBadRequest()
        name = ACCOUNT
        if body["mode"] != "guest":
            name, password = body.get("name"), body.get("password")
            if not isinstance(name, str) or not isinstance(password, str):
                raise web.HTTPBadRequest()
            name = name.strip().lower()
            try:
                await asyncio.to_thread(check_password, name, password, body["mode"] == "register")
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
        accounts.pop(request.cookies.get("local_profile"), None)
        response = web.json_response({"name": name}, headers={"Cache-Control":"no-store"})
        if name == ACCOUNT:
            response.del_cookie("local_profile", path="/")
        else:
            token = secrets.token_urlsafe(32)
            accounts[token] = (name, time.monotonic() + 86400)
            response.set_cookie("local_profile", token, httponly=True, samesite="Strict", max_age=86400, path="/")
        return response

    async def gamebox_login(request):
        body = await request.json()
        name = body.get("identifier") if isinstance(body, dict) else None
        password = body.get("password") if isinstance(body, dict) else None
        headers = {"Cache-Control": "no-store"}
        if not isinstance(name, str) or not isinstance(password, str):
            return web.json_response({"code": "INVALID_REQUEST"}, status=400, headers=headers)
        name = name.strip().lower()
        try:
            await asyncio.to_thread(check_password, name, password, False)
        except ValueError:
            return web.json_response({"code": "INVALID_CREDENTIALS"}, status=401, headers=headers)
        now = time.monotonic()
        for key in [k for k, (_, expiry) in gamebox_grants.items() if expiry <= now]:
            gamebox_grants.pop(key, None)
        grant = secrets.token_urlsafe(32)
        gamebox_grants[grant] = (name, now + 120)
        return web.json_response({"code": "OK", "data": {"authorizeCode": grant, "accountId": name}},
                                 headers=headers)

    async def native_game(request):
        op = request.match_info["op"]
        headers = {"Cache-Control": "no-store"}
        body = await request.json()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        try:
            if op == "login":
                name, password = body.get("name"), body.get("password")
                if not isinstance(name, str) or not isinstance(password, str):
                    raise ValueError("请输入账号和密码")
                account = name.strip().lower()
                await asyncio.to_thread(check_password, account, password, False)
                summary = await asyncio.to_thread(world.summary, account)
                ticket = secrets.token_urlsafe(32)
                now = time.monotonic()
                for expired in [key for key, value in native_sessions.items() if value[2] <= now]:
                    native_sessions.pop(expired, None)
                native_sessions[ticket] = (account, None, now + 3600)
                value = dict(session=ticket, roles=summary["roles"])
            else:
                token = request.headers.get("Authorization", "").removeprefix("Bearer ")
                account, player, expiry = native_sessions.get(token, (None, None, 0))
                if not account or expiry <= time.monotonic():
                    return web.json_response({"error":"请重新登录"}, status=401, headers=headers)
                if op == "enter":
                    selected, _, _ = await asyncio.to_thread(world.call, account, "ILogin.login",
                        [dict(username=account, codeVersion=VERSION, playerId=body.get("playerId"))])
                    player = selected["playerId"]
                    key = selected["sessionKey"]
                    await asyncio.to_thread(world.call, account, "ILoginGame.loginGame",
                        [player, account, selected["name"], key["id"], key["key"], VERSION, "127.0.0.1", "{}"])
                    value = await asyncio.to_thread(world.play_state, account, player)
                    native_sessions[token] = (account, player, expiry)
                elif op == "move" and player:
                    value = await asyncio.to_thread(world.move, account, player, body.get("x"), body.get("y"))
                elif op == "logout":
                    native_sessions.pop(token, None)
                    value = {}
                else:
                    raise ValueError("请先选择角色")
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400, headers=headers)
        return web.json_response(value, headers=headers)

    @web.middleware
    async def local_only(request, handler):
        if request.host != address or request.headers.get("Origin", base) != base:
            raise web.HTTPForbidden()
        response = await handler(request)
        if not response.prepared:
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                f"connect-src 'self' ws://{address}; frame-ancestors 'none'"
            )
        return response

    async def dashboard(request):
        return web.FileResponse(HERE / "index.html")

    async def js(request):
        code = modules if request.path == "/modules.js" else (HERE / request.path[1:]).read_text("utf8")
        return web.Response(text=code, content_type="text/javascript")

    async def art(request):
        key = request.match_info["path"]
        if not re.fullmatch(r"(scene\.json|minimap\.webp|map/\d+_\d+\.webp|actors/[A-Za-z0-9_-]+\.png|ui/[A-Za-z0-9_-]+\.(?:png|webp))", key):
            raise web.HTTPNotFound()
        path = HERE / "art" / key
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def api(request):
        code, message = 1000, "ok"
        if request.path.endswith("/get_version"):
            data = dict(res_url=base + "/2006/android/", login_api="local", verify_app="0",
                        platform="local", get_server_status="0", code_version=VERSION)
            if cocos:
                data.update(chat_key="", code_version=ORIGINAL_VERSION)
        elif request.path.endswith("/login/local"):
            if cocos:
                token = request.query.get("authorize_code")
                name, expires = gamebox_grants.get(token, (None, 0))
                if name and name == request.query.get("user_id") and expires > time.monotonic():
                    gamebox_grants.pop(token)
                    now = time.monotonic()
                    for old in [k for k, (_, end) in game_identities.items() if end <= now]:
                        game_identities.pop(old)
                    game_id = secrets.token_urlsafe(24)
                    game_identities[game_id + "_local"] = (name, now + 3600)
                    data = dict(user_id=game_id, client_ip="127.0.0.1")
                else:
                    code, message, data = 1001, "请重新登录", {}
            else:
                data = dict(user_id=identity(request), client_ip="127.0.0.1")
        else:
            server = dict(unit_server=1, code=1, server_name="贤良测试服" if cocos else SERVER_NAME, status=2,
                          ip=f"ws://{address}/game" if cocos else address, open_time=world.opened)
            data = dict(server_info=server, maintain_desc="")
        response = web.json_response(dict(code=code, msg=message, data=data), headers={"Cache-Control":"no-store"})
        if cocos:
            # The native PHP client inflates the entity itself, after HTTP decoding.
            return web.Response(body=zlib.compress(response.body), content_type="application/octet-stream",
                                headers={"Cache-Control":"no-store"})
        return response

    async def summary(request):
        state = await asyncio.to_thread(world.summary, identity(request))
        return web.json_response(state, headers={"Cache-Control": "no-store"})

    async def original_socket(request):
        ws = web.WebSocketResponse(max_msg_size=65536)
        await ws.prepare(request)
        identity_key = None
        entered_player = None
        async for event in ws:
            if event.type != WSMsgType.BINARY:
                await ws.close(code=1003)
                break
            try:
                request_id, method, body = original_request(event.data)
            except ValueError:
                await ws.close(code=1002)
                break
            scene = None
            try:
                if method in ("IMap.move", "IMap.stopMove"):
                    inputs, outputs = ["Message_Public_SPoint"], []
                elif method in original.signatures:
                    inputs, outputs = original.signatures[method]
                else:
                    raise ValueError("当前服务尚未实现此游戏接口")
                args = [original.read_field(body, kind) for kind in inputs]
                if body.read(1):
                    raise ValueError("游戏请求存在多余字段")
                presented = identity_key
                if method == "ILogin.login":
                    presented = args[0]["username"]
                elif method == "ILoginGame.loginGame":
                    presented = args[1]
                account, expires = game_identities.get(presented, (None, 0))
                if not account or expires <= time.monotonic() or (identity_key and identity_key != presented):
                    raise ValueError("请重新登录账号")
                if method == "ILogin.login":
                    if args[0]["codeVersion"] != ORIGINAL_VERSION:
                        raise ValueError("登录协议版本不匹配")
                    args[0].update(username=account, codeVersion=VERSION)
                elif method == "ILoginGame.loginGame":
                    if args[5] != ORIGINAL_VERSION:
                        raise ValueError("进服协议版本不匹配")
                    args[1], args[5] = account, VERSION
                if method == "ILogin.enterCreateRoleScene":
                    result = []
                elif method in ("IMap.move", "IMap.stopMove"):
                    if entered_player is None:
                        raise ValueError("请先选择角色进图")
                    point = args[0]
                    await asyncio.to_thread(world.move, account, entered_player, point["x"], point["y"])
                    result = []
                else:
                    result = await asyncio.to_thread(world.call, account, method, args)
                if method in ("ILogin.login", "ILogin.createFirstRole"):
                    result[0].update(clientVersion=ORIGINAL_VERSION, urls=[dict(type=0, url=address + "/game")])
                elif method == "ILoginGame.loginGame":
                    result[0]["player"].update(username=presented, serverName="贤良测试服")
                identity_key = presented
                payload = b"".join(original.write_field(kind, value)
                                   for kind, value in zip(outputs, result, strict=True))
                reply = invocation_reply(request_id, 0, payload)
                if method == "ILoginGame.loginGame":
                    entered_player = result[0]["player"]["playerId"]
                    play_state = await asyncio.to_thread(world.play_state, account, entered_player)
                    scene = original.scene_messages(result[0], world.default_models, play_state["task"])
            except ValueError as exc:
                reply = invocation_reply(request_id, 2, string(str(exc)) + struct.pack("<i", 1))
            await ws.send_bytes(reply)
            if scene is not None:
                for frame in scene:
                    await ws.send_bytes(frame)
        return ws

    async def socket(request):
        account = identity(request)
        ws = web.WebSocketResponse(max_msg_size=65536, heartbeat=15)
        await ws.prepare(request)
        ticket = None
        ws_game_token = None
        async for message in ws:
            if request.cookies.get("local_profile") and request.cookies["local_profile"] not in accounts:
                await ws.close(code=1008)
                break
            if message.type != WSMsgType.BINARY or len(message.data) < 5:
                await ws.close(code=1003)
                break
            def entered(player):
                nonlocal ticket
                sessions.pop(ticket, None)
                ticket = secrets.token_urlsafe(24)
                sessions[ticket] = (player, account, time.monotonic() + 86400)

            reply = await asyncio.to_thread(protocol.invoke, world, account, message.data, entered)
            if ticket and ws_game_token != ticket:
                await ws.send_json({"session": ticket})
                ws_game_token = ticket
            await ws.send_bytes(reply)
        sessions.pop(ticket, None)
        return ws

    async def play(request):
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        player, account, expires = sessions.get(token, (None, None, 0))
        if player is None or account != identity(request) or expires < time.monotonic():
            raise web.HTTPUnauthorized(text="请重新选择角色")
        op = request.match_info["op"]
        try:
            if op == "state" and request.method == "GET":
                value = await asyncio.to_thread(world.play_state, account, player)
            elif op == "move" and request.method == "POST":
                body = await request.json()
                if not isinstance(body, dict) or type(body.get("x")) is not int or type(body.get("y")) is not int:
                    raise ValueError("坐标无效")
                value = await asyncio.to_thread(world.move, account, player, body["x"], body["y"])
            elif op == "talk" and request.method == "POST":
                value = await asyncio.to_thread(world.talk, account, player)
            elif op == "claim" and request.method == "POST":
                body = await request.json() if request.can_read_body else {}
                if not isinstance(body, dict):
                    raise ValueError("任务参数无效")
                value = await asyncio.to_thread(world.talk, account, player, True, body.get("taskId", 1000))
            elif op == "use-item" and request.method == "POST":
                body = await request.json()
                if not isinstance(body, dict):
                    raise ValueError("物品参数无效")
                value = await asyncio.to_thread(world.use_item, account, player,
                                                body.get("item"), body.get("expectedAmount"))
            else:
                raise web.HTTPNotFound()
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response(value, headers={"Cache-Control": "no-store"})

    async def asset(request):
        try:
            body, mime = await asyncio.to_thread(resources.get, request.path, base)
        except FileNotFoundError:
            raise web.HTTPNotFound() from None
        return web.Response(body=body, content_type=mime)

    async def cleanup(app):
        resources.close()

    app = web.Application(middlewares=[local_only])
    if cocos:
        app.router.add_get("/game", original_socket)
        app.router.add_post("/api/v1/gamebox/app-login", gamebox_login)
        app.router.add_post("/native/{op:login|enter|move|logout}", native_game)
    app.add_routes([
        web.get("/", dashboard), web.get("/client.js", js), web.get("/modules.js", js), web.get("/scene.js", js),
        web.get("/art/{path:.*}", art), web.get("/play/{op}", play), web.post("/play/{op}", play),
        web.get(API + "/client/get_version", api), web.get(API + "/client/get_server", api),
        web.get(API + "/login/local", api), web.get("/state", summary),
        web.post("/account", authenticate), web.get("/rpc", socket), web.get("/{path:.*}", asset),
    ])
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18390)
    parser.add_argument("--cocos", action="store_true", help="使用 Cocos 原生客户端的压缩 API 响应")
    parser.add_argument("--cocos-cache", type=Path, help="基础版导出的 gamecaches 目录，内含 cacheList.json")
    parser.add_argument("--client-port", type=int, help="模拟器 adb reverse 使用的客户端端口")
    parser.add_argument("--db", type=Path, default=HERE / "data/world.sqlite3")
    args = parser.parse_args()
    if args.cocos_cache and not args.cocos:
        parser.error("--cocos-cache requires --cocos")
    web.run_app(application(args.client_port or args.port, args.db, cocos=args.cocos,
                            cache_directory=args.cocos_cache),
                host="127.0.0.1", port=args.port, access_log=None)
