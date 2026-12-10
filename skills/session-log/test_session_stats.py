import os
import unittest

import session_stats as ss

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "projects")


class SessionStats(unittest.TestCase):
    def setUp(self):
        self.rows = ss.collect(FIX, since="2026-11-01", workers=1)
        self.main = [r for r in self.rows if not r["is_sub"]][0]
        self.sub = [r for r in self.rows if r["is_sub"]][0]

    def test_counts_one_main_session_and_one_subagent(self):
        self.assertEqual(len(self.rows), 2)

    def test_a_split_message_is_counted_once(self):
        self.assertEqual(self.main["turns"], 3)
        self.assertAlmostEqual(self.main["cost"], 0.958424, places=5)

    def test_5m_and_1h_cache_writes_have_their_own_price(self):
        self.assertAlmostEqual(self.sub["cost"], 0.290008, places=5)

    def test_subagent_role_and_requested_model_come_from_meta(self):
        self.assertEqual(ss.role(self.sub["meta"]["description"]), "task-review")
        self.assertEqual(self.sub["meta"]["model"], "opus")

    def test_handover_after_crossing_is_found_with_its_lag(self):
        h = ss.handover_check(self.rows, threshold=300_000)
        self.assertEqual((h["crossed"], h["handed_over"], h["lags"]), (1, 1, [1]))

    def test_denials_are_counted(self):
        self.assertEqual(sum(self.main["denials"].values()), 1)

    def test_turns_before_since_are_left_out(self):
        self.assertEqual(ss.collect(FIX, since="2026-11-18", workers=1), [])


if __name__ == "__main__":
    unittest.main()
