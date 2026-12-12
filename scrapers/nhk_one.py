"""NHK ONE（www.web.nhk）のページ解析で共通に使う関数。"""

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import List


def parse_rsc_objects(html: str) -> list:
    """Next.js が self.__next_f.push([1,"..."]) で埋め込む RSC ペイロードを JSON オブジェクト列に復元する。"""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', html)
    try:
        payload = "".join(json.loads('"' + c + '"') for c in chunks)
    except ValueError:
        return []
    objs = []
    for line in payload.split("\n"):
        m = re.match(r"^[0-9a-f]+:([\[{].*)$", line)
        if not m:
            continue
        try:
            objs.append(json.loads(m.group(1)))
        except ValueError:
            pass
    return objs


def iter_rsc_dicts(html: str):
    """埋め込みJSON内のすべてのdictを、出現順（親が先）にたどる。"""
    def walk(o):
        if isinstance(o, dict):
            yield o
            for v in o.values():
                yield from walk(v)
        elif isinstance(o, list):
            for v in o:
                yield from walk(v)

    for obj in parse_rsc_objects(html):
        yield from walk(obj)


@dataclass
class EpisodeInfo:
    """シリーズページに埋め込まれた1エピソード分の情報。"""
    id: str
    name: str
    # (開始, 終了) のISO 8601文字列（例: "2026-12-09T21:00:00+09:00"）
    events: List[tuple] = field(default_factory=list)


EVENT_KEYS = ("detailedRecentEvent", "detailedComingEvent", "releasedEvent")


def extract_episodes(html: str) -> List[EpisodeInfo]:
    """シリーズページの埋め込みJSONから、エピソードのID・名前・放送日時を取り出す。"""
    found: dict[str, EpisodeInfo] = {}

    for o in iter_rsc_dicts(html):
        ep_id = o.get("id")
        if not ep_id or not any(k in o for k in EVENT_KEYS):
            continue
        info = found.setdefault(ep_id, EpisodeInfo(id=ep_id, name=o.get("name") or ""))
        if not info.name and o.get("name"):
            info.name = o["name"]
        for key in EVENT_KEYS:
            ev = o.get(key) or {}
            start, end = ev.get("startDate", ""), ev.get("endDate", "")
            if start and (start, end) not in info.events:
                info.events.append((start, end))
    return list(found.values())


def normalize_title(text: str) -> str:
    """タイトル照合用に、全角半角・空白・括弧・記号の違いを吸収する。"""
    text = unicodedata.normalize("NFKC", text or "")
    text = text.replace("〜", "~").replace("～", "~")
    # 括弧・空白・区切り記号は照合では無視する
    return re.sub(r"[\s「」『』“”\"'‘’()（）\[\]【】〈〉《》~・、。,.!?！？:：▽▼/／-]", "", text).lower()
