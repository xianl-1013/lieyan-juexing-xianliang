import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import onboarding
from protocol import Protocol


class GiftWorld:
    def __init__(self, path, catalog):
        self.path = path
        self.onboarding = catalog
        self.bag_capacity = 165
        with closing(self._connect()) as db, db:
            db.execute("CREATE TABLE roles(id INTEGER PRIMARY KEY, career INTEGER, account TEXT)")
            db.executemany("INSERT INTO roles VALUES(?,?,?)", [(1, 2, "a"), (2, 1, "a"), (3, 3, "b")])
            db.execute("CREATE TABLE inventory(player INTEGER, item INTEGER, amount INTEGER, PRIMARY KEY(player,item))")
            onboarding.initialize(db)

    def _connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _entered_role(self, db, account, player):
        role = db.execute("SELECT * FROM roles WHERE id=? AND account=?", (player, account)).fetchone()
        if not role:
            raise ValueError("未进入角色")
        return role

    def _play_state(self, db, role):
        player = role["id"]
        bag = dict(db.execute("SELECT item,amount FROM inventory WHERE player=?", (player,)))
        return dict(onboarding=onboarding.state(db, player), bag=bag)

    def read(self, player):
        with closing(self._connect()) as db:
            return self._play_state(db, {"id": player})


class OnboardingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1] / "MuMu-209018"
        cls.catalog = onboarding.Onboarding(root / "tables")
        cls.protocol = Protocol(root, gameplay=True)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.world = GiftWorld(Path(temp.name) / "gifts.sqlite3", self.catalog)

    def test_native_gift_contents_and_hud_messages(self):
        initial = self.world.read(1)
        started = list(onboarding.messages(self.protocol, None, initial))
        self.assertIn(self.protocol.push(12319, 21013, "Message_Public_SCommonMsg", {
            "value": 0, "valueEx": 0, "valueStr": "", "jsStr": ""}), started)
        previous = initial
        expected_books = ({20120001: 1}, {20500007: 1, 20500019: 1}, {20500009: 1, 20500010: 1})
        bag = {}
        for gift, contents in enumerate(expected_books, 1):
            current = onboarding.claim(self.world, "a", 1, gift)
            bag.update(contents)
            self.assertEqual(current["bag"], bag)
            cart = current["onboarding"]
            self.assertEqual(cart["claimed"], list(range(1, gift + 1)))
            self.assertEqual(cart["goldBind"], 20000)
            frames = list(onboarding.messages(self.protocol, previous, current, inventory_frames=[b"inventory"]))
            self.assertEqual(frames[-2], b"inventory")
            value = ("[1]", "[1,2]", "[1,2,3]")[gift - 1]
            self.assertEqual(frames[-1], self.protocol.push(12319, 21013, "Message_Public_SCommonMsg", {
                "value": 0, "valueEx": 0, "valueStr": value, "jsStr": ""}))
            if gift == 1:
                self.assertEqual(frames[2], self.protocol.push(12003, 20105, "Message_Public_SClientMoneyChange", {
                    "code": 363, "codeJson": "", "moneyChanges": [{"unit": 4, "amount": 20000, "change": 20000}]}))
            previous = current
        self.assertEqual(cart["privileges"], {3: 1, 1: 1, 5: 2})
        self.assertEqual(cart["effects"], {1: 26, 2: 22, 3: 24})
        self.assertEqual(self.world.read(1), previous)

    def test_class_filtering_and_account_ownership(self):
        self.assertEqual(onboarding.claim(self.world, "a", 2, 2)["bag"], {20500017: 1, 20500003: 1})
        self.assertEqual(onboarding.claim(self.world, "b", 3, 3)["bag"], {20500022: 1, 20500015: 1})
        with self.assertRaises(ValueError):
            onboarding.claim(self.world, "other", 1, 1)
        for gift in (0, 4, True, "1"):
            with self.assertRaises(ValueError):
                onboarding.claim(self.world, "a", 1, gift)
        self.assertEqual(self.world.read(1)["onboarding"]["claimed"], [])

    def test_duplicate_concurrent_claim_and_failed_claim_are_atomic(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: onboarding.claim(self.world, "a", 1, 1), range(4)))
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(results[0]["bag"], {20120001: 1})
        self.assertEqual(results[0]["onboarding"]["goldBind"], 20000)
        self.assertEqual(list(onboarding.messages(self.protocol, results[0], results[1])), [])
        with closing(self.world._connect()) as db, db:
            db.execute("""CREATE TRIGGER fail_gift BEFORE INSERT ON new_player_gifts
                          BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            onboarding.claim(self.world, "a", 2, 1)
        state = self.world.read(2)
        self.assertEqual((state["bag"], state["onboarding"]["goldBind"], state["onboarding"]["claimed"]),
                         ({}, 0, []))

    def test_stacks_use_the_original_limit_and_claim_needs_enough_bag_slots(self):
        self.world.bag_capacity = 1
        with self.assertRaisesRegex(ValueError, "空位"):
            onboarding.claim(self.world, "a", 1, 2)
        self.assertEqual(self.world.read(1)["bag"], {})
        limit = self.catalog.stack_limits[20120001]
        with closing(self.world._connect()) as db, db:
            db.execute("INSERT INTO inventory VALUES(1,20120001,?)", (limit,))
        with self.assertRaisesRegex(ValueError, "堆叠"):
            onboarding.claim(self.world, "a", 1, 1)
        self.assertEqual(self.world.read(1)["onboarding"]["goldBind"], 0)
        with closing(self.world._connect()) as db, db:
            db.execute("UPDATE inventory SET amount=amount-1 WHERE player=1")
        self.assertEqual(onboarding.claim(self.world, "a", 1, 1)["bag"], {20120001: limit})

    def test_first_bound_egg_enters_hatch_slot_and_relogin_preserves_deadline(self):
        before = self.world.read(1)
        with patch("onboarding.time.time", return_value=1798477993):
            current = onboarding.claim_first_egg(self.world, "a", 1)
        hatch = {"posId": 1, "code": 23340001, "startDt": 1798477993}
        info = {"value": 1798479793, "valueEx": 0, "valueStr": "", "jsStr": ""}
        self.assertEqual(current["bag"], {})
        self.assertEqual(current["onboarding"]["firstEgg"], dict(hatch, readyDt=info["value"]))
        self.assertEqual(list(onboarding.messages(self.protocol, before, current)), [
            self.protocol.push(15323, 12324, "Message_Game_SPetHatch", hatch),
            self.protocol.push(15330, 21013, "Message_Public_SCommonMsg", info)])
        replay = list(onboarding.messages(self.protocol, None, self.world.read(1)))
        self.assertIn(self.protocol.push(15322, 12325, "Message_Game_SPetHatchLsit", {"hatchList": [hatch]}), replay)
        self.assertEqual(onboarding.claim_first_egg(self.world, "a", 1), current)
        self.assertEqual(self.world.read(2)["onboarding"]["firstEgg"], None)


if __name__ == "__main__":
    unittest.main()
