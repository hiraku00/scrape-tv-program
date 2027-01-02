"""gather/merge/appendで共有する、出力ファイルの検索・読み込み・書き出し。"""

import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from core.models import Episode
from core.utils import build_blocks, build_header, group_and_sort_episodes

OUTPUT_DIR = Path(__file__).parent.parent / "output"


def archive_dir(target_date_str: str) -> Path:
    """月別アーカイブのディレクトリ（output/YYMM）。"""
    return OUTPUT_DIR / target_date_str[2:6]


_DATED_OUTPUT_RE = re.compile(r"^(\d{8})(\.raw)?\.txt$")


def archive_old_outputs() -> List[Path]:
    """output直下には最新日付の出力だけを残し、それより前の日付のファイルを月別フォルダ（output/YYMM）へ移す。

    同じ名前のファイルが月別フォルダにあれば上書きする。直下に .raw.txt が無い日付は、
    月別フォルダに残っている古い .raw.txt を消す（新しい .txt と食い違う古い .raw.txt を残さないように）。
    戻り値: 移したファイルの移動先
    """
    by_date: dict[str, List[Path]] = {}
    for path in OUTPUT_DIR.iterdir():
        m = _DATED_OUTPUT_RE.match(path.name)
        if m and path.is_file():
            by_date.setdefault(m.group(1), []).append(path)
    if len(by_date) <= 1:
        return []

    latest = max(by_date)
    moved = []
    for date_str, paths in by_date.items():
        if date_str == latest:
            continue
        dest_dir = archive_dir(date_str)
        dest_dir.mkdir(parents=True, exist_ok=True)
        stale_raw = dest_dir / f"{date_str}.raw.txt"
        if stale_raw.exists() and not any(p.name.endswith(".raw.txt") for p in paths):
            stale_raw.unlink()
        for path in paths:
            dest = dest_dir / path.name
            path.replace(dest)
            moved.append(dest)
    return moved


def x_dir(target_date_str: str) -> Path:
    """X検索のHTMLとxsearchの結果（YYYYMMDD.x.json）の置き場所（output/x/YYMM）。"""
    return OUTPUT_DIR / "x" / target_date_str[2:6]


def x_json_path(target_date_str: str) -> Path:
    """xsearchの結果（YYYYMMDD.x.json）のパス。"""
    return x_dir(target_date_str) / f"{target_date_str}.x.json"


def resolve_output_file(target_date_str: str) -> Optional[Path]:
    """対象日の出力ファイルを、直下と月別アーカイブから探す。

    手で編集するのは .txt なので .txt を優先する（.raw.txt は .txt が無いときだけ使う）。
    分割済みの .txt も parse_output でそのまま読める。
    """
    for base in (OUTPUT_DIR, archive_dir(target_date_str)):
        for suffix in (".txt", ".raw.txt"):
            candidate = base / f"{target_date_str}{suffix}"
            if candidate.exists():
                return candidate
    return None


def write_output(out_dir: Path, target_date_str: str, episodes: List[Episode], backup: bool = False) -> tuple[Path, bool]:
    """番組ごとにまとめて .txt（分割済み）と、分割した場合は .raw.txt（分割前）を書き出す。

    backup=True なら、内容の違う既存の .txt（手で編集したものなど）を output/bk/ に残してから書く。
    戻り値: (.txtのパス, 分割したか)
    """
    sorted_items = group_and_sort_episodes(episodes)
    overall_header = build_header(datetime.strptime(target_date_str, "%Y%m%d"))
    raw_blocks, final_blocks, needs_split = build_blocks(sorted_items, overall_header)

    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{target_date_str}.txt"
    raw_file = out_dir / f"{target_date_str}.raw.txt"

    content = overall_header + "\n\n".join(final_blocks) + "\n"
    if backup:
        _backup_existing(target_date_str, content)

    if needs_split:
        raw_file.write_text(overall_header + "\n\n".join(raw_blocks) + "\n", encoding="utf-8")
    elif raw_file.exists():
        raw_file.unlink()

    out_file.write_text(content, encoding="utf-8")
    return out_file, needs_split


def _backup_existing(target_date_str: str, new_content: str):
    """既存の .txt が新しい内容と違えば、output/bk/（gitでは管理しない）に写しを残す。"""
    existing = resolve_output_file(target_date_str)
    if existing is None or existing.name.endswith(".raw.txt"):
        return
    old_content = existing.read_text(encoding="utf-8")
    if old_content == new_content:
        return
    backup_dir = OUTPUT_DIR / "bk"
    backup_dir.mkdir(parents=True, exist_ok=True)
    path = backup_dir / f"{target_date_str}_{datetime.now():%Y%m%d%H%M%S}.txt"
    path.write_text(old_content, encoding="utf-8")
    print(f"既存の {existing.name} と内容が違うため、元のファイルを残しました: output/bk/{path.name}")


def parse_output(content: str) -> List[Episode]:
    """gatherが生成した（手編集された場合も含む）テキストをEpisodeのリストへ戻す。"""
    episodes = []
    current_program = None
    current_channel = ""
    current_time = ""
    pending_title = None

    def flush(url: str = ""):
        episodes.append(Episode(
            program_name=current_program,
            channel=current_channel,
            title=pending_title,
            url=url,
            broadcast_time=current_time,
        ))

    for line in content.splitlines():
        if line.startswith("●"):
            if pending_title:
                flush()
            current_program, current_channel, current_time = _parse_program_header(line)
            pending_title = None
        elif line.startswith("・"):
            if pending_title:
                flush()
            pending_title = line[1:].strip()
        elif pending_title and line.startswith(("http://", "https://")):
            flush(line.strip())
            pending_title = None

    if pending_title:
        flush()

    return episodes


def _parse_program_header(header: str) -> tuple[str, str, str]:
    if "(" not in header:  # 手編集で「(放送局 時刻)」が無くなった見出し
        return header[1:].strip(), "", ""
    program_name, details = header[1:].rsplit("(", 1)
    details = details.rstrip(")")
    time_match = re.search(r"\s(\d{1,2}:\d{2}(?:-\d{1,2}:\d{2})?)$", details)
    if time_match:
        return program_name, details[:time_match.start()].strip(), time_match.group(1)
    return program_name, details, ""
