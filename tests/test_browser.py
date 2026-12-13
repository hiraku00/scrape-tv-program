import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import core.browser as browser

SAVED = {"search_box": {"x": 1, "y": 2}, "extension_button": {"x": 3, "y": 4}}


class PositionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "positions.json"
        patcher = mock.patch.object(browser, "POSITIONS_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_or_incomplete_is_none(self):
        self.assertIsNone(browser.load_positions())
        self.path.write_text(json.dumps({"search_box": {"x": 1, "y": 2}}))
        with mock.patch("builtins.print"):
            self.assertIsNone(browser.load_positions())

    def test_saved_positions_used_without_terminal(self):
        self.path.write_text(json.dumps(SAVED))
        with mock.patch("sys.stdin.isatty", return_value=False):
            self.assertEqual(browser.resolve_positions(), SAVED)

    def test_recaptures_when_declined(self):
        self.path.write_text(json.dumps(SAVED))
        with mock.patch("sys.stdin.isatty", return_value=True), \
                mock.patch("builtins.input", return_value="n"), \
                mock.patch.object(browser, "capture_positions", return_value={"new": True}):
            self.assertEqual(browser.resolve_positions(), {"new": True})


if __name__ == "__main__":
    unittest.main()
