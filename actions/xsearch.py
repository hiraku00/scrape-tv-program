"""xsearch: X(@NHK_BS1)の告知ポストから、対象日のNHK BSの番組とエピソードURLを取り出す。

X検索とHTMLの取得は twitter-html-extractor のGUI操作（検索欄への入力とCopy HTML拡張のボタン押下）を使う。
"""

import importlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

from core.logger import setup_logger
from core.output import OUTPUT_DIR, x_dir
from scrapers.base import BaseScraper
from scrapers.nhk_one import extract_episodes
from scrapers.x_nhkbs1 import is_search_url, parse_timeline_html, parse_tweet, to_x_episode

CONFIG_PATH = Path(__file__).parent.parent / "config" / "programs.json"
DEFAULT_EXTRACTOR_DIR = Path(__file__).resolve().parents[2] / "twitter-html-extractor"


def x_json_path(target_date_str: str) -> Path:
    return x_dir(target_date_str) / f"{target_date_str}.x.json"


def run_xsearch(target_date_str: str, from_html: bool = False):
    logger = setup_logger("xsearch")
    target_date = datetime.strptime(target_date_str, "%Y%m%d")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        conf = json.load(f)["xsearch"]
    programs = conf["programs"]

    logger.info(f"=== X検索開始 ({target_date_str}) ===")

    # 1. extractorの all と同じく、キーワードごとに「検索 → HTMLコピー → 保存 → 抽出」を終えてから次の検索に進む
    if from_html:
        get_html = _saved_html_getter(target_date_str, logger)
    else:
        get_html = _search_html_getter(target_date_str, conf, logger)
    if get_html is None:
        return

    candidates = []
    seen_tweets = set()
    for program in programs:
        html = get_html(program)
        if not html:
            continue
        # 2. 告知ポストを解析し、対象日の放送だけを残す
        tweets = parse_timeline_html(html)
        logger.info(f"{program['name']}: ポスト{len(tweets)}件")
        for tweet in tweets:
            if tweet.url in seen_tweets:
                continue
            seen_tweets.add(tweet.url)
            if tweet.has_show_more:
                logger.warning(f"本文が省略されたポストがあります（タイトルが途中で切れている可能性）: {tweet.url}")
            candidate = parse_tweet(tweet, programs, target_date.year)
            if candidate is None:
                logger.debug(f"告知の書式ではないためスキップ: {tweet.text[:60]}")
                continue
            if candidate.air_date != target_date.date():
                continue
            candidates.append(candidate)

    # 3. シリーズページでエピソードを照合する
    series_cache: dict[str, list] = {}
    results = []
    for candidate in sorted(candidates, key=lambda c: c.start_time):
        series_url = candidate.program["series_url"]
        if series_url not in series_cache:
            series_cache[series_url] = _fetch_series_episodes(series_url, logger)
        results.append(to_x_episode(candidate, conf["channel"], series_cache[series_url]))

    # 4. 保存（前回の結果に手で入れたURLは残す）
    out_path = x_json_path(target_date_str)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _keep_manual_urls(results, out_path)
    _save_x_json(out_path, target_date, results)

    for r in results:
        url = "（URL未特定）" if is_search_url(r.url) else r.url
        logger.info(f"{r.program_name} ({r.channel} {r.broadcast_time}) {r.title} {url}")
    logger.info(f"=== X検索完了: {len(results)}件を {out_path.name} に保存しました ===")

    # 5. NHK ONEで見つからなかった回は、Google検索URLを1件ずつ出し、調べた正しいURLを入力してもらう
    if _ask_unresolved_urls(results):
        _save_x_json(out_path, target_date, results)
        logger.info(f"入力したURLを {out_path.name} に保存しました")


def _save_x_json(out_path: Path, target_date: datetime, results: list):
    out_path.write_text(
        json.dumps(
            {"date": target_date.strftime("%Y-%m-%d"), "episodes": [r.to_dict() for r in results]},
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )


def _search_html_getter(target_date_str: str, conf: dict, logger):
    """twitter-html-extractorのGUI操作で、番組1つ分のX検索とHTMLのコピー・保存を行う関数を返す。"""
    gui = _import_extractor_gui(logger)
    if gui is None:
        return None

    # 座標の確認から検索・コピーまで、extractor（main.py の all / create_twitter_html_all.main）と同じ手順・待ち時間で行う
    search_box, extension_button = _get_positions(gui)
    x_dir(target_date_str).mkdir(parents=True, exist_ok=True)

    def get_html(program: dict):
        # 期間（since/until）は付けない。該当日は検索結果のポスト本文の日付で絞り込む
        query = f"{program['keyword']} from:{conf['user']}"
        logger.info(f"X検索: {query}")

        print("\n=== 自動化開始 ===")
        time.sleep(gui.config.WAIT_SECONDS["before_automation_start"])

        print("Twitterの検索を実行中...")
        gui.navigate_to_twitter_search(query, search_box)

        print("ページの読み込みを待機中...")
        time.sleep(gui.config.WAIT_SECONDS["initial_page_load"])

        print("HTMLをコピー中...")
        html = gui.copy_html_with_extension(extension_button)
        if not html:
            logger.error(f"HTMLの取得に失敗しました: {program['name']}")
            return None

        path = _html_path(target_date_str, program["key"])
        path.write_text(html, encoding="utf-8")
        logger.info(f"HTMLを保存しました: {path.relative_to(OUTPUT_DIR.parent)}")
        return html

    return get_html


def _get_positions(gui):
    """extractorと同じく、保存済みの座標を使うか確認し、使わない場合は取り直す。"""
    positions = gui.load_positions()
    has_saved_positions = all(
        "x" in positions.get(name, {}) and "y" in positions.get(name, {})
        for name in ("search_box", "extension_button")
    )
    use_saved = False
    if has_saved_positions:
        if sys.stdin.isatty():
            use_saved = input("保存された位置を使用しますか？ [Y/n]: ").strip().lower() not in ("n", "no")
        else:
            use_saved = True
    search_box = gui.get_position("検索ボックスの位置(✗ボタンの位置)にマウスを移動してください", "search_box", use_saved=use_saved)
    extension_button = gui.get_position("ブラウザ拡張ボタンの位置にマウスを移動してください", "extension_button", use_saved=use_saved)
    return search_box, extension_button


def _saved_html_getter(target_date_str: str, logger):
    """保存済みのHTMLを読む関数を返す（--from-html）。"""
    if not list(x_dir(target_date_str).glob(f"{target_date_str}_*.html")):
        logger.error("保存済みのHTMLが1件もありません。--from-html を付けずに実行してください。")
        return None

    def get_html(program: dict):
        path = _html_path(target_date_str, program["key"])
        if not path.exists():
            logger.warning(f"保存済みのHTMLがありません: {path.relative_to(OUTPUT_DIR.parent)}")
            return None
        return path.read_text(encoding="utf-8")

    return get_html


def _html_path(target_date_str: str, key: str) -> Path:
    return x_dir(target_date_str) / f"{target_date_str}_{key}.html"


def _import_extractor_gui(logger):
    """twitter-html-extractor の src/create_twitter_html_all.py を読み込む。"""
    load_dotenv()
    extractor_dir = Path(os.getenv("TWITTER_EXTRACTOR_DIR") or DEFAULT_EXTRACTOR_DIR).expanduser()
    if not (extractor_dir / "src" / "create_twitter_html_all.py").exists():
        logger.error(f"twitter-html-extractorが見つかりません: {extractor_dir}（.envのTWITTER_EXTRACTOR_DIRで指定してください）")
        return None
    if str(extractor_dir) not in sys.path:
        sys.path.insert(0, str(extractor_dir))
    try:
        return importlib.import_module("src.create_twitter_html_all")
    except Exception as e:
        logger.error(f"twitter-html-extractorの読み込みに失敗しました: {e}")
        return None


def _fetch_series_episodes(series_url: str, logger) -> list:
    try:
        resp = requests.get(series_url, headers=BaseScraper.HEADERS, timeout=BaseScraper.TIMEOUT)
        resp.raise_for_status()
    except Exception as e:
        logger.error(f"シリーズページの取得に失敗しました ({series_url}): {e}")
        return []
    return extract_episodes(resp.text)


def _keep_manual_urls(results: list, out_path: Path):
    """URLを特定できなかった回は、前回のx.jsonに手で入れたURLを引き継ぐ。"""
    if not out_path.exists():
        return
    try:
        previous = json.loads(out_path.read_text(encoding="utf-8")).get("episodes", [])
    except ValueError:
        return
    manual = {
        p.get("tweet_url"): p.get("url")
        for p in previous
        if p.get("url") and not is_search_url(p.get("url")) and p.get("tweet_url")
    }
    for r in results:
        if is_search_url(r.url) and r.tweet_url in manual:
            r.url = manual[r.tweet_url]
            r.search_query = ""


def clean_input(text: str) -> str:
    """入力から制御文字（Escなど）と前後の空白を取り除く。"""
    return re.sub(r"[\x00-\x1f\x7f]", "", text).strip()


def _discard_pending_input():
    """ターミナルに溜まっている未読の入力を捨てる。"""
    try:
        import termios
        termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except Exception:
        pass


def _ask_unresolved_urls(results: list) -> bool:
    """見つからなかった番組ごとにGoogle検索URLを表示し、調べた正しいURLの入力を待つ。

    何も入力せずEnterならその番組は飛ばす（x.jsonにはGoogle検索URLのまま残る）。
    戻り値: 1件でもURLを入力したか
    """
    unresolved = [r for r in results if is_search_url(r.url)]
    if not unresolved:
        return False
    print(f"\n=== NHK ONEで見つからなかった番組（{len(unresolved)}件） ===")
    if not sys.stdin.isatty():
        # 対話できない場合は検索URLだけを出す
        for r in unresolved:
            print(r.url)
        return False

    print("検索URLで調べて、正しいエピソードURLを入力してください（Enterだけで飛ばします）。")
    # X検索のGUI操作で押したEscキーなどがターミナルの入力に残っているため、聞く前に捨てる
    _discard_pending_input()
    changed = False
    for i, r in enumerate(unresolved, 1):
        print(f"\n[{i}/{len(unresolved)}] {r.program_name} ({r.broadcast_time}) {r.title}")
        print(r.url)
        while True:
            try:
                answer = clean_input(input("正しいURL: "))
            except EOFError:
                # 入力が終わった（Ctrl+Dなど）。残りは飛ばし、ここまでの入力は保存する
                print()
                return changed
            if not answer:
                print("飛ばしました（あとで xsearch をやり直すと、もう一度聞きます）。")
                break
            if answer.startswith(("http://", "https://")) and not is_search_url(answer):
                r.url = answer
                r.search_query = ""
                changed = True
                break
            print("http:// か https:// で始まるエピソードのURLを入力してください。")
    return changed
