"""Local character storage and game RPCs for the 209018 client."""

import csv
import json
import re
import secrets
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from play import find_path, load_grid
import storage
import chat
import npc as npc_service
import onboarding
from progression import advance_experience, load_experience_costs, observed_mage_attributes, mage_panel_checkpoint


VERSION = "2.0.3.8"
SERVER_NAME = "本地测试服"
RETURN_STONE = 20350001
RANDOM_STONE = 20360001
# 233000 / 1200 = 194.17 ms per tile, fitted to the recorded character's ~195 ms steps.
OBSERVED_MOVEMENT_SPEED = 1200
SECOND_NS = 1_000_000_000
BLESSING_EXP = 100_000
ONLINE_TIMEOUT_NS = 6 * SECOND_NS
GAME_TIMEZONE = timezone(timedelta(hours=8))


class World:
    def __init__(self, root: Path, db_path: Path, address: str, *, movement_profile="observed", clock_ns=time.time_ns):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.address = address
        tables = Path(root) / "tables"
        constants = json.loads((tables / "t_const.json").read_bytes())
        self.clock_ns = clock_ns
        self.exp_costs = load_experience_costs(tables)
        self.max_level = constants["312"]["const_value"]
        if not 1 <= self.max_level < len(self.exp_costs):
            raise ValueError("角色等级上限超出经验表")
        turns = json.loads((tables / "t_reincarnate.json").read_bytes())
        # q_attr is the complete bonus at this turn, replacing the previous row.
        self.turn_attributes = {row["q_rein_level"]: dict(row.get("q_attr", []))
                                for key, row in turns.items() if key.isdecimal()}
        if movement_profile not in ("observed", "base"):
            raise ValueError("移动参数必须选择 observed 或 base")
        self.player_speed = OBSERVED_MOVEMENT_SPEED if movement_profile == "observed" else constants["13"]["const_value"]
        systems = json.loads((tables / "t_system_open.json").read_bytes())
        # These level-one features have a local server implementation.
        self.open_systems = [row["q_id"] for row in systems.values()
                             if row.get("q_system_name") in ("Bag", "Setting", "Skill", "newPlayerGift")
                             and row.get("q_level") == 1]
        self.bag_capacity = constants["1"]["const_value"]
        self.chat_history_limit = constants["71"]["const_value"]
        self.warehouse_capacity = constants["2"]["const_value"]
        self.default_models = {201: constants["41"]["const_value"], 202: constants["42"]["const_value"]}
        tasks = json.loads((tables / "t_task.json").read_bytes())
        task = tasks["1000"]
        training = tasks["1001"]
        npc_id, map_id, x, y = task["q_location_to"][0]
        npc_rows = json.loads((tables / "t_npc.json").read_bytes())
        npc = npc_rows[str(npc_id)]
        if (npc["q_map"], npc["q_pos_x"], npc["q_pos_y"]) != (map_id, x, y):
            raise ValueError("主线任务与 NPC 坐标不一致")
        maps = json.loads((tables / "t_map.json").read_bytes())
        scene = maps[str(map_id)]
        self.stone_bans = {RETURN_STONE: scene.get("ban_back") == 1,
                           RANDOM_STONE: scene.get("ban_random") == 1}
        self.npcs = npc_service.map_catalog(npc_rows, maps, map_id)
        self.healer_id = dict(constants["171"]["const_value_str"])[map_id]
        self.heal_cd = constants["170"]["const_value"]
        self.heal_cost = constants["164"]["const_value_ex"]
        self.heal_limit = constants["164"]["const_value"]
        spawn_x, spawn_y = scene["q_map_transfer"][0][:2]
        self.scene = dict(id=map_id, name=scene["q_name"], x=spawn_x, y=spawn_y)
        self.npc = dict(id=npc_id, name=npc["q_name"], x=x, y=y)
        self.task = dict(id=task["q_id"], name=task["q_name"], description=task["q_desc"],
                         dialog=task["q_start_dialog"])
        if training["q_sumbit_task"] != npc_id:
            raise ValueError("职业任务提交 NPC 与迎新使者不一致")
        self.training = dict(id=training["q_id"], name=training["q_name"],
                             description=training["q_desc"], dialog="领取本职业的四本技能书。")
        self.rewards = {task["q_id"]: task["q_prize"], training["q_id"]: training["q_prize"]}
        items = json.loads((tables / "t_item.json").read_bytes())
        self.onboarding = onboarding.Onboarding(tables, items=items)
        skill_rows = json.loads((tables / "t_skill.json").read_bytes())
        self.items = {}
        self.skill_books = {}
        self.skill_info = {}
        task_items = {reward[0] for prizes in self.rewards.values() for reward in prizes}
        for item in task_items.union(self.onboarding.inventory_items):
            row = items[str(item)]
            self.items[item] = dict(id=item, name=row["q_name"], icon=row["q_icon"],
                                    bagType=row.get("q_bag_type", 0),
                                    description=re.sub(r"</?color(?:=\#[0-9a-fA-F]+)?>", "", row["q_desc"]))
            if row["q_type"] == 50:
                code = row["q_param1"]
                self.skill_books[item] = (code, row["q_job_limit"])
                self.skill_info[code] = skill_rows[str(code)]
        self.grid = load_grid(Path(root), map_id)
        # Keep random arrivals in the same eight-neighbor component as the town.
        reachable = {(spawn_x, spawn_y)}
        pending = list(reachable)
        while pending:
            x, y = pending.pop()
            for nx in range(x - 1, x + 2):
                for ny in range(y - 1, y + 2):
                    if (0 <= nx < len(self.grid) and 0 <= ny < len(self.grid[nx])
                            and self.grid[nx][ny] & 1 and (nx, ny) not in reachable):
                        reachable.add((nx, ny))
                        pending.append((nx, ny))
        self.arrivals = tuple(sorted(reachable))
        for row in self.npcs.values():
            row["reachable"] = any((row["x"]+dx, row["y"]+dy) in reachable
                                   for dx in range(-2, 3) for dy in range(-2, 3)
                                   if dx*dx + dy*dy <= npc_service.TALK_RADIUS**2)
        self.npc_points = [{k: row[k] for k in ("id", "name", "x", "y", "reachable")}
                           for row in self.npcs.values()]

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
                CREATE TABLE IF NOT EXISTS learned_skills (
                    player INTEGER NOT NULL REFERENCES roles(id), skill INTEGER NOT NULL,
                    PRIMARY KEY(player,skill)
                );
                CREATE TABLE IF NOT EXISTS system_settings (
                    player INTEGER NOT NULL REFERENCES roles(id), setting INTEGER NOT NULL, value INTEGER NOT NULL,
                    PRIMARY KEY(player,setting)
                );
                CREATE TABLE IF NOT EXISTS skill_slots (
                    player INTEGER NOT NULL REFERENCES roles(id), slot INTEGER NOT NULL,
                    skill INTEGER NOT NULL, PRIMARY KEY(player,slot), UNIQUE(player,skill),
                    FOREIGN KEY(player,skill) REFERENCES learned_skills(player,skill)
                );
                CREATE TABLE IF NOT EXISTS client_preferences (
                    player INTEGER NOT NULL REFERENCES roles(id), key TEXT NOT NULL, value TEXT NOT NULL,
                    PRIMARY KEY(player,key)
                );
            """)
            # Lock before inspecting the schema so concurrent starters cannot both migrate it.
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(roles)")}
            if "level" not in columns:
                db.execute("ALTER TABLE roles ADD COLUMN level INTEGER NOT NULL DEFAULT 1 CHECK(level >= 1)")
            if "career_level" not in columns:
                db.execute("ALTER TABLE roles ADD COLUMN career_level INTEGER NOT NULL DEFAULT 0 CHECK(career_level >= 0)")
            for column in ("experience", "experience_awarded", "blessing_tick_ns", "online_seen_ns", "mage_checkpoint"):
                if column not in columns:
                    db.execute(f"ALTER TABLE roles ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0 CHECK({column} >= 0)")
            storage.initialize(db)
            chat.initialize(db)
            npc_service.initialize(db)
            onboarding.initialize(db)
            db.execute("CREATE TABLE IF NOT EXISTS world_metadata (key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
            db.execute("""INSERT OR IGNORE INTO world_metadata(key,value)
                          SELECT 'opened', COALESCE(min(created), ?) FROM roles""", (int(time.time()),))
            self.opened = db.execute("SELECT value FROM world_metadata WHERE key='opened'").fetchone()[0]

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

    def _active_task(self, db, player):
        completed = {row["task"] for row in db.execute(
            "SELECT task FROM completed_tasks WHERE player=?", (player,))}
        task = self.training if self.task["id"] in completed else self.task
        return dict(task, done=task["id"] in completed)

    def _combat_attributes(self, role, phase="loaded"):
        level = role["level"]
        panel = observed_mage_attributes(level, phase=phase, career=role["career"],
                                         career_level=role["career_level"])
        # Keep the panel already earned by this local mage beyond the recorded range.
        # Migrated high-level roles have no such checkpoint in their history.
        if panel is None and phase == "loaded" and role["career"] == 2 and role["mage_checkpoint"]:
            panel = observed_mage_attributes(role["mage_checkpoint"])
        attrs = dict(panel or {1: 100, 63: 20})
        for key, value in self.turn_attributes[role["career_level"]].items():
            attrs[key] = attrs.get(key, 0) + value
        return attrs

    def _combat_state(self, db, role, phase="loaded"):
        attrs = self._combat_attributes(role, phase)
        life, maximum, emoney, _, _ = npc_service.vitals(db, role["id"], attrs[1] - 100)
        attrs[1] = maximum
        return dict(attributes=attrs, life=life, maxLife=maximum, mag=attrs[63], maxMag=attrs[63],
                    eMoney=emoney)

    def _play_state(self, db, role):
        player = role["id"]
        x, y = self._position(db, player)
        rows = db.execute("SELECT item,amount FROM inventory WHERE player=? ORDER BY item", (player,))
        bag = [dict(self.items[item], amount=count, usable=item in self.skill_books or item in self.stone_bans)
               for item, count in rows]
        stored = db.execute("SELECT item,amount FROM warehouse WHERE player=? ORDER BY item", (player,))
        warehouse = [dict(self.items[row["item"]], amount=row["amount"], usable=False) for row in stored]
        learned = db.execute("SELECT skill FROM learned_skills WHERE player=? ORDER BY skill", (player,))
        skills = [dict(id=code, name=self.skill_info[code]["name"], level=1) for code, in learned]
        finished = [code for code, in db.execute("SELECT task FROM completed_tasks WHERE player=? ORDER BY task",
                                                 (player,))]
        settings = {602: 1}
        settings.update(db.execute("SELECT setting,value FROM system_settings WHERE player=?", (player,)))
        slots = dict(db.execute("SELECT slot,skill FROM skill_slots WHERE player=?", (player,)))
        combat = self._combat_state(db, role)
        if role["level"] == 1 and role["career"] == 2 and role["career_level"] == 0:
            combat["loginSnapshot"] = dict(self._combat_state(db, role, "initial"), fightScore=297788)
        return dict(x=x, y=y, mapId=self.scene["id"], mapName=self.scene["name"],
                    npcs=self.npc_points, **combat,
                    baseLevel=role["level"], experience=role["experience"],
                    experienceAwarded=role["experience_awarded"], maxLevel=self.max_level,
                    nextLevelExperience=self.exp_costs[min(role["level"], self.max_level)],
                    playerId=player, speed=self.player_speed, skills=skills, skillSlots=slots, settings=settings,
                    bagCapacity=self.bag_capacity, warehouse=warehouse, warehouseCapacity=self.warehouse_capacity,
                    completedTasks=finished, openSystems=self.open_systems, onboarding=onboarding.state(db, player),
                    npc=self.npc.copy(), task=self._active_task(db, player), bag=bag,
                    name=role["name"], career=role["career"], sex=role["sex"],
                    level=role["level"], careerLevel=role["career_level"])

    def play_state(self, account, player_id):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            return self._play_state(db, self._entered_role(db, account, player_id))

    def progress(self, account, player_id):
        """Settle complete online seconds once across transports and concurrent callers."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            role = self._entered_role(db, account, player_id)
            now = self.clock_ns()
            seen, tick = role["online_seen_ns"], role["blessing_tick_ns"]
            if not seen or not 0 <= now - seen <= ONLINE_TIMEOUT_NS:
                tick = now
            level, exp = role["level"], role["experience"]
            checkpoint = role["mage_checkpoint"]
            sampled_mage = role["career"] == 2 and role["career_level"] == 0
            if sampled_mage:
                checkpoint = mage_panel_checkpoint(level) or checkpoint
            events = []
            while now - tick >= SECOND_NS:
                tick += SECOND_NS
                if level > self.max_level:
                    continue
                gain = BLESSING_EXP if level < self.max_level else min(BLESSING_EXP, self.exp_costs[level] - exp)
                if gain <= 0:
                    continue
                level, exp = advance_experience(self.exp_costs, level, exp, gain, max_level=self.max_level)
                if sampled_mage:
                    checkpoint = mage_panel_checkpoint(level) or checkpoint
                events.append(dict(exp=exp, addExp=gain, rate=0, updateCode=356, level=level, baseLevel=level))
            db.execute("""UPDATE roles SET level=?,experience=?,experience_awarded=experience_awarded+?,
                          mage_checkpoint=?,blessing_tick_ns=?,online_seen_ns=? WHERE id=?""",
                       (level, exp, sum(e["addExp"] for e in events), checkpoint, tick, now, player_id))
            return self._play_state(db, self._entered_role(db, account, player_id)), events

    def move(self, account, player_id, x, y, preview=False, *, within=0):
        if type(x) is not int or type(y) is not int or type(preview) is not bool:
            raise ValueError("地图坐标必须为整数")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN" if preview else "BEGIN IMMEDIATE")
            self._entered_role(db, account, player_id)
            start = self._position(db, player_id)
            path = find_path(self.grid, start, (x, y), within=within)
            x, y = path[-1] if path else start
            if not preview:
                db.execute("""INSERT INTO positions(player,x,y) VALUES(?,?,?)
                              ON CONFLICT(player) DO UPDATE SET x=excluded.x,y=excluded.y""",
                           (player_id, x, y))
            return dict(x=x, y=y, path=path)

    def talk(self, account, player_id, claim=False, task_id=1000):
        if type(claim) is not bool:
            raise ValueError("领奖参数无效")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if claim else "BEGIN")
            role = self._entered_role(db, account, player_id)
            x, y = self._position(db, player_id)
            if not npc_service.in_talk_range(x, y, self.npc):
                raise ValueError("请走到迎新使者身边再对话")
            claimed = False
            if claim:
                if type(task_id) is not int or task_id not in self.rewards:
                    raise ValueError("未知任务")
                active = self._active_task(db, player_id)
                if task_id != active["id"] and task_id != self.task["id"]:
                    raise ValueError("请先完成初临玛法")
                inserted = db.execute("""INSERT INTO completed_tasks(player,task) VALUES(?,?)
                                         ON CONFLICT(player,task) DO NOTHING""",
                                      (player_id, task_id))
                claimed = bool(inserted.rowcount)
                if claimed:
                    db.executemany("""INSERT INTO inventory(player,item,amount) VALUES(?,?,?)
                                      ON CONFLICT(player,item) DO UPDATE SET amount=amount+excluded.amount""",
                                   [(player_id, prize[0], prize[1]) for prize in self.rewards[task_id]
                                    if len(prize) == 3 or prize[3] == role["career"]])
            return dict(self._play_state(db, role), claimed=claimed)

    def use_item(self, account, player_id, item, expected_amount):
        if type(item) is not int or item not in self.items:
            raise ValueError("无法使用该物品")
        if type(expected_amount) is not int or expected_amount < 1:
            raise ValueError("物品数量无效")
        return self._use_inventory_item(account, player_id, item, expected_amount)

    def pass_stone(self, account, player_id, pass_type, source, map_id, point, extra):
        # SceneProxy.Pass uses the current map and a zero point for both kinds of stone.
        if (pass_type not in (5, 6) or source != 0 or extra != 0 or map_id != self.scene["id"]
                or point != {"x": 0, "y": 0, "rotation": 0}):
            raise ValueError("当前传送参数不受支持")
        item = RETURN_STONE if pass_type == 5 else RANDOM_STONE
        return self._use_inventory_item(account, player_id, item, None)

    def _use_inventory_item(self, account, player_id, item, expected_amount):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            role = self._entered_role(db, account, player_id)
            row = db.execute("SELECT amount FROM inventory WHERE player=? AND item=?",
                             (player_id, item)).fetchone()
            if row is None or (expected_amount is not None and row["amount"] != expected_amount):
                raise ValueError("行囊数量已变化，请重新打开行囊")
            if self.stone_bans.get(item):
                raise ValueError("当前地图无法传送")
            position = None
            if item in self.skill_books:
                code, career = self.skill_books[item]
                if role["career"] != career:
                    raise ValueError("该技能书与角色职业不符")
                learned = db.execute("INSERT OR IGNORE INTO learned_skills(player,skill) VALUES(?,?)",
                                     (player_id, code))
                if not learned.rowcount:
                    raise ValueError("角色已学会该技能")
            elif item == RETURN_STONE:
                position = (self.scene["x"], self.scene["y"])
            elif item == RANDOM_STONE:
                current = self._position(db, player_id)
                position = secrets.choice(self.arrivals)
                while position == current and len(self.arrivals) > 1:
                    position = secrets.choice(self.arrivals)
            else:
                raise ValueError("该物品的使用效果尚未开放")
            if row["amount"] == 1:
                db.execute("DELETE FROM inventory WHERE player=? AND item=?", (player_id, item))
            else:
                db.execute("UPDATE inventory SET amount=amount-1 WHERE player=? AND item=?", (player_id, item))
            if position is not None:
                db.execute("""INSERT INTO positions(player,x,y) VALUES(?,?,?)
                              ON CONFLICT(player) DO UPDATE SET x=excluded.x,y=excluded.y""",
                           (player_id, *position))
            return self._play_state(db, role)

    def update_settings(self, account, player, values):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            role = self._entered_role(db, account, player)
            if values is None:
                db.execute("DELETE FROM system_settings WHERE player=?", (player,))
            else:
                db.executemany("INSERT OR REPLACE INTO system_settings VALUES(?,?,?)",
                               [(player, key, value) for key, value in values.items()])
            return self._play_state(db, role)

    def set_skill_slots(self, account, player, changes):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            role = self._entered_role(db, account, player)
            if changes is None:
                db.execute("DELETE FROM skill_slots WHERE player=?", (player,))
            else:
                learned = {code for code, in db.execute("SELECT skill FROM learned_skills WHERE player=?", (player,))}
                if any(type(pos) is not int or not 1 <= pos <= 7 or type(code) is not int
                       or (code != 0 and code not in learned) for pos, code in changes.items()):
                    raise ValueError("技能键位或技能无效")
                assigned = [(player, pos, code) for pos, code in changes.items() if code]
                if len({code for _, _, code in assigned}) != len(assigned):
                    raise ValueError("同一技能不能重复设置")
                db.executemany("DELETE FROM skill_slots WHERE player=? AND (slot=? OR skill=?)",
                               [(player, pos, code) for pos, code in changes.items()])
                db.executemany("INSERT INTO skill_slots VALUES(?,?,?)", assigned)
            return self._play_state(db, role)

    def client_preferences(self, account, player, changes=None):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if changes else "BEGIN")
            self._entered_role(db, account, player)
            for key, value in (changes or {}).items():
                if value is None:
                    db.execute("DELETE FROM client_preferences WHERE player=? AND key=?", (player, key))
                else:
                    db.execute("INSERT OR REPLACE INTO client_preferences VALUES(?,?,?)", (player, key, value))
            return dict(db.execute("SELECT key,value FROM client_preferences WHERE player=?", (player,)))

    @staticmethod
    def _roles(db, account):
        rows = db.execute("SELECT * FROM roles WHERE account=? ORDER BY id", (account,))
        return [
            dict(playerId=row["id"], name=row["name"], career=row["career"], sex=row["sex"],
                 careerLevel=row["career_level"], level=row["level"], reincarnationLevel=0, vipLevel=0, fightScore=0,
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
                        map=self.scene.copy(), npc=self.npc.copy(),
                        task=self._active_task(db, current["id"]) if current else self.task.copy())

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
        entered = self.clock_ns()
        tick = role["blessing_tick_ns"]
        if not role["online_seen_ns"] or not 0 <= entered - role["online_seen_ns"] <= ONLINE_TIMEOUT_NS:
            tick = entered
        db.execute("UPDATE roles SET entered=?,online_seen_ns=?,blessing_tick_ns=? WHERE id=?",
                   (entered, entered, tick, player))
        profile = dict(playerId=player, username=account, name=name, serverName=SERVER_NAME,
                       sex=role["sex"], speed=self.player_speed, createDt=role["created"], mode=0, status=0,
                       issm=0, platform="local", lastLoginDt=now, onlineDays=1, onlineTime=0,
                       career=role["career"], mainLandLevel=1)
        x, y = self._position(db, player)
        # WelcomeView requests the first pet egg when the player closes it.
        # Emit the first-login marker only while consuming the first entry ticket.
        def timestamp(value):
            return datetime.fromtimestamp(value, GAME_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S.000")

        opened_at = timestamp(self.opened)
        extensions = [dict(type=2, valueInt=role["created"], valueStr=timestamp(role["created"])),
                      dict(type=1, valueInt=self.opened, valueStr=opened_at)]
        if role["entered"] == 0:
            extensions.append(dict(type=7, valueInt=1, valueStr=opened_at))
        return dict(
            entityId=dict(type=1, typeEx=0, typeEx2=0, id=player),
            player=profile, money=dict(self.money, eMoney=self._combat_state(db, role)["eMoney"],
                                       goldBind=onboarding.state(db, player)["goldBind"]),
            pos=dict(map=self.scene["id"], x=x, y=y, rotation=0),
            sesionKey=dict(id=ticket_id, key=secrets.token_urlsafe(24)),
            sysDt=now, playerExtendInfos=extensions, createIp="127.0.0.1",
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
