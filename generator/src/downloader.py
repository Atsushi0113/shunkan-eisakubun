"""動画URLから音声をダウンロードするモジュール。

yt-dlp を Python API（import yt_dlp）で使用する。yt_dlp の import は関数内で行い、
未インストール環境でも本モジュールの import 自体は失敗しないようにしている。
"""

from __future__ import annotations

import json
import urllib.parse
from pathlib import Path
from typing import Any, Callable

from errors import GeneratorError

# ダウンロード途中・無関係ファイルとして無視する拡張子
_IGNORED_SUFFIXES: tuple[str, ...] = (".part", ".ytdl", ".temp", ".json")


def validate_url(url: str) -> str:
    """URLを検証し、前後の空白を除去して返す。

    http/https スキームのみ許可する。不正な場合は GeneratorError を送出する。

    Args:
        url: 検証対象のURL文字列。

    Returns:
        前後空白を除去したURL文字列。

    Raises:
        GeneratorError: URLが不正な場合。
    """
    stripped = url.strip()
    try:
        parsed = urllib.parse.urlparse(stripped)
    except ValueError as e:
        raise GeneratorError(
            "URLの形式が正しくありません。http または https のURLを入力してください。",
            f"urlparse failed for input: {stripped!r}",
        ) from e
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise GeneratorError(
            "URLの形式が正しくありません。http または https のURLを入力してください。",
            f"invalid URL scheme or netloc: {stripped!r}",
        )
    return stripped


def _find_source(work_dir: Path) -> Path | None:
    """work_dir 内の既存の音声ファイル source.* を探す。

    ダウンロード途中ファイル（.part 等）や meta.json は対象外。

    Args:
        work_dir: 作業ディレクトリ。

    Returns:
        見つかった音声ファイルのパス。無ければ None。
    """
    candidates = sorted(
        p
        for p in work_dir.glob("source.*")
        if p.is_file() and p.suffix.lower() not in _IGNORED_SUFFIXES
    )
    return candidates[0] if candidates else None


def _extract_info_nodownload(url: str) -> dict[str, Any]:
    """ダウンロードせずに動画メタデータを取得する内部ヘルパー。

    Args:
        url: 動画URL（検証済みであること）。

    Returns:
        yt-dlp が返すメタデータ辞書。取得できない場合は空辞書。

    Raises:
        GeneratorError: yt-dlp 未インストール、またはメタデータ取得に失敗した場合。
    """
    try:
        import yt_dlp
    except ImportError as e:
        raise GeneratorError(
            "yt-dlp がインストールされていません。仮想環境で pip install yt-dlp を実行してください。",
            "yt_dlp import failed",
        ) from e

    opts: dict[str, Any] = {
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "skip_download": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        raise GeneratorError(
            "動画情報の取得に失敗しました。URLとネットワーク接続を確認してください。",
            f"yt-dlp metadata fetch failed: {e}",
        ) from e
    return info if isinstance(info, dict) else {}


def probe_title(url: str) -> str:
    """動画タイトルのみを取得する（pipeline.make_slug 用の公開関数）。

    ダウンロードは行わず、メタデータのみ取得する。

    Args:
        url: 動画URL（検証済みであること）。

    Returns:
        動画タイトル。取得できない場合は空文字列。

    Raises:
        GeneratorError: yt-dlp 未インストール、またはメタデータ取得に失敗した場合。
    """
    return str(_extract_info_nodownload(url).get("title") or "")


def _write_meta(work_dir: Path, info: dict[str, Any], url: str) -> None:
    """meta.json（title / source_url / duration）を保存する内部ヘルパー。

    Args:
        work_dir: 作業ディレクトリ。
        info: yt-dlp のメタデータ辞書。
        url: 動画URL。
    """
    meta: dict[str, Any] = {
        "title": str(info.get("title") or ""),
        "source_url": url,
        "duration": float(info.get("duration") or 0.0),
    }
    with (work_dir / "meta.json").open("w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def download_audio(
    url: str,
    work_dir: Path,
    progress_cb: Callable[[str], None] | None = None,
) -> Path:
    """動画URLから音声をダウンロードし、work_dir/source.<ext> として保存する。

    既に source.* が存在する場合は再ダウンロードせずそのパスを返す（再開性）。
    ダウンロード完了後、meta.json（title / source_url / duration）を保存する。

    Args:
        url: 動画URL（validate_url 済みであること）。
        work_dir: 作業ディレクトリ（無ければ作成する）。
        progress_cb: 進捗メッセージを受け取るコールバック（任意）。

    Returns:
        ダウンロードした音声ファイルのパス。

    Raises:
        GeneratorError: yt-dlp 未インストール、またはダウンロードに失敗した場合。
    """
    work_dir.mkdir(parents=True, exist_ok=True)

    existing = _find_source(work_dir)
    if existing is not None:
        if not (work_dir / "meta.json").exists():
            # 前回実行がダウンロード完了後・meta.json 書き込み前に中断していた場合の修復
            if progress_cb:
                progress_cb("動画情報を再取得しています...")
            _write_meta(work_dir, _extract_info_nodownload(url), url)
        if progress_cb:
            progress_cb("既存の音声ファイルを再利用します。")
        return existing

    try:
        import yt_dlp
    except ImportError as e:
        raise GeneratorError(
            "yt-dlp がインストールされていません。仮想環境で pip install yt-dlp を実行してください。",
            "yt_dlp import failed",
        ) from e

    def _hook(d: dict[str, Any]) -> None:
        """yt-dlp の進捗フックを progress_cb に中継する。"""
        if progress_cb is None:
            return
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            downloaded = d.get("downloaded_bytes")
            if total and downloaded is not None:
                percent = downloaded / total * 100
                progress_cb(f"音声をダウンロード中... {percent:.0f}%")
            else:
                progress_cb("音声をダウンロード中...")
        elif status == "finished":
            progress_cb("ダウンロード完了。")

    opts: dict[str, Any] = {
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": str(work_dir / "source.%(ext)s"),
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "progress_hooks": [_hook],
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as e:
        raise GeneratorError(
            "音声のダウンロードに失敗しました。URLとネットワーク接続を確認してください。",
            f"yt-dlp download failed: {e}",
        ) from e

    source = _find_source(work_dir)
    if source is None:
        raise GeneratorError(
            "ダウンロードした音声ファイルが見つかりませんでした。もう一度お試しください。",
            f"downloaded source file not found in {work_dir}",
        )

    if not isinstance(info, dict):
        info = {}
    _write_meta(work_dir, info, url)

    return source
