"""209018 RPC payloads and the loopback development transport."""

import csv
import io
import struct

import onboarding


NUMBERS = {
    "Message_Int": "<i", "Message_CDateTime": "<i", "Message_Long64": "<q",
    "Message_Byte": "<B", "Message_Bool": "<?", "Message_Short": "<h", "Message_Double": "<d",
    "Message_Public_EEntityAttribute": "<h",
    "Message_Public_EPlayerItemPosType": "<B",
    "Message_Public_EPlayerFriendType": "<B",
}
SEQUENCES = {
    "Message_Login_SeqMyRole": "Message_Login_SMyRole",
    "Message_Public_SeqUrl": "Message_Public_SUrl",
    "Message_Game_SeqSPlayerExtendInfo": "Message_Game_SPlayerExtendInfo",
    "Message_Public_SeqAttributeUpdate": "Message_Public_SAttributeUpdate",
    "Message_Public_SeqSAttributeUpdateEx": "Message_Public_SAttributeUpdateEx",
    "Message_Game_SeqSPlayerTaskInfo": "Message_Game_SPlayerTaskInfo",
    "Message_Game_SeqPlayerItemUpdate": "Message_Game_SPlayerItemUpdate",
    "Message_Public_SeqPlayerItem": "Message_Public_SPlayerItem",
    "Message_Public_SeqMoneyChange": "Message_Public_SMoneyChange",
    "Message_Public_SeqInt": "Message_Int", "Message_Public_SetInt": "Message_Int",
    "Message_Public_SeqString": "Message_String",
    "Message_Game_SeqSChatMsg": "Message_Game_SChatMsg",
    "Message_Public_SeqHextechSettlementPlayer": "Message_Public_SHextechSettlementPlayer",
    "Message_Public_SeqSFriendInfo": "Message_Public_SFriendInfo",
    "Message_Game_SeqSPetHatch": "Message_Game_SPetHatch",
}
MAPS = {
    "Message_Public_DictIntInt": ("Message_Int", "Message_Int"),
    "Message_Public_DictIntLong": ("Message_Int", "Message_Long64"),
    "Message_Public_DictShortLong": ("Message_Short", "Message_Long64"),
    "Message_Public_DictShortInt": ("Message_Short", "Message_Int"),
    "Message_Public_DictIntStr": ("Message_Int", "Message_String"),
    "Message_Public_DictStrStr": ("Message_String", "Message_String"),
    "Message_Public_MapSRoleSkill": ("Message_Int", "Message_Public_SRoleSkill"),
}
METHODS = {
    "ILogin.login", "ILogin.enterCreateRoleScene", "ILogin.createFirstRole",
    "ILoginGame.loginGame", "IKeepActive.keepActive",
}
GAME_METHODS = {
    "IMap.move", "IMap.stopMove", "IMap.pass", "ITask.talkToNpc", "ITask.finish", "ITask.get",
    "IBag.getBag", "IBag.tidy", "IBag.use", "IBag.use2", "IBag.moveItems",
    "IFight.enableSkill", "IFight.operLifeNpc", "IPlayer.systemSet", "IPlayer.resetSystemSet",
    "IFight.setSkillPos", "IFight.resetSkillPos", "IOperation.getClientData", "IOperation.saveClientData",
    "IOperation.saveClientDataMap", "IOperation.deleteClientData",
    "IPlayer.chat", "IFight.checkSystemTime", "IPlayer.getNewPlayerGift",
    "IFriend.getList", "IGuaji.setAutoCruiseStatus", "IPet.getFirstPetEgg",
}


def size(n):
    return bytes([n]) if n < 255 else struct.pack("<Bi", 255, n)


def string(value):
    raw = value.encode("utf-8")
    return size(len(raw)) + raw


class Reader(io.BytesIO):
    def take(self, length):
        data = self.read(length)
        if len(data) != length:
            raise ValueError("请求数据不完整")
        return data

    def number(self, fmt):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def size(self):
        length = self.number("<B")
        if length == 255:
            length = self.number("<i")
        if not 0 <= length <= 65535:
            raise ValueError("数据长度超限")
        return length

    def string(self):
        return self.take(self.size()).decode("utf-8")


def original_request(packet):
    frame = Reader(packet)
    if frame.number("<B") != 18 or frame.number("<i") != len(packet) - 5:
        raise ValueError("游戏包头无效")
    mask = frame.take(3)
    body = Reader(bytes(value ^ mask[i % 3] for i, value in enumerate(frame.read())))
    length = body.size()
    if length != len(body.getbuffer()) - body.tell() or body.number("<B") != 0:
        raise ValueError("游戏请求长度或类型无效")
    request_id = body.number("<i")
    if body.number("<B") != 1:
        raise ValueError("游戏请求标记无效")
    method = body.string() + "." + body.string()
    if body.take(5) != bytes(5):
        raise ValueError("游戏请求保留字段无效")
    return request_id, method, body


def invocation_reply(request_id, status, payload):
    message = struct.pack("<BiB5x", 1, request_id, status) + payload
    body = size(len(message)) + message
    return struct.pack("<Bi", 0, len(body)) + body


class Protocol:
    def __init__(self, root, *, gameplay=False):
        with (root / "消息结构.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = csv.reader(f)
            next(rows)
            self.fields = {r[1]: [field.split() for field in r[3].split(" | ")] for r in rows}
        self.signatures = {"IKeepActive.keepActive": ([], [])}
        methods = METHODS | GAME_METHODS if gameplay else METHODS
        if "Message_Game_SPetHatch" not in self.fields:
            methods = methods - {"IPet.getFirstPetEgg"}
        with (root / "RPC方法.csv").open(encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                name = row[1] + "." + row[2]
                if name in methods:
                    inputs = row[4].split(" | ") if row[4] else []
                    outputs = [part.split(": ")[1] for part in row[5].split(" | ") if part]
                    self.signatures[name] = inputs, outputs
        if set(self.signatures) != methods:
            raise RuntimeError("游戏接口清单不完整")
        # 209018 Regist.ts inserts SDictDictIntInt at 20414.
        self.preferences_type = 20415 if self.signatures["ILogin.enterCreateRoleScene"][0] else 20414

    def empty_field(self, kind):
        if kind in NUMBERS:
            return 0
        if kind == "Message_String":
            return ""
        if kind in MAPS:
            return {}
        if kind in SEQUENCES:
            return []
        return {key: self.empty_field(ty) for key, ty in self.fields[kind]}

    def read_field(self, stream, kind):
        if kind in NUMBERS:
            return stream.number(NUMBERS[kind])
        if kind == "Message_String":
            return stream.string()
        if kind in MAPS:
            key_type, value_type = MAPS[kind]
            return {self.read_field(stream, key_type): self.read_field(stream, value_type)
                    for _ in range(stream.size())}
        if kind in SEQUENCES:
            return [self.read_field(stream, SEQUENCES[kind]) for _ in range(stream.size())]
        return {key: self.read_field(stream, ty) for key, ty in self.fields[kind]}

    def write_field(self, kind, value):
        if kind in NUMBERS:
            return struct.pack(NUMBERS[kind], value)
        if kind == "Message_String":
            return string(value)
        if kind in MAPS:
            key_type, value_type = MAPS[kind]
            return size(len(value)) + b"".join(self.write_field(key_type, k) + self.write_field(value_type, v)
                                               for k, v in value.items())
        if kind in SEQUENCES:
            return size(len(value)) + b"".join(self.write_field(SEQUENCES[kind], v) for v in value)
        return b"".join(self.write_field(ty, value[k]) for k, ty in self.fields[kind])

    def push(self, command, type_id, kind, value):
        payload = self.write_field(kind, value) if kind is not None else b""
        message = b"\x04" + size(command) + b"\0\0" + size(type_id) + payload
        body = size(len(message)) + message
        return struct.pack("<Bi", 0, len(body)) + body

    @staticmethod
    def skill_payload(skill, config):
        row = config[skill["id"]]
        return dict(skillCode=skill["id"], level=skill["level"], exp=0, attrLevels=[],
                    lastUseTime=0, canRelease=1, pos=0, targetNum=row.get("target_num", 1), cd=row.get("cd", 0))

    @staticmethod
    def item_payload(player, item, pos_type, amount):
        uid = ("2:" if pos_type == 2 else "") + str(item)
        return dict(playerId=player, roleUid=str(player), uid=uid, itemCode=item, unbind=0, itemAmount=amount,
                    posType=pos_type, jsStr="{}", posTypeEx=0, createDt=0, limitTime=0, endDt=0)

    def inventory_messages(self, before, state):
        updates = []
        player = state["playerId"]
        for key, pos_type, capacity in (("bag", 0, state["bagCapacity"]), ("warehouse", 2, state["warehouseCapacity"])):
            new = {row["id"]: row["amount"] for row in state[key]}
            if before is None:
                yield self.push(12020, 12006, "Message_Game_SBag", dict(posType=pos_type, capacity=capacity,
                                playerItems=[self.item_payload(player, k, pos_type, v) for k, v in new.items()]))
                continue
            old = {row["id"]: row["amount"] for row in before[key]}
            for item in sorted(old.keys() | new.keys()):
                count, original = new.get(item, 0), old.get(item, 0)
                if count != original:
                    updates.append(dict(updateType=2 if not count else (4 if original else 1),
                                        updateAmount=count-original,
                                        playerItem=self.item_payload(player, item, pos_type, count)))
        if before is None:
            yield self.push(12020, 12006, "Message_Game_SBag", dict(posType=1, capacity=0, playerItems=[]))
        if updates:
            yield self.push(12001, 12001, "Message_Game_SSeqPlayerItemUpdate", dict(code=0, playerItemUpdates=updates))

    def task_messages(self, before, state):
        task = state["task"]
        updates = []
        if before and not before["task"]["done"] and (before["task"]["id"] != task["id"] or task["done"]):
            updates.append(dict(code=before["task"]["id"], status=5, isNew=False, conditions={}))
        if not task["done"] and (not before or task != before["task"]):
            # Both tasks have no objectives. Npc.check_task opens the claim panel for Finish (2).
            updates.append(dict(code=task["id"], status=2,
                                isNew=bool(before and before["task"]["id"] != task["id"]), conditions={}))
        if before is None or before["completedTasks"] != state["completedTasks"]:
            yield self.push(12098, 20401, "Message_Public_SSeqInt", dict(si=state["completedTasks"]))
        if before is None or updates:
            yield self.push(12091, 12062, "Message_Game_SPlayerTaskList", dict(list=updates))

    def scene_messages(self, state, models, play, skill_info, preferences):

        player, pos = state["player"], state["pos"]
        opening = {**play, **play.get("loginSnapshot", {})}
        base = self.empty_field("Message_Public_SFightRoleBaseInfo")
        base.update(serverId=1, playerId=player["playerId"], name=player["name"],
                    roleUid=str(player["playerId"]), sex=player["sex"], career=player["career"],
                    level=opening["level"], careerLevel=opening["careerLevel"],
                    experience=opening["experience"], fightScore=opening.get("fightScore", 0),
                    maxLife=opening["maxLife"], currentLife=opening["life"], currentMag=opening["mag"])
        # RoleData reads max magic from EFightAttrMag (63) in this same map.
        fight = dict(fightRoleBaseInfo=base, fightAttribute=dict(isLogin=True, buffType=0, attrMap=opening["attributes"]),
                     roleSkillMap={s["id"]: self.skill_payload(s, skill_info) for s in play["skills"]},
                     skillPos=play["skillSlots"])
        position = dict(updateCode=2, mapCode=pos["map"], point=pos)
        # EntityUpdate uses 15 for role level, 20 for base level and 33 for career ascension.
        attributes = {**models, 15: play["level"], 20: play["baseLevel"], 22: play["speed"], 33: play["careerLevel"]}
        appearance = dict(code=0, updates=[dict(attribute=key, value=value, valueStr="")
                                           for key, value in attributes.items()])
        return (self.push(12011, 20203, "Message_Public_SClientFightRole", fight),
                self.push(12010, 20102, "Message_Public_SSeqAttributeUpdate", appearance),
                *self.combat_changes(opening, play, login=True),
                *(onboarding.messages(self, None, play) if self.preferences_type == 20415 else ()),
                self.push(20514, 20402, "Message_Public_SDictIntInt", {"ii": play["settings"]}),
                self.push(23151, self.preferences_type, "Message_Public_SDictStrStr", {"ss": preferences}),
                *self.inventory_messages(None, play),
                self.push(12130, 20103, "Message_Public_SAttribute",
                          {"value": 0, "valueStr": ",".join(map(str, play["openSystems"]))}),
                self.push(12008, 0, None, None),
                self.push(12005, 21031, "Message_Public_SMapUpdate", position),
                *self.vital_changes(opening, play),
                *self.task_messages(None, play))

    def combat_changes(self, before, play, *, login=False):
        old, new = before["attributes"], play["attributes"]
        # The original client merges only the keys present in this update.
        delta = {k: new.get(k, 0) for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
        if delta:
            yield self.push(12015, 20201, "Message_Public_SClientAttribute",
                            dict(isLogin=login, buffType=0, attrMap=delta))
        ext = [dict(attribute=key, value=play[field]) for key, field in
               ((32, "maxLife"), (28, "fightScore"))
               if field in play and before.get(field) != play[field]]
        if ext:
            yield self.push(12014, 20107, "Message_Public_SSeqSAttributeUpdateEx", dict(code=0, updates=ext))

    def vital_changes(self, before, play):
        if play["life"] != before["life"]:
            yield self.push(10012, 10011, "Message_BroadCast_SLifeUpdateBroadcast",
                            dict(entityId=f"1_0_0_{play['playerId']}", currentLife=play["life"]))
        if play["maxMag"] != before["maxMag"]:
            yield self.push(12014, 20107, "Message_Public_SSeqSAttributeUpdateEx",
                            dict(code=0, updates=[dict(attribute=57, value=play["maxMag"])]))
        if play["mag"] != before["mag"]:
            yield self.push(21136, 12078, "Message_Game_SSingleLong", dict(val=play["mag"]))

    def progress_messages(self, before, play, events):
        if "experienceAwarded" in before and "experienceAwarded" in play:
            total = play["experienceAwarded"] - before["experienceAwarded"]
            if total > sum(e["addExp"] for e in events):
                # A sibling HTTP server sharing SQLite may have settled earlier seconds.
                # Its intermediate balances are unavailable; report one exact net award.
                events = [dict(level=play["level"], baseLevel=play["baseLevel"], exp=play["experience"],
                               addExp=total, rate=0, updateCode=356)]
        last = before
        for index, state in enumerate((*events, play)):
            fields = [(key, state[field]) for key, field in ((15, "level"), (20, "baseLevel"), (33, "careerLevel"))
                      if field in state and state[field] != last[field]]
            if fields:
                yield self.push(12010, 20102, "Message_Public_SSeqAttributeUpdate",
                                dict(code=0, updates=[dict(attribute=k, value=v, valueStr="") for k, v in fields]))
            if index == max(0, len(events) - 1):
                yield from self.combat_changes(before, play)
            if index < len(events):
                yield self.push(21108, 21132, "Message_Public_SExpUpdate", state)
                last = dict(last, level=state["level"], baseLevel=state["baseLevel"])
        yield from self.vital_changes(before, play)

    def invoke(self, world, account, packet, entered=None):
        # The development client adds its own request ID and method before the
        # unmodified argument bytes written by the recovered RPC module.
        stream = Reader(packet)
        request_id = stream.number("<i")
        try:
            method = stream.string()
            if method not in self.signatures:
                raise ValueError("未知本地接口")
            inputs, outputs = self.signatures[method]
            args = [self.read_field(stream, ty) for ty in inputs]
            if stream.read(1):
                raise ValueError("请求存在多余字段")
            result = world.call(account, method, args)
            payload = b"".join(self.write_field(ty, v) for ty, v in zip(outputs, result, strict=True))
            if entered and method == "ILoginGame.loginGame":
                entered(result[0]["player"]["playerId"])
            status = 0
        except ValueError as exc:
            status = 2
            payload = string(str(exc)) + struct.pack("<i", 1)

        # NetMessageReader reads a five-byte packet header, a variable-size
        # message length and an invoke result with five reserved bytes.
        return invocation_reply(request_id, status, payload)
