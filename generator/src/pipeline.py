"""GUIから呼ばれる高水準パイプラインAPI。

step1〜step5 の各関数が教材生成の各段階を実行する。
src 内モジュールはフラット import（INTERFACES.md §5 の方針に従う）。
"""

from __future__ import annotations

import datetime
import re
import unicodedata
from pathlib import Path
from typing import Callable

from errors import GeneratorError
from downloader import validate_url, download_audio, probe_title
from transcriber import transcribe
from segmenter import split_sentences, save_sentences, load_sentences
from audio_cutter import cut_sentences
from translation_io import (
    build_prompt,
    parse_translations,
    save_translations,
    load_translations,
)
from tts import synthesize_all
from packager import create_package


def make_slug(title: str) -> str:
    """動画タイトルからASCII安全なslugを生成する。

    NFKD正規化 → 空白を "_" に変換 → ASCII英数と "-" "_" のみ残し、
    最大40字に切り詰めて "_YYYYMMDD" を付加する。
    英数が1文字も残らない場合は "course_YYYYMMDD" を返す。

    Args:
        title: 動画タイトル。

    Returns:
        slug文字列（例: "My_Video_Title_20260723"）。
    """
    date_str = datetime.date.today().strftime("%Y%m%d")
    normalized = unicodedata.normalize("NFKD", title)
    normalized = re.sub(r"\s+", "_", normalized.strip())
    slug = "".join(
        c for c in normalized if c.isascii() and (c.isalnum() or c in "-_")
    )
    slug = slug[:40]
    if not any(c.isalnum() for c in slug):
        return f"course_{date_str}"
    return f"{slug}_{date_str}"


def step1_fetch_and_transcribe(
    url: str,
    output_root: Path,
    progress_cb: Callable[[str], None] | None = None,
) -> Path:
    """URL検証→ダウンロード→文字起こし→文分割→英語音声切り出しまで実行する。

    Args:
        url: 動画URL。
        output_root: 教材出力のルートディレクトリ（output/）。
        progress_cb: 進捗メッセージを受け取るコールバック（任意）。

    Returns:
        作成した作業ディレクトリ（output_root/<slug>/）のパス。

    Raises:
        GeneratorError: いずれかの段階で失敗した場合。
    """
    valid_url = validate_url(url)

    if progress_cb:
        progress_cb("動画情報を取得中...")
    title = probe_title(valid_url)
    slug = make_slug(title)
    work_dir = output_root / slug
    work_dir.mkdir(parents=True, exist_ok=True)

    audio_path = download_audio(valid_url, work_dir, progress_cb=progress_cb)
    transcript = transcribe(audio_path, work_dir, progress_cb=progress_cb)

    if progress_cb:
        progress_cb("文単位に分割しています...")
    sentences = split_sentences(transcript)
    if not sentences:
        raise GeneratorError(
            "文字起こし結果から文を検出できませんでした。別の動画でお試しください。",
            "no sentences detected from transcript",
        )
    save_sentences(sentences, work_dir)

    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    cut_cb: Callable[[int, int], None] | None = None
    if progress_cb is not None:
        outer_cb = progress_cb

        def _cut_cb(done: int, total: int) -> None:
            """切り出し進捗を文字列メッセージに変換して中継する。"""
            outer_cb(f"英語音声を切り出し中... {done}/{total}")

        cut_cb = _cut_cb

    cut_sentences(audio_path, sentences, audio_dir, progress_cb=cut_cb)

    return work_dir


def step2_get_prompt(work_dir: Path) -> str:
    """AIチャット貼り付け用の和訳プロンプトを生成して返す。

    Args:
        work_dir: 作業ディレクトリ。

    Returns:
        プロンプト文字列。

    Raises:
        GeneratorError: sentences.json の読み込みに失敗した場合。
    """
    sentences = load_sentences(work_dir)
    return build_prompt(sentences)


def step3_apply_translations(work_dir: Path, pasted_text: str) -> int:
    """貼り戻された和訳テキストをパースして保存し、文数を返す。

    Args:
        work_dir: 作業ディレクトリ。
        pasted_text: AIチャットから貼り戻された和訳テキスト。

    Returns:
        パースに成功した和訳の件数。

    Raises:
        GeneratorError: パース失敗（欠番・重複・件数不一致等）の場合。
    """
    sentences = load_sentences(work_dir)
    translations = parse_translations(pasted_text, len(sentences))
    save_translations(translations, work_dir)
    return len(translations)


def step4_synthesize(
    work_dir: Path,
    progress_cb: Callable[[int, int], None] | None = None,
) -> None:
    """保存済みの和訳から日本語音声を合成する。

    Args:
        work_dir: 作業ディレクトリ。
        progress_cb: 進捗 (done, total) を受け取るコールバック（任意）。

    Raises:
        GeneratorError: 和訳の読み込みまたは音声合成に失敗した場合。
    """
    translations = load_translations(work_dir)
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    synthesize_all(translations, audio_dir, progress_cb=progress_cb)


def step5_package(work_dir: Path) -> Path:
    """教材パッケージ（zip）を作成してそのパスを返す。

    Args:
        work_dir: 作業ディレクトリ。

    Returns:
        作成した zip ファイルのパス。

    Raises:
        GeneratorError: パッケージ作成に失敗した場合。
    """
    return create_package(work_dir)
