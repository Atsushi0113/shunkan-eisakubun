"""test_packager.py — packager モジュールの単体テスト。

INTERFACES.md §5 のテスト方針に従い、tmp_path 上にダミーの
sentences.json / translations.json / meta.json / audio/*.mp3 を作成して
manifest スキーマ・zip 内容・arcname 安全性・欠落音声時のエラーを検証する。
"""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import packager
from errors import GeneratorError


def _make_work_dir(tmp_path: Path, count: int = 3) -> Path:
    """ダミー教材一式（JSON 3種 + en/ja 音声）を持つ work_dir を作成する。

    Args:
        tmp_path: pytest の一時ディレクトリ。
        count: 作成する文の数。

    Returns:
        作成した work_dir のパス。
    """
    work_dir = tmp_path / "course_20260723"
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True)

    sentences = [
        {"no": i, "en": f"Sentence {i}.", "start": float(i), "end": float(i) + 1.5}
        for i in range(1, count + 1)
    ]
    with open(work_dir / "sentences.json", "w", encoding="utf-8") as f:
        json.dump({"sentences": sentences}, f, ensure_ascii=False)

    translations = {str(i): f"訳文{i}です。" for i in range(1, count + 1)}
    with open(work_dir / "translations.json", "w", encoding="utf-8") as f:
        json.dump({"translations": translations}, f, ensure_ascii=False)

    meta = {"title": "テスト動画", "source_url": "https://example.com/watch?v=abc", "duration": 12.3}
    with open(work_dir / "meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)

    for i in range(1, count + 1):
        (audio_dir / f"en_{i:03d}.mp3").write_bytes(b"EN\x00dummy")
        (audio_dir / f"ja_{i:03d}.mp3").write_bytes(b"JA\x00dummy")

    return work_dir


def _sample_inputs(count: int = 2) -> tuple[list[dict], dict[int, str], dict]:
    """build_manifest 用のダミー入力（sentences, translations, meta）を返す。"""
    sentences = [
        {"no": i, "en": f"Hello {i}.", "start": i * 2.0, "end": i * 2.0 + 1.0}
        for i in range(1, count + 1)
    ]
    translations = {i: f"こんにちは{i}。" for i in range(1, count + 1)}
    meta = {"title": "動画タイトル", "source_url": "https://example.com/v"}
    return sentences, translations, meta


class TestBuildManifest:
    """build_manifest のスキーマ検証テスト。"""

    def test_manifest_schema(self) -> None:
        """manifest がスキーマどおりのキーと値を持つこと。"""
        sentences, translations, meta = _sample_inputs(2)
        manifest = packager.build_manifest(sentences, translations, meta)

        assert manifest["format_version"] == packager.FORMAT_VERSION == 1
        assert manifest["title"] == "動画タイトル"
        assert manifest["source_url"] == "https://example.com/v"
        assert isinstance(manifest["created_at"], str)
        assert len(manifest["sentences"]) == 2

        first = manifest["sentences"][0]
        assert first == {
            "no": 1,
            "en": "Hello 1.",
            "ja": "こんにちは1。",
            "en_audio": "audio/en_001.mp3",
            "ja_audio": "audio/ja_001.mp3",
            "source_start": 2.0,
            "source_end": 3.0,
        }

    def test_created_at_is_jst_iso(self) -> None:
        """created_at が JST（UTC+9）オフセット付き ISO 形式であること。"""
        sentences, translations, meta = _sample_inputs(1)
        manifest = packager.build_manifest(sentences, translations, meta)

        dt = datetime.fromisoformat(manifest["created_at"])
        assert dt.utcoffset() == timedelta(hours=9)
        assert manifest["created_at"].endswith("+09:00")

    def test_missing_translation_raises(self) -> None:
        """和訳が欠けた番号があれば GeneratorError（番号を日本語で提示）。"""
        sentences, translations, meta = _sample_inputs(3)
        del translations[2]

        with pytest.raises(GeneratorError) as excinfo:
            packager.build_manifest(sentences, translations, meta)
        assert "2" in excinfo.value.user_message
        assert "和訳" in excinfo.value.user_message


class TestCreatePackage:
    """create_package の zip 内容・エラー処理テスト。"""

    def test_zip_arcnames(self, tmp_path: Path) -> None:
        """zip 内の arcname が manifest.json と audio/*.mp3 のみであること。"""
        work_dir = _make_work_dir(tmp_path, count=3)
        out_zip = packager.create_package(work_dir)

        with zipfile.ZipFile(out_zip) as zf:
            names = sorted(zf.namelist())

        expected = sorted(
            ["manifest.json"]
            + [f"audio/en_{i:03d}.mp3" for i in range(1, 4)]
            + [f"audio/ja_{i:03d}.mp3" for i in range(1, 4)]
        )
        assert names == expected
        # 絶対パス・トラバーサルを含む arcname が無いこと
        for name in names:
            assert not name.startswith("/")
            assert ".." not in Path(name).parts

    def test_zip_is_stored(self, tmp_path: Path) -> None:
        """zip 内の全エントリが STORE（無圧縮）方式であること。"""
        work_dir = _make_work_dir(tmp_path, count=2)
        out_zip = packager.create_package(work_dir)

        with zipfile.ZipFile(out_zip) as zf:
            for info in zf.infolist():
                assert info.compress_type == zipfile.ZIP_STORED

    def test_default_out_zip_path_and_manifest_saved(self, tmp_path: Path) -> None:
        """既定の出力先が work_dir/<name>.zip で、manifest.json も保存されること。"""
        work_dir = _make_work_dir(tmp_path, count=1)
        out_zip = packager.create_package(work_dir)

        assert out_zip == work_dir.resolve() / f"{work_dir.name}.zip"
        assert out_zip.is_file()

        manifest_path = work_dir / "manifest.json"
        assert manifest_path.is_file()
        with open(manifest_path, "r", encoding="utf-8") as f:
            saved = json.load(f)
        with zipfile.ZipFile(out_zip) as zf:
            in_zip = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert saved == in_zip
        assert in_zip["format_version"] == 1
        assert in_zip["title"] == "テスト動画"
        assert in_zip["sentences"][0]["ja"] == "訳文1です。"

    def test_explicit_out_zip(self, tmp_path: Path) -> None:
        """out_zip を明示指定した場合にそのパスへ出力されること。"""
        work_dir = _make_work_dir(tmp_path, count=1)
        dest = tmp_path / "custom_name.zip"
        out_zip = packager.create_package(work_dir, out_zip=dest)

        assert out_zip == dest
        assert dest.is_file()

    def test_missing_en_audio_raises_with_number(self, tmp_path: Path) -> None:
        """英語音声が欠けている場合、欠けた番号を日本語で示す GeneratorError。"""
        work_dir = _make_work_dir(tmp_path, count=3)
        (work_dir / "audio" / "en_002.mp3").unlink()

        with pytest.raises(GeneratorError) as excinfo:
            packager.create_package(work_dir)
        msg = excinfo.value.user_message
        assert "英語音声" in msg
        assert "2番" in msg
        assert "音声ファイルが不足" in msg

    def test_missing_ja_audio_raises_with_numbers(self, tmp_path: Path) -> None:
        """日本語音声が複数欠けている場合、全ての欠番が示されること。"""
        work_dir = _make_work_dir(tmp_path, count=3)
        (work_dir / "audio" / "ja_001.mp3").unlink()
        (work_dir / "audio" / "ja_003.mp3").unlink()

        with pytest.raises(GeneratorError) as excinfo:
            packager.create_package(work_dir)
        msg = excinfo.value.user_message
        assert "日本語音声" in msg
        assert "1" in msg and "3" in msg

    def test_missing_sentences_json_raises(self, tmp_path: Path) -> None:
        """sentences.json が無い場合に日本語メッセージの GeneratorError。"""
        work_dir = _make_work_dir(tmp_path, count=1)
        (work_dir / "sentences.json").unlink()

        with pytest.raises(GeneratorError) as excinfo:
            packager.create_package(work_dir)
        assert "sentences.json" in excinfo.value.user_message
        assert "見つかりません" in excinfo.value.user_message
