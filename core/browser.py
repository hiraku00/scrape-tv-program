"""X(Twitter)の検索をブラウザのGUI操作で行い、結果ページのHTMLを取得する。

検索欄への入力と、Copy HTML拡張のボタン押下を画面の座標クリックで行う（macOS）。
pyautogui / pyperclip は画面がないと使えないため、操作する関数の中で読み込む。
"""

import json
import sys
import time
from pathlib import Path

# クリックする座標はPCの画面ごとに違うため、gitでは管理しない
POSITIONS_PATH = Path(__file__).parent.parent / "config" / "positions.json"

_POSITION_LABELS = {
    "search_box": "検索ボックス(✗ボタンの位置)",
    "extension_button": "ブラウザ拡張ボタン",
}

# UI操作の待機秒数
WAIT_SECONDS = {
    "before_automation_start": 0.2,
    "before_extension_click": 0.2,
    "after_search_box_click": 0.4,
    "after_search_clear_click": 0.4,
    "after_clipboard_copy": 0.9,
    "after_search_paste": 0.4,
    # Xの検索結果はSPA描画のため、Enter直後に固定秒数だけ待つ
    "search_results_load": 2.0,
    "initial_page_load": 0.5,
    "extension_copy_complete": 2.0,
}


def load_positions() -> dict | None:
    """保存済みの座標を返す。未保存・不完全な場合は None。"""
    try:
        positions = json.loads(POSITIONS_PATH.read_text(encoding="utf-8"))
        return {name: {"x": positions[name]["x"], "y": positions[name]["y"]} for name in _POSITION_LABELS}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"警告: マウスポジションの読み込みに失敗しました: {e}")
        return None


def capture_positions() -> dict:
    """ユーザーにマウスを置いてもらい、各座標を取得して保存する。"""
    import pyautogui

    print("\n=== 位置設定 ===")
    positions = {}
    for name, label in _POSITION_LABELS.items():
        input(f"{label}にマウスを移動させて、Enterキーを押してください...")
        point = pyautogui.position()
        positions[name] = {"x": point.x, "y": point.y}
        print(f"{label}の位置を記録しました: {positions[name]}")
    POSITIONS_PATH.write_text(json.dumps(positions, indent=2) + "\n", encoding="utf-8")
    return positions


def resolve_positions() -> dict:
    """保存済みの座標があれば使うかを確認し（対話できない場合はそのまま使う）、なければ取得する。"""
    saved = load_positions()
    if saved is None:
        print("保存されている位置情報が見つかりませんでした。新しい位置を設定します。")
        return capture_positions()
    if sys.stdin.isatty() and input("保存された位置を使用しますか？ [Y/n]: ").strip().lower() in ("n", "no"):
        return capture_positions()
    return saved


def fetch_search_html(query: str, positions: dict) -> str | None:
    """X検索を実行し、結果ページのHTMLを返す。取得できなければ None。"""
    print("\n=== 自動化開始 ===")
    _wait("before_automation_start")

    print("Twitterの検索を実行中...")
    _search(query, positions["search_box"])

    print("ページの読み込みを待機中...")
    _wait("initial_page_load")

    print("HTMLをコピー中...")
    return _copy_html(positions["extension_button"])


def _wait(name: str):
    time.sleep(WAIT_SECONDS[name])


def _search(query: str, search_box: dict):
    """検索欄を空にしてクエリを貼り付け、検索する。"""
    import pyautogui
    import pyperclip

    # 拡張機能のポップアップなどが残っていると、最初のクリックが吸われることがある
    pyautogui.press("esc")
    _wait("before_extension_click")

    pyautogui.click(search_box["x"], search_box["y"])
    _wait("after_search_box_click")

    # 検索欄右端の×ボタンで前の検索語を消す。
    # フォーカスが外れているとページ全体が選択されるため、cmd+Aは使わない
    pyautogui.click(search_box["x"], search_box["y"])
    _wait("after_search_clear_click")

    # クリップボードへのコピー完了を確認してから貼り付ける
    pyperclip.copy(query)
    _wait("after_clipboard_copy")
    if pyperclip.paste() != query:
        pyperclip.copy(query)
        _wait("after_clipboard_copy")

    pyautogui.click(search_box["x"], search_box["y"])
    _wait("after_search_box_click")
    _paste()
    _wait("after_search_paste")
    pyautogui.press("enter")
    _wait("search_results_load")


def _paste():
    """クリップボードを貼り付ける。

    hotkey() ではCommandの認識前にvが送られ、「v」だけが入力されることがあるため、キー操作を分ける。
    """
    import pyautogui

    pyautogui.keyDown("command")
    time.sleep(0.1)
    pyautogui.press("v")
    time.sleep(0.1)
    pyautogui.keyUp("command")


def _copy_html(extension_button: dict) -> str | None:
    """拡張ボタンを押して、ページのHTMLをクリップボード経由で受け取る。"""
    import pyautogui
    import pyperclip

    x, y = extension_button["x"], extension_button["y"]
    _wait("before_extension_click")
    pyautogui.click(x, y)
    print(f"拡張ボタンクリック位置: ({x}, {y})")
    _wait("extension_copy_complete")

    html = pyperclip.paste()

    # 次の検索にフォーカスを戻すため、拡張機能のポップアップを閉じる
    pyautogui.press("esc")
    _wait("before_extension_click")

    # コピーに失敗すると検索クエリなどの短い文字列が残るため、長さで判定する
    if not html or len(html) < 500:
        print("エラー: HTMLの取得に失敗しました。拡張ボタンの位置を確認してください。")
        return None
    return html
