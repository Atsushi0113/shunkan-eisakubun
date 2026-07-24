# プロジェクト名: 瞬間英作文作成アプリ（動画→文単位練習教材ジェネレータ＋PWAプレーヤー）

> 入力元: `rough_plan.md`（2026-07-23 ユーザー合意事項を反映）
> 本計画書は make-plan スキルにより生成。実装は Claude Code、事前・事後レビューは Codex（`mcp__codex__codex`）が担当する。

## 1. アプリの概要

英語動画（主に YouTube）の URL を与えると、文単位の瞬間英作文練習教材（日本語合成音声＋**元動画から切り出した英語ネイティブ音声**）を Mac 上で自動生成し、iPhone の PWA プレーヤーで「日本語 → ポーズ → 英語」の順に練習できるようにする個人利用ツール。
教材の単位は「1文」。各文に通し番号を付け、早押しでのスキップ／リピート、チェックした文だけのループ練習に対応する。
構成は「Mac側: Python 製教材生成ツール」＋「iPhone側: 静的 PWA プレーヤー」の2コンポーネント。クラウド AI API キーは一切使用しない。

## 2. 技術スタック

- **Mac側（教材生成ツール）**
  - Python 3.x（venv: `~/venvs/shunkan_eisakubun` を新規作成）
  - GUI: `customtkinter`（既存 pptx_script_maker と同様の操作感）
  - 音声取得: `yt-dlp`
  - 文字起こし: `mlx-whisper`（M4 Mac の Metal 活用、第一候補）／代替 `faster-whisper`
  - 音声切り出し: `ffmpeg`（システム依存、`brew install ffmpeg`。`shutil.which` で自動検出）
  - 日本語TTS: `edge-tts`（非同期処理はスレッド分離）
  - 和訳: プロンプト自動生成 → 操作者が AI チャットにコピペ → 結果を貼り戻し（API キー不使用の既存運用を踏襲）
- **iPhone側（PWAプレーヤー）**
  - フレームワークなしの vanilla HTML / CSS / JavaScript（ビルドステップなし、個人利用の保守性優先）
  - Service Worker（オフライン動作）＋ Web App Manifest（ホーム画面追加）
  - 教材保存: IndexedDB（音声 Blob と manifest を格納）
  - zip 展開: `zip.js` などの単一ファイルライブラリを**ローカル同梱**（CDN 依存を避ける）
- **データベース**: なし（Mac側はファイルベース、iPhone側は IndexedDB のみ）
- **ホスティング**: GitHub Pages（公開するのは `player/` のプレーヤー本体のみ。教材データは絶対に含めない）
- **テスト**: `pytest`（Mac側モジュール）、iPhone 実機 Safari ＋ Mac の Safari/Chrome（PWA動作確認）

## 3. ディレクトリ構成

```
瞬間英作文作成アプリ_project/
├── plan.md                      # 本計画書
├── rough_plan.md                # 元のラフ計画
├── README.md                    # 使い方・法的注意（私的使用の範囲）を明記
├── .gitignore
├── requirements.txt             # バージョン完全固定
├── generator/                   # Mac側教材生成ツール
│   ├── main.py                  # customtkinter GUI 起動点
│   ├── src/
│   │   ├── __init__.py
│   │   ├── downloader.py        # yt-dlp による音声取得（URLバリデーション含む）
│   │   ├── transcriber.py       # mlx-whisper 文字起こし（タイムスタンプ付き）
│   │   ├── segmenter.py         # 文分割・通し番号付与・切り出しマージン調整
│   │   ├── audio_cutter.py      # ffmpeg で一文ずつ英語音声を切り出し
│   │   ├── translation_io.py    # 和訳プロンプト生成＋貼り戻しテキストのパース
│   │   ├── tts.py               # edge-tts で日本語音声合成
│   │   └── packager.py          # manifest.json 生成＋教材 zip 化
│   └── tests/                   # pytest 単体テスト
│       ├── test_segmenter.py
│       ├── test_translation_io.py
│       └── test_packager.py
├── player/                      # PWA プレーヤー（GitHub Pages 公開対象はここだけ）
│   ├── index.html
│   ├── app.js                   # 再生制御・文リスト・選択ループ
│   ├── db.js                    # IndexedDB ラッパ
│   ├── styles.css
│   ├── sw.js                    # Service Worker（アプリ殻のみキャッシュ）
│   ├── manifest.webmanifest
│   ├── lib/                     # zip 展開ライブラリ（ローカル同梱）
│   └── icons/
└── output/                      # 生成された教材 zip（git 管理外）
```

### 教材パッケージ仕様（manifest.json の骨子）

```json
{
  "format_version": 1,
  "title": "動画タイトル",
  "source_url": "https://...",
  "created_at": "2026-07-23T00:00:00+09:00",
  "sentences": [
    {
      "no": 1,
      "en": "The most important thing is to enjoy it.",
      "ja": "一番大切なのは楽しむことです。",
      "en_audio": "en_001.mp3",
      "ja_audio": "ja_001.mp3",
      "source_start": 12.34,
      "source_end": 15.10
    }
  ]
}
```

### 和訳貼り戻しフォーマット（translation_io の仕様）

- 生成プロンプトは「番号付き英文リスト＋訳出指示」をクリップボードにコピーできる形で出力する。
- 貼り戻しは `1. 日本語訳` 形式の番号付きテキストを想定し、番号の欠落・重複・文数不一致を検出してユーザーに日本語ダイアログで警告する。

## 4. セキュリティ要件

### 機密情報管理
- [ ] 本アプリは**APIキー・シークレットを一切使用しない**設計とする（whisper/edge-tts/yt-dlp はすべてキー不要）
- [ ] 万一将来キーを導入する場合は環境変数または `.env`（`.gitignore` 登録済み）に限定し、ハードコード禁止
- [ ] `.claude/settings.local.json` に機密情報を含めない

### `.gitignore` テンプレート

```
# 環境変数・シークレット
.env
.env.*
*.key
*.pem
config.yaml   # APIキーを含む場合

# Claude Code ローカル設定
.claude/settings.local.json

# Python
__pycache__/
*.pyc
*.egg-info/
.venv/

# OS
.DS_Store
Thumbs.db

# データ・キャッシュ
*.db
*.sqlite3
data/

# 本プロジェクト固有: 動画由来の教材データは絶対に公開しない
output/
*.zip
*.mp3
*.m4a
*.wav
downloads/
```

### 入力バリデーション
- [ ] URL バリデーション: `yt-dlp` へ渡す前に URL 形式を検証し、`subprocess` 引数はリスト形式・`shell=False` で実行
- [ ] 貼り戻し和訳テキストのパースは番号・文数を厳密検証（外部AI応答をそのまま信用しない）
- [ ] 出力ファイルパスのディレクトリトラバーサル対策（教材 zip 内のファイル名は生成側で機械的に採番）
- [ ] PWA 側: zip 展開時に manifest の `format_version`・ファイル名（`^(en|ja)_\d{3}\.mp3$`）を検証し、想定外エントリは無視
- [ ] SQL は使用しない（該当なし。IndexedDB はキー・バリューのみ）

### 依存パッケージ
- [ ] `requirements.txt` にバージョン完全固定（`^`/`~` 不使用）
- [ ] 導入前に各パッケージの信頼性確認、導入後 `pip audit` で脆弱性チェック
- [ ] PWA のライブラリは CDN 参照せずローカル同梱し、取得時にバージョンと配布元を記録

### 法的・運用上の注意（README に明記）
- [ ] YouTube 利用規約は動画ダウンロードを禁止しており、本ツールは日本の著作権法30条（私的使用目的の複製）の範囲での個人学習利用に限る
- [ ] 生成した教材（動画由来音声・書き起こし）の配布・公開・アップロードを行わない
- [ ] GitHub Pages に公開するのはプレーヤーのコードのみで、教材データを含むファイルはリポジトリに含めない（上記 `.gitignore` で担保）

### Codex セキュリティレビュー観点（事前・事後レビュー共通）
- プロンプトインジェクション対策（貼り戻しテキスト・動画メタデータ等の外部由来文字列の扱い）
- クレデンシャルリーク（APIキー・パスワードのハードコードがないこと）
- 外部入力のサニタイズ（URL、zip 内ファイル名、和訳テキスト）
- 機密情報・教材データの除外（`.gitignore` の適切さ）
- `subprocess` の安全な使用（`shell=False`・引数リスト形式）

## 5. 実装フェーズ

> **AI分業体制（全フェーズ共通）**
> - 実装担当: Claude Code（必要に応じ Agent Teams で並行実装）
> - 事前レビュー: Codex（`mcp__codex__codex`）— 設計の妥当性・セキュリティリスク監査
> - 事後レビュー: Codex（`mcp__codex__codex`）— コード品質・エラーハンドリング・セキュリティ要件充足の監査
>
> **※ 2026-07-23 ユーザー指示: 今回の実装では Codex 事前・事後レビュー（各フェーズの 5.x.1 / 5.x.3）は実施しない。また Gemini レビューは今後一切実施しない（全プロジェクト共通方針）。品質担保は Claude Code のサブエージェントによる内部レビューで行う。**
> - 各フェーズ完了時に `pytest` を実行し、グリーンであることを確認してから次フェーズへ進む

### Phase 1: Mac側パイプラインのコア（URL → 文単位の英語音声＋英文リスト）

**ゴール**: URL を与えると `downloads/` に音声、`work/` に文字起こし結果、文単位に切り出した `en_NNN.mp3` と暫定 manifest が生成される（CLI レベルで動作）。

#### 5.1.1 Codex事前レビュー
`mcp__codex__codex` を以下のプロンプトで呼び出す:
> 瞬間英作文教材ジェネレータの Phase 1 設計をレビューしてください。対象: plan.md の Phase 1（yt-dlp による音声取得 → mlx-whisper 文字起こし → 文分割・番号付与 → ffmpeg による文単位切り出し）。観点: (1) mlx-whisper のセグメント境界を文単位に整形する方法の妥当性（文結合・分割・マージン±100〜200ms）、(2) subprocess を shell=False で安全に使えているか、URL バリデーションの方式、(3) 長い動画（30分超）でのメモリ・処理時間の見積もりと分割処理の要否、(4) エラーハンドリング設計（ダウンロード失敗・文字起こし失敗時の再開性）。

#### 5.1.2 Claude Codeによる実装
- **Agent A（downloader + transcriber）**: `downloader.py`（URL検証・yt-dlp 実行・音声正規化）、`transcriber.py`（mlx-whisper 実行、セグメント＋タイムスタンプの JSON 保存）
- **Agent B（segmenter + audio_cutter）**: `segmenter.py`（文分割・通し番号・マージン調整、単体テスト付き）、`audio_cutter.py`(ffmpeg 切り出し）
- 中間成果物（文字起こし JSON）を介して疎結合にし、再実行時は中間ファイルがあればスキップできるようにする
- `tests/test_segmenter.py` を含む単体テストを作成し `pytest` グリーンを確認

#### 5.1.3 Codex事後レビュー
`mcp__codex__codex` を以下のプロンプトで呼び出す:
> Phase 1 実装コード（generator/src/downloader.py, transcriber.py, segmenter.py, audio_cutter.py とテスト）をレビューしてください。観点: (1) subprocess の shell=False・引数リスト・パスのバリデーション、(2) 文分割ロジックの境界条件（極端に短い/長いセグメント、無音区間）、(3) エラーハンドリングと日本語ユーザー向けメッセージ/英語ログの分離、(4) 型ヒント・docstring・encoding='utf-8' の遵守、(5) テストカバレッジの過不足。

---

### Phase 2: 和訳ワークフロー＋日本語TTS＋教材パッケージ化＋GUI

**ゴール**: GUI 上で「URL入力 → 文字起こし → 和訳プロンプトのコピー → 和訳貼り戻し → 日本語音声合成 → 教材 zip 出力」が完結する。

#### 5.2.1 Codex事前レビュー
`mcp__codex__codex` を以下のプロンプトで呼び出す:
> Phase 2 設計をレビューしてください。対象: plan.md の Phase 2（和訳プロンプト生成と貼り戻しパース、edge-tts による日本語音声合成、manifest.json + zip パッケージ化、customtkinter GUI）。観点: (1) AI チャットからの貼り戻しテキストを信頼境界外の入力として扱うパース設計（番号欠落・文数不一致・余計な指示文の混入への耐性、プロンプトインジェクション対策）、(2) edge-tts の非同期処理とGUIスレッド分離の設計、(3) manifest.json スキーマの妥当性と将来拡張性、(4) zip 生成時のファイル名採番とトラバーサル対策。

#### 5.2.2 Claude Codeによる実装
- **Agent A（translation_io + tts）**: `translation_io.py`（プロンプト生成・貼り戻しパース・検証）、`tts.py`（edge-tts、スレッド分離、進捗コールバック）
- **Agent B（packager + GUI）**: `packager.py`（manifest 生成・zip 化）、`main.py`（customtkinter GUI: 進行状況表示、全テキストエリアにコピー/ペーストボタン、プログレスバー、日本語エラーダイアログ）
- `tests/test_translation_io.py`, `tests/test_packager.py` を作成し `pytest` グリーンを確認

#### 5.2.3 Codex事後レビュー
`mcp__codex__codex` を以下のプロンプトで呼び出す:
> Phase 2 実装コード（translation_io.py, tts.py, packager.py, main.py とテスト）をレビューしてください。観点: (1) 貼り戻しパースの堅牢性と異常系テストの網羅、(2) GUI フリーズ防止（長時間処理のスレッド化）と例外時のダイアログ表示、(3) zip 内ファイル名の機械的採番・トラバーサル対策、(4) APIキー等の混入がないこと、(5) requirements.txt のバージョン固定。

---

### Phase 3: PWAプレーヤー（コア機能一式）

**ゴール**: iPhone Safari で教材 zip を取り込み、オフラインで「日本語→ポーズ→英語」の自動再生、早押しスキップ/リピート、選択文のみループ練習ができる。

#### 5.3.1 Codex事前レビュー
`mcp__codex__codex` を以下のプロンプトで呼び出す:
> PWA プレーヤーの Phase 3 設計をレビューしてください。対象: plan.md の Phase 3（vanilla JS、zip インポート → IndexedDB 保存、Service Worker はアプリ殻のみキャッシュ、Web Audio ではなく HTMLAudioElement ベースの再生制御を想定）。観点: (1) iOS Safari の制約（自動再生ポリシー: ユーザー操作起点の再生連鎖、IndexedDB 容量と退避、ホーム画面追加時の挙動差）への対処、(2) 「日本語→ポーズ→英語→次の文」のステートマシン設計と早押し割り込みの競合対策、(3) zip 展開時の manifest / ファイル名検証（想定外エントリの無視）、(4) 教材データを Service Worker キャッシュに含めない設計の妥当性。

#### 5.3.2 Claude Codeによる実装
- **Agent A（データ層）**: `db.js`（IndexedDB: 教材の保存・一覧・削除・練習状態の永続化）、zip インポート（ローカル同梱ライブラリ、manifest 検証）
- **Agent B（再生・UI層）**: `app.js`（再生ステートマシン、早押しコントロール、文リスト＋チェックボックス、選択文のみループ、英文表示トグル、ポーズ長・再生速度設定）、`index.html` / `styles.css`（日本語UI、iPhone 画面最適化）
- **Agent C（PWA殻）**: `sw.js`（アプリ殻のみキャッシュ、更新戦略）、`manifest.webmanifest`、アイコン
- Mac の Safari ＋ レスポンシブモードで動作確認後、iPhone 実機で確認

#### 5.3.3 Codex事後レビュー
`mcp__codex__codex` を以下のプロンプトで呼び出す:
> Phase 3 実装コード（player/ 配下一式）をレビューしてください。観点: (1) iOS Safari の自動再生制約下で再生連鎖が破綻しないか（ユーザー操作起点の担保）、(2) 早押し連打・再生中の教材切替など競合状態の処理、(3) IndexedDB のエラー処理（容量超過・プライベートブラウズ）、(4) zip 由来データの検証（XSS: 英文・和訳文字列を innerHTML に入れていないか等）、(5) Service Worker のキャッシュ対象にユーザーデータが含まれていないか。

---

### Phase 4: 統合・実機検証・デプロイ・ドキュメント

**ゴール**: エンドツーエンド（URL → zip → iPhone 転送 → 練習）が実機で動作し、GitHub Pages にプレーヤーが公開され、README が整備されている。

#### 5.4.1 Codex事前レビュー
`mcp__codex__codex` を以下のプロンプトで呼び出す:
> Phase 4 のリリース前チェック計画をレビューしてください。対象: plan.md の Phase 4（GitHub Pages へのプレーヤー公開、README 整備、E2E 検証手順）。観点: (1) 公開リポジトリに教材データ・動画由来コンテンツが混入しない保証（.gitignore と公開前チェック手順）、(2) E2E テスト項目の網羅性（長尺動画、文数100超、和訳やり直し、iPhone 再インポート・オフライン練習）、(3) README の法的注意（YouTube 規約・著作権法30条・私的使用限定）の記載内容。

#### 5.4.2 Claude Codeによる実装
- **Agent A**: E2E 検証（テスト動画で全パイプライン実行 → AirDrop で iPhone へ → 実機練習フロー確認）、発見された不具合の修正
- **Agent B**: `README.md`（セットアップ手順: venv・brew 依存、使い方、法的注意）、GitHub リポジトリ整備（`player/` のみ公開する構成、GitHub Pages 設定手順の記載）
- 公開前に `git status` / zip・音声ファイル混入チェックを実施

#### 5.4.3 Codex事後レビュー
`mcp__codex__codex` を以下のプロンプトで呼び出す:
> リリース前最終監査をお願いします。対象: リポジトリ全体。観点: (1) 公開対象に教材データ・APIキー・個人情報が含まれていないか、(2) requirements.txt の固定バージョンと pip audit 結果、(3) README の手順どおりに新規環境で再現可能か、(4) セキュリティチェックリスト（plan.md 第4章）の全項目充足確認。

---

## 6. 未確定事項（実装中に判断・ユーザー確認）

- Whisper の文分割精度が低い動画（複数話者・音楽混じり）への対応: Phase 1 実装後にテスト動画で品質を見て、手動修正 UI の要否をユーザーに確認する
- ポーズ長の自動調整（英文語数×係数）の係数既定値: Phase 3 で実際に練習して調整
- iOS の IndexedDB 退避対策: 教材 zip を保管しておき再インポートで復旧、を基本方針とする（Phase 3 で README に明記）
