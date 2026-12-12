import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core.output as co
from scrapers.tvtokyo import build_broadcast_time


class ResolveOutputFileTest(unittest.TestCase):
    def test_prefers_hand_edited_txt_over_raw(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "20261207.txt").write_text("edited")
            (out / "20261207.raw.txt").write_text("raw")
            with mock.patch.object(co, "OUTPUT_DIR", out):
                self.assertEqual(co.resolve_output_file("20261207").name, "20261207.txt")

    def test_falls_back_to_raw_and_month_folder(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "2612").mkdir()
            (out / "2612" / "20261207.raw.txt").write_text("raw")
            with mock.patch.object(co, "OUTPUT_DIR", out):
                self.assertEqual(co.resolve_output_file("20261207"), out / "2612" / "20261207.raw.txt")
                self.assertIsNone(co.resolve_output_file("20261208"))

    def test_split_txt_parses_like_raw(self):
        raw = (
            "26/12/07(月)のニュース・ドキュメンタリー番組など\n\n"
            "●番組A(NHK総合 21:00-21:50)\n・回1\nhttps://example.com/1\n・回2\nhttps://example.com/2\n"
        )
        split = (
            "26/12/07(月)のニュース・ドキュメンタリー番組など\n\n"
            "●番組A(NHK総合 21:00-21:50)\n・回1\nhttps://example.com/1\n\n・回2\nhttps://example.com/2\n"
        )
        self.assertEqual(co.parse_output(raw), co.parse_output(split))


class ConfirmPostTest(unittest.TestCase):
    def test_requires_yes(self):
        from actions.post import confirm_post
        with mock.patch("sys.stdin.isatty", return_value=True):
            with mock.patch("builtins.input", return_value="y"):
                self.assertTrue(confirm_post(3))
            with mock.patch("builtins.input", return_value=""):
                self.assertFalse(confirm_post(3))

    def test_non_interactive_aborts_unless_yes_flag(self):
        from actions.post import confirm_post
        with mock.patch("sys.stdin.isatty", return_value=False):
            self.assertFalse(confirm_post(3))
            self.assertTrue(confirm_post(3, assume_yes=True))


class TVTokyoBroadcastTimeTest(unittest.TestCase):
    def test_uses_config_duration(self):
        self.assertEqual(build_broadcast_time("22:00:00", "22:00-22:58"), "22:00-22:58")
        self.assertEqual(build_broadcast_time("22:10:00", "22:00-22:58"), "22:10-23:08")

    def test_crosses_midnight(self):
        self.assertEqual(build_broadcast_time("23:30:00", "23:30-00:30"), "23:30-00:30")

    def test_missing_time_falls_back_to_config(self):
        self.assertEqual(build_broadcast_time(None, "22:00-22:58"), "22:00-22:58")
        self.assertEqual(build_broadcast_time("", "22:00"), "22:00")
        self.assertEqual(build_broadcast_time("22:00:00", "22:00"), "22:00")


if __name__ == "__main__":
    unittest.main()
