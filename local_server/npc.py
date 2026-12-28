"""Biqi NPC destinations, dialogue and the 209018 healer."""

import re
import time
from contextlib import closing
from html import unescape


# HotRadiusController.npcShowBtnDis, in Euclidean tile coordinates.
TALK_RADIUS = 2.5


def plain(value):
    text = re.sub(r"<br\s*/?>", "\n", value or "", flags=re.I)
    return unescape(re.sub(r"</?[a-z][^>]*>", "", text, flags=re.I)).strip()


def map_catalog(rows, maps, map_id):
    catalog = {}
    for row in rows.values():
        if row.get("q_map") != map_id:
            continue
        entry = dict(id=row["q_id"], name=row["q_name"].strip(), x=row["q_pos_x"], y=row["q_pos_y"],
                     text=plain(row.get("q_dialog")), button=plain(row.get("q_button_text")) or "关闭")
        target = maps.get(str(row.get("q_delivery_map")))
        if target:
            entry["destination"] = dict(id=target["q_id"], name=target["q_name"],
                                        description=plain(row.get("q_delivery_text")),
                                        condition=plain(row.get("q_show_condition")))
        catalog[entry["id"]] = entry
    return catalog


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS role_vitals (
            player INTEGER PRIMARY KEY REFERENCES roles(id),
            life INTEGER NOT NULL CHECK(life >= 0 AND life <= max_life),
            max_life INTEGER NOT NULL CHECK(max_life > 0),
            emoney INTEGER NOT NULL CHECK(emoney >= 0),
            heal_at INTEGER NOT NULL,
            clears_used INTEGER NOT NULL CHECK(clears_used >= 0)
        )
    """)
    if "applied_life_bonus" not in {row[1] for row in db.execute("PRAGMA table_info(role_vitals)")}:
        db.execute("ALTER TABLE role_vitals ADD COLUMN applied_life_bonus INTEGER NOT NULL DEFAULT 0")


def vitals(db, player, life_bonus):
    row = db.execute("SELECT life,max_life,emoney,heal_at,clears_used,applied_life_bonus FROM role_vitals WHERE player=?",
                     (player,)).fetchone()
    if row is None:
        # Original local profile; the client tables supply the turn bonus.
        maximum = 100 + life_bonus
        return maximum, maximum, 0, 0, 0
    life, saved_max, emoney, heal_at, clears, saved_bonus = row
    maximum = saved_max - saved_bonus + life_bonus
    # Keep the saved health percentage across a change of turn, including death.
    current = max(1, life * maximum // saved_max) if life else 0
    return current, maximum, emoney, heal_at, clears


def lookup(world, npc_id):
    if type(npc_id) is not int or npc_id not in world.npcs:
        raise ValueError("当前地图没有此 NPC")
    return world.npcs[npc_id]


def in_talk_range(x, y, entry):
    return (x-entry["x"])**2 + (y-entry["y"])**2 <= TALK_RADIUS**2


def _nearby(world, db, account, player, npc_id):
    world._entered_role(db, account, player)
    entry = lookup(world, npc_id)
    x, y = world._position(db, player)
    if not in_talk_range(x, y, entry):
        raise ValueError(f"请先走到{entry['name']}身边")
    return entry


def _life_bonus(world, db, player):
    role = db.execute("SELECT * FROM roles WHERE id=?", (player,)).fetchone()
    return world._combat_attributes(role)[1] - 100


def _healer(world, db, player, bonus):
    life, maximum, emoney, heal_at, used = vitals(db, player, bonus)
    return dict(life=life, maxLife=maximum, eMoney=emoney, canFreeTime=heal_at,
                canClearCdCount=max(0, world.heal_limit-used), clearCost=world.heal_cost)


def visit(world, account, player, npc_id):
    with closing(world._connect()) as db, db:
        db.execute("BEGIN")
        entry = _nearby(world, db, account, player, npc_id).copy()
        if npc_id == world.healer_id:
            entry["healer"] = _healer(world, db, player, _life_bonus(world, db, player))
        return entry


def heal(world, account, player, mode):
    if type(mode) is not int or mode not in (0, 1, 2):
        raise ValueError("治疗操作无效")
    if mode == 0:
        return visit(world, account, player, world.healer_id)
    with closing(world._connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        entry = _nearby(world, db, account, player, world.healer_id).copy()
        bonus = _life_bonus(world, db, player)
        life, maximum, emoney, heal_at, used = vitals(db, player, bonus)
        now = int(time.time())
        if life >= maximum:
            raise ValueError("已经达到最大血量")
        if mode == 1 and heal_at > now:
            raise ValueError("免费治疗正在冷却")
        if mode == 2:
            if heal_at <= now:
                raise ValueError("免费治疗没有冷却，无需清除")
            if used >= world.heal_limit:
                raise ValueError("清除冷却的剩余次数不足")
            if emoney < world.heal_cost:
                raise ValueError("钻石不足")
            emoney -= world.heal_cost
            used += 1
        db.execute("""UPDATE role_vitals SET life=?,max_life=?,applied_life_bonus=?,emoney=?,heal_at=?,clears_used=?
                      WHERE player=?""", (maximum, maximum, bonus, emoney, now + world.heal_cd, used, player))
        entry["healer"] = _healer(world, db, player, bonus)
        return entry
