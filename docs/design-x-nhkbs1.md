# 設計: X(@NHK_BS1)検索結果からNHK ONEのエピソードを特定してgatherに統合する

## 目的

次の3つのX検索結果から、対象日に放送されるNHK BSの番組（再放送の「選」を含む）を取り出す。
エピソードURL（`.../ep/<ID>`）を特定して `gather` の結果に統合し、既存の `append` でwatch-listへ登録する。

```
英雄の選択 from:NHK_BS1
アナザーストーリーズ from:NHK_BS1
世界のドキュメンタリー from:NHK_BS1
```

## なぜXが必要か（調査結果）

既存の `NHKScraper` に3番組のシリーズページを渡し、12/7〜12/10で試した結果と、手で整えた `output/2612/*.txt` を比べた。

| 日付 | 実際の放送（出力ファイル） | NHKScraperの結果 |
|---|---|---|
| 12/7 | アナザーストーリーズ 11:00「ラスベガスＶＳ．ＭＩＴの天才」 | 取れたが、タイトルが「運命の分岐点」（シリーズの副題）になった |
| 12/8 | 英雄たちの選択　選 21:00 / 世界のドキュメンタリー　選 11:00 | 取れなかった（再放送） |
| 12/9 | 英雄たちの選択 17:00 | 取れなかった |
| 12/9 | アナザーストーリーズ 21:00「スーパーカー狂想曲」 | タイトルが「運命の分岐点」になった |

役割を次のように分ける。

- **X（ツイート）**: どの番組が・何時から・どの回（タイトル）を・初回か再放送か、の情報源
- **NHK ONE（シリーズページ）**: その回のエピソードURLを特定する

## 実装で分かったこと・設計からの変更（2026-12-11）

- 告知ポストの書式は `NHK BS1 MM/DD HH:MM 番組名[選][▽|「|全角空白]タイトル #nhkbs1 ...` で、**放送の約3分前に投稿される**。
  検索クエリは指示どおり `英雄の選択 from:NHK_BS1` などで、**期間（since/until）は付けない**（付けるとXの仕様で正しく抽出できないため）。放送日は本文の `MM/DD` で判定する。
- ポスト内のリンク（t.co）は番組ごとに同じで、展開先は設定のシリーズページそのもの。**t.coの展開はしない**。
- シリーズページの埋め込みJSONには直近約10回分のエピソード（名前と直近・次回・初回の放送日時）が入っている。照合は **放送日時 → タイトル** の順。
  時間は合うがタイトルがまったく違う場合（差し替え前の予定が残っている等）は、タイトルが一致する回を優先する。
- 12/2〜12/10の実際のポスト10件で試し、シリーズページに載っている回（6件）はすべて手で整えた出力と同じURLになった。
  世界のドキュメンタリーの再放送（選）など古い回はシリーズページに無いため、Google検索用クエリを出す対象になる。
- mergeでは、X側でURLを特定できなかった回に、gather側（手で入れたもの）の同じ回のURLを引き継ぐ。
- 「英雄の選択」での検索は「英雄たちの選択」のポストに当たる（確認済み）。

## 全体の構成（4段）

```bash
python main.py gather   [YYYYMMDD]   # 既存。変更なし
python main.py xsearch  [YYYYMMDD]   # 新規。X検索3つ → 番組・タイトル・ep URL
python main.py merge    [YYYYMMDD]   # 新規。gatherの結果とxsearchの結果を統合
python main.py append   [YYYYMMDD]   # 既存。変更なし
```

| 段 | 入力 | 出力 |
|---|---|---|
| gather | 既存どおり | `output/YYYYMMDD.txt`（`.raw.txt`） |
| xsearch | X検索3つ（期間指定なし。本文の日付で該当日を抽出） | `output/x/YYMM/YYYYMMDD.x.json` |
| merge | 上の2つ | `output/YYYYMMDD.txt`（`.raw.txt`）を作り直す |
| append | 既存どおり | 変更なし |

段を分けると、X取得（画面操作）が失敗してもgatherをやり直さずに済み、途中の結果をファイルで確認・手直しできる。

## 1. xsearch

### 1-1. X検索とタイムラインの取得

- twitter-html-extractor と同じ方法を使う。検索欄に入力し、Copy HTML拡張のボタンを押してタイムラインのHTMLを取得する。全文は「さらに表示」の詳細ページから取る。
- 実装はextractorの処理（`src/create_twitter_html_all.py` / `src/extract_tweets_from_html.py`）を呼び出して使い回す。マウス位置の設定（`positions.json`）もextractorのものを使う。extractorの場所は `.env` の `TWITTER_EXTRACTOR_DIR` で指定する。
- 検索クエリに期間（since/until）は付けない。該当日は検索結果のポスト本文の日付で絞り込む。
- 取得したHTMLは `output/x/YYMM/YYYYMMDD_<番組キー>.html` に保存する（解析ルールの見直しや再実行用）。

### 1-2. ツイートの解析

各ツイートから次を取り出す。

| 項目 | 例 | 取り方 |
|---|---|---|
| 番組名 | 英雄たちの選択 | 設定で「検索キーワード → 正式名」を対応づける（`英雄の選択` → `英雄たちの選択`） |
| 再放送か | 選 | 「選」「アンコール」「再放送」が付いているか |
| タイトル | 幕府を再び偉大に！水野忠邦の「天保の改革」 | 「」内、または番組名の後の文字列 |
| 放送日 | 2026-12-09 | 本文の日付 → 「今夜」「きょう」ならツイートの日付 → 「あす」なら翌日 |
| 開始時刻 | 21:00 | 午前/午後表記は `convert_jp_ampm_to_24h` で変換 |
| リンク | t.co | ツイート内のURL |

- **放送日が対象日の候補だけ** を残す。放送日が判定できない候補はログに出して捨てる。
- 番組名の表記は既存の出力に合わせ、再放送は `英雄たちの選択　選` のように「　選」を付ける。チャンネルは `NHK BS`。

### 1-3. ep URLの特定

1. t.coを展開する（`requests.get(..., allow_redirects=True)` の最終URL）。展開先が `/ep/` ならそれを使う。
2. 一覧ページの場合は、**設定に定義した番組のシリーズページ** を取り、タイトルで照合する。
   - 照合対象: ページ内の `/ep/` リンクと、埋め込みJSON（既存の `_parse_rsc_objects`）に含まれるエピソード。
   - 正規化して比べる: NFKC、空白・「」『』・「選」を除く、`！`/`!` を揃える。
   - まず完全一致、無ければ部分一致（一方が他方を含む）。複数当たった場合は、埋め込みJSONの放送日時が対象日の開始時刻と一致するものを選ぶ。
3. 決まったepの詳細ページを取り、終了時刻が無ければ既存の `_extract_time_from_detail` で `HH:MM-HH:MM` にする。
4. **一覧に無い場合**: URLは空のまま `x.json` に `"url": ""` と `"search_query"` を入れて残す。xsearchの最後に、Google検索用のクエリをまとめてターミナルに出して終了する（後述）。

NHK ONEの処理（埋め込みJSONの解析、タイトルの正規化、詳細ページからの時刻取得）は `NHKScraper` と共通なので、`scrapers/nhk_one.py` に関数として切り出して両方から使う。

### 1-4. 一覧に無い回のGoogle検索クエリ

クエリは `番組名 タイトル NHK ONE` の3語にする（番組名は「　選」を除いた正式名）。

```
"英雄たちの選択" "シリーズ 島の歴史旅 種子島〜戦国を変えたイノベーション〜" "NHK ONE"
```

- 番組名とタイトルはそれぞれ `"` で囲み、完全一致で検索されるようにする。タイトル内の「」『』は外す。
- xsearchの最後に、見つからなかった件数分をまとめて出力する。

```
=== NHK ONEで見つからなかった番組（3件中1件） ===
英雄たちの選択　選 (NHK BS 21:00)
  タイトル: シリーズ 島の歴史旅 種子島〜戦国を変えたイノベーション〜
  ツイート: https://x.com/NHK_BS1/status/...
  検索: "英雄たちの選択" "シリーズ 島の歴史旅 種子島〜戦国を変えたイノベーション〜" "NHK ONE"
```

- 見つけたURLは `output/x/YYMM/YYYYMMDD.x.json` の `url` に手で入れてから `merge` する。URLが空のままでも `merge` はでき、その回はURL無しで出力される（`append` はURL無しでも登録できる）。

### 1-5. 出力 `output/x/YYMM/YYYYMMDD.x.json`

```json
{
  "date": "2026-12-08",
  "episodes": [
    {
      "program_name": "英雄たちの選択　選",
      "channel": "NHK BS",
      "title": "シリーズ　島の歴史旅　種子島〜戦国を変えたイノベーション〜",
      "url": "https://www.web.nhk/tv/an/heroes/pl/series-tep-2QVXZQV7NM/ep/77V4NJ7N93",
      "broadcast_time": "21:00-22:00",
      "tweet_url": "https://x.com/NHK_BS1/status/...",
      "search_query": ""
    }
  ]
}
```

`episodes` の各要素は `Episode` の項目に `tweet_url` と `search_query` を足したもの。

## 2. merge

1. `output/YYYYMMDD.raw.txt`（無ければ `.txt`）を `append` と同じ解析処理（`_parse_output`）で `Episode` のリストに戻す。月別アーカイブ（`output/YYMM/`）も探す。
2. `output/x/YYMM/YYYYMMDD.x.json` を読み、`Episode` のリストにする。
3. 統合する。同じep URLが両方にあれば、X側を残す（時間・タイトルが正確なため）。
4. 既存の `group_and_sort_episodes` → `build_blocks` で `.txt` / `.raw.txt` を作り直す。書き出し処理はgatherと共通の関数に切り出す。
5. 何度実行しても同じ結果になるようにする（X側の回が二重にならない）。

gatherの結果を手で直した内容は `_parse_output` で読み戻すので、merge後も残る。

## 3. 設定（`config/programs.json`）

既存の `twitter` セクション（API版、`nhk_docudocu`）は削除し、`TwitterScraper` もgatherから外す。

```json
"xsearch": {
  "user": "NHK_BS1",
  "channel": "NHK BS",
  "programs": [
    {"key": "heroes", "keyword": "英雄の選択", "name": "英雄たちの選択",
     "series_url": "https://www.web.nhk/tv/an/heroes/pl/series-tep-2QVXZQV7NM"},
    {"key": "another", "keyword": "アナザーストーリーズ", "name": "アナザーストーリーズ",
     "series_url": "https://www.web.nhk/tv/an/anotherstories/pl/series-tep-VWRZ1WWNYP"},
    {"key": "wdoc", "keyword": "世界のドキュメンタリー", "name": "世界のドキュメンタリー",
     "series_url": "https://www.web.nhk/tv/an/wdoc/pl/series-tep-WV2GPJ1YY9"}
  ]
}
```

検索クエリは `{keyword} from:{user}` で組み立てる（期間は付けない）。

## 4. テスト

- 取得したHTMLを `tests/fixtures/` に保存し、ツイート解析（番組・選・タイトル・放送日・時刻）を確かめる。
- シリーズページのHTMLを保存し、タイトル照合でep URLが決まること、見つからない場合に検索クエリが作られることを確かめる（ネットワークに出ない）。
- mergeを2回実行しても結果が変わらないこと、同じep URLならX側が残ることを確かめる。
- 12/7〜12/10の手で整えた出力（`output/2612/`）を正解として、3番組の分が一致するかを確かめる。

## 残っている点

- 実際のGUI操作（`python main.py xsearch`）での通し確認。
- シリーズページに無い古い回のURLを自動で引く手段（今は手でGoogle検索する）。
