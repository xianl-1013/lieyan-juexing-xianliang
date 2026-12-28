import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import npc
from protocol import Protocol
from world import World


class NpcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.world = World(root/"MuMu-209018", Path(tmp.name)/"world.db", "localhost")
        cls.protocol = Protocol(root, gameplay=True)

    def setUp(self):
        with closing(self.world._connect()) as db, db:
            self.player = db.execute("INSERT INTO roles(account,name,career,sex,created,entered) VALUES(?,?,1,1,1,1)",
                                     ("owner", self._testMethodName)).lastrowid

    def approach(self, npc_id, preview=False):
        entry = npc.lookup(self.world, npc_id)
        return self.world.move("owner", self.player, entry["x"], entry["y"], preview, within=npc.TALK_RADIUS)

    def test_preview_approach_and_read_destination(self):
        inn = 100010154
        state = self.world.play_state("owner", self.player)
        self.assertEqual(len(state["npcs"]), 62)
        self.assertFalse(npc.lookup(self.world, 100020001)["reachable"])
        with self.assertRaises(ValueError):
            npc.visit(self.world, "owner", self.player, inn)
        preview = self.approach(inn, preview=True)
        self.assertTrue(preview["path"])
        self.assertEqual(self.world.play_state("owner", self.player)["x"], state["x"])
        self.assertEqual(self.approach(inn), preview)
        self.assertIn("酒", npc.visit(self.world, "owner", self.player, inn)["text"])
        self.assertEqual(self.approach(inn)["path"], [])
        entrance = 100010120
        self.approach(entrance)
        destination = npc.visit(self.world, "owner", self.player, entrance)["destination"]
        self.assertEqual(destination["id"], 110010)
        self.assertTrue(destination["description"])
        with self.assertRaises(ValueError):
            npc.visit(self.world, "other", self.player, entrance)

    def test_healing_uses_current_turn_once_and_preserves_saved_health(self):
        self.approach(self.world.healer_id)
        with closing(self.world._connect()) as db, db:
            db.execute("UPDATE roles SET level=30000,career_level=150 WHERE id=?", (self.player,))
            db.execute("""INSERT INTO role_vitals(player,life,max_life,emoney,heal_at,clears_used)
                          VALUES(?,60,120,500,0,3)""", (self.player,))
        state = self.world.play_state("owner", self.player)
        maximum = 34500000 + 120
        self.assertEqual(state["attributes"], {1: maximum, 2: 0, 3: 69000, 4: 0, 5: 69000,
                                               6: 0, 7: 69000, 39: 7500, 63: 20})
        self.assertEqual((state["life"], state["maxLife"]), (maximum // 2, maximum))
        healed = npc.heal(self.world, "owner", self.player, 1)["healer"]
        self.assertEqual((healed["life"], healed["maxLife"], healed["eMoney"]), (maximum, maximum, 500))
        with closing(self.world._connect()) as db, db:
            db.execute("UPDATE roles SET career_level=1 WHERE id=?", (self.player,))
        state = self.world.play_state("owner", self.player)
        self.assertEqual((state["life"], state["maxLife"], state["attributes"][5]), (10120, 10120, 100))

    def test_free_and_paid_healing_persist(self):
        healer = self.world.healer_id
        self.approach(healer)
        with self.assertRaises(ValueError):
            npc.heal(self.world, "owner", self.player, 1)
        with closing(self.world._connect()) as db, db:
            db.execute("""INSERT INTO role_vitals(player,life,max_life,emoney,heal_at,clears_used)
                          VALUES(?,40,100,10000,0,0)""", (self.player,))
        with patch("npc.time.time", return_value=1000):
            free = npc.heal(self.world, "owner", self.player, 1)["healer"]
            self.assertEqual((free["life"], free["canFreeTime"], free["canClearCdCount"]), (100, 1080, 90))
            with closing(self.world._connect()) as db, db:
                db.execute("UPDATE role_vitals SET life=70 WHERE player=?", (self.player,))
            with self.assertRaises(ValueError):
                npc.heal(self.world, "owner", self.player, 1)
            paid = npc.heal(self.world, "owner", self.player, 2)["healer"]
            self.assertEqual((paid["life"], paid["eMoney"], paid["canClearCdCount"]), (100, 0, 89))
            with closing(self.world._connect()) as db, db:
                db.execute("UPDATE role_vitals SET life=70 WHERE player=?", (self.player,))
            with self.assertRaises(ValueError):
                npc.heal(self.world, "owner", self.player, 2)
            current = npc.heal(self.world, "owner", self.player, 0)["healer"]
            self.assertEqual((current["life"], current["canClearCdCount"]), (70, 89))
        self.assertEqual(self.protocol.signatures["IFight.operLifeNpc"],
                         (["Message_Int"], ["Message_Int", "Message_Int"]))
        self.assertTrue(self.protocol.push(10012, 10011, "Message_BroadCast_SLifeUpdateBroadcast",
                                          dict(entityId=f"1_0_0_{self.player}", currentLife=100)))
        change = dict(unit=1, amount=0, change=-10000)
        self.assertTrue(self.protocol.push(12003, 20105, "Message_Public_SClientMoneyChange",
                                          dict(code=0, codeJson="{}", moneyChanges=[change])))
