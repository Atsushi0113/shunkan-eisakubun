"""segmenter モジュールの単体テスト。

文分割・略語の非分割・タイムスタンプ補間・空文除外・通し番号付与・
sentences.json の保存/読み込みを検証する。外部依存は import しない。
"""

from pathlib import Path

import pytest

import segmenter


def _word(text: str, start: float, end: float) -> dict:
    """words 要素を作るヘルパー。"""
    return {"word": text, "start": start, "end": end}


def test_multiple_sentences_in_one_segment() -> None:
    """1セグメント内の複数文が文末記号で分割されること。"""
    transcript = {
        "language": "en",
        "segments": [
            {
                "start": 0.0, "end": 2.0,
                "text": " Hello world. How are you?",
                "words": [
                    _word(" Hello", 0.0, 0.4),
                    _word(" world.", 0.5, 0.9),
                    _word(" How", 1.2, 1.4),
                    _word(" are", 1.5, 1.6),
                    _word(" you?", 1.7, 2.0),
                ],
            },
        ],
    }
    sentences = segmenter.split_sentences(transcript)
    assert len(sentences) == 2
    assert sentences[0]["no"] == 1
    assert sentences[0]["en"] == "Hello world."
    assert sentences[1]["no"] == 2
    assert sentences[1]["en"] == "How are you?"


def test_sentence_end_uses_last_word_timestamp() -> None:
    """words がある場合、文の start/end が単語タイムスタンプ由来であること。"""
    transcript = {
        "segments": [
            {
                "start": 0.0, "end": 2.0,
                "text": " Hello world. Bye.",
                "words": [
                    _word(" Hello", 0.1, 0.4),
                    _word(" world.", 0.5, 0.9),
                    _word(" Bye.", 1.5, 2.0),
                ],
            },
        ],
    }
    sentences = segmenter.split_sentences(transcript)
    assert sentences[0]["start"] == pytest.approx(0.1)
    assert sentences[0]["end"] == pytest.approx(0.9)
    assert sentences[1]["start"] == pytest.approx(1.5)
    assert sentences[1]["end"] == pytest.approx(2.0)


def test_sentence_spanning_multiple_segments() -> None:
    """複数セグメントにまたがる文が1文に連結されること。"""
    transcript = {
        "segments": [
            {
                "start": 0.0, "end": 1.0,
                "text": " This is",
                "words": [_word(" This", 0.0, 0.3), _word(" is", 0.4, 0.6)],
            },
            {
                "start": 1.0, "end": 2.0,
                "text": " a pen.",
                "words": [_word(" a", 1.0, 1.1), _word(" pen.", 1.2, 1.8)],
            },
        ],
    }
    sentences = segmenter.split_sentences(transcript)
    assert len(sentences) == 1
    assert sentences[0]["en"] == "This is a pen."
    assert sentences[0]["start"] == pytest.approx(0.0)
    assert sentences[0]["end"] == pytest.approx(1.8)


def test_abbreviations_not_split() -> None:
    """Mr. や Dr. などの略語では文を区切らないこと。"""
    transcript = {
        "segments": [
            {
                "start": 0.0, "end": 3.0,
                "text": " Mr. Smith met Dr. Brown.",
                "words": [
                    _word(" Mr.", 0.0, 0.2),
                    _word(" Smith", 0.3, 0.6),
                    _word(" met", 0.7, 0.9),
                    _word(" Dr.", 1.0, 1.2),
                    _word(" Brown.", 1.3, 1.8),
                ],
            },
        ],
    }
    sentences = segmenter.split_sentences(transcript)
    assert len(sentences) == 1
    assert sentences[0]["en"] == "Mr. Smith met Dr. Brown."


def test_abbreviations_us_and_eg_not_split() -> None:
    """U.S. や e.g. i.e. etc. vs. でも文を区切らないこと。"""
    transcript = {
        "segments": [
            {
                "start": 0.0, "end": 4.0,
                "text": " We visited the U.S. and tried snacks, e.g. pretzels, i.e. salty ones, etc. and more.",
                "words": [
                    _word(" We", 0.0, 0.2),
                    _word(" visited", 0.3, 0.6),
                    _word(" the", 0.7, 0.8),
                    _word(" U.S.", 0.9, 1.2),
                    _word(" and", 1.3, 1.4),
                    _word(" tried", 1.5, 1.7),
                    _word(" snacks,", 1.8, 2.0),
                    _word(" e.g.", 2.1, 2.3),
                    _word(" pretzels,", 2.4, 2.6),
                    _word(" i.e.", 2.7, 2.8),
                    _word(" salty", 2.9, 3.0),
                    _word(" ones,", 3.1, 3.2),
                    _word(" etc.", 3.3, 3.4),
                    _word(" and", 3.5, 3.6),
                    _word(" more.", 3.7, 4.0),
                ],
            },
        ],
    }
    sentences = segmenter.split_sentences(transcript)
    assert len(sentences) == 1
    assert sentences[0]["en"].endswith("and more.")


def test_interpolation_without_words() -> None:
    """words が無い場合、セグメント境界と文字数比で時刻を補間すること。"""
    # "Hello there. Goodbye now." 全25文字（単語間スペース込み）
    # "there." の終端は 12 文字目 → 10.0 + 10.0 * 12/25 = 14.8
    # "Goodbye" の開始は 13 文字目 → 10.0 + 10.0 * 13/25 = 15.2
    transcript = {
        "segments": [
            {"start": 10.0, "end": 20.0, "text": " Hello there. Goodbye now."},
        ],
    }
    sentences = segmenter.split_sentences(transcript)
    assert len(sentences) == 2
    assert sentences[0]["en"] == "Hello there."
    assert sentences[0]["start"] == pytest.approx(10.0)
    assert sentences[0]["end"] == pytest.approx(14.8)
    assert sentences[1]["en"] == "Goodbye now."
    assert sentences[1]["start"] == pytest.approx(15.2)
    assert sentences[1]["end"] == pytest.approx(20.0)


def test_exclamation_and_question_split() -> None:
    """! や ? でも文が分割されること。"""
    transcript = {
        "segments": [
            {"start": 0.0, "end": 3.0, "text": " Stop! Really? Yes."},
        ],
    }
    sentences = segmenter.split_sentences(transcript)
    assert [s["en"] for s in sentences] == ["Stop!", "Really?", "Yes."]


def test_empty_transcript_returns_empty_list() -> None:
    """空テキスト・空セグメントの transcript は空リストを返すこと。"""
    assert segmenter.split_sentences({"segments": []}) == []
    assert segmenter.split_sentences({}) == []
    assert segmenter.split_sentences(
        {"segments": [{"start": 0.0, "end": 1.0, "text": "   "}]}
    ) == []


def test_symbol_only_sentence_excluded_and_renumbered() -> None:
    """記号のみの文は除外され、通し番号が連番のまま付与されること。"""
    transcript = {
        "segments": [
            {"start": 0.0, "end": 1.0, "text": " Hi."},
            {"start": 1.0, "end": 2.0, "text": " ... !!!"},
            {"start": 2.0, "end": 3.0, "text": " Bye."},
        ],
    }
    sentences = segmenter.split_sentences(transcript)
    assert [s["en"] for s in sentences] == ["Hi.", "Bye."]
    assert [s["no"] for s in sentences] == [1, 2]


def test_trailing_text_without_terminator_kept() -> None:
    """文末記号で終わらない末尾のテキストも1文として残ること。"""
    transcript = {
        "segments": [
            {"start": 0.0, "end": 2.0, "text": " First one. and then it just ends"},
        ],
    }
    sentences = segmenter.split_sentences(transcript)
    assert len(sentences) == 2
    assert sentences[1]["en"] == "and then it just ends"


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    """save_sentences と load_sentences の往復で内容が保存されること。"""
    sentences = [
        {"no": 1, "en": "Hello world.", "start": 0.0, "end": 0.9},
        {"no": 2, "en": "How are you?", "start": 1.2, "end": 2.0},
    ]
    path = segmenter.save_sentences(sentences, tmp_path)
    assert path == tmp_path / "sentences.json"
    assert path.is_file()
    loaded = segmenter.load_sentences(tmp_path)
    assert loaded == sentences
