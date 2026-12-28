"""209018 RPC payloads and the loopback development transport."""

import csv
import io
import struct


NUMBERS = {
    "Message_Int": "<i", "Message_CDateTime": "<i", "Message_Long64": "<q",
    "Message_Byte": "<B", "Message_Bool": "<?", "Message_Short": "<h",
    "Message_Public_EEntityAttribute": "<h",
}
SEQUENCES = {
    "Message_Login_SeqMyRole": "Message_Login_SMyRole",
    "Message_Public_SeqUrl": "Message_Public_SUrl",
    "Message_Game_SeqSPlayerExtendInfo": "Message_Game_SPlayerExtendInfo",
    "Message_Public_SeqAttributeUpdate": "Message_Public_SAttributeUpdate",
    "Message_Game_SeqSPlayerTaskInfo": "Message_Game_SPlayerTaskInfo",
}
METHODS = {
    "ILogin.login", "ILogin.enterCreateRoleScene", "ILogin.createFirstRole",
    "ILoginGame.loginGame", "IKeepActive.keepActive",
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
    def __init__(self, root):
        with (root / "消息结构.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = csv.reader(f)
            next(rows)
            self.fields = {r[1]: [field.split() for field in r[3].split(" | ")] for r in rows}
        self.signatures = {"IKeepActive.keepActive": ([], [])}
        with (root / "RPC方法.csv").open(encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                name = row[1] + "." + row[2]
                if name in METHODS:
                    inputs = row[4].split(" | ") if row[4] else []
                    outputs = [part.split(": ")[1] for part in row[5].split(" | ") if part]
                    self.signatures[name] = inputs, outputs
        if set(self.signatures) != METHODS:
            raise RuntimeError("209018 登录接口清单不完整")

    def read_field(self, stream, kind):
        if kind in NUMBERS:
            return stream.number(NUMBERS[kind])
        if kind == "Message_String":
            return stream.string()
        if kind == "Message_Public_DictStrStr":
            return {stream.string(): stream.string() for _ in range(stream.size())}
        return {key: self.read_field(stream, ty) for key, ty in self.fields[kind]}

    def write_field(self, kind, value):
        if kind in NUMBERS:
            return struct.pack(NUMBERS[kind], value)
        if kind == "Message_String":
            return string(value)
        if kind == "Message_Public_DictIntInt":
            return size(len(value)) + b"".join(struct.pack("<ii", k, v) for k, v in value.items())
        if kind == "Message_Public_DictIntLong":
            return size(len(value)) + b"".join(struct.pack("<iq", k, v) for k, v in value.items())
        if kind == "Message_Public_MapSRoleSkill" and not value:
            return size(0)
        if kind in SEQUENCES:
            return size(len(value)) + b"".join(self.write_field(SEQUENCES[kind], v) for v in value)
        return b"".join(self.write_field(ty, value[k]) for k, ty in self.fields[kind])

    def scene_messages(self, state, models, task):
        def push(command, type_id, kind, value):
            message = b"\x04" + size(command) + b"\0\0" + size(type_id) + self.write_field(kind, value)
            body = size(len(message)) + message
            return struct.pack("<Bi", 0, len(body)) + body

        player, pos = state["player"], state["pos"]
        base = {name: "" if ty == "Message_String" else 0
                for name, ty in self.fields["Message_Public_SFightRoleBaseInfo"]}
        base.update(serverId=1, playerId=player["playerId"], name=player["name"],
                    roleUid=str(player["playerId"]), sex=player["sex"], career=player["career"],
                    level=1, maxLife=100, currentLife=100, currentMag=20)
        fight = dict(fightRoleBaseInfo=base, fightAttribute=dict(isLogin=True, buffType=0, attrMap={}),
                     roleSkillMap={}, skillPos={})
        position = dict(updateCode=2, mapCode=pos["map"], point=pos)
        appearance = dict(code=0, updates=[dict(attribute=key, value=value, valueStr="")
                                           for key, value in models.items()])
        tasks = [] if task["done"] else [dict(code=task["id"], status=1, isNew=False, conditions={})]
        return (push(12011, 20203, "Message_Public_SClientFightRole", fight),
                push(12010, 20102, "Message_Public_SSeqAttributeUpdate", appearance),
                # ESystemSetClickMove enables pathfinding when the player taps the ground.
                push(20514, 20402, "Message_Public_SDictIntInt", {"ii": {602: 1}}),
                push(12005, 21031, "Message_Public_SMapUpdate", position),
                push(12091, 12062, "Message_Game_SPlayerTaskList", dict(list=tasks)))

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
