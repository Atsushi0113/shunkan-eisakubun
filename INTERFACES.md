# INTERFACES.md — モジュール間インターフェース仕様書（実装エージェント必読）

全エージェントはこの仕様に**厳密に**従うこと。ここに書かれた関数シグネチャ・ファイル名・JSONスキーマを勝手に変更しない。
コーディングルール: 型ヒント必須、docstringは日本語、ファイルI/Oは `encoding='utf-8'`、subprocess は `shell=False`＋引数リスト、ユーザー向けエラーは日本語・ログは英語。

## 1. 作業ディレクトリ構造（教材1本 = 1ワークディレクトリ）

`output/<slug>/` （slug は動画タイトルから生成した安全なASCII文字列＋日付）

```
output/<slug>/
├── source.m4a            # yt-dlp でダウンロードした音声
├── meta.json             # {"title": str, "source_url": str, "duration": float}
├── transcript.json       # transcriber の出力
├── sentences.json        # segmenter の出力
├── translations.json     # 和訳貼り戻しのパース結果
├── audio/
│   ├── en_001.mp3 ...    # 切り出した英語音声
│   └── ja_001.mp3 ...    # edge-tts の日本語音声
├── manifest.json         # packager が生成
└── <slug>.zip            # 最終教材パッケージ
```

ファイル名の採番: `f"en_{no:03d}.mp3"` / `f"ja_{no:03d}.mp3"`（no が 1000 以上なら自然に4桁になる `f"{no:03d}"` の仕様でよい）。

## 2. 共通例外（generator/src/errors.py — gen-core エージェントが作成）

```python
class GeneratorError(Exception):
    """パイプライン共通例外。user_message は日本語でGUIダイアログに表示される。"""
    def __init__(self, user_message: str, log_message: str = "") -> None: ...
    # 属性: self.user_message: str, self.log_message: str
```

各モジュールは失敗時に `GeneratorError` を送出する（内部例外は `raise GeneratorError(...) from e`）。

## 3. generator/src モジュール仕様

### downloader.py
```python
def validate_url(url: str) -> str
    # http/https のみ許可。前後空白除去して返す。不正なら GeneratorError（日本語メッセージ）。
def probe_title(url: str) -> str
    # ダウンロードせずメタデータのみ取得しタイトルを返す（pipeline.make_slug 用）。失敗は GeneratorError。
def download_audio(url: str, work_dir: Path, progress_cb: Callable[[str], None] | None = None) -> Path
    # yt-dlp を Python API（import yt_dlp）で使用。format="bestaudio[ext=m4a]/bestaudio/best"、
    # outtmpl は work_dir/"source.%(ext)s"。既に source.* があれば再ダウンロードせずそのパスを返す（再開性）。
    # 完了後 meta.json（title, source_url, duration）を保存。戻り値は音声ファイルパス。
```

### transcriber.py
```python
DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"
def transcribe(audio_path: Path, work_dir: Path, model: str = DEFAULT_MODEL,
               progress_cb: Callable[[str], None] | None = None) -> dict
    # mlx_whisper.transcribe(str(audio_path), path_or_hf_repo=model, word_timestamps=True, language="en")
    # 結果を transcript.json に保存して dict を返す。既に transcript.json があれば読み込んで返す（再開性）。
```
transcript.json スキーマ（whisper出力から必要部分を正規化）:
```json
{"language": "en", "segments": [
  {"start": 0.0, "end": 3.2, "text": " Hello.",
   "words": [{"word": " Hello.", "start": 0.0, "end": 0.5}]}
]}
```
`words` が無いセグメントも許容（キー自体省略可）。

### segmenter.py
```python
def split_sentences(transcript: dict) -> list[dict]
    # segments を連結し、文末記号（. ! ?）で文単位に分割。略語（Mr. Dr. St. U.S. e.g. i.e. etc.）では区切らない。
    # 各文の start/end は word タイムスタンプから決定（words が無い場合はセグメント境界と文字数比で補間）。
    # 空文・記号のみの文は除外。戻り値: [{"no": 1, "en": "...", "start": 0.0, "end": 3.2}, ...]
def save_sentences(sentences: list[dict], work_dir: Path) -> Path   # sentences.json に保存
def load_sentences(work_dir: Path) -> list[dict]
```
sentences.json スキーマ: `{"sentences": [{"no": int, "en": str, "start": float, "end": float}]}`

### audio_cutter.py
```python
def find_ffmpeg() -> str
    # shutil.which("ffmpeg") → 無ければ ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"] を探索。
    # 見つからなければ GeneratorError（brew install ffmpeg を案内する日本語メッセージ）。
def cut_sentences(source_audio: Path, sentences: list[dict], audio_dir: Path,
                  margin_pre: float = 0.15, margin_post: float = 0.20,
                  progress_cb: Callable[[int, int], None] | None = None) -> list[Path]
    # 各文につき: start' = max(0, start - margin_pre), dur = (end + margin_post) - start'
    # subprocess.run([ffmpeg, "-nostdin", "-y", "-ss", f"{start':.3f}", "-i", str(source_audio),
    #                 "-t", f"{dur:.3f}", "-vn", "-codec:a", "libmp3lame", "-qscale:a", "4", str(out)],
    #                shell=False, capture_output=True)
    # 出力: audio_dir/en_{no:03d}.mp3。既存ファイルはスキップ（再開性）。progress_cb(done, total)。
```

### translation_io.py
```python
def build_prompt(sentences: list[dict]) -> str
    # AIチャット貼り付け用プロンプト。内容: 「以下の英文を1文ずつ自然な日本語に訳し、
    # 『番号. 訳文』の形式のみで、1行1文、全N文、余計な説明なしで出力してください」＋番号付き英文リスト。
def parse_translations(pasted_text: str, expected_count: int) -> dict[int, str]
    # 貼り戻しテキストをパース。受理する行: 正規表現 r"^\s*(\d+)[\.．。:：、)）]?\s*(.+?)\s*$"
    # 検証: 番号が 1..expected_count をちょうど1回ずつカバーすること。欠番・重複・件数不一致は
    # GeneratorError（どの番号が欠けているか等を日本語で具体的に示す）。マッチしない行は無視する。
def save_translations(translations: dict[int, str], work_dir: Path) -> Path  # translations.json に保存
def load_translations(work_dir: Path) -> dict[int, str]
```
translations.json スキーマ: `{"translations": {"1": "訳文", "2": "..."}}`（キーはstr化した番号）

### tts.py
```python
DEFAULT_VOICE = "ja-JP-NanamiNeural"
def synthesize_all(translations: dict[int, str], audio_dir: Path, voice: str = DEFAULT_VOICE,
                   progress_cb: Callable[[int, int], None] | None = None) -> list[Path]
    # edge_tts.Communicate(text, voice).save(...) を asyncio で実行（本関数自体は同期。内部で asyncio.run）。
    # 出力: audio_dir/ja_{no:03d}.mp3。既存ファイルはスキップ。ネットワークエラーは GeneratorError
    # （「ネットワーク接続を確認してください」等の日本語メッセージ）。
```

### packager.py
```python
FORMAT_VERSION = 1
def build_manifest(sentences: list[dict], translations: dict[int, str], meta: dict) -> dict
    # 下記スキーマの manifest dict を構築。en/ja 音声の存在は呼び出し側で保証済みとする。
def create_package(work_dir: Path, out_zip: Path | None = None) -> Path
    # work_dir から sentences/translations/meta を読み、manifest.json を保存し、
    # zipfile.ZipFile(out_zip, "w", zipfile.ZIP_STORED) で manifest.json と audio/*.mp3 を格納。
    # arcname は "manifest.json", "audio/en_001.mp3" 形式（work_dir 外への書き込み・絶対パス禁止）。
    # 既定の out_zip は work_dir/f"{work_dir.name}.zip"。
```
manifest.json スキーマ:
```json
{
  "format_version": 1,
  "title": "動画タイトル",
  "source_url": "https://...",
  "created_at": "2026-07-23T19:00:00+09:00",
  "sentences": [
    {"no": 1, "en": "...", "ja": "...",
     "en_audio": "audio/en_001.mp3", "ja_audio": "audio/ja_001.mp3",
     "source_start": 12.34, "source_end": 15.10}
  ]
}
```

### pipeline.py（GUIから呼ばれる高水準API）
```python
def make_slug(title: str) -> str
    # タイトルを ASCII 安全なslugへ（英数と-_のみ、最大40字）＋"_YYYYMMDD"。空になったら "course_YYYYMMDD"。
def step1_fetch_and_transcribe(url: str, output_root: Path,
                               progress_cb: Callable[[str], None] | None = None) -> Path
    # validate_url → work_dir 作成 → download_audio → transcribe → split_sentences → save_sentences
    # → cut_sentences まで実行し work_dir を返す。
def step2_get_prompt(work_dir: Path) -> str            # load_sentences → build_prompt
def step3_apply_translations(work_dir: Path, pasted_text: str) -> int   # パース→保存、文数を返す
def step4_synthesize(work_dir: Path, progress_cb=None) -> None          # load_translations → synthesize_all
def step5_package(work_dir: Path) -> Path              # create_package、zipパスを返す
```

## 4. player/ ファイル構成と契約

読み込み順: `index.html` が `zipread.js` → `db.js` → `app.js` を `<script>`（非module、グローバル関数）で読み込む。
UIは全て日本語。iPhone Safari（縦画面）最適化。外部CDN読み込み禁止（全て同梱）。

### zipread.js
```js
// グローバル: async function readZip(arrayBuffer) -> Map<string /*arcname*/, Uint8Array>
// EOCD探索→セントラルディレクトリ走査。STORE(0)はそのまま、DEFLATE(8)は
// new DecompressionStream("deflate-raw") で伸長。ZIP64・暗号化zipは非対応（エラー）。
// arcname の検証は呼び出し側(db.js)で行う。
```

### db.js
```js
// IndexedDB名 "shunkan_player" version 1。objectStore:
//   "courses": keyPath "id"  → {id, title, source_url, created_at, imported_at, sentences:[{no,en,ja,en_audio,ja_audio}]}
//   "audio":   keyPath ["courseId","name"] → {courseId, name, data}   // data: ArrayBuffer(音声バイナリ)。旧形式 {blob: Blob} も読み取り互換
//   "state":   keyPath "courseId" → {courseId, selected:[no...], lastNo, settings:{pauseSec, rate, showEn, selectedOnly}}
// グローバルAPI（全て Promise を返す）:
//   dbImportZip(arrayBuffer) -> course   // manifest.json をパース・検証して保存。id は crypto.randomUUID()
//   dbListCourses() -> [{id,title,created_at,sentenceCount}]
//   dbGetCourse(id) -> course
//   dbGetAudioURL(courseId, name) -> objectURL文字列（内部でBlob取得→URL.createObjectURL）
//   dbDeleteCourse(id)、dbGetState(courseId)、dbSaveState(state)
// manifest検証: format_version===1、sentences が配列で各要素に no/en/ja/en_audio/ja_audio、
//   音声パスは /^audio\/(en|ja)_\d{3,}\.mp3$/ に一致し zip 内に実在すること。不一致はエラー（日本語メッセージ）。
// XSS対策: en/ja テキストは表示時に textContent でのみ挿入（innerHTML禁止）。
```

### app.js（再生ステートマシン）
- 画面: ①教材一覧（インポートボタン=`<input type="file" accept=".zip">`、教材カード、削除）②練習画面
- 練習画面: ヘッダ（戻る、教材名、n/N）、文リスト（番号・日本語・チェックボックス・現在文ハイライト、英文表示トグルで英文も表示）、コントロール（前へ／もう一度／再生・停止／次へ）、設定（ポーズ秒数スライダ 1〜10秒、再生速度 0.5〜1.5、選択した文のみループ ON/OFF）
- 再生シーケンス（1文）: 日本語音声 → ポーズ（pauseSec秒）→ 英語音声 → 0.8秒 → 次の文へ自動進行
- **単一の `new Audio()` インスタンスを使い回す**（初回のユーザー操作で unlock し、以降 src 差し替え→play()。iOS自動再生対策）
- 早押し: 前へ／次へ／もう一度は再生中いつでも即時反応（現在の audio.pause() → タイマー全クリア → 対象文の頭から）
- 「選択した文のみループ」ON時: チェック済みの文だけを順に再生し、最後まで行ったら先頭に戻る。OFF時は全文を順に再生し最終文で停止
- 状態（チェック・最終位置・設定）は変更のたびに dbSaveState
- objectURL は使い終わったら revoke してメモリリークを防ぐ

### sw.js / manifest.webmanifest
- キャッシュ対象はアプリ殻のみ: `index.html, styles.css, app.js, db.js, zipread.js, manifest.webmanifest, icons/*`
- キャッシュ名にバージョン（例 `shell-v1`）。activate で旧キャッシュ削除。教材データ・blob URLは絶対にキャッシュしない
- fetch は same-origin の GET のみ cache-first。`manifest.webmanifest`: name "瞬間英作文プレーヤー", short_name "瞬間英作文", display "standalone", start_url "./", background/theme 白系, icons 192/512
- 登録は app.js から `navigator.serviceWorker.register("./sw.js")`（存在チェック付き）

## 5. テスト方針
- pytest 対象: segmenter（文分割・略語・タイムスタンプ補間）、translation_io（正常系・欠番・重複・件数不一致・余計な行の無視）、packager（manifest生成・zip内容・arcname安全性）
- ネットワーク・whisperモデル・ffmpeg 実行を要するテストは書かない（それらは統合検証で実施）
- テストから `generator/src` を import する際は `sys.path` 調整ではなく、リポジトリ直下から `python -m pytest generator/tests` で実行できるよう `generator/` に `__init__.py` は置かず、`generator/tests/conftest.py` で `sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))` とし、テストは `import segmenter` のようにフラットに import する。src 内モジュール同士も同様にフラット import（`from errors import GeneratorError`）とする。main.py も `sys.path` に `src` を追加してからフラット import する。
