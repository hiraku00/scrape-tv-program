"""merge: gatherの結果とxsearchの結果（.x.json）を統合して、出力ファイルを作り直す。"""

import json
from dataclasses import replace
from pathlib import Path
from typing import Optional

from core.logger import setup_logger
from core.models import Episode
from core.output import OUTPUT_DIR, archive_old_outputs, parse_output, resolve_output_file, write_output, x_dir
from scrapers.nhk_one import normalize_title
from scrapers.x_nhkbs1 import is_search_url


def run_merge(target_date_str: str):
    logger = setup_logger("merge")

    x_path = _resolve_x_json(target_date_str)
    if x_path is None:
        logger.error(f"xsearchの結果が見つかりません: output/x/{target_date_str[2:6]}/{target_date_str}.x.json（先に xsearch を実行してください）")
        return
    x_episodes = [
        Episode(
            program_name=e["program_name"],
            channel=e["channel"],
            title=e["title"],
            url=e.get("url", ""),
            broadcast_time=e.get("broadcast_time", ""),
        )
        for e in json.loads(x_path.read_text(encoding="utf-8")).get("episodes", [])
    ]

    gather_path = resolve_output_file(target_date_str)
    if gather_path is None:
        logger.warning(f"gatherの結果が見つからないため、xsearchの結果だけで作成します: output/{target_date_str}.txt")
        gather_episodes = []
        out_dir = OUTPUT_DIR
    else:
        gather_episodes = parse_output(gather_path.read_text(encoding="utf-8"))
        out_dir = gather_path.parent

    merged = merge_episodes(gather_episodes, x_episodes)
    if not merged:
        logger.warning("統合できる番組情報がありませんでした。")
        return

    out_file, needs_split = write_output(out_dir, target_date_str, merged)
    replaced = len(gather_episodes) + len(x_episodes) - len(merged)
    status = f"gather {len(gather_episodes)}件 + X {len(x_episodes)}件（重複{replaced}件）→ {len(merged)}件"
    if needs_split:
        status += f"（自動分割実施。生データは {target_date_str}.raw.txt）"
    logger.info(f"=== 統合完了: {status} を {out_file.relative_to(OUTPUT_DIR.parent)} に保存しました ===")
    for path in archive_old_outputs():
        logger.info(f"前の日付の出力を月別フォルダへ移しました: {path.relative_to(OUTPUT_DIR.parent)}")


def merge_episodes(gather_episodes: list[Episode], x_episodes: list[Episode]) -> list[Episode]:
    """X側を優先して統合する。同じ回（同じURL、または同じ番組・タイトル・開始時刻）はX側を残す。

    mergeを繰り返しても、前回統合したX側の回が二重にならない。
    X側でURLを特定できなかった回（URLが空、またはGoogle検索URL）は、gather側（手で入れたものを含む）の同じ回のURLを引き継ぐ。
    """
    gather_urls = {_episode_key(e): e.url for e in gather_episodes if e.url and not is_search_url(e.url)}
    x_episodes = [
        replace(e, url=gather_urls.get(_episode_key(e), e.url)) if not e.url or is_search_url(e.url) else e
        for e in x_episodes
    ]
    x_urls = {e.url for e in x_episodes if e.url}
    x_keys = {_episode_key(e) for e in x_episodes}
    kept = [
        e for e in gather_episodes
        if not (e.url and e.url in x_urls) and _episode_key(e) not in x_keys
    ]
    return kept + x_episodes


def _episode_key(e: Episode) -> tuple:
    start = e.broadcast_time.split("-")[0] if e.broadcast_time else ""
    return (e.program_name, normalize_title(e.title), start)


def _resolve_x_json(target_date_str: str) -> Optional[Path]:
    candidate = x_dir(target_date_str) / f"{target_date_str}.x.json"
    return candidate if candidate.exists() else None
