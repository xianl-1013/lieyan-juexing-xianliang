"""Original Cocos scene messages against an isolated SQLite character."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import chat
from protocol import Protocol, Reader
from server import original_action
from world import RANDOM_STONE, RETURN_STONE, VERSION, World


def push_body(data):
    packet = Reader(data)
    assert packet.number("<B") == 0
    assert packet.number("<i") == len(data) - 5
    length = packet.size()
    assert length == len(data) - packet.tell()
    assert packet.number("<B") == 4
    command = packet.size()
    assert packet.take(2) == bytes(2)
    return command, packet.size(), packet


class SceneRpcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.world = World(root / "MuMu-209018", Path(cls.temp.name) / "world.db", "127.0.0.1")
        cls.protocol = Protocol(root, gameplay=True)

    def setUp(self):
        with closing(self.world._connect()) as db, db:
            self.player = db.execute("INSERT INTO roles(account,name,career,sex,created,entered) VALUES(?,?,1,1,1,1)",
                                     ("owner", self._testMethodName)).lastrowid
        self.state = self.world.play_state("owner", self.player)

    def action(self, method, *args):
        self.state, frames = original_action(self.world, self.protocol, "owner", self.player, method, args, self.state)
        return [push_body(frame) for frame in frames]

    def test_first_login_marker_reaches_new_role_once_on_the_native_wire(self):
        protocol = Protocol(Path(__file__).resolve().parents[1] / "MuMu-209018", gameplay=True)
        selected, = self.world.call("owner", "ILogin.createFirstRole",
                                    [dict(name="WelcomeMage", career=2, sex=1)])
        player = selected["playerId"]
        for first_login in (True, False):
            ticket = selected["sessionKey"]
            result, = self.world.call("owner", "ILoginGame.loginGame", [
                player, "owner", selected["name"], ticket["id"], ticket["key"], VERSION, "127.0.0.1", "{}"])
            kind = "Message_Game_SLoginGameReturn"
            stream = Reader(protocol.write_field(kind, result))
            login = protocol.read_field(stream, kind)
            self.assertEqual(stream.read(), b"")
            extensions = {row["type"]: row for row in login["playerExtendInfos"]}
            for kind_id, timestamp in ((1, self.world.opened), (2, login["player"]["createDt"])):
                expected = datetime.fromtimestamp(timestamp, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S.000")
                self.assertEqual(extensions[kind_id], dict(type=kind_id, valueInt=timestamp, valueStr=expected))
            if first_login:
                self.assertEqual(extensions[7], dict(type=7, valueInt=1, valueStr=extensions[1]["valueStr"]))
                selected, _, _ = self.world.call("owner", "ILogin.login",
                    [dict(username="owner", playerId=player, codeVersion=VERSION)])
            else:
                self.assertNotIn(7, extensions)
        self.assertIsNone(self.world.play_state("owner", player)["onboarding"]["firstEgg"])

    def test_movement_profiles_reach_login_and_scene_clients(self):
        base = World(Path(__file__).resolve().parents[1] / "MuMu-209018", self.world.db_path,
                     "127.0.0.1", movement_profile="base")
        for world, expected in ((self.world, 1200), (base, 350)):
            with self.subTest(speed=expected):
                role, _, _ = world.call("owner", "ILogin.login", [dict(username="owner", playerId=self.player,
                                                                         codeVersion=VERSION)])
                ticket = role["sessionKey"]
                login, = world.call("owner", "ILoginGame.loginGame",
                                    [self.player, "owner", role["name"], ticket["id"], ticket["key"],
                                     VERSION, "127.0.0.1", "{}"])
                state = world.play_state("owner", self.player)
                self.assertEqual((login["player"]["speed"], state["speed"]), (expected, expected))
                frames = self.protocol.scene_messages(login, world.default_models, state, world.skill_info, {})
                appearance, = [reader for cmd, _, reader in map(push_body, frames) if cmd == 12010]
                attrs = self.protocol.read_field(appearance, "Message_Public_SSeqAttributeUpdate")["updates"]
                self.assertEqual([attr["value"] for attr in attrs if attr["attribute"] == 22], [expected])
                opened, = [reader for cmd, _, reader in map(push_body, frames) if cmd == 12130]
                systems = self.protocol.read_field(opened, "Message_Public_SAttribute")["valueStr"]
                self.assertEqual(set(systems.split(",")), {"1", "4", "9", "250"})

    def test_old_role_progress_reaches_login_scene_chat_and_http_state(self):
        root = Path(__file__).resolve().parents[1] / "MuMu-209018"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("""CREATE TABLE roles(id INTEGER PRIMARY KEY,account TEXT NOT NULL,
                             name TEXT NOT NULL UNIQUE COLLATE NOCASE,career INTEGER NOT NULL,
                             sex INTEGER NOT NULL,created INTEGER NOT NULL,entered INTEGER NOT NULL DEFAULT 0)""")
                db.execute("INSERT INTO roles VALUES(1,'tester','老角色',2,1,100,101)")
            old = World(root, path, "127.0.0.1")
            self.assertEqual((old.summary("tester")["roles"][0]["level"],
                              old.play_state("tester", 1)["careerLevel"]), (1, 0))
            chat.messages(old, "tester", 1, {"channel": chat.WORLD, "text": "原有消息"})
            with closing(old._connect()) as db, db:
                db.execute("UPDATE roles SET level=30000,career_level=150 WHERE id=1")
            world = World(root, path, "127.0.0.1")
            world.call("tester", "ILogin.createFirstRole", [dict(name="新角色", career=1, sex=2)])
            selected, roles, _ = world.call("tester", "ILogin.login", [
                dict(username="tester", playerId=1, codeVersion=VERSION)])
            protocol = Protocol(root, gameplay=True)
            data = protocol.write_field("Message_Login_SeqMyRole", roles)
            decoded = protocol.read_field(Reader(data), "Message_Login_SeqMyRole")
            self.assertEqual([(r["level"], r["careerLevel"], r["reincarnationLevel"]) for r in decoded],
                             [(30000, 150, 0), (1, 0, 0)])
            self.assertEqual(world.summary("tester")["roles"], roles)
            ticket = selected["sessionKey"]
            login, = world.call("tester", "ILoginGame.loginGame", [
                1, "tester", "老角色", ticket["id"], ticket["key"], VERSION, "127.0.0.1", "{}"])
            play = world.play_state("tester", 1)
            self.assertEqual((play["level"], play["careerLevel"]), (30000, 150))
            frames = {cmd: reader for cmd, _, reader in map(push_body, protocol.scene_messages(
                login, world.default_models, play, world.skill_info, {}))}
            fight = protocol.read_field(frames[12011], "Message_Public_SClientFightRole")["fightRoleBaseInfo"]
            self.assertEqual((fight["level"], fight["careerLevel"], fight["reincarnationLevel"]), (30000, 150, 0))
            attrs = {r["attribute"]: r["value"] for r in protocol.read_field(
                frames[12010], "Message_Public_SSeqAttributeUpdate")["updates"]}
            self.assertEqual((attrs[15], attrs[20], attrs[33]), (30000, 30000, 150))
            msg, = chat.messages(world, "tester", 1, {})
            wire = protocol.write_field("Message_Game_SChatMsg", chat.cocos_message(protocol, msg))
            msg = protocol.read_field(Reader(wire), "Message_Game_SChatMsg")
            self.assertEqual((msg["level"], msg["careerLevel"], msg["reincarnationLevel"]), (30000, 150, 0))

    def test_native_fight_payload_uses_current_vitals_and_long_attribute_values(self):
        protocol = Protocol(Path(__file__).resolve().parents[1] / "MuMu-209018", gameplay=True)
        maximum = 2**34 + 123
        attributes = {1: maximum, 2: 130, 3: 413, 8: 28, 9: 91, 63: 327}
        play = dict(self.state, attributes=attributes, life=maximum-77, maxLife=maximum, mag=45, maxMag=327)
        login = {"player": play, "pos": {"map": play["mapId"], "x": play["x"], "y": play["y"], "rotation": 0}}
        packet, = [reader for cmd, kind, reader in map(push_body, protocol.scene_messages(
            login, self.world.default_models, play, self.world.skill_info, {})) if (cmd, kind) == (12011, 20203)]
        state = protocol.read_field(packet, "Message_Public_SClientFightRole")
        self.assertEqual(packet.read(), b"")
        self.assertEqual(state["fightAttribute"], {"isLogin": True, "buffType": 0, "attrMap": attributes})
        base = state["fightRoleBaseInfo"]
        self.assertEqual((base["currentLife"], base["maxLife"], base["currentMag"]), (maximum-77, maximum, 45))

    def test_greeting_bag_skill_and_relogin(self):
        task_frame, = [p for p in self.protocol.task_messages(None, self.state) if push_body(p)[0] == 12091]
        cmd, kind, reader = push_body(task_frame)
        self.assertEqual((cmd, kind), (12091, 12062))
        task, = self.protocol.read_field(reader, "Message_Game_SPlayerTaskList")["list"]
        self.assertEqual((task["code"], task["status"], reader.read()), (1000, 2, b""))
        with self.assertRaises(ValueError):
            self.action("ITask.finish", 1000, 0)
        npc = self.world.npc
        path = self.world.move("owner", self.player, npc["x"], npc["y"], preview=True)
        self.assertEqual(path["path"][-1], [npc["x"], npc["y"]])
        self.assertEqual(self.world.play_state("owner", self.player)["x"], self.state["x"])
        # The original client stops at (93,96) and opens the guide at (95,96).
        self.world.move("owner", self.player, npc["x"]-2, npc["y"])
        self.action("ITask.talkToNpc", npc["id"])
        frames = self.action("ITask.finish", 1000, 0)
        bag, = [r for cmd, kind, r in frames if (cmd, kind) == (12001, 12001)]
        updates = self.protocol.read_field(bag, "Message_Game_SSeqPlayerItemUpdate")["playerItemUpdates"]
        self.assertEqual([r["updateAmount"] for r in updates], [99, 99])
        self.assertEqual(bag.read(), b"")
        self.assertFalse(self.action("ITask.finish", 1000, 0))
        self.action("ITask.finish", 1001, 0)
        book = next(row for row in self.state["bag"] if row["id"] in self.world.skill_books)
        code = self.world.skill_books[book["id"]][0]
        frames = self.action("IFight.enableSkill", code)
        self.assertIn((20055, 20202), [(cmd, kind) for cmd, kind, _ in frames])
        self.assertEqual(self.world.play_state("owner", self.player)["skills"][0]["id"], code)
        self.action("IFight.setSkillPos", {1: code})
        self.action("IFight.setSkillPos", {2: code})
        self.assertEqual(self.state["skillSlots"], {2: code})
        with self.assertRaises(ValueError):
            self.action("IFight.setSkillPos", {2: 0, 8: code})
        self.assertEqual(self.world.play_state("owner", self.player)["skillSlots"], {2: code})
        self.action("IFight.resetSkillPos")
        self.assertFalse(self.state["skillSlots"])
        with self.assertRaises(ValueError):
            self.action("IFight.enableSkill", code)
        frames = self.action("IBag.use", str(RETURN_STONE), 1)
        pos, = [r for cmd, kind, r in frames if (cmd, kind) == (12005, 21031)]
        self.assertEqual(self.protocol.read_field(pos, "Message_Public_SMapUpdate")["updateCode"], 120)
        self.assertEqual(pos.read(), b"")
        self.assertEqual((self.state["x"], self.state["y"]), (self.world.scene["x"], self.world.scene["y"]))

    def test_setting_and_initial_bags(self):
        frames = [push_body(frame) for frame in self.protocol.inventory_messages(None, self.state)]
        bags = [self.protocol.read_field(r, "Message_Game_SBag") for cmd, kind, r in frames
                if (cmd, kind) == (12020, 12006)]
        self.assertEqual([(bag["posType"], bag["capacity"]) for bag in bags],
                         [(0, self.world.bag_capacity), (2, self.world.warehouse_capacity), (1, 0)])
        self.assertEqual(self.action("IBag.getBag", 0), [])
        frame, = self.action("IPlayer.systemSet", {602: 0})
        self.assertEqual(self.protocol.read_field(frame[2], "Message_Public_SDictIntInt"), {"ii": {602: 0}})
        self.assertEqual(self.world.play_state("owner", self.player)["settings"][602], 0)
        self.action("IPlayer.resetSystemSet")
        self.assertEqual(self.state["settings"][602], 1)

    def test_chat_history_and_authoritative_sender(self):
        msg = {"channel": chat.WORLD, "text": "<hello>", "name": "伪造昵称"}
        rows = chat.messages(self.world, "owner", self.player, msg)
        latest = rows[-1]
        self.assertEqual((latest["text"], latest["name"]), ("<hello>", self._testMethodName))
        self.assertEqual(chat.messages(self.world, "owner", self.player, {}), rows)
        game = chat.cocos_message(self.protocol, latest)
        data = self.protocol.write_field("Message_Game_SChatMsg", game)
        self.assertEqual(self.protocol.read_field(Reader(data), "Message_Game_SChatMsg")["content"], "&lt;hello&gt;")
        with self.assertRaises(ValueError):
            chat.messages(self.world, "someone", self.player, msg)
        with self.assertRaises(ValueError):
            chat.messages(self.world, "owner", self.player, {"channel": 1, "text": "系统"})

    def test_hotupdate_login_bag_and_chat_payloads(self):
        root = Path(__file__).resolve().parents[1] / "MuMu-209018"
        protocol = Protocol(root, gameplay=True)
        self.assertEqual(protocol.signatures["ILogin.enterCreateRoleScene"][0],
                         ["Message_String", "Message_Public_DictStrStr"])
        selected, roles, _ = self.world.call("owner", "ILogin.login", [
            dict(username="owner", playerId=self.player, codeVersion=VERSION)])

        def round_trip(kind, value):
            source = Reader(protocol.write_field(kind, value))
            decoded = protocol.read_field(source, kind)
            self.assertEqual(source.read(), b"")
            return decoded

        self.assertTrue(all(role["reincarnationLevel"] == 0
                            for role in round_trip("Message_Login_SeqMyRole", roles)))
        ticket = selected["sessionKey"]
        login, = self.world.call("owner", "ILoginGame.loginGame", [self.player, "owner",
            selected["name"], ticket["id"], ticket["key"], VERSION, "127.0.0.1", "{}"])
        decoded = round_trip("Message_Game_SLoginGameReturn", login)
        self.assertEqual(len(decoded["money"]), 35)
        self.assertEqual(decoded["pos"], login["pos"])
        npc = self.world.npc
        self.world.move("owner", self.player, npc["x"]-1, npc["y"])
        self.world.talk("owner", self.player, True, 1000)
        state = self.world.play_state("owner", self.player)
        frames = list(map(push_body, protocol.scene_messages(login, self.world.default_models, state,
                                                            self.world.skill_info, {"tab": "bag"})))
        frame, = [p for p in frames if p[0] == 23151]
        self.assertEqual(frame[1], 20415)
        self.assertEqual(protocol.read_field(frame[2], "Message_Public_SDictStrStr")["ss"], {"tab": "bag"})
        bags = [protocol.read_field(s, "Message_Game_SBag") for c, t, s in frames if c == 12020 and t == 12006]
        self.assertEqual([i["itemAmount"] for i in bags[0]["playerItems"]], [99, 99])
        message = chat.messages(self.world, "owner", self.player, {"channel": chat.WORLD, "text": "比奇省"})[-1]
        wire = round_trip("Message_Game_SChatMsg", chat.cocos_message(protocol, message))
        self.assertEqual(wire["content"], "比奇省")
        self.assertEqual(wire["hextechInfo"]["team2"]["players"], [])

    def test_native_stones_use_map_pass(self):
        world = self.world
        town = world.scene
        point = {"x": 0, "y": 0, "rotation": 0}
        guide = world.npc
        world.move("owner", self.player, guide["x"] - 1, guide["y"])
        world.talk("owner", self.player, True, 1000)
        args = (5, 0, town["id"], point, 0)
        with self.assertRaises(ValueError):
            world.pass_stone("other", self.player, *args)
        with self.assertRaises(ValueError):
            world.pass_stone("owner", self.player, 5, 0, town["id"]+1, point, 0)
        back = world.pass_stone("owner", self.player, *args)
        self.assertEqual((back["x"], back["y"]), (town["x"], town["y"]))
        self.assertEqual({r["id"]: r["amount"] for r in back["bag"]}, {RETURN_STONE: 98, RANDOM_STONE: 99})
        rand = world.pass_stone("owner", self.player, 6, 0, town["id"], point, 0)
        self.assertNotEqual((rand["x"], rand["y"]), (back["x"], back["y"]))
        self.assertEqual({r["id"]: r["amount"] for r in rand["bag"]}, {RETURN_STONE: 98, RANDOM_STONE: 98})
