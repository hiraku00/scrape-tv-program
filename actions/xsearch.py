"""xsearch: X(@NHK_BS1)の告知ポストから、対象日のNHK BSの番組とエピソードURLを取り出す。

X検索とHTMLの取得は core/browser.py のGUI操作（検索欄への入力とCopy HTML拡張のボタン押下）で行う。
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

import requests

from core.browser import fetch_search_html, resolve_positions
from core.config import load_config
from core.logger import setup_logger
from core.output import OUTPUT_DIR, x_dir, x_json_path
from scrapers.base import BaseScraper
from scrapers.nhk_one import extract_episodes
from scrapers.x_nhkbs1 import (
    RERUN_SUFFIX,
    XEpisode,
    is_search_url,
    parse_timeline_html,
    parse_tweet,
    to_x_episode,
)


def run_xsearch(target_date_str: str, from_html: bool = False) -> bool:
    logger = setup_logger("xsearch")
    target_date = datetime.strptime(target_date_str, "%Y%m%d")
    conf = load_config()["xsearch"]
    programs = conf["programs"]

    logger.info(f"=== X検索開始 ({target_date_str}) ===")

    # 1. キーワードごとに「検索 → HTMLコピー → 保存 → 抽出」を終えてから次の検索に進む
    if from_html:
        get_html = _saved_html_getter(target_date_str, logger)
    else:
        get_html = _search_html_getter(target_date_str, conf, logger)
    if get_html is None:
        return False

    # 2. 告知ポストを解析し、対象日の放送だけを残す
    candidates, parsed = _collect_candidates(programs, get_html, target_date, logger)

    # 3. シリーズページでエピソードを照合する
    results = _match_episodes(candidates, conf["channel"], logger)

    # 4. 保存（今回の検索に出なかった回と、手で入れたURLは前回から残す）
    out_path = x_json_path(target_date_str)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    previous = _load_previous(out_path)
    results += _carry_over(previous, results)
    results.sort(key=lambda r: r.broadcast_time)
    _keep_manual_urls(results, previous)
    _save_x_json(out_path, target_date, results)
    _clean_up_html(target_date_str, programs, parsed, logger)

    for r in results:
        url = "（URL未特定）" if is_search_url(r.url) else r.url
        logger.info(f"{r.program_name} ({r.channel} {r.broadcast_time}) {r.title} {url}")
    logger.info(f"=== X検索完了: {len(results)}件を {out_path.name} に保存しました ===")

    # 5. NHK ONEで見つからなかった回は、Google検索URLを1件ずつ出し、調べた正しいURLを入力してもらう
    if _ask_unresolved_urls(results):
        _save_x_json(out_path, target_date, results)
        logger.info(f"入力したURLを {out_path.name} に保存しました")
    return bool(parsed)  # 1番組もポストを読めなければ失敗


def _collect_candidates(programs: list, get_html, target_date: datetime, logger) -> tuple[list, list]:
    """番組ごとにHTMLを取得して告知ポストを読む。戻り値: (対象日の放送, ポストを読めた番組)"""
    candidates = []
    seen_tweets = set()
    parsed = []  # ポストを読めた番組（HTMLは不要になる）
    for program in programs:
        html = get_html(program)
        if not html:
            continue
        tweets = parse_timeline_html(html)
        logger.info(f"{program['name']}: ポスト{len(tweets)}件")
        if tweets:
            parsed.append(program)
        for tweet in tweets:
            if tweet.url in seen_tweets:
                continue
            seen_tweets.add(tweet.url)
            if tweet.has_show_more:
                logger.warning(f"本文が省略されたポストがあります（タイトルが途中で切れている可能性）: {tweet.url}")
            candidate = parse_tweet(tweet, programs, target_date.year)
            if candidate is None:
                logger.debug(f"告知の書式ではないためスキップ: {tweet.text[:60]}")
            elif candidate.air_date == target_date.date():
                candidates.append(candidate)
    return candidates, parsed


def _match_episodes(candidates: list, channel: str, logger) -> list:
    """放送をシリーズページのエピソードと照合する。シリーズページは番組ごとに1回だけ取得する。"""
    series_cache: dict[str, list] = {}
    results = []
    for candidate in sorted(candidates, key=lambda c: c.start_time):
        series_url = candidate.program["series_url"]
        if series_url not in series_cache:
            series_cache[series_url] = _fetch_series_episodes(series_url, logger)
        results.append(to_x_episode(candidate, channel, series_cache[series_url]))
    return results


def _clean_up_html(target_date_str: str, programs: list, parsed: list, logger):
    """解析できた番組のHTMLは消し、ポストを読めなかった番組の分だけ原因調査用に残す。"""
    for program in programs:
        path = _html_path(target_date_str, program["key"])
        if program in parsed:
            path.unlink(missing_ok=True)
        elif path.exists():
            logger.warning(f"ポストを読めなかったためHTMLを残します: {path.relative_to(OUTPUT_DIR.parent)}")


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
    """番組1つ分のX検索とHTMLの保存をGUI操作で行う関数を返す。"""
    positions = resolve_positions()
    x_dir(target_date_str).mkdir(parents=True, exist_ok=True)

    def get_html(program: dict):
        # 期間（since/until）は付けない。該当日は検索結果のポスト本文の日付で絞り込む
        query = f"{program['keyword']} from:{conf['user']}"
        logger.info(f"X検索: {query}")

        html = fetch_search_html(query, positions)
        if not html:
            logger.error(f"HTMLの取得に失敗しました: {program['name']}")
            return None

        path = _html_path(target_date_str, program["key"])
        path.write_text(html, encoding="utf-8")
        logger.info(f"HTMLを保存しました: {path.relative_to(OUTPUT_DIR.parent)}")
        return html

    return get_html


def _saved_html_getter(target_date_str: str, logger):
    """保存済みのHTMLを読む関数を返す（--from-html）。"""
    if not list(x_dir(target_date_str).glob(f"{target_date_str}_*.html")):
        logger.error("保存済みのHTMLがありません（解析できた番組のHTMLは削除されます）。--from-html を付けずに実行してください。")
        return None

    def get_html(program: dict):
        path = _html_path(target_date_str, program["key"])
        if not path.exists():
            logger.info(f"保存済みのHTMLがありません: {path.relative_to(OUTPUT_DIR.parent)}")
            return None
        return path.read_text(encoding="utf-8")

    return get_html


def _html_path(target_date_str: str, key: str) -> Path:
    return x_dir(target_date_str) / f"{target_date_str}_{key}.html"


def _fetch_series_episodes(series_url: str, logger) -> list:
    try:
        resp = requests.get(series_url, headers=BaseScraper.HEADERS, timeout=BaseScraper.TIMEOUT)
        resp.raise_for_status()
    except Exception as e:
        logger.error(f"シリーズページの取得に失敗しました ({series_url}): {e}")
        return []
    return extract_episodes(resp.text)


def _load_previous(out_path: Path) -> list:
    """前回のx.jsonの番組を返す。"""
    if not out_path.exists():
        return []
    try:
        return json.loads(out_path.read_text(encoding="utf-8")).get("episodes", [])
    except ValueError:
        return []


def _carry_over(previous: list, results: list) -> list:
    """前回の結果のうち、今回の結果に無い回を返す。

    日がたつと告知ポストが検索結果から流れるため、ポストを読めた番組でも前回の回を消さない。
    """
    def key(program_name: str, tweet_url: str) -> tuple:
        return program_name.removesuffix(RERUN_SUFFIX), tweet_url

    current = {key(r.program_name, r.tweet_url) for r in results}
    return [XEpisode(**e) for e in previous if key(e["program_name"], e["tweet_url"]) not in current]


def _keep_manual_urls(results: list, previous: list):
    """URLを特定できなかった回は、前回のx.jsonに手で入れたURLを引き継ぐ。"""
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
