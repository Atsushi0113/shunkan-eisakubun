"""mlx-whisper による文字起こしモジュール。

mlx_whisper の import は関数内で行い、未インストール環境でも
本モジュールの import 自体は失敗しないようにしている。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from errors import GeneratorError

DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"


def _normalize_result(result: dict[str, Any]) -> dict[str, Any]:
    """whisper の出力から必要部分のみを正規化した transcript dict を作る。

    segments の start / end / text と、存在する場合は words（word / start / end）
    のみを残す。words が取得できないセグメントでは words キー自体を省略する。

    Args:
        result: mlx_whisper.transcribe の戻り値。

    Returns:
        transcript.json スキーマに従う dict。
    """
    segments: list[dict[str, Any]] = []
    for seg in result.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        if seg.get("start") is None or seg.get("end") is None:
            continue
        norm_seg: dict[str, Any] = {
            "start": float(seg["start"]),
            "end": float(seg["end"]),
            "text": str(seg.get("text") or ""),
        }
        words_raw = seg.get("words")
        if words_raw:
            words: list[dict[str, Any]] = []
            for w in words_raw:
                if not isinstance(w, dict):
                    continue
                if w.get("start") is None or w.get("end") is None:
                    continue
                words.append(
                    {
                        "word": str(w.get("word") or ""),
                        "start": float(w["start"]),
                        "end": float(w["end"]),
                    }
                )
            if words:
                norm_seg["words"] = words
        segments.append(norm_seg)
    return {
        "language": str(result.get("language") or "en"),
        "segments": segments,
    }


def transcribe(
    audio_path: Path,
    work_dir: Path,
    model: str = DEFAULT_MODEL,
    progress_cb: Callable[[str], None] | None = None,
) -> dict:
    """音声ファイルを文字起こしし、結果を transcript.json に保存して返す。

    既に transcript.json が存在する場合は読み込んで返す（再開性）。

    Args:
        audio_path: 文字起こし対象の音声ファイルパス。
        work_dir: 作業ディレクトリ（transcript.json の保存先）。
        model: mlx-whisper のモデル指定（Hugging Face リポジトリ名）。
        progress_cb: 進捗メッセージを受け取るコールバック（任意）。

    Returns:
        transcript.json スキーマに従う dict。

    Raises:
        GeneratorError: 音声ファイルが無い、mlx-whisper 未インストール、
            または文字起こしに失敗した場合。
    """
    transcript_path = work_dir / "transcript.json"
    if transcript_path.exists():
        try:
            with transcript_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                if progress_cb:
                    progress_cb("既存の文字起こし結果を再利用します。")
                return data
        except (json.JSONDecodeError, OSError):
            # 壊れた transcript.json は無視して再文字起こしする
            pass

    if not audio_path.exists():
        raise GeneratorError(
            "音声ファイルが見つかりません。先にダウンロードを実行してください。",
            f"audio file not found: {audio_path}",
        )

    try:
        import mlx_whisper
    except ImportError as e:
        raise GeneratorError(
            "mlx-whisper がインストールされていません。仮想環境で pip install mlx-whisper を実行してください。",
            "mlx_whisper import failed",
        ) from e

    if progress_cb:
        progress_cb("文字起こしを実行中です（数分かかることがあります）...")

    try:
        result = mlx_whisper.transcribe(
            str(audio_path),
            path_or_hf_repo=model,
            word_timestamps=True,
            language="en",
        )
    except Exception as e:
        raise GeneratorError(
            "文字起こしに失敗しました。音声ファイルとモデル設定を確認してください。",
            f"mlx_whisper.transcribe failed: {e}",
        ) from e

    transcript = _normalize_result(result)

    work_dir.mkdir(parents=True, exist_ok=True)
    with transcript_path.open("w", encoding="utf-8") as f:
        json.dump(transcript, f, ensure_ascii=False, indent=2)

    if progress_cb:
        progress_cb("文字起こしが完了しました。")

    return transcript
