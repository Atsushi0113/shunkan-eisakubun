"""translation_io モジュールの単体テスト。

build_prompt のプロンプト生成、parse_translations の番号形式のゆらぎ・
前置き行の無視・欠番・重複・件数超過・空入力の検証、および
save/load の往復を確認する。
"""

from pathlib import Path

import pytest

from errors import GeneratorError
from translation_io import (
    build_prompt,
    load_translations,
    parse_translations,
    save_translations,
)


def _sentences() -> list[dict]:
    """テスト用の文リストを返す。"""
    return [
        {"no": 1, "en": "Hello, everyone.", "start": 0.0, "end": 1.2},
        {"no": 2, "en": "This is a test.", "start": 1.2, "end": 2.5},
        {"no": 3, "en": "Thank you for watching.", "start": 2.5, "end": 4.0},
    ]


# ---------------------------------------------------------------------------
# build_prompt
# ---------------------------------------------------------------------------


def test_build_prompt_contains_instruction_and_all_sentences() -> None:
    """プロンプトに日本語指示・文数・全英文の番号付きリストが含まれること。"""
    prompt = build_prompt(_sentences())
    assert "番号. 訳文" in prompt
    assert "全3文" in prompt
    assert "1. Hello, everyone." in prompt
    assert "2. This is a test." in prompt
    assert "3. Thank you for watching." in prompt


# ---------------------------------------------------------------------------
# parse_translations 正常系（番号形式のゆらぎ）
# ---------------------------------------------------------------------------


def test_parse_half_width_period() -> None:
    """「1.」形式（半角ピリオド）をパースできること。"""
    text = "1. こんにちは、皆さん。\n2. これはテストです。\n3. ご視聴ありがとうございます。"
    result = parse_translations(text, 3)
    assert result == {
        1: "こんにちは、皆さん。",
        2: "これはテストです。",
        3: "ご視聴ありがとうございます。",
    }


def test_parse_full_width_period() -> None:
    """「1．」形式（全角ピリオド）をパースできること。"""
    text = "1．こんにちは。\n2．テストです。"
    result = parse_translations(text, 2)
    assert result == {1: "こんにちは。", 2: "テストです。"}


def test_parse_colon() -> None:
    """「1:」形式（コロン）をパースできること。"""
    text = "1: こんにちは。\n2: テストです。"
    result = parse_translations(text, 2)
    assert result == {1: "こんにちは。", 2: "テストです。"}


def test_parse_paren() -> None:
    """「1)」形式（閉じ括弧）をパースできること。"""
    text = "1) こんにちは。\n2) テストです。"
    result = parse_translations(text, 2)
    assert result == {1: "こんにちは。", 2: "テストです。"}


def test_parse_mixed_formats_and_whitespace() -> None:
    """形式が混在し前後に空白があってもパースできること。"""
    text = "  1. こんにちは。  \n2） テストです。\n3： ありがとう。"
    result = parse_translations(text, 3)
    assert result == {1: "こんにちは。", 2: "テストです。", 3: "ありがとう。"}


# ---------------------------------------------------------------------------
# parse_translations 前置き行の無視
# ---------------------------------------------------------------------------


def test_parse_ignores_preamble_and_trailing_lines() -> None:
    """番号形式にマッチしない前置き行・後書き行・空行を無視すること。"""
    text = (
        "はい、承知しました。以下が訳文です。\n"
        "\n"
        "1. こんにちは。\n"
        "2. テストです。\n"
        "\n"
        "以上です。ほかにお手伝いできることはありますか？"
    )
    result = parse_translations(text, 2)
    assert result == {1: "こんにちは。", 2: "テストです。"}


# ---------------------------------------------------------------------------
# parse_translations 異常系
# ---------------------------------------------------------------------------


def test_parse_missing_number_raises_with_detail() -> None:
    """欠番がある場合、欠けている番号を日本語で示す GeneratorError となること。"""
    text = "1. こんにちは。\n3. ありがとう。"
    with pytest.raises(GeneratorError) as exc_info:
        parse_translations(text, 3)
    assert "2" in exc_info.value.user_message
    assert "欠け" in exc_info.value.user_message


def test_parse_duplicate_number_raises_with_detail() -> None:
    """番号が重複した場合、重複番号を示す GeneratorError となること。"""
    text = "1. こんにちは。\n2. テストです。\n2. 重複した訳文。\n3. ありがとう。"
    with pytest.raises(GeneratorError) as exc_info:
        parse_translations(text, 3)
    assert "2" in exc_info.value.user_message
    assert "重複" in exc_info.value.user_message


def test_parse_too_many_lines_raises() -> None:
    """期待数を超える番号がある場合（件数超過）、GeneratorError となること。"""
    text = "1. こんにちは。\n2. テストです。\n3. 余計な訳文。"
    with pytest.raises(GeneratorError) as exc_info:
        parse_translations(text, 2)
    assert "3" in exc_info.value.user_message


def test_parse_empty_input_raises() -> None:
    """空入力の場合、訳文が見つからない旨の GeneratorError となること。"""
    with pytest.raises(GeneratorError) as exc_info:
        parse_translations("", 3)
    assert "見つかりません" in exc_info.value.user_message


def test_parse_only_preamble_raises() -> None:
    """訳文行が1行もない（前置きのみ）場合、GeneratorError となること。"""
    with pytest.raises(GeneratorError):
        parse_translations("以下が訳文です。よろしくお願いします。", 3)


# ---------------------------------------------------------------------------
# save_translations / load_translations
# ---------------------------------------------------------------------------


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    """保存した訳文を読み込むと同じ辞書（intキー）が得られること。"""
    translations = {1: "こんにちは。", 2: "テストです。", 3: "ありがとう。"}
    saved_path = save_translations(translations, tmp_path)
    assert saved_path == tmp_path / "translations.json"
    assert saved_path.exists()
    loaded = load_translations(tmp_path)
    assert loaded == translations


def test_load_missing_file_raises(tmp_path: Path) -> None:
    """translations.json が無い場合、GeneratorError となること。"""
    with pytest.raises(GeneratorError) as exc_info:
        load_translations(tmp_path)
    assert "見つかりません" in exc_info.value.user_message
