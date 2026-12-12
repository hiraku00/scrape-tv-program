# ニュース番組情報収集・投稿システム (News Scraper)

## セットアップ

1. **環境変数の準備**
   `.env.example` をコピーして `.env` ファイルを作成し、必要なAPIキーを設定してください。
   ```bash
   cp .env.example .env
   ```

## 使い方

すべての操作は `main.py` を通じて行います。

### 1. 番組情報の収集
指定した日付（YYYYMMDD）の情報を収集し、整理・ソート済みのテキストファイルを生成します。
**日付を省略した場合は、自動的に前日の情報が取得されます。**
生成されたファイルを編集して、投稿内容を最終調整します。

```bash
python main.py gather [20260507]
```
生成ファイル:
- `output/YYYYMMDD.txt`: 投稿用ファイル。文字数制限を超える場合は自動で分割されます。手で編集するのはこのファイルです。
- `output/YYYYMMDD.raw.txt`: 分割前の生データ（記録用）。`merge` / `append` / `open` / `post` はすべて `.txt` を読み、`.raw.txt` は `.txt` が無いときだけ使います。

`output` 直下には最新日付の出力だけを置きます。`gather` / `merge` の実行後、それより前の日付の `YYYYMMDD.txt` / `.raw.txt` は月別フォルダ（`output/YYMM/`、例: `output/2612/`）へ自動で移します（同じ名前のファイルがあれば上書き）。

NHKの番組は、初回放送に加えて再放送（アンコール）も収集対象です。番組ページの一覧には「初回放送日」しか表示されないため、ページに埋め込まれた放送予定データ（直近・次回の放送日時）から対象日の再放送を判定します。このデータはエピソードごとに直近・次回の各1回分しか保持されないため、再放送の取得は放送日から日を置かずに実行してください。

### 2. X(@NHK_BS1)からの番組取得

「英雄たちの選択」「アナザーストーリーズ」「世界のドキュメンタリー」は、NHK ONEの番組ページだけでは再放送（選）や正しい回のタイトルを取りこぼすため、@NHK_BS1の告知ポスト（`NHK BS1 12/09 21:00 アナザーストーリーズ「スーパーカー狂想曲」` の形式）から取得します。

```bash
python main.py xsearch [20260507]
```

- twitter-html-extractor のGUI操作で、`config/programs.json` の `xsearch` に定義した3つのキーワードでXを検索します。座標の確認（`保存された位置を使用しますか？`）、検索欄のクリアと入力、待ち時間、HTMLのコピーまで、extractorと同じ関数・同じ設定（extractorの `data/config/positions.json` と `config.py` の `WAIT_SECONDS`）を使います。
- extractorは、このリポジトリと同じ階層の `twitter-html-extractor` を使います。
- 検索クエリは `英雄の選択 from:NHK_BS1` のように期間を付けずに検索します（`since`/`until` を付けると正しく取れないため）。該当日は、検索結果のポスト本文の日付（`NHK BS1 12/10 ...`）で絞り込みます。コピーされるのは画面に表示されたポストだけなので、古い日付を指定すると結果に含まれないことがあります。
- エピソードURLは、番組のシリーズページに埋め込まれたエピソード情報と、放送日時→タイトルの順に照合して決めます。終了時刻もここから補います。
- 取得したHTMLは `output/x/YYMM/YYYYMMDD_<番組キー>.html`（容量が大きいためgitでは管理しません）、結果は `output/x/YYMM/YYYYMMDD.x.json` に、月別フォルダへ直接保存します（手で移す必要はありません）。`--from-html` を付けると、X検索をせずに保存済みのHTMLを解析し直します。
- シリーズページに無い古い回の再放送などはURLを特定できません。その場合は最後に、見つからなかった番組を1件ずつ、Google検索URL（クエリ `"番組名" "タイトル" "NHK ONE"` を埋め込んだもの）とともに表示し、入力待ちになります。検索して見つけた正しいエピソードURLを入力すると `.x.json` に保存されます。Enterだけで飛ばした番組は、`.x.json` の `url` がGoogle検索URLのまま残り、次にxsearchを実行したときにもう一度聞かれます（入力済みのURLは再実行しても残ります）。

### 3. gatherとxsearchの結果の統合

```bash
python main.py merge [20260507]
```

`output/YYYYMMDD.txt`（無ければ `.raw.txt`、月別アーカイブも参照）と `output/x/YYMM/YYYYMMDD.x.json` を統合して、`.txt` / `.raw.txt` を作り直します。同じ回（同じURL、または同じ番組名・タイトル・開始時刻）はX側を残します。X側でURLを特定できなかった回は、gather側（手で入れたものを含む）のURLを引き継ぎます。何度実行しても結果は同じです。

### 4. watch-list DBへの登録

`gather` の結果を確認・編集した後、以下を実行するとwatch-listのDBへ登録します。手で編集した `.txt` の内容を使います（分割済みでも問題ありません）。`output/YYYYMMDD.*` がない場合は、`output/YYMM/YYYYMMDD.*` の月別アーカイブも参照します。

事前に`.env`またはシェルの環境変数へwatch-list APIの接続情報を設定してください。

```bash
export WATCH_LIST_API_URL="https://your-watch-list.example.com"
export WATCH_LIST_ACCESS_CLIENT_ID="..."
export WATCH_LIST_ACCESS_CLIENT_SECRET="..."
```

```bash
python main.py append [20260507]
```

登録先はwatch-listの`POST /api/imports`です。放送局を正規化した媒体名（`NHK` / `テレ東` / `BS-TBS` など）を「人物・媒体」、番組名を「番組・連載名」、当日の放送内容を「タイトル」、放送局・時間を「内容・メモ」、番組ページをリンクとして登録します。リンク名はURLに応じて `NHK ONE` / `テレ東BIZ` / `BS-TBS` などに正規化されます。番組ページのURLが無いタイトル（アーカイブ非公開の番組など）もリンク無しで登録されます。放送日時（収集日＋放送時刻の開始時刻、日本時間）も `airedAt` として送り、watch-listの一覧は同じ日の中でその時刻順に並びます。

重複判定は `sourceSystem=tv-program` の `externalId` で行います。`externalId` には放送日と正規化URLを含めるため、同じアーカイブURLを複数の放送日で共有する番組も日付ごとに登録できます。URLが無い場合は放送日・番組名・タイトル・放送時間の組で重複判定します。

ただし、NHK ONEのエピソードURL（`.../ep/<ID>`）のように1回の放送に固有なURLは、放送日が異なっても同一URLが登録済みであれば重複としてスキップします。これにより、再放送で同じ回が別の日に収集されてもwatch-listには重複登録されません。報道1930のアーカイブ一覧URLのように複数の放送日で共有されるURLは、従来どおり放送日ごとに登録されます。

### 5. URLの確認
取得したURLに間違いがないか、ブラウザで一括確認できます。
（日付省略時は前日。月別フォルダに移した日付も開けます）
```bash
python main.py open [20260507]
```

### 6. Twitterへの投稿
`YYYYMMDD.txt` の内容を読み込み、自動で分割して投稿します。
（日付省略時は前日）
実行時にコンソール上で**投稿内容のプレビュー**が表示され、`y` を入力したときだけ投稿します。確認せずに投稿するには `--yes` を付けます（対話できない環境では `--yes` が無いと投稿しません）。
```bash
python main.py post [20260507]
```

### 自動分割機能について
Twitterの文字数制限（日本語140文字相当）を超える番組ブロックがある場合、`gather` 実行時に自動的に適切な箇所で分割し、複数のツイートとして投稿できるように構成します。分割されたツイートはスレッドとして順番に投稿されます。

## ディレクトリ構造
- `core/`: ログ、モデル、ユーティリティ
- `scrapers/`: 各媒体のスクレイピングロジック
- `actions/`: コマンドの実体 (gather, xsearch, merge, append, post, open)
- `config/`: 番組設定 (`programs.json`)
- `output/`: 生成ファイル
- `tests/`: テスト（`pip install -r requirements-dev.txt` の後、`python3 -m pytest tests`）
