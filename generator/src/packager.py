"""packager.py — manifest.json 生成と教材 zip パッケージ化モジュール。

INTERFACES.md §3 (packager.py) の契約に従い、work_dir 内の
sentences.json / translations.json / meta.json / audio/*.mp3 から
manifest.json を生成し、ZIP_STORED 方式で教材 zip を作成する。
"""

from __future__ import annotations

import json
import logging
import re
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from errors import GeneratorError

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1

#: 日本標準時（JST, UTC+9）
_JST = timezone(timedelta(hours=9))

#: zip 内に格納を許可する音声 arcname のパターン
_AUDIO_ARCNAME_RE = re.compile(r"^audio/(en|ja)_\d{3,}\.mp3$")


def _en_audio_arcname(no: int) -> str:
    """文番号から英語音声の arcname（例: "audio/en_001.mp3"）を返す。

    Args:
        no: 文の通し番号（1始まり）。

    Returns:
        zip 内での英語音声の相対パス文字列。
    """
    return f"audio/en_{no:03d}.mp3"


def _ja_audio_arcname(no: int) -> str:
    """文番号から日本語音声の arcname（例: "audio/ja_001.mp3"）を返す。

    Args:
        no: 文の通し番号（1始まり）。

    Returns:
        zip 内での日本語音声の相対パス文字列。
    """
    return f"audio/ja_{no:03d}.mp3"


def _load_json(path: Path, label: str) -> dict:
    """work_dir 内の JSON ファイルを読み込む。

    Args:
        path: 読み込む JSON ファイルのパス。
        label: エラーメッセージ用のファイル表示名（例: "sentences.json"）。

    Returns:
        パース済みの dict。

    Raises:
        GeneratorError: ファイルが存在しない、または JSON として不正な場合。
    """
    if not path.is_file():
        raise GeneratorError(
            f"{label} が見つかりません。前のステップからやり直してください。",
            f"required file not found: {path}",
        )
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        raise GeneratorError(
            f"{label} の読み込みに失敗しました。ファイルが壊れている可能性があります。",
            f"failed to load {path}: {e}",
        ) from e
    if not isinstance(data, dict):
        raise GeneratorError(
            f"{label} の形式が不正です。前のステップからやり直してください。",
            f"unexpected JSON top-level type in {path}: {type(data).__name__}",
        )
    return data


def _resolve_inside(work_dir: Path, arcname: str) -> Path:
    """arcname を work_dir 内の実ファイルパスへ安全に解決する。

    絶対パス・親ディレクトリ参照・work_dir 外への解決を拒否する
    （ディレクトリトラバーサル対策）。

    Args:
        work_dir: 教材ワークディレクトリ（resolve 済みであること）。
        arcname: zip 内相対パス（例: "audio/en_001.mp3"）。

    Returns:
        work_dir 内の実ファイルパス。

    Raises:
        GeneratorError: arcname が絶対パス・トラバーサル・work_dir 外を指す場合。
    """
    parts = Path(arcname).parts
    if Path(arcname).is_absolute() or ".." in parts:
        raise GeneratorError(
            "教材パッケージ内のファイル名が不正です。",
            f"unsafe arcname rejected: {arcname}",
        )
    candidate = (work_dir / arcname).resolve()
    if not candidate.is_relative_to(work_dir):
        raise GeneratorError(
            "教材パッケージ内のファイル名が不正です。",
            f"arcname resolves outside work_dir: {arcname} -> {candidate}",
        )
    return candidate


def build_manifest(
    sentences: list[dict], translations: dict[int, str], meta: dict
) -> dict:
    """manifest.json スキーマに従った manifest dict を構築する。

    en/ja 音声ファイルの存在確認は呼び出し側（create_package）で
    保証済みとする。created_at は JST（UTC+9）の ISO 8601 形式。

    Args:
        sentences: 文リスト。各要素は {"no": int, "en": str, "start": float, "end": float}。
        translations: 文番号 -> 日本語訳 の辞書。
        meta: {"title": str, "source_url": str, ...} のメタ情報。

    Returns:
        manifest.json スキーマ（INTERFACES.md §3）に従った dict。

    Raises:
        GeneratorError: 文番号に対応する和訳が欠けている場合。
    """
    missing = [int(s["no"]) for s in sentences if int(s["no"]) not in translations]
    if missing:
        nums = ", ".join(str(n) for n in missing)
        raise GeneratorError(
            f"和訳が見つからない文があります（{nums}番）。和訳の貼り付けからやり直してください。",
            f"missing translations for sentence numbers: {missing}",
        )

    manifest_sentences: list[dict] = []
    for s in sentences:
        no = int(s["no"])
        manifest_sentences.append(
            {
                "no": no,
                "en": str(s["en"]),
                "ja": str(translations[no]),
                "en_audio": _en_audio_arcname(no),
                "ja_audio": _ja_audio_arcname(no),
                "source_start": float(s["start"]),
                "source_end": float(s["end"]),
            }
        )

    return {
        "format_version": FORMAT_VERSION,
        "title": str(meta.get("title", "")),
        "source_url": str(meta.get("source_url", "")),
        "created_at": datetime.now(_JST).isoformat(timespec="seconds"),
        "sentences": manifest_sentences,
    }


def create_package(work_dir: Path, out_zip: Path | None = None) -> Path:
    """work_dir から manifest.json を生成し、教材 zip を作成する。

    sentences.json / translations.json / meta.json を読み込み、
    en/ja 音声ファイルの実在を確認したうえで manifest.json を保存し、
    zipfile.ZIP_STORED（無圧縮）で manifest.json と audio/*.mp3 を格納する。
    arcname は "manifest.json" と "audio/en_001.mp3" 形式のみ
    （絶対パス・work_dir 外参照は禁止）。

    Args:
        work_dir: 教材ワークディレクトリ。
        out_zip: 出力 zip パス。省略時は work_dir/f"{work_dir.name}.zip"。

    Returns:
        作成した zip ファイルのパス。

    Raises:
        GeneratorError: 必要ファイルの欠落・音声ファイルの不足・zip 作成失敗時。
    """
    work_dir = Path(work_dir).resolve()
    if not work_dir.is_dir():
        raise GeneratorError(
            "作業フォルダが見つかりません。手順を最初からやり直してください。",
            f"work_dir not found: {work_dir}",
        )

    sentences_data = _load_json(work_dir / "sentences.json", "sentences.json")
    translations_data = _load_json(work_dir / "translations.json", "translations.json")
    meta = _load_json(work_dir / "meta.json", "meta.json")

    sentences = sentences_data.get("sentences")
    if not isinstance(sentences, list) or not sentences:
        raise GeneratorError(
            "sentences.json に文データがありません。文字起こしからやり直してください。",
            f"no sentences in {work_dir / 'sentences.json'}",
        )

    raw_translations = translations_data.get("translations")
    if not isinstance(raw_translations, dict):
        raise GeneratorError(
            "translations.json に和訳データがありません。和訳の貼り付けからやり直してください。",
            f"no translations in {work_dir / 'translations.json'}",
        )
    translations: dict[int, str] = {int(k): str(v) for k, v in raw_translations.items()}

    # en/ja 音声ファイルの実在確認（欠けている番号を日本語で提示）
    audio_dir = work_dir / "audio"
    missing_en: list[int] = []
    missing_ja: list[int] = []
    for s in sentences:
        no = int(s["no"])
        if not (audio_dir / f"en_{no:03d}.mp3").is_file():
            missing_en.append(no)
        if not (audio_dir / f"ja_{no:03d}.mp3").is_file():
            missing_ja.append(no)
    if missing_en or missing_ja:
        parts: list[str] = []
        if missing_en:
            parts.append("英語音声: " + ", ".join(str(n) for n in missing_en) + "番")
        if missing_ja:
            parts.append("日本語音声: " + ", ".join(str(n) for n in missing_ja) + "番")
        raise GeneratorError(
            "音声ファイルが不足しています（" + " / ".join(parts) + "）。"
            "音声の切り出し・合成のステップをやり直してください。",
            f"missing audio files: en={missing_en}, ja={missing_ja}",
        )

    manifest = build_manifest(sentences, translations, meta)

    manifest_path = work_dir / "manifest.json"
    try:
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    except OSError as e:
        raise GeneratorError(
            "manifest.json の保存に失敗しました。ディスクの空き容量を確認してください。",
            f"failed to write {manifest_path}: {e}",
        ) from e

    if out_zip is None:
        out_zip = work_dir / f"{work_dir.name}.zip"
    out_zip = Path(out_zip)

    try:
        with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_STORED) as zf:
            zf.write(manifest_path, arcname="manifest.json")
            for entry in manifest["sentences"]:
                for arcname in (entry["en_audio"], entry["ja_audio"]):
                    if not _AUDIO_ARCNAME_RE.match(arcname):
                        raise GeneratorError(
                            "教材パッケージ内のファイル名が不正です。",
                            f"invalid audio arcname: {arcname}",
                        )
                    src = _resolve_inside(work_dir, arcname)
                    zf.write(src, arcname=arcname)
    except GeneratorError:
        raise
    except (OSError, zipfile.BadZipFile) as e:
        raise GeneratorError(
            "教材パッケージ（zip）の作成に失敗しました。ディスクの空き容量を確認してください。",
            f"failed to create zip {out_zip}: {e}",
        ) from e

    logger.info("package created: %s (%d sentences)", out_zip, len(manifest["sentences"]))
    return out_zip
