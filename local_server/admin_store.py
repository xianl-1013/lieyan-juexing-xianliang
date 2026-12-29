"""Persistent administration identity, audit history and read-only game queries."""

import hashlib
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path


class AdminStore:
    def __init__(self, path, game_db):
        self.path = Path(path).resolve()
        self.game_db = Path(game_db).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS admins(
                    name TEXT PRIMARY KEY, salt BLOB NOT NULL, verifier BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions(
                    token_hash TEXT PRIMARY KEY, name TEXT NOT NULL,
                    csrf TEXT NOT NULL, expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS operations(
                    request_id TEXT PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
                    target TEXT NOT NULL, status TEXT NOT NULL, result TEXT NOT NULL,
                    created REAL NOT NULL, updated REAL NOT NULL
                );
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def initialized(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM admins LIMIT 1").fetchone() is not None

    def setup(self, name, password):
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_]{3,32}", name):
            raise ValueError("管理员名称需要 3 至 32 位字母、数字或下划线")
        if not isinstance(password, str) or not 12 <= len(password) <= 128:
            raise ValueError("管理员密码需要 12 至 128 个字符")
        salt = secrets.token_bytes(16)
        verifier = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM admins LIMIT 1").fetchone():
                raise ValueError("管理员已建立，请登录")
            db.execute("INSERT INTO admins VALUES(?,?,?)", (name, salt, verifier))

    def login(self, name, password):
        if not isinstance(name, str) or not isinstance(password, str) or len(password) > 128:
            raise ValueError("管理员账号或密码有误")
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT salt,verifier FROM admins WHERE name=?", (name,)).fetchone()
            salt = row["salt"] if row else bytes(16)
            verifier = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
            if row is None or not secrets.compare_digest(verifier, row["verifier"]):
                raise ValueError("管理员账号或密码有误")
            token = secrets.token_urlsafe(32)
            csrf = secrets.token_urlsafe(24)
            db.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
            db.execute("INSERT INTO sessions VALUES(?,?,?,?)",
                       (hashlib.sha256(token.encode()).hexdigest(), name, csrf, time.time() + 28800))
        return token, {"name": name, "csrf": csrf}

    def session(self, token):
        digest = hashlib.sha256(token.encode()).hexdigest()
        with closing(self.connect()) as db:
            row = db.execute("SELECT name,csrf FROM sessions WHERE token_hash=? AND expires>?",
                             (digest, time.time())).fetchone()
        return dict(row) if row else None

    def logout(self, token):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM sessions WHERE token_hash=?",
                       (hashlib.sha256(token.encode()).hexdigest(),))

    def begin(self, request_id, actor, action, target):
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{12,80}", request_id):
            raise ValueError("操作请求标识无效，请刷新后重试")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT * FROM operations WHERE request_id=?", (request_id,)).fetchone()
            if previous:
                if (previous["actor"], previous["action"], previous["target"]) != (actor, action, target):
                    raise ValueError("请求标识已用于其他操作")
                return dict(previous)
            now = time.time()
            db.execute("INSERT INTO operations VALUES(?,?,?,?,?,?,?,?)",
                       (request_id, actor, action, target, "running", "{}", now, now))
        return None

    def finish(self, request_id, status, result):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE operations SET status=?,result=?,updated=? WHERE request_id=?",
                       (status, json.dumps(result, ensure_ascii=False), time.time(), request_id))

    def recover_operations(self):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE operations SET status='unknown',result=?,updated=? WHERE status='running'",
                       (json.dumps({"message": "后台曾重启，请核对实际状态后再操作"}, ensure_ascii=False), time.time()))

    def history(self):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM operations ORDER BY created DESC LIMIT 80").fetchall()
        return [{**dict(row), "result": json.loads(row["result"])} for row in rows]

    def players(self, query=""):
        if not self.game_db.is_file():
            return {"accounts": [], "roles": []}
        with closing(sqlite3.connect(self.game_db.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            pattern = "%" + query[:80].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            roles = db.execute("""
                SELECT r.id,r.account,r.name,r.career,r.sex,r.level,r.created,r.entered,
                       p.x,p.y
                FROM roles r LEFT JOIN positions p ON p.player=r.id
                WHERE r.account LIKE ? ESCAPE '\\' OR r.name LIKE ? ESCAPE '\\'
                ORDER BY r.entered DESC,r.id DESC LIMIT 200
            """, (pattern, pattern)).fetchall()
            accounts = db.execute("""
                SELECT a.name,COUNT(r.id) AS role_count,MAX(r.entered) AS last_entered
                FROM accounts a LEFT JOIN roles r ON r.account=a.name
                WHERE a.name LIKE ? ESCAPE '\\'
                GROUP BY a.name ORDER BY a.name LIMIT 200
            """, (pattern,)).fetchall()
        return {"accounts": [dict(row) for row in accounts], "roles": [dict(row) for row in roles]}

    def player_counts(self):
        if not self.game_db.is_file():
            return {"accounts": 0, "roles": 0}
        with closing(sqlite3.connect(self.game_db.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            return {table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in ("accounts", "roles")}

    def backups(self):
        directory = self.game_db.parent / "backups"
        if not directory.is_dir():
            return []
        return [{"name": f.name, "size": f.stat().st_size, "created": f.stat().st_mtime}
                for f in sorted(directory.glob("world-*.sqlite3"), reverse=True)[:100]]

    def backup(self, request_id):
        if not self.game_db.is_file():
            raise ValueError("游戏数据库尚未创建")
        directory = self.game_db.parent / "backups"
        directory.mkdir(exist_ok=True)
        path = directory / ("world-" + time.strftime("%Y%m%d-%H%M%S") + "-" + request_id + ".sqlite3")
        staging = path.with_suffix(".sqlite3.partial")
        with closing(sqlite3.connect(self.game_db.as_uri() + "?mode=ro", uri=True)) as source:
            # Exclusive file creation prevents overwriting a previous backup.
            with staging.open("xb"):
                pass
            with closing(sqlite3.connect(staging)) as destination:
                source.backup(destination)
                if destination.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("备份完整性检查失败，请查看操作记录")
        if path.exists():
            raise RuntimeError("备份文件已存在，请核对操作记录")
        staging.rename(path)
        return {"message": "存档备份完成，完整性检查通过", "name": path.name, "size": path.stat().st_size}
