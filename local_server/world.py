"""Local character storage and game RPCs for the 209018 client."""

import csv
import json
import re
import secrets
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from play import find_path, load_grid


VERSION = "2.0.3.8"
SERVER_NAME = "本地测试服"


class World:
    def __init__(self, root: Path, db_path: Path, address: str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.address = address
        tables = Path(root) / "tables"
        task = json.loads((tables / "t_task.json").read_bytes())["1000"]
        npc_id, map_id, x, y = task["q_location_to"][0]
        npc = json.loads((tables / "t_npc.json").read_bytes())[str(npc_id)]
        if (npc["q_map"], npc["q_pos_x"], npc["q_pos_y"]) != (map_id, x, y):
            raise ValueError("主线任务与 NPC 坐标不一致")
        scene = json.loads((tables / "t_map.json").read_bytes())[str(map_id)]
        spawn_x, spawn_y = scene["q_map_transfer"][0][:2]
        self.scene = dict(id=map_id, name=scene["q_name"], x=spawn_x, y=spawn_y)
        self.npc = dict(id=npc_id, name=npc["q_name"], x=x, y=y)
        self.task = dict(id=task["q_id"], name=task["q_name"], description=task["q_desc"],
                         dialog=task["q_start_dialog"])
        self.rewards = [(item, amount) for item, amount, _ in task["q_prize"]]
        items = json.loads((tables / "t_item.json").read_bytes())
        self.items = {}
        for item, _ in self.rewards:
            row = items[str(item)]
            self.items[item] = dict(id=item, name=row["q_name"], icon=row["q_icon"],
                                    description=re.sub(r"</?color(?:=\#[0-9a-fA-F]+)?>", "", row["q_desc"]))
        self.grid = load_grid(Path(root), map_id)

        with (Path(root) / "消息结构.csv").open(encoding="utf-8-sig", newline="") as f:
            money_layout = next(row[3] for row in csv.reader(f) if row[1] == "Message_Game_SMoney")
        self.money = {field.split()[0]: 0 for field in money_layout.split(" | ")}

        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS roles (
                    id INTEGER PRIMARY KEY,
                    account TEXT NOT NULL,
                    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    career INTEGER NOT NULL,
                    sex INTEGER NOT NULL,
                    created INTEGER NOT NULL,
                    entered INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS by_account ON roles(account);
                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY,
                    player INTEGER NOT NULL REFERENCES roles(id),
                    token TEXT NOT NULL,
                    expires INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS positions (
                    player INTEGER PRIMARY KEY REFERENCES roles(id),
                    x INTEGER NOT NULL,
                    y INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS inventory (
                    player INTEGER NOT NULL REFERENCES roles(id),
                    item INTEGER NOT NULL,
                    amount INTEGER NOT NULL CHECK(amount > 0),
                    PRIMARY KEY(player,item)
                );
                CREATE TABLE IF NOT EXISTS completed_tasks (
                    player INTEGER NOT NULL REFERENCES roles(id),
                    task INTEGER NOT NULL,
                    PRIMARY KEY(player,task)
                );
            """)
            self.opened = db.execute("SELECT min(created) FROM roles").fetchone()[0] or int(time.time())

    def _connect(self):
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def _position(self, db, player_id):
        row = db.execute("SELECT x,y FROM positions WHERE player=?", (player_id,)).fetchone()
        return (row["x"], row["y"]) if row else (self.scene["x"], self.scene["y"])

    @staticmethod
    def _entered_role(db, account, player_id):
        if type(player_id) is not int or not 0 < player_id <= 2147483647:
            raise ValueError("角色编号无效")
        role = db.execute("SELECT * FROM roles WHERE id=? AND account=? AND entered>0",
                          (player_id, account)).fetchone()
        if role is None:
            raise ValueError("请先使用当前账号进入该角色")
        return role

    def _play_state(self, db, role):
        player = role["id"]
        x, y = self._position(db, player)
        done = db.execute("SELECT 1 FROM completed_tasks WHERE player=? AND task=?",
                          (player, self.task["id"])).fetchone() is not None
        rows = db.execute("SELECT item,amount FROM inventory WHERE player=? ORDER BY item", (player,))
        bag = [dict(self.items[row["item"]], amount=row["amount"]) for row in rows]
        return dict(x=x, y=y, mapId=self.scene["id"], mapName=self.scene["name"],
                    npc=self.npc.copy(), task=dict(self.task, done=done), bag=bag,
                    name=role["name"], career=role["career"], sex=role["sex"], level=1)

    def play_state(self, account, player_id):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            return self._play_state(db, self._entered_role(db, account, player_id))

    def move(self, account, player_id, x, y):
        if type(x) is not int or type(y) is not int:
            raise ValueError("地图坐标必须为整数")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._entered_role(db, account, player_id)
            path = find_path(self.grid, self._position(db, player_id), (x, y))
            db.execute("""INSERT INTO positions(player,x,y) VALUES(?,?,?)
                          ON CONFLICT(player) DO UPDATE SET x=excluded.x,y=excluded.y""",
                       (player_id, x, y))
            return dict(x=x, y=y, path=path)

    def talk(self, account, player_id, claim=False):
        if type(claim) is not bool:
            raise ValueError("领奖参数无效")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if claim else "BEGIN")
            role = self._entered_role(db, account, player_id)
            x, y = self._position(db, player_id)
            if max(abs(x - self.npc["x"]), abs(y - self.npc["y"])) > 1:
                raise ValueError("请走到迎新使者身边再对话")
            claimed = False
            if claim:
                inserted = db.execute("""INSERT INTO completed_tasks(player,task) VALUES(?,?)
                                         ON CONFLICT(player,task) DO NOTHING""",
                                      (player_id, self.task["id"]))
                claimed = bool(inserted.rowcount)
                if claimed:
                    db.executemany("""INSERT INTO inventory(player,item,amount) VALUES(?,?,?)
                                      ON CONFLICT(player,item) DO UPDATE SET amount=amount+excluded.amount""",
                                   [(player_id, item, amount) for item, amount in self.rewards])
            return dict(self._play_state(db, role), claimed=claimed)

    @staticmethod
    def _roles(db, account):
        rows = db.execute("SELECT * FROM roles WHERE account=? ORDER BY id", (account,))
        return [
            dict(playerId=row["id"], name=row["name"], career=row["career"], sex=row["sex"],
                 careerLevel=0, level=1, reincarnationLevel=0, vipLevel=0, fightScore=0,
                 mainlandLevel=1, models={}, oldServer="")
            for row in rows
        ]

    def summary(self, account: str) -> dict:
        with closing(self._connect()) as db:
            db.execute("BEGIN")
            current = db.execute(
                "SELECT id FROM roles WHERE account=? AND entered>0 ORDER BY entered DESC LIMIT 1",
                (account,),
            ).fetchone()
            return dict(roles=self._roles(db, account), playerId=current["id"] if current else 0,
                        map=self.scene.copy(), npc=self.npc.copy(), task=self.task.copy())

    def _selected(self, db, account, player_id):
        if type(player_id) is not int or not 0 <= player_id <= 2147483647:
            raise ValueError("角色编号无效")
        name = ""
        ticket = dict(id=0, key="")
        if player_id:
            role = db.execute(
                "SELECT name FROM roles WHERE id=? AND account=?", (player_id, account)
            ).fetchone()
            if not role:
                raise ValueError("当前账号下没有该角色")
            name = role["name"]
            # Keep IDs exactly representable in the client's JavaScript Number.
            ticket = dict(id=secrets.randbelow(2**53 - 1) + 1, key=secrets.token_urlsafe(24))
            now = int(time.time())
            db.execute("DELETE FROM tickets WHERE expires<=?", (now,))
            db.execute("INSERT INTO tickets VALUES (?,?,?,?)",
                       (ticket["id"], player_id, ticket["key"], now + 120))
        return dict(retStatus=0, playerId=player_id, name=name, sessionKey=ticket,
                    urls=[dict(type=0, url=self.address)], clientVersion=VERSION,
                    serverOpenDate=self.opened, oldServerLimit=False)

    def _create(self, db, account, info):
        name = info.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[一-鿿A-Za-z0-9_]{1,12}", name):
            raise ValueError("角色名限 1 到 12 个汉字、字母、数字或下划线")
        career, sex = info.get("career"), info.get("sex")
        if type(career) is not int or career not in (1, 2, 3):
            raise ValueError("职业无效")
        if type(sex) is not int or sex not in (1, 2):
            raise ValueError("性别无效")
        result = db.execute(
            """INSERT INTO roles(account,name,career,sex,created) VALUES(?,?,?,?,?)
               ON CONFLICT(name) DO NOTHING""",
            (account, name, career, sex, int(time.time())),
        )
        if not result.rowcount:
            raise ValueError("角色名已存在")
        return self._selected(db, account, result.lastrowid)

    def _enter(self, db, account, args):
        player, username, name, ticket_id, key, version, _, _ = args
        if account != username or version != VERSION:
            raise ValueError("账号或版本不匹配")
        if (type(player) is not int or not 0 < player <= 2147483647
                or type(ticket_id) is not int or not 0 < ticket_id < 2**53
                or not isinstance(key, str) or not isinstance(name, str)):
            raise ValueError("进服参数无效")
        now = int(time.time())
        role = db.execute(
            """SELECT r.* FROM roles r JOIN tickets t ON t.player=r.id
               WHERE t.id=? AND t.token=? AND t.expires>? AND r.id=?
                 AND r.account=? AND r.name=? COLLATE BINARY""",
            (ticket_id, key, now, player, account, name),
        ).fetchone()
        if not role:
            raise ValueError("进服票据无效或过期，请重新选角")
        db.execute("DELETE FROM tickets WHERE id=?", (ticket_id,))
        db.execute("UPDATE roles SET entered=? WHERE id=?", (time.time_ns(), player))
        profile = dict(playerId=player, username=account, name=name, serverName=SERVER_NAME,
                       sex=role["sex"], speed=4, createDt=role["created"], mode=0, status=0,
                       issm=0, platform="local", lastLoginDt=now, onlineDays=1, onlineTime=0,
                       career=role["career"], mainLandLevel=1)
        x, y = self._position(db, player)
        return dict(
            entityId=dict(type=1, typeEx=0, typeEx2=0, id=player),
            player=profile, money=self.money.copy(),
            pos=dict(map=self.scene["id"], x=x, y=y, rotation=0),
            sesionKey=dict(id=ticket_id, key=secrets.token_urlsafe(24)),
            sysDt=now, playerExtendInfos=[], createIp="127.0.0.1",
        )

    def call(self, account: str, method: str, args: list) -> list:
        if not isinstance(account, str) or not account.strip() or not isinstance(args, list):
            raise ValueError("账号或参数无效")
        if method == "IKeepActive.keepActive" and not args:
            return []
        if method == "ILogin.enterCreateRoleScene" and len(args) == 2:
            if not isinstance(args[0], str) or not isinstance(args[1], dict):
                raise ValueError("创角场景参数无效")
            return []
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if method == "ILoginGame.loginGame" and len(args) == 8:
                return [self._enter(db, account, args)]
            if len(args) != 1 or not isinstance(args[0], dict):
                raise ValueError("RPC 参数无效")
            info = args[0]
            if method == "ILogin.createFirstRole":
                return [self._create(db, account, info)]
            if method == "ILogin.login":
                if info.get("username") != account or info.get("codeVersion") != VERSION:
                    raise ValueError("账号或版本不匹配")
                selected = self._selected(db, account, info.get("playerId", 0))
                roles = self._roles(db, account)
                return [selected, roles, dict(Counter(role["sex"] for role in roles))]
            raise ValueError("不支持的游戏方法")
