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

    def test_capture_saves_positions(self):
        gui = mock.Mock()
        gui.position.side_effect = [mock.Mock(x=1, y=2), mock.Mock(x=3, y=4)]
        with mock.patch.dict("sys.modules", pyautogui=gui), mock.patch("builtins.input"), mock.patch("builtins.print"):
            self.assertEqual(browser.resolve_positions(), SAVED)  # 未保存なら取得して保存する
        self.assertEqual(browser.load_positions(), SAVED)


class FetchSearchHtmlTest(unittest.TestCase):
    """実際の画面は使わず、操作の順番とクリップボードの扱いを確かめる。"""

    def fetch(self, copied):
        """copied: 拡張ボタンを押したときにクリップボードへ入る内容（Noneなら何も入らない）"""
        self.actions = []
        clipboard = {"text": "以前の内容"}

        def click(x, y):
            self.actions.append(("click", x, y))
            if (x, y) == (3, 4) and copied is not None:
                clipboard["text"] = copied

        gui = mock.Mock()
        gui.click.side_effect = click
        for name in ("press", "keyDown", "keyUp"):
            getattr(gui, name).side_effect = lambda key, name=name: self.actions.append((name, key))
        clip = mock.Mock()
        clip.copy.side_effect = lambda text: (self.actions.append(("copy", text)), clipboard.update(text=text))
        clip.paste.side_effect = lambda: clipboard["text"]
        with mock.patch.dict("sys.modules", pyautogui=gui, pyperclip=clip), \
                mock.patch.object(browser.time, "sleep"), mock.patch("builtins.print"):
            return browser.fetch_search_html("検索語", SAVED)

    def test_searches_then_copies_html(self):
        html = "<html>" + "x" * 500
        self.assertEqual(self.fetch(html), html)
        search, button = ("click", 1, 2), ("click", 3, 4)
        self.assertEqual(self.actions, [
            ("press", "esc"), search, search, ("copy", "検索語"), search,
            ("keyDown", "command"), ("press", "v"), ("keyUp", "command"), ("press", "enter"),
            button, ("press", "esc"),
        ])

    def test_copy_failure_returns_none(self):
        self.assertIsNone(self.fetch(None))  # クリップボードに検索語が残ったまま
        self.assertIsNone(self.fetch(""))


if __name__ == "__main__":
    unittest.main()
