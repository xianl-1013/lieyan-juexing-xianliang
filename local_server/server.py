"""Loopback-only development service for the recovered 209018 project."""

import argparse
import asyncio
import re
import secrets
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from protocol import Protocol
from resources import Resources
from world import SERVER_NAME, VERSION, World


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "MuMu-209018"
ACCOUNT = "local_test"
API = "/game.php/api"


def application(port, db):
    address = f"127.0.0.1:{port}"
    base = f"http://{address}"
    world = World(ROOT, db, address)
    protocol = Protocol(ROOT)
    modules = (HERE / "modules.js").read_text("utf8")
    resources = Resources(ROOT)
    sessions = {}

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
        if not re.fullmatch(r"(scene\.json|minimap\.webp|map/\d+_\d+\.webp|actors/[A-Za-z0-9_-]+\.png)", key):
            raise web.HTTPNotFound()
        path = HERE / "art" / key
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path)

    async def api(request):
        if request.path.endswith("/get_version"):
            data = dict(res_url=base + "/2006/android/", login_api="local", verify_app="0",
                        platform="local", get_server_status="0", code_version=VERSION)
        elif request.path.endswith("/login/local"):
            data = dict(user_id=ACCOUNT, client_ip="127.0.0.1")
        else:
            server = dict(unit_server=1, code=1, server_name=SERVER_NAME, status=2,
                          ip=address, open_time=world.opened)
            data = dict(server_info=server, maintain_desc="")
        return web.json_response(dict(code=1000, msg="ok", data=data))

    async def summary(request):
        state = await asyncio.to_thread(world.summary, ACCOUNT)
        return web.json_response(state, headers={"Cache-Control": "no-store"})

    async def socket(request):
        ws = web.WebSocketResponse(max_msg_size=65536, heartbeat=15)
        await ws.prepare(request)
        ticket = None
        ws_game_token = None
        async for message in ws:
            if message.type != WSMsgType.BINARY or len(message.data) < 5:
                await ws.close(code=1003)
                break
            def entered(player):
                nonlocal ticket
                sessions.pop(ticket, None)
                ticket = secrets.token_urlsafe(24)
                sessions[ticket] = (player, time.monotonic() + 86400)

            reply = await asyncio.to_thread(protocol.invoke, world, ACCOUNT, message.data, entered)
            if ticket and ws_game_token != ticket:
                await ws.send_json({"session": ticket})
                ws_game_token = ticket
            await ws.send_bytes(reply)
        sessions.pop(ticket, None)
        return ws

    async def play(request):
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        player, expires = sessions.get(token, (None, 0))
        if player is None or expires < time.monotonic():
            raise web.HTTPUnauthorized(text="请重新选择角色")
        op = request.match_info["op"]
        try:
            if op == "state" and request.method == "GET":
                value = await asyncio.to_thread(world.play_state, ACCOUNT, player)
            elif op == "move" and request.method == "POST":
                body = await request.json()
                if not isinstance(body, dict) or type(body.get("x")) is not int or type(body.get("y")) is not int:
                    raise ValueError("坐标无效")
                value = await asyncio.to_thread(world.move, ACCOUNT, player, body["x"], body["y"])
            elif op in ("talk", "claim") and request.method == "POST":
                value = await asyncio.to_thread(world.talk, ACCOUNT, player, op == "claim")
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
    app.add_routes([
        web.get("/", dashboard), web.get("/client.js", js), web.get("/modules.js", js), web.get("/scene.js", js),
        web.get("/art/{path:.*}", art), web.get("/play/{op}", play), web.post("/play/{op}", play),
        web.get(API + "/client/get_version", api), web.get(API + "/client/get_server", api),
        web.get(API + "/login/local", api), web.get("/state", summary),
        web.get("/rpc", socket), web.get("/{path:.*}", asset),
    ])
    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18390)
    parser.add_argument("--db", type=Path, default=HERE / "data/world.sqlite3")
    args = parser.parse_args()
    web.run_app(application(args.port, args.db), host="127.0.0.1", port=args.port, access_log=None)
