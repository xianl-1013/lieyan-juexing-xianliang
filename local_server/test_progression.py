import hashlib
import unittest
from pathlib import Path

from progression import advance_experience, load_experience_costs, mage_panel_checkpoint, observed_mage_attributes


class ProgressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tables = Path(__file__).resolve().parents[1] / "MuMu-209018" / "tables"
        cls.costs = load_experience_costs(tables)

    def test_all_551_observed_awards_match(self):
        # Digest of each original 21108 report's most recent level and remaining XP,
        # in arrival order, from entry-20261229-011206/inbound-attributes.json.
        observed_sha256 = "559b7683ee7bbf632beeb836c1edcc5e8e6170304b28e1450080dfbc6697914e"
        level, xp = 1, 0
        replay = []
        for _ in range(551):
            level, xp = advance_experience(self.costs, level, xp, 100000)
            replay.append((level, xp))
        self.assertEqual(replay[:3], [(4, 10000), (7, 20000), (11, 0)])
        self.assertEqual(replay[399:402], [(515, 0), (515, 100000), (515, 200000)])
        self.assertEqual(replay[-2:], [(545, 0), (545, 100000)])
        raw = "".join(f"{level},{xp}\n" for level, xp in replay)
        self.assertEqual(hashlib.sha256(raw.encode()).hexdigest(), observed_sha256)
        self.assertEqual(advance_experience(self.costs, 1, 0, 55100000), replay[-1])

    def test_current_row_cost_and_inclusive_equality(self):
        self.assertEqual(advance_experience(self.costs, 100, 29999, 0), (100, 29999))
        self.assertEqual(advance_experience(self.costs, 100, 29999, 1), (101, 0))
        self.assertEqual(advance_experience(self.costs, 100, 29999, 50002), (102, 1))
        self.assertEqual(self.costs[30000], 90000000000000)
        cap = dict(max_level=30000)
        before = self.costs[29999] - 1
        self.assertEqual(advance_experience(self.costs, 29999, before, 2, **cap), (30000, 1))
        self.assertEqual(advance_experience(self.costs, 30000, 1, 10**17, **cap),
                         (30000, self.costs[30000]))
        for args in ((0, 0, 1), (35001, 0, 0), (1, -1, 1), (2, 0, -1), (2, False, 1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                advance_experience(self.costs, *args)

    def test_original_login_then_partial_updates_keep_unmodified_fields(self):
        first = observed_mage_attributes(1, phase="initial")
        loaded = observed_mage_attributes(1)
        self.assertEqual((first[1], first[5], first[63]), (36029, 2007, 2232))
        self.assertEqual((loaded[1], loaded[5], loaded[63]), (148573, 4019, 33990))
        self.assertEqual(first[13], loaded[13])
        # The original did not emit an attribute update when crossing 515.
        for level, checkpoint in ((50, 1), (51, 51), (349, 301), (350, 350), (515, 500),
                                  (519, 500), (520, 520), (539, 520), (540, 540), (545, 540)):
            self.assertEqual(mage_panel_checkpoint(level), checkpoint)
            self.assertEqual(observed_mage_attributes(level), observed_mage_attributes(checkpoint))
        self.assertEqual(observed_mage_attributes(515)[1], 162380)
        self.assertEqual(observed_mage_attributes(520)[63], 36445)
        self.assertEqual(observed_mage_attributes(540)[5], 5753)
        loaded[1] = 123
        self.assertEqual(observed_mage_attributes(1)[1], 148573)

    def test_no_unobserved_class_turn_or_level_totals(self):
        for level in (0, 546, 1000, 30000):
            self.assertIsNone(observed_mage_attributes(level))
        self.assertIsNone(observed_mage_attributes(51, phase="initial"))
        self.assertIsNone(observed_mage_attributes(500, career=1))
        self.assertIsNone(observed_mage_attributes(500, career_level=150))
        with self.assertRaises(ValueError):
            observed_mage_attributes(1, phase="unknown")


if __name__ == "__main__":
    unittest.main()
