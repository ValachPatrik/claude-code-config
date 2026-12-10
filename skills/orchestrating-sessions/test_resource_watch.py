import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("resource_watch", os.path.join(HERE, "resource_watch.py"))
rw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rw)

class HasRoom(unittest.TestCase):
    def test_room_at_level_1_with_3_gb_and_low_load(self):
        self.assertTrue(rw.has_room(pressure=1, free_mb=3072, load5=29.9, ncpu=10))

    def test_no_room_at_level_2(self):
        self.assertFalse(rw.has_room(pressure=2, free_mb=8000, load5=1.0, ncpu=10))

    def test_no_room_under_3_gb(self):
        self.assertFalse(rw.has_room(pressure=1, free_mb=3071, load5=1.0, ncpu=10))

    def test_no_room_at_3_x_cpu_load(self):
        self.assertFalse(rw.has_room(pressure=1, free_mb=8000, load5=30.0, ncpu=10))


class ParseWaitingPanes(unittest.TestCase):
    def test_reads_tab_separated_lines_and_skips_blank_ones(self):
        text = "/w/a\t/h/a.md\tname-a\tworker\n\n/w/b\t/h/b.md\tname-b\treview\n"
        self.assertEqual(rw.parse_waiting_panes(text), [["/w/a", "/h/a.md", "name-a", "worker"],
                                                        ["/w/b", "/h/b.md", "name-b", "review"]])

    def test_missing_file_means_no_panes(self):
        self.assertEqual(rw.read_waiting_panes("/nonexistent/waiting-for-room.txt"), [])


class PaneLine(unittest.TestCase):
    def test_names_the_first_pane_and_the_exact_command(self):
        line = rw.pane_line([["/w/a", "/h/a.md", "name-a", "worker"], ["/w/b", "/h/b.md", "n", "k"]])
        self.assertIn("name-a", line)
        self.assertIn("open-pane.sh /w/a /h/a.md name-a worker", line)
        self.assertNotIn("/w/b", line)

    def test_quotes_arguments_with_spaces(self):
        self.assertIn("'/w/a b'", rw.pane_line([["/w/a b", "/h/a.md", "n", "k"]]))


if __name__ == "__main__":
    unittest.main()
