import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import npc
from world import SECOND_NS, VERSION, World


class OnlineProgressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(__file__).resolve().parents[1] / "MuMu-209018"
        cls.now = 200 * SECOND_NS
        args = root, Path(tmp.name) / "world.db", "localhost"
        cls.world = World(*args, clock_ns=lambda: cls.now)
        cls.peer = World(*args, clock_ns=lambda: cls.now)

    def setUp(self):
        type(self).now = 200 * SECOND_NS
        name = f"本地法师{self._testMethodName[-2:]}"
        created, = self.world.call(name, "ILogin.createFirstRole", [dict(name=name, career=2, sex=1)])
        self.name, self.player = name, created["playerId"]
        self.enter(created)

    def enter(self, selected):
        ticket = selected["sessionKey"]
        self.world.call(self.name, "ILoginGame.loginGame", [self.player, self.name, self.name, ticket["id"],
                                                           ticket["key"], VERSION, "localhost", "{}"])

    def settle(self, seconds=0):
        type(self).now += int(seconds * SECOND_NS)
        return self.world.progress(self.name, self.player)

    def test_first_snapshot_and_two_concurrent_transports(self):
        state, events = self.settle(.5)
        self.assertEqual(events, [])
        self.assertEqual((state["maxLife"], state["loginSnapshot"]["maxLife"]), (148573, 36029))
        type(self).now += SECOND_NS // 2
        with ThreadPoolExecutor(2) as pool:
            pair = list(pool.map(lambda w: w.progress(self.name, self.player), (self.world, self.peer)))
        self.assertEqual(sorted(len(e) for s, e in pair), [0, 1])
        for state, _ in pair:
            self.assertEqual((state["level"], state["experience"], state["experienceAwarded"]), (4, 10000, 100000))
            self.assertNotIn("loginSnapshot", state)
        state, events = self.settle(2)
        self.assertEqual([e["level"] for e in events], [7, 11])
        self.assertEqual(state["experience"], 0)
        with self.assertRaises(ValueError):
            self.world.progress("其他账号", self.player)

    def test_offline_and_reconnect(self):
        self.settle(1)
        self.assertEqual(self.settle(120)[1], [])
        selected, _, _ = self.world.call(self.name, "ILogin.login",
                                         [dict(username=self.name, playerId=self.player, codeVersion=VERSION)])
        self.enter(selected)
        self.assertEqual(self.settle(.5)[1], [])
        self.assertEqual(self.settle(.5)[0]["experienceAwarded"], 200000)

    def test_mage_checkpoints_healing_and_death(self):
        with closing(self.world._connect()) as db, db:
            db.execute("UPDATE roles SET level=545,experience=? WHERE id=?",
                       (self.world.exp_costs[545]-1, self.player))
            db.execute("""INSERT INTO role_vitals(player,life,max_life,emoney,heal_at,clears_used)
                          VALUES(?,50,100,0,0,0)""", (self.player,))
        state, _ = self.settle(1)
        self.assertEqual((state["level"], state["life"], state["maxLife"], state["maxMag"]),
                         (546, 82570, 165140, 36668))
        healer = self.world.npcs[self.world.healer_id]
        self.world.move(self.name, self.player, healer["x"], healer["y"], within=npc.TALK_RADIUS)
        self.assertEqual(npc.heal(self.world, self.name, self.player, 1)["healer"]["life"], 165140)
        with closing(self.world._connect()) as db, db:
            db.execute("UPDATE roles SET career_level=1 WHERE id=?", (self.player,))
            db.execute("UPDATE role_vitals SET life=0 WHERE player=?", (self.player,))
        state, _ = self.settle()
        self.assertEqual((state["life"], state["maxLife"]), (0, 175140))

    def test_migrated_full_level_cap(self):
        with closing(self.world._connect()) as db, db:
            db.execute("UPDATE roles SET level=30000,career_level=150,experience=? WHERE id=?",
                       (self.world.exp_costs[30000]-7, self.player))
        state, events = self.settle(1)
        self.assertEqual((events[0]["addExp"], state["experienceAwarded"], state["level"]), (7, 7, 30000))
        self.assertEqual(state["maxLife"], 34500100)
        self.assertEqual(self.settle(2)[1], [])
