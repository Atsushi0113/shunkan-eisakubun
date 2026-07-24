"""edge-tts による日本語音声合成モジュール。

訳文辞書から日本語音声（ja_XXX.mp3）を生成する。edge_tts の import は
関数内で行い、非同期APIは asyncio.run で同期APIとして提供する。
同時実行はセマフォで3並列程度に制御する。
"""

import asyncio
from collections.abc import Callable
from pathlib import Path

from errors import GeneratorError

DEFAULT_VOICE: str = "ja-JP-NanamiNeural"

# edge-tts への同時リクエスト数（サーバ負荷・レート制限対策）
_MAX_CONCURRENCY: int = 3


def synthesize_all(
    translations: dict[int, str],
    audio_dir: Path,
    voice: str = DEFAULT_VOICE,
    progress_cb: Callable[[int, int], None] | None = None,
) -> list[Path]:
    """全訳文の日本語音声を edge-tts で合成し、mp3 ファイルとして保存する。

    出力は audio_dir/ja_{no:03d}.mp3。既に存在するファイルは合成をスキップする
    （再開性）。本関数自体は同期関数であり、内部で asyncio.run により
    非同期合成を実行する。同時実行はセマフォで3並列に制限する。

    Args:
        translations: 番号→訳文の辞書。
        audio_dir: 音声ファイルの出力ディレクトリ。
        voice: edge-tts の音声名（既定: ja-JP-NanamiNeural）。
        progress_cb: 進捗コールバック。progress_cb(done, total) で呼ばれる。

    Returns:
        生成（またはスキップ）した mp3 ファイルのパスのリスト（番号順）。

    Raises:
        GeneratorError: edge-tts が未インストールの場合、または合成に失敗した
            場合（ネットワーク接続の確認を促す日本語メッセージ）。
    """
    try:
        import edge_tts
    except ImportError as e:
        raise GeneratorError(
            "音声合成ライブラリ edge-tts がインストールされていません。"
            "仮想環境で pip install -r requirements.txt を実行してください。",
            f"edge_tts import failed: {e}",
        ) from e

    audio_dir.mkdir(parents=True, exist_ok=True)
    items: list[tuple[int, str]] = sorted(translations.items())
    total: int = len(items)

    async def _synthesize_one(
        semaphore: asyncio.Semaphore, no: int, text: str
    ) -> Path:
        """1文の日本語音声を合成する（既存ファイルはスキップ）。

        書きかけファイルの残留を防ぐため、一時ファイル（.part）に保存してから
        アトミックに正式名へ改名する。失敗・キャンセル時（asyncio.CancelledError
        は BaseException 直下のため except BaseException で捕捉）は一時ファイルを
        削除して再送出する（再開時の誤スキップ防止）。
        """
        out_path: Path = audio_dir / f"ja_{no:03d}.mp3"
        if not out_path.exists():
            tmp_path: Path = audio_dir / f"ja_{no:03d}.mp3.part"
            async with semaphore:
                try:
                    communicate = edge_tts.Communicate(text, voice)
                    await communicate.save(str(tmp_path))
                    # 完全に書き終えてから正式名へアトミックに改名する
                    tmp_path.replace(out_path)
                except BaseException:
                    tmp_path.unlink(missing_ok=True)
                    raise
        return out_path

    async def _run_all() -> list[Path]:
        """全文を3並列で合成し、進捗を通知する。"""
        semaphore = asyncio.Semaphore(_MAX_CONCURRENCY)
        done: int = 0
        results: dict[int, Path] = {}

        async def _task(no: int, text: str) -> None:
            nonlocal done
            path = await _synthesize_one(semaphore, no, text)
            results[no] = path
            done += 1
            if progress_cb is not None:
                progress_cb(done, total)

        await asyncio.gather(*(_task(no, text) for no, text in items))
        return [results[no] for no, _ in items]

    try:
        return asyncio.run(_run_all())
    except GeneratorError:
        raise
    except Exception as e:
        raise GeneratorError(
            "日本語音声の合成に失敗しました。ネットワーク接続を確認してから、"
            "もう一度お試しください。",
            f"edge-tts synthesis failed: {e}",
        ) from e
