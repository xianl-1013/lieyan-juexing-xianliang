"""Text channels hosted by the local game service."""

import html
import time
from contextlib import closing


WORLD = 2
NEAR = 13


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS chat_messages (
        id INTEGER PRIMARY KEY, player INTEGER NOT NULL REFERENCES roles(id),
        channel INTEGER NOT NULL, map INTEGER NOT NULL, text TEXT NOT NULL, sent INTEGER NOT NULL
    )""")


def messages(world, account, player, body):
    """Append and read in one transaction, ordered by the server's message IDs."""
    with closing(world._connect()) as db, db:
        db.execute("BEGIN IMMEDIATE" if body else "BEGIN")
        world._entered_role(db, account, player)
        map_id = world.scene["id"]
        if body:
            channel, text = body.get("channel"), body.get("text")
            if type(channel) is not int or channel not in (WORLD, NEAR):
                raise ValueError("请选择世界或附近频道")
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 256:
                raise ValueError("请输入 1 至 256 个字符")
            text = text.strip()
            if any(ord(c) < 32 for c in text):
                raise ValueError("聊天内容包含无效字符")
            db.execute("INSERT INTO chat_messages(player,channel,map,text,sent) VALUES(?,?,?,?,?)",
                       (player, channel, map_id, text, int(time.time())))
        rows = db.execute("""SELECT m.id,m.channel,m.player AS playerId,r.name,r.career,r.sex,
                                    r.level,r.career_level AS careerLevel,
                                    m.text,m.sent AS time,m.map AS mapId
                             FROM chat_messages m JOIN roles r ON r.id=m.player
                             WHERE m.channel=? OR m.map=? ORDER BY m.id DESC LIMIT ?""",
                          (WORLD, map_id, world.chat_history_limit))
        return [dict(row) for row in rows][::-1]


def cocos_message(protocol, row):
    payload = protocol.empty_field("Message_Game_SChatMsg")
    head = dict(career=row["career"], sex=row["sex"], avatarFashion=0, headFashion=0, customizeHead=0)
    payload.update(playerId=row["playerId"], serverId=1, playerName=row["name"], serverName="贤良测试服",
                   sex=row["sex"], career=row["career"], level=row["level"], careerLevel=row["careerLevel"],
                   chatType=row["channel"],
                   content=html.escape(row["text"], quote=False), chatDt=row["time"], items=[],
                   chatNearType=4 if row["channel"] == NEAR else 0, labelMap={}, headInfo=head)
    return payload
