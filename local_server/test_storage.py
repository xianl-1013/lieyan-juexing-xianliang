"""Warehouse transfers exercised against an isolated character database."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from storage import BAG, WAREHOUSE, move_items, transfer
from world import RANDOM_STONE, RETURN_STONE, World


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "world.sqlite3"
        self.root = Path(__file__).resolve().parents[1] / "MuMu-209018"
        self.world = World(self.root, self.path, "localhost")
        with closing(self.world._connect()) as db, db:
            db.execute("""INSERT INTO roles(id,account,name,career,sex,created,entered)
                          VALUES(1,'owner','Tester',1,1,1,1)""")
            db.executemany("INSERT INTO inventory VALUES(1,?,?)",
                           [(RETURN_STONE, 4), (RANDOM_STONE, 1)])

    def amounts(self):
        with closing(self.world._connect()) as db:
            return [dict(db.execute(f"SELECT item,amount FROM {table} WHERE player=1"))
                    for table in ("inventory", "warehouse")]

    def test_partial_deposit_and_complete_native_withdrawal_persist(self):
        state = transfer(self.world, "owner", 1, BAG, WAREHOUSE, RETURN_STONE, 2, 4)
        self.assertEqual([(i["id"], i["amount"]) for i in state["warehouse"]], [(RETURN_STONE, 2)])
        self.world = World(self.root, self.path, "localhost")
        self.assertEqual(self.world.play_state("owner", 1)["warehouse"], state["warehouse"])
        move_items(self.world, "owner", 1, WAREHOUSE, BAG, [f"2:{RETURN_STONE}"])
        self.assertEqual(self.amounts(), [{RETURN_STONE: 4, RANDOM_STONE: 1}, {}])

    def test_batch_rollback_and_capacity(self):
        self.world.warehouse_capacity = 1
        snapshot = self.amounts()
        with self.assertRaises(ValueError):
            move_items(self.world, "owner", 1, BAG, WAREHOUSE, [str(RETURN_STONE), str(RANDOM_STONE)])
        self.assertEqual(self.amounts(), snapshot)
        transfer(self.world, "owner", 1, BAG, WAREHOUSE, RETURN_STONE, 1, 4)
        move_items(self.world, "owner", 1, BAG, WAREHOUSE, [str(RETURN_STONE)])
        self.assertEqual(self.amounts(), [{RANDOM_STONE: 1}, {RETURN_STONE: 4}])

    def test_stale_quantity_and_role_isolation(self):
        def deposit():
            try:
                transfer(self.world, "owner", 1, BAG, WAREHOUSE, RETURN_STONE, 1, 4)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(deposit) for _ in range(2)]
        self.assertCountEqual([a.result() for a in attempts], [True, False])
        with self.assertRaises(ValueError):
            move_items(self.world, "someone", 1, BAG, WAREHOUSE, [str(RETURN_STONE)])
        for invalid in ([], ["invalid"], ["2:" + str(RETURN_STONE)], [str(RETURN_STONE)] * 2):
            with self.subTest(uids=invalid), self.assertRaises(ValueError):
                move_items(self.world, "owner", 1, BAG, WAREHOUSE, invalid)
        self.assertEqual(self.amounts(), [{RETURN_STONE: 3, RANDOM_STONE: 1}, {RETURN_STONE: 1}])


if __name__ == "__main__":
    unittest.main()
