"""Original 209018 Android new-player gifts and their role-scoped claim state."""

import json
import time
from contextlib import closing
from pathlib import Path


class Onboarding:
    def __init__(self, tables, items=None):
        tables = Path(tables)
        source = json.loads((tables / "t_new_player_gift_config.json").read_bytes())
        if items is None:
            items = json.loads((tables / "t_item.json").read_bytes())
        privileges = json.loads((tables / "t_privilege.json").read_bytes())
        constants = json.loads((tables / "t_const.json").read_bytes())
        (egg, count, bound), = constants["493"]["const_value_str"]
        if count != 1 or bound != 1 or items[str(egg)]["q_type"] != 334:
            raise ValueError("首枚宠物蛋配置无效")
        self.first_egg = egg
        self.hatch_seconds = items[str(egg)]["q_param3"]
        self.rewards = {}
        self.stack_limits = {}
        self.inventory_items = self.stack_limits.keys()
        for key, gift in source.items():
            if not key.isdecimal():
                continue
            rewards = []
            for item, count, bound, *jobs in gift["q_reward"]:
                row = items[str(item)]
                if bound or len(jobs) > 1:
                    raise ValueError(f"不支持的新手礼包奖励格式: {item}")
                job = jobs[0] if jobs else None
                if row["q_type"] == 84:
                    code = row["q_param1"]
                    group, level = divmod(code, 100)
                    reward = ("privilege", (group, level, privileges[str(code)]["q_effect"]), count, job)
                elif row["q_type"] == 2:
                    if row["q_param1"] != 4:
                        raise ValueError(f"不支持的新手礼包货币: {item}")
                    reward = ("goldBind", item, count, job)
                else:
                    self.stack_limits[item] = row["q_merge"]
                    reward = ("item", item, count, job)
                rewards.append(reward)
            self.rewards[gift["q_id"]] = rewards


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS new_player_gifts (
        player INTEGER NOT NULL REFERENCES roles(id), gift INTEGER NOT NULL,
        privilege_group INTEGER NOT NULL, privilege_level INTEGER NOT NULL, effect INTEGER NOT NULL,
        PRIMARY KEY(player,gift)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS role_bound_gold (
        player INTEGER PRIMARY KEY REFERENCES roles(id), amount INTEGER NOT NULL CHECK(amount >= 0)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS first_pet_hatches (
        player INTEGER PRIMARY KEY REFERENCES roles(id), code INTEGER NOT NULL,
        start_dt INTEGER NOT NULL, ready_dt INTEGER NOT NULL
    )""")


def state(db, player):
    claimed = []
    privileges = {}
    effects = {}
    for gift, group, level, effect in db.execute(
        """SELECT gift,privilege_group,privilege_level,effect FROM new_player_gifts
           WHERE player=? ORDER BY gift""", (player,)
    ):
        claimed.append(gift)
        privileges[group] = max(privileges.get(group, 0), level)
        effects[gift] = effect
    balance = db.execute("SELECT amount FROM role_bound_gold WHERE player=?", (player,)).fetchone()
    egg = db.execute("SELECT code,start_dt,ready_dt FROM first_pet_hatches WHERE player=?", (player,)).fetchone()
    hatch = dict(posId=1, code=egg[0], startDt=egg[1], readyDt=egg[2]) if egg else None
    return dict(claimed=claimed, privileges=privileges, effects=effects, goldBind=balance[0] if balance else 0,
                firstEgg=hatch)


def claim(world, account, player, gift):
    if type(gift) is not int or gift not in world.onboarding.rewards:
        raise ValueError("新手礼包编号无效")
    with closing(world._connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        role = world._entered_role(db, account, player)
        if db.execute("SELECT 1 FROM new_player_gifts WHERE player=? AND gift=?", (player, gift)).fetchone():
            return world._play_state(db, role)
        stacks = dict(db.execute("SELECT item,amount FROM inventory WHERE player=?", (player,)))
        privilege = None
        for kind, value, amount, job in world.onboarding.rewards[gift]:
            if job is not None and job != role["career"]:
                continue
            if kind == "privilege":
                privilege = value
            elif kind == "goldBind":
                db.execute("""INSERT INTO role_bound_gold(player,amount) VALUES(?,?)
                              ON CONFLICT(player) DO UPDATE SET amount=amount+excluded.amount""", (player, amount))
            else:
                if value not in stacks and len(stacks) >= world.bag_capacity:
                    raise ValueError("行囊空位不足")
                stacks[value] = stacks.get(value, 0) + amount
                if stacks[value] > world.onboarding.stack_limits[value]:
                    raise ValueError("行囊中该道具已达到单格堆叠上限")
                db.execute("""INSERT INTO inventory(player,item,amount) VALUES(?,?,?)
                              ON CONFLICT(player,item) DO UPDATE SET amount=amount+excluded.amount""",
                           (player, value, amount))
        if privilege is None:
            raise ValueError("新手礼包缺少特权配置")
        db.execute("""INSERT INTO new_player_gifts(player,gift,privilege_group,privilege_level,effect)
                      VALUES(?,?,?,?,?)""", (player, gift, *privilege))
        return world._play_state(db, role)


def claim_first_egg(world, account, player):
    """The first bound egg goes straight to hatch slot 1, never through the bag."""
    with closing(world._connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        role = world._entered_role(db, account, player)
        now = int(time.time())
        db.execute("""INSERT INTO first_pet_hatches(player,code,start_dt,ready_dt) VALUES(?,?,?,?)
                      ON CONFLICT(player) DO NOTHING""",
                   (player, world.onboarding.first_egg, now, now + world.onboarding.hatch_seconds))
        return world._play_state(db, role)


def messages(protocol, previous, current, *, inventory_frames=()):
    """Emit the observed privilege, wallet, inventory and claim-list messages in order."""
    new = current["onboarding"]
    old = previous["onboarding"] if previous is not None else None
    newly_claimed = [gift for gift in new["claimed"] if old is not None and gift not in old["claimed"]]
    for gift in newly_claimed:
        yield protocol.push(12146, 21013, "Message_Public_SCommonMsg",
                            dict(value=new["effects"][gift], valueEx=0, valueStr="", jsStr=""))
    if old is None or new["privileges"] != old["privileges"]:
        yield protocol.push(12145, 20402, "Message_Public_SDictIntInt", {"ii": new["privileges"]})
    if old is not None and new["goldBind"] != old["goldBind"]:
        change = dict(unit=4, amount=new["goldBind"], change=new["goldBind"] - old["goldBind"])
        yield protocol.push(12003, 20105, "Message_Public_SClientMoneyChange",
                            dict(code=363, codeJson="", moneyChanges=[change]))
    yield from inventory_frames
    if old is None or newly_claimed:
        claimed = json.dumps(new["claimed"], separators=(",", ":")) if new["claimed"] else ""
        yield protocol.push(12319, 21013, "Message_Public_SCommonMsg",
                            dict(value=0, valueEx=0, valueStr=claimed, jsStr=""))
    egg = new["firstEgg"]
    if old is None or egg != old["firstEgg"]:
        hatch = {k: egg[k] for k in ("posId", "code", "startDt")} if egg else None
        if old is None:
            yield protocol.push(15321, 12110, "Message_Game_SSingleString", {"value": "[1]"})
            yield protocol.push(15322, 12325, "Message_Game_SPetHatchLsit", {"hatchList": [hatch] if egg else []})
        elif hatch:
            yield protocol.push(15323, 12324, "Message_Game_SPetHatch", hatch)
        yield protocol.push(15330, 21013, "Message_Public_SCommonMsg",
                            dict(value=egg["readyDt"] if egg else 0, valueEx=0, valueStr="", jsStr=""))
