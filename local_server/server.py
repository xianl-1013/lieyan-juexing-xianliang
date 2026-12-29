"""Loopback-only development service for the recovered 209018 project."""

import argparse
import zlib
import hashlib
import logging
import sqlite3
import struct
from contextlib import closing, suppress
import asyncio
import re
import secrets
import time
from pathlib import Path

from aiohttp import WSMsgType, web

import storage
import chat
import npc
import onboarding
from service_lock import database_service_lock
from native_sources import extra_cache_sources
from protocol import GAME_METHODS, Protocol, original_request, invocation_reply, string
from resources import Resources
from world import RANDOM_STONE, RETURN_STONE, SERVER_NAME, VERSION, World


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "MuMu-209018"
ACCOUNT = "local_test"
PUBLIC_TEST_ACCOUNT = "xianl_520"
API = "/game.php/api"
ORIGINAL_VERSION = "2.0.1.2"


def original_action(world, protocol, account, player, method, args, previous):
    """Apply a scene RPC and emit changes since this connection's last snapshot."""
    state = world.play_state(account, player)
    item_used = None
    if method == "IPlayer.getNewPlayerGift":
        if protocol.preferences_type != 20415:
            raise ValueError("此礼包仅支持 209018 客户端")
        state = onboarding.claim(world, account, player, args[0])
    elif method == "IPet.getFirstPetEgg":
        state = onboarding.claim_first_egg(world, account, player)
    elif method == "ITask.talkToNpc":
        if args[0] != world.npc["id"] or state["task"]["done"]:
            raise ValueError("当前没有可提交的迎新任务")
        state = world.talk(account, player)
    elif method == "ITask.finish":
        if args[0] not in state["completedTasks"]:
            if args[0] != state["task"]["id"]:
                raise ValueError("请先完成当前任务")
            state = world.talk(account, player, True, args[0])
    elif method == "ITask.get":
        if state["task"]["done"] or args[0] != state["task"]["id"]:
            raise ValueError("当前无法接取该任务")
    elif method in ("IBag.getBag", "IBag.tidy"):
        if args[0] not in (0, 1, 2):
            raise ValueError("此物品栏尚未开放")
        # The client retains each initialized bag. Sending it twice adds duplicate stacks.
        # The deltas below also catch up changes made through the local HTTP client.
    elif method == "IBag.moveItems":
        state = storage.move_items(world, account, player, *args)
    elif method == "IMap.pass":
        state = world.pass_stone(account, player, *args)
        item_used = RETURN_STONE if args[0] == 5 else RANDOM_STONE
    elif method in ("IBag.use", "IBag.use2", "IFight.enableSkill"):
        if method == "IFight.enableSkill":
            item = next((row for row in state["bag"] if world.skill_books.get(row["id"], (0,))[0] == args[0]), None)
        else:
            if args[1] != 1:
                raise ValueError("每次使用一件物品")
            item = next((row for row in state["bag"] if str(row["id"]) == args[0]), None)
        if item is None:
            raise ValueError("背包中没有该物品")
        item_used = item["id"]
        state = world.use_item(account, player, item_used, item["amount"])
    elif method in ("IPlayer.systemSet", "IPlayer.resetSystemSet"):
        state = world.update_settings(account, player, args[0] if args else None)
    elif method in ("IFight.setSkillPos", "IFight.resetSkillPos"):
        state = world.set_skill_slots(account, player, args[0] if args else None)
    else:
        raise ValueError("当前服务尚未实现此游戏接口")

    inventory = protocol.inventory_messages(previous, state)
    if protocol.preferences_type == 20415:
        frames = list(onboarding.messages(protocol, previous, state, inventory_frames=inventory))
    else:
        frames = list(inventory)
    frames.extend(protocol.task_messages(previous, state))
    learned = {skill["id"] for skill in previous["skills"]}
    for skill in state["skills"]:
        if skill["id"] not in learned:
            frames.append(protocol.push(20055, 20202, "Message_Public_SRoleSkill",
                                        protocol.skill_payload(skill, world.skill_info)))
    if item_used in (RETURN_STONE, RANDOM_STONE):
        update = dict(updateCode=120 if item_used == RETURN_STONE else 119, mapCode=state["mapId"],
                      point=dict(x=state["x"], y=state["y"], rotation=0))
        frames.append(protocol.push(12005, 21031, "Message_Public_SMapUpdate", update))
    if method in ("IPlayer.systemSet", "IPlayer.resetSystemSet") or state["settings"] != previous["settings"]:
        frames.append(protocol.push(20514, 20402, "Message_Public_SDictIntInt", {"ii": state["settings"]}))
    return state, frames


def friend_list(world, protocol, account, player, category, online):
    if category not in (*range(1, 10), 100):
        raise ValueError("未知的关系列表")
    with closing(world._connect()) as conn:
        conn.execute("BEGIN")
        world._entered_role(conn, account, player)
        rows = conn.execute("""SELECT r.* FROM role_relations l JOIN roles r ON l.target=r.id
                               WHERE l.player=? AND l.category=? ORDER BY r.id""", (player, category))
        result = []
        for role in rows:
            entry = protocol.empty_field("Message_Public_SFriendInfo")
            mini = entry["miniPlayer"]
            mini.update(entityId=dict(type=1, typeEx=0, typeEx2=0, id=role["id"]),
                        roleUid=str(role["id"]), name=role["name"], sex=role["sex"], career=role["career"],
                        level=role["level"], careerLevel=role["career_level"], exp=role["experience"],
                        onlineStatus=int(role["id"] in online))
            result.append(entry)
        return result


class SceneProgress:
    """Serialize settlement and fan out each committed experience event to this character's sockets."""

    def __init__(self, world, protocol):
        self.world = world
        self.protocol = protocol
        self.peers = {}
        self.lock = asyncio.Lock()

    async def advance(self, account, player):
        async with self.lock:
            play, events = await asyncio.to_thread(self.world.progress, account, player)
            for ws, (character, expiry, before) in list(self.peers.items()):
                if ws.closed or expiry <= time.monotonic():
                    self.peers.pop(ws, None)
                elif character == (account, player):
                    try:
                        async with asyncio.timeout(3):
                            for packet in self.protocol.progress_messages(before, play, events):
                                await ws.send_bytes(packet)
                    except (ConnectionError, RuntimeError, TimeoutError):
                        self.peers.pop(ws, None)
                        with suppress(ConnectionError, RuntimeError):
                            await ws.close(code=1011)
                    else:
                        self.peers[ws] = (character, expiry, play)
            return play

    async def tick(self):
        while True:
            await asyncio.sleep(1)
            characters = set()
            for ws, (character, expiry, _) in list(self.peers.items()):
                if ws.closed or expiry <= time.monotonic():
                    self.peers.pop(ws, None)
                else:
                    characters.add(character)
            for account, player in characters:
                try:
                    await self.advance(account, player)
                except Exception:
                    # An invalid character or a temporary database error must not halt the other sessions.
                    logging.getLogger(__name__).exception("在线角色结算失败")

    async def lifecycle(self, app):
        worker = asyncio.create_task(self.tick())
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


def application(port, db, *, cocos=False, cache_directory=None, movement_profile="observed",
                native_assets=None, extra_caches=()):
    address = f"127.0.0.1:{port}"
    base = f"http://{address}"
    world = World(ROOT, db, address, movement_profile=movement_profile)
    protocol = Protocol(ROOT)
    modules = (HERE / "modules.js").read_text("utf8")
    game_version = VERSION if native_assets is not None else ORIGINAL_VERSION
    if native_assets is not None:
        if not cocos:
            raise ValueError("完整热更新资源需要 Cocos 模式")
        resources = Resources(Path(native_assets), native_209018=True,
                              builtin_root=HERE.parent / "原烈焰觉醒" / "assets",
                              extra_caches=extra_cache_sources(native_assets, HERE.parent, extra_caches))
        if "assets/main/index.f2812.js" not in resources.project["assets"]:
            resources.close()
            raise ValueError("请指定含 209018 完整主脚本和清单的 MuMu-209018 目录")
        original = Protocol(ROOT, gameplay=True)
    elif cocos:
        original = Protocol(HERE.parent, gameplay=True)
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
    chat_peers = {}
    chat_lock = asyncio.Lock()
    progress = SceneProgress(world, original if cocos else None)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS accounts(name TEXT PRIMARY KEY, salt BLOB NOT NULL, verifier BLOB NOT NULL)")
        conn.execute("""CREATE TABLE IF NOT EXISTS role_relations(
                        player INTEGER NOT NULL REFERENCES roles(id), category INTEGER NOT NULL,
                        target INTEGER NOT NULL REFERENCES roles(id), PRIMARY KEY(player,category,target))""")

    def check_password(name, password, register):
        if not re.fullmatch(r"[a-z0-9_]{3,24}", name) or name == ACCOUNT:
            raise ValueError("新版账号限 3 到 24 位字母、数字或下划线")
        minimum = 6 if name == PUBLIC_TEST_ACCOUNT else 8
        if not minimum <= len(password) <= 128:
            raise ValueError(f"新版密码限 {minimum} 到 128 个字符")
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

    def play_action(op, body, account, player):
        if op == "claim-gift":
            return onboarding.claim(world, account, player, body.get("gift"))
        if op == "first-egg":
            return onboarding.claim_first_egg(world, account, player)
        if op == "move":
            return world.move(account, player, body.get("x"), body.get("y"), body.get("preview", False))
        if op == "approach-npc":
            destination = npc.lookup(world, body.get("npcId"))
            if not destination["reachable"]:
                raise ValueError("当前地图通行数据中没有可抵达的对话位置")
            return world.move(account, player, destination["x"], destination["y"],
                              body.get("preview", False), within=npc.TALK_RADIUS)
        if op == "visit-npc":
            return npc.visit(world, account, player, body.get("npcId"))
        if op == "heal":
            return npc.heal(world, account, player, body.get("mode"))
        if op == "talk":
            return world.talk(account, player)
        if op == "claim":
            return world.talk(account, player, True, body.get("taskId", 1000))
        if op == "transfer":
            return storage.transfer(world, account, player, body.get("from"), body.get("to"),
                                    body.get("item"), body.get("amount"), body.get("expectedAmount"))
        if op == "settings":
            values = body.get("settings")
            if (not isinstance(values, dict) or set(values) != {"602"}
                    or type(values["602"]) is not int or values["602"] not in (0, 1)):
                raise ValueError("点地移动设置无效")
            return world.update_settings(account, player, {602: values["602"]})
        if op == "skill-slots":
            if body == {"reset": True} and body["reset"] is True:
                return world.set_skill_slots(account, player, None)
            slots = body.get("slots")
            if not isinstance(slots, dict) or any(key not in "1234567" or len(key) != 1 for key in slots):
                raise ValueError("技能栏参数无效")
            return world.set_skill_slots(account, player, {int(key): code for key, code in slots.items()})
        if op == "use-item":
            return world.use_item(account, player, body.get("item"), body.get("expectedAmount"))
        raise web.HTTPNotFound()

    async def dispatch_play(op, body, account, player):
        if op == "state":
            return await progress.advance(account, player)
        if op != "chat":
            return await asyncio.to_thread(play_action, op, body, account, player)
        async with chat_lock:
            rows = await asyncio.to_thread(chat.messages, world, account, player, body)
            if body and chat_peers:
                message = rows[-1]
                command = 20502 if message["channel"] == chat.WORLD else 20521
                frame = original.push(command, 12007, "Message_Game_SChatMsg", chat.cocos_message(original, message))
                for peer, (map_id, expiry) in list(chat_peers.items()):
                    if peer.closed or expiry <= time.monotonic():
                        chat_peers.pop(peer, None)
                    elif message["channel"] == chat.WORLD or message["mapId"] == map_id:
                        try:
                            await peer.send_bytes(frame)
                        except (ConnectionError, RuntimeError):
                            chat_peers.pop(peer, None)
            return {"messages": rows}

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
                elif op == "logout":
                    native_sessions.pop(token, None)
                    value = {}
                elif player:
                    value = await dispatch_play(op, body, account, player)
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
                data.update(chat_key="", code_version=game_version)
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
        try:
            return await serve_original(ws)
        finally:
            progress.peers.pop(ws, None)
            chat_peers.pop(ws, None)

    async def serve_original(ws):
        identity_key = None
        entered_player = None
        previous = None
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
            join_chat = False
            try:
                if method in original.signatures:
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
                    if args[0]["codeVersion"] != game_version:
                        raise ValueError("登录协议版本不匹配")
                    args[0].update(username=account, codeVersion=VERSION)
                elif method == "ILoginGame.loginGame":
                    if args[5] != game_version:
                        raise ValueError("进服协议版本不匹配")
                    args[1], args[5] = account, VERSION
                if method == "ILogin.enterCreateRoleScene":
                    result = []
                elif method == "IFight.checkSystemTime":
                    result = [int(time.time())]
                elif method in GAME_METHODS:
                    if entered_player is None:
                        raise ValueError("请先选择角色进图")
                    result = []
                    if method == "IPlayer.chat":
                        message = args[0]
                        if message["voice"] or message["items"]:
                            raise ValueError("本地频道支持文字消息")
                        await dispatch_play("chat", {"channel": message["chatType"], "text": message["content"]},
                                            account, entered_player)
                    elif method == "IFriend.getList":
                        live = {who[1] for peer, (who, expiry, _) in progress.peers.items()
                                if not peer.closed and expiry > time.monotonic()}
                        result = [await asyncio.to_thread(friend_list, world, original, account, entered_player,
                                                          args[1], live)]
                    elif method == "IGuaji.setAutoCruiseStatus":
                        if args[0] != 0:
                            raise ValueError("当前服务尚未开放自动巡航")
                        await asyncio.to_thread(world.client_preferences, account, entered_player,
                                                {"autoCruiseStatus": "0"})
                    elif method.startswith("IOperation."):
                        changes = None
                        if method == "IOperation.saveClientDataMap":
                            changes = args[0]
                        elif method == "IOperation.saveClientData":
                            changes = {args[0]: args[1]}
                        elif method == "IOperation.deleteClientData":
                            changes = {args[0]: None}
                        preferences = await asyncio.to_thread(world.client_preferences, account, entered_player, changes)
                        if method == "IOperation.getClientData":
                            result = [preferences.get(args[0], "")]
                    elif method == "IFight.operLifeNpc":
                        visit = await asyncio.to_thread(npc.heal, world, account, entered_player, args[0])
                        healer = visit["healer"]
                        result = [healer["canFreeTime"], healer["canClearCdCount"]]
                        if args[0] in (1, 2):
                            scene = [original.push(10012, 10011, "Message_BroadCast_SLifeUpdateBroadcast",
                                                   dict(entityId=f"1_0_0_{entered_player}", currentLife=healer["life"]))]
                            if args[0] == 2:
                                change = dict(unit=1, amount=healer["eMoney"], change=-healer["clearCost"])
                                scene.append(original.push(12003, 20105, "Message_Public_SClientMoneyChange",
                                                           dict(code=0, codeJson="{}", moneyChanges=[change])))
                    elif method in ("IMap.move", "IMap.stopMove"):
                        point = args[0]
                        await asyncio.to_thread(world.move, account, entered_player, point["x"], point["y"])
                    else:
                        current, scene = await asyncio.to_thread(original_action, world, original, account,
                                                                 entered_player, method, args, previous)
                        previous = current
                        if method == "IFight.resetSkillPos":
                            result = [current["skillSlots"]]
                else:
                    result = await asyncio.to_thread(world.call, account, method, args)
                if method in ("ILogin.login", "ILogin.createFirstRole"):
                    result[0].update(clientVersion=game_version, urls=[dict(type=0, url=address + "/game")])
                elif method == "ILoginGame.loginGame":
                    result[0]["player"].update(username=presented, serverName="贤良测试服")
                identity_key = presented
                payload = b"".join(original.write_field(kind, value)
                                   for kind, value in zip(outputs, result, strict=True))
                reply = invocation_reply(request_id, 0, payload)
                if method == "ILoginGame.loginGame":
                    entered_player = result[0]["player"]["playerId"]
                    join_chat = True
            except ValueError as exc:
                reply = invocation_reply(request_id, 2, string(str(exc)) + struct.pack("<i", 1))
            await ws.send_bytes(reply)
            if scene is not None:
                for frame in scene:
                    await ws.send_bytes(frame)
            if join_chat:
                async with progress.lock:
                    previous = await asyncio.to_thread(world.play_state, account, entered_player)
                    preferences = await asyncio.to_thread(world.client_preferences, account, entered_player)
                    for packet in original.scene_messages(result[0], world.default_models, previous, world.skill_info, preferences):
                        await ws.send_bytes(packet)
                    progress.peers[ws] = ((account, entered_player), expires, previous)
                async with chat_lock:
                    rows = await asyncio.to_thread(chat.messages, world, account, entered_player, {})
                    history = [chat.cocos_message(original, row) for row in rows]
                    await ws.send_bytes(original.push(20524, 12010, "Message_Game_SSeqChatMsg", {"msgList": history}))
                    chat_peers[ws] = (previous["mapId"], expires)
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
            if (op == "state") != (request.method == "GET"):
                raise web.HTTPNotFound()
            body = await request.json() if request.can_read_body else {}
            if not isinstance(body, dict):
                raise ValueError("参数无效")
            value = await dispatch_play(op, body, account, player)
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
        app.cleanup_ctx.append(progress.lifecycle)
        app.router.add_get("/game", original_socket)
        app.router.add_post("/api/v1/gamebox/app-login", gamebox_login)
        app.router.add_post("/native/{op:login|enter|state|move|approach-npc|visit-npc|heal|talk|claim|claim-gift|first-egg|use-item|transfer|settings|skill-slots|chat|logout}", native_game)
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
    parser.add_argument("--cocos-cache", type=Path, help="基础版导出的 gamecaches 目录或包含 cacheList.json 的缓存 ZIP")
    parser.add_argument("--native-assets", type=Path,
                        help="209018 原生客户端的完整 MuMu-209018 目录（含热更新与远程资源）")
    parser.add_argument("--extra-cache", type=Path, action="append", default=[],
                        help="补充的本地 gamecaches 目录或 ZIP，可重复指定")
    parser.add_argument("--client-port", type=int, help="模拟器 adb reverse 使用的客户端端口")
    parser.add_argument("--movement-profile", choices=("observed", "base"), default="observed",
                        help="observed 匹配录像约 195 毫秒/格；base 使用配置表中的角色初始速度")
    parser.add_argument("--db", type=Path, default=HERE / "data/world.sqlite3")
    args = parser.parse_args()
    if args.cocos_cache and not args.cocos:
        parser.error("--cocos-cache requires --cocos")
    if args.native_assets and (not args.cocos or args.cocos_cache):
        parser.error("--native-assets requires --cocos and is independent of --cocos-cache")
    if args.extra_cache and not args.native_assets:
        parser.error("--extra-cache requires --native-assets")
    notes = (HERE.parent / "开发笔记.md").read_text("utf8")
    print(f"已读取开发笔记，共 {len(notes.splitlines())} 行", flush=True)
    try:
        with database_service_lock(args.db):
            web.run_app(application(args.client_port or args.port, args.db, cocos=args.cocos,
                                    cache_directory=args.cocos_cache, movement_profile=args.movement_profile,
                                    native_assets=args.native_assets, extra_caches=args.extra_cache),
                        host="127.0.0.1", port=args.port, access_log=None)
    except RuntimeError as error:
        parser.exit(1, str(error) + "\n")
