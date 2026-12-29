"""Regression checks for the admin entry point and deployment boundaries."""

import asyncio
import json
import sqlite3
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from aiohttp.test_utils import TestClient, TestServer
from aiohttp import ClientSession, web

from admin import create_app, resource_status
from admin_deployment import AMPDeployment, LocalDeployment, TEMPLATES, process_record, validate_amp_url
from admin_store import AdminStore
from service_lock import database_service_lock
from test_environment import DEVICE_NAME, select_device


class AdminTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Keep test artifacts for review. Project instructions prohibit batch deletion.
        self.directory = Path(tempfile.mkdtemp(prefix="xianliang-admin-test-"))
        self.game = self.directory / "world.sqlite3"
        with sqlite3.connect(self.game) as db:
            db.executescript("""
                CREATE TABLE accounts(name TEXT PRIMARY KEY, salt BLOB, verifier BLOB);
                CREATE TABLE roles(id INTEGER PRIMARY KEY, account TEXT, name TEXT,
                  career INTEGER,sex INTEGER,level INTEGER,created INTEGER,entered INTEGER);
                CREATE TABLE positions(player INTEGER PRIMARY KEY,x INTEGER,y INTEGER);
                INSERT INTO accounts VALUES('tester',X'01',X'02');
                INSERT INTO roles VALUES(1,'tester','TestRole',1,1,10,1,1000000000);
                INSERT INTO positions VALUES(1,89,100);
            """)
        self.store = AdminStore(self.directory / "admin/admin.sqlite3", self.game)
        self.client = TestClient(TestServer(create_app(self.store)))
        await self.client.start_server()
        self.headers = {"Host": "127.0.0.1:18394", "Origin": "http://127.0.0.1:18394"}

    async def asyncTearDown(self):
        await self.client.close()

    async def setup_admin(self):
        key = (self.directory / "admin/setup-key.txt").read_text().strip()
        response = await self.client.post("/api/setup", json={
            "setup_key": key, "name": "operator", "password": "Testing-Admin-2026"
        }, headers=self.headers)
        self.assertEqual(response.status, 200, await response.text())
        admin = (await response.json())["admin"]
        self.headers["X-CSRF-Token"] = admin["csrf"]

    async def test_setup_auth_csrf_and_relogin(self):
        response = await self.client.get("/api/players", headers=self.headers)
        self.assertEqual(response.status, 401)
        response = await self.client.post("/api/setup", json={
            "setup_key": "bad", "name": "operator", "password": "Testing-Admin-2026"
        }, headers=self.headers)
        self.assertEqual(response.status, 400)
        await self.setup_admin()
        response = await self.client.get("/api/players?q=tester", headers=self.headers)
        data = await response.json()
        self.assertEqual(data["accounts"][0]["name"], "tester")
        self.assertEqual(data["roles"][0]["x"], 89)
        self.assertNotIn("verifier", json.dumps(data))
        response = await self.client.post("/api/backups", json={"request_id": "test-backup-blocked"},
                                          headers={**self.headers, "X-CSRF-Token": "bad"})
        self.assertEqual(response.status, 403)
        response = await self.client.post("/api/backups", json={"request_id": "test-backup-origin"},
                                          headers={**self.headers, "Origin": "http://evil.invalid"})
        self.assertEqual(response.status, 403)
        response = await self.client.post("/api/logout", json={}, headers=self.headers)
        self.assertEqual(response.status, 200)
        response = await self.client.get("/api/players", headers=self.headers)
        self.assertEqual(response.status, 401)
        response = await self.client.post("/api/login", json={
            "name": "operator", "password": "Testing-Admin-2026"
        }, headers=self.headers)
        self.assertEqual(response.status, 200)

    async def test_backup_idempotency_and_audit(self):
        await self.setup_admin()
        command = {"request_id": "test-backup-0001"}
        first = await self.client.post("/api/backups", json=command, headers=self.headers)
        self.assertEqual(first.status, 200, await first.text())
        created = await first.json()
        repeated = await self.client.post("/api/backups", json=command, headers=self.headers)
        self.assertEqual((await repeated.json())["name"], created["name"])
        self.assertEqual(len(self.store.backups()), 1)
        with sqlite3.connect(self.game.parent / "backups" / created["name"]) as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT name FROM roles").fetchone()[0], "TestRole")
        operations = self.store.history()
        self.assertEqual(len(operations), 1)
        self.assertEqual(operations[0]["status"], "done")
        response = await self.client.post("/api/local/templates/web/start", json=command, headers=self.headers)
        self.assertEqual(response.status, 400)

    async def test_single_setup_and_unknown_provider(self):
        await self.setup_admin()
        response = await self.client.post("/api/setup", json={
            "setup_key": (self.directory / "admin/setup-key.txt").read_text().strip(),
            "name": "second", "password": "Testing-Admin-2026"
        }, headers=self.headers)
        self.assertEqual(response.status, 400)
        response = await self.client.get("/api/amp/instances", headers=self.headers)
        self.assertEqual(await response.json(), {"configured": False, "instances": []})
        response = await self.client.get("/api/notes", headers=self.headers)
        self.assertEqual(response.status, 200)

    async def test_bad_backup_request_creates_no_file(self):
        await self.setup_admin()
        response = await self.client.post("/api/backups", json={"request_id": "../escape"},
                                          headers=self.headers)
        self.assertEqual(response.status, 400)
        self.assertEqual(self.store.backups(), [])

    async def test_failed_operation_retry_remains_failed(self):
        await self.setup_admin()
        command = {"request_id": "test-invalid-template"}
        response = await self.client.post("/api/local/templates/missing/start", json=command,
                                          headers=self.headers)
        self.assertEqual(response.status, 400)
        response = await self.client.post("/api/local/templates/missing/start", json=command,
                                          headers=self.headers)
        self.assertEqual(response.status, 409)
        self.assertEqual((await response.json())["status"], "failed")


class LocalLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_reuses_same_instance_and_stop_checks_identity(self):
        directory = Path(tempfile.mkdtemp(prefix="xianliang-local-lifecycle-"))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        template = {"name": "隔离测试服务", "port": port, "client_port": port,
                    "arguments": ["--port", str(port)]}
        deployment = LocalDeployment(directory / "world.sqlite3")
        identity = None
        with patch.dict(TEMPLATES, {"isolated-test": template}):
            try:
                first = await deployment.start("isolated-test")
                repeated = await deployment.start("isolated-test")
                self.assertEqual(first["pid"], repeated["pid"])
                self.assertTrue(repeated["existing"])
                instance = next(r for r in await deployment.list_instances() if r["pid"] == first["pid"])
                identity = instance["id"]
                self.assertEqual(instance["database"], str(directory / "world.sqlite3"))
                with self.assertRaises(ValueError):
                    await deployment.control(identity + "-stale", "stop")
                await deployment.control(identity, "stop")
                identity = None
                self.assertNotIn(first["pid"], [r["pid"] for r in await deployment.list_instances()])
            finally:
                if identity:
                    await deployment.control(identity, "stop")


class AMPAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_instance_names_and_game_proxy_actions(self):
        calls = []

        async def endpoint(request):
            calls.append((request.path, await request.json(), request.headers.get("Authorization")))
            if request.path.endswith("Core/Login"):
                return web.json_response({"success": True, "sessionID": "test-session"})
            self.assertEqual(request.headers.get("Authorization"), "Bearer test-session")
            if request.path.endswith("ADSModule/GetInstances"):
                return web.json_response([{"AvailableInstances": [{
                    "InstanceID": "instance-guid", "InstanceName": "Game01",
                    "FriendlyName": "测试区服", "Running": True
                }]}])
            if request.path.endswith("Core/GetUpdates"):
                return web.json_response({"ConsoleEntries": [{"Contents": "Game started"}]})
            return web.json_response({"Success": True})

        app = web.Application()
        app.router.add_post("/API/{path:.*}", endpoint)
        async with TestServer(app) as server, ClientSession() as session:
            adapter = AMPDeployment({"url": str(server.make_url("")).rstrip("/"),
                                     "username": "api-user", "password": "test-password"}, session)
            rows = await adapter.list_instances()
            self.assertEqual(rows[0]["name"], "测试区服")
            await adapter.control("instance-guid", "restart")
            result = await adapter.logs("instance-guid")
            self.assertEqual(result["ConsoleEntries"][0]["Contents"], "Game started")
            self.assertTrue(any(path == "/API/ADSModule/Servers/instance-guid/API/Core/Restart"
                                for path, body, auth in calls))
            self.assertEqual(sum(path.endswith("Core/Login") for path, body, auth in calls), 1)
            with self.assertRaises(ValueError):
                await adapter.control("unknown-instance", "stop")


class DeploymentTests(unittest.TestCase):
    def test_admin_displays_running_resource_version(self):
        base = resource_status([{"resource_version": "1.0.100588", "mumu": True}])
        native = resource_status([{"resource_version": "1.0.209018.1022", "mumu": True}])
        self.assertFalse(base["native_active"])
        self.assertTrue(native["native_active"])
        self.assertEqual(native["android"]["protocol"], "2.0.3.8")
        self.assertIn("1.0.209018.1022", native["android"]["label"])

    def test_device_is_selected_by_exact_name(self):
        device = {"index": "2", "name": DEVICE_NAME}
        self.assertEqual(select_device({"0": {"name": "其他设备"}, "2": device}), device)
        with self.assertRaises(RuntimeError):
            select_device({"0": {"name": "其他设备"}})
        with self.assertRaises(RuntimeError):
            select_device({"2": device, "3": device})

    def test_same_database_cannot_start_twice(self):
        directory = Path(tempfile.mkdtemp(prefix="xianliang-service-lock-"))
        path = directory / "world.sqlite3"
        with database_service_lock(path):
            with self.assertRaises(RuntimeError):
                with database_service_lock(path):
                    self.fail("Second lock was admitted")
            with database_service_lock(directory / "isolated.sqlite3"):
                pass
        with database_service_lock(path):
            pass

    def test_only_repository_game_entry_is_admitted(self):
        process = MagicMock()
        process.cmdline.return_value = ["python", "server.py"]
        process.cwd.return_value = tempfile.gettempdir()
        self.assertIsNone(process_record(process))

    def test_amp_url_validation(self):
        self.assertEqual(validate_amp_url("http://127.0.0.1:8080/"), "http://127.0.0.1:8080")
        for value in ("http://public.example", "https://user:pass@example.com", "file:///tmp/file"):
            with self.assertRaises(ValueError):
                validate_amp_url(value)

    def test_stale_operation_is_marked_unknown(self):
        directory = Path(tempfile.mkdtemp(prefix="xianliang-operation-test-"))
        store = AdminStore(directory / "admin.sqlite3", directory / "world.sqlite3")
        store.begin("test-recovery-0001", "operator", "start", "web")
        store.recover_operations()
        self.assertEqual(store.history()[0]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
