"""音声切り出しモジュール。

ffmpeg を使い、元音声から文単位の英語音声（en_XXX.mp3）を切り出す。
subprocess は shell=False・引数リスト形式で実行する。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from errors import GeneratorError

# shutil.which で見つからない場合に探索する候補パス
_FFMPEG_CANDIDATES: tuple[str, ...] = (
    "/opt/homebrew/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
)

# GeneratorError の log_message に含める stderr 末尾の最大文字数
_STDERR_TAIL_CHARS: int = 1000


def find_ffmpeg() -> str:
    """ffmpeg 実行ファイルのパスを探す。

    shutil.which("ffmpeg") を優先し、無ければ候補パス
    （/opt/homebrew/bin/ffmpeg, /usr/local/bin/ffmpeg）を探索する。

    Returns:
        ffmpeg 実行ファイルの絶対パス。

    Raises:
        GeneratorError: ffmpeg が見つからない場合。
    """
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in _FFMPEG_CANDIDATES:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise GeneratorError(
        "ffmpeg が見つかりません。ターミナルで「brew install ffmpeg」を実行して"
        "インストールしてから、再度お試しください。",
        "ffmpeg executable not found in PATH or candidate locations",
    )


def cut_sentences(source_audio: Path, sentences: list[dict], audio_dir: Path,
                  margin_pre: float = 0.15, margin_post: float = 0.20,
                  progress_cb: Callable[[int, int], None] | None = None) -> list[Path]:
    """各文の区間を元音声から mp3 で切り出す。

    各文について start' = max(0, start - margin_pre)、
    dur = (end + margin_post) - start' の区間を ffmpeg で切り出す。
    出力ファイル audio_dir/en_{no:03d}.mp3 が既に存在する場合はスキップする（再開性）。

    Args:
        source_audio: 元音声ファイルのパス。
        sentences: [{"no": int, "en": str, "start": float, "end": float}, ...]。
        audio_dir: 出力先ディレクトリ（無ければ作成する）。
        margin_pre: 文頭に付ける前マージン秒。
        margin_post: 文末に付ける後マージン秒。
        progress_cb: 進捗コールバック progress_cb(done, total)。

    Returns:
        切り出した（またはスキップした既存の）mp3 ファイルパスのリスト。

    Raises:
        GeneratorError: ffmpeg が見つからない・実行に失敗した場合。
    """
    if not source_audio.is_file():
        raise GeneratorError(
            "元音声ファイルが見つかりません。先に音声のダウンロードを実行してください。",
            f"source audio not found: {source_audio}",
        )
    ffmpeg = find_ffmpeg()
    audio_dir.mkdir(parents=True, exist_ok=True)

    total = len(sentences)
    out_paths: list[Path] = []
    for done, sentence in enumerate(sentences, start=1):
        no = int(sentence["no"])
        out_path = audio_dir / f"en_{no:03d}.mp3"
        if out_path.exists():
            # 既存ファイルはスキップ（再開性）
            out_paths.append(out_path)
            if progress_cb is not None:
                progress_cb(done, total)
            continue

        start = max(0.0, float(sentence["start"]) - margin_pre)
        dur = (float(sentence["end"]) + margin_post) - start
        cmd: list[str] = [
            ffmpeg, "-nostdin", "-y",
            "-ss", f"{start:.3f}",
            "-i", str(source_audio),
            "-t", f"{dur:.3f}",
            "-vn", "-codec:a", "libmp3lame", "-qscale:a", "4",
            str(out_path),
        ]
        try:
            result = subprocess.run(cmd, shell=False, capture_output=True)
        except OSError as e:
            raise GeneratorError(
                "音声の切り出しに失敗しました。ffmpeg を実行できません。",
                f"failed to execute ffmpeg: {e}",
            ) from e
        if result.returncode != 0:
            stderr_tail = result.stderr.decode("utf-8", errors="replace")[-_STDERR_TAIL_CHARS:]
            raise GeneratorError(
                f"音声の切り出しに失敗しました（文番号 {no}）。",
                f"ffmpeg failed with exit code {result.returncode} "
                f"for sentence {no}: {stderr_tail}",
            )
        out_paths.append(out_path)
        if progress_cb is not None:
            progress_cb(done, total)
    return out_paths
