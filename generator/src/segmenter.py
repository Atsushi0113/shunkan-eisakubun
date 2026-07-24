"""文分割モジュール。

transcriber の出力（transcript.json 相当の dict）を受け取り、
文末記号（. ! ?）で文単位に分割して通し番号を付与する。
略語（Mr. Mrs. Dr. St. U.S. e.g. i.e. etc. vs.）では区切らない。
各文の start/end は word タイムスタンプから決定し、words が無い
セグメントではセグメント境界と文字数比で補間する。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from errors import GeneratorError

# 文末とみなさない略語（小文字化して比較する）
_ABBREVIATIONS: frozenset[str] = frozenset({
    "mr.", "mrs.", "dr.", "st.", "u.s.", "e.g.", "i.e.", "etc.", "vs.",
})

# 文末記号の後ろに付き得る閉じ記号類
_TRAILING_CLOSERS: str = "\"')]}”’»"
# 単語の先頭に付き得る開き記号類
_LEADING_OPENERS: str = "\"'([{“‘«"

_SENTENCE_END_CHARS: frozenset[str] = frozenset(".!?")


def _is_sentence_end(token: str) -> bool:
    """トークンが文末かどうかを判定する。

    Args:
        token: 判定対象の単語トークン（前後空白を含んでもよい）。

    Returns:
        文末記号（. ! ?）で終わり、かつ略語ではない場合 True。
    """
    core = token.strip().rstrip(_TRAILING_CLOSERS)
    if not core:
        return False
    if core[-1] not in _SENTENCE_END_CHARS:
        return False
    if core[-1] == ".":
        word = core.lstrip(_LEADING_OPENERS).lower()
        if word in _ABBREVIATIONS:
            return False
    return True


def _words_from_segment(segment: dict) -> list[dict]:
    """セグメントから単語リスト（text/start/end）を作る。

    words タイムスタンプがあればそれを使い、無ければセグメント境界と
    文字数比で各単語の時刻を線形補間する。

    Args:
        segment: transcript.json の segments 要素。

    Returns:
        [{"text": str, "start": float, "end": float}, ...] のリスト。
    """
    seg_start = float(segment.get("start", 0.0))
    seg_end = float(segment.get("end", seg_start))

    raw_words = segment.get("words")
    if raw_words:
        words: list[dict] = []
        for w in raw_words:
            text = str(w.get("word", "")).strip()
            if not text:
                continue
            words.append({
                "text": text,
                "start": float(w.get("start", seg_start)),
                "end": float(w.get("end", seg_end)),
            })
        if words:
            return words

    # words が無い場合: セグメント境界と文字数比で補間
    text = str(segment.get("text", "")).strip()
    if not text:
        return []
    tokens = text.split()
    duration = max(seg_end - seg_start, 0.0)
    # 単語間を単一スペースとみなした総文字数
    total_chars = sum(len(t) for t in tokens) + (len(tokens) - 1)
    words = []
    pos = 0
    for t in tokens:
        start_char = pos
        end_char = pos + len(t)
        if total_chars > 0:
            start = seg_start + duration * (start_char / total_chars)
            end = seg_start + duration * (end_char / total_chars)
        else:
            start, end = seg_start, seg_end
        words.append({"text": t, "start": start, "end": end})
        pos = end_char + 1
    return words


def _build_sentence(words: list[dict]) -> dict | None:
    """単語列から1文の dict（en/start/end）を作る。

    Args:
        words: 1文を構成する単語リスト。

    Returns:
        {"en": str, "start": float, "end": float}。
        空文・記号のみの文は None。
    """
    if not words:
        return None
    text = re.sub(r"\s+", " ", " ".join(w["text"] for w in words)).strip()
    if not text or not re.search(r"\w", text):
        return None
    return {
        "en": text,
        "start": round(float(words[0]["start"]), 3),
        "end": round(float(words[-1]["end"]), 3),
    }


def split_sentences(transcript: dict) -> list[dict]:
    """transcript を文単位に分割し、通し番号を付与する。

    segments を連結し、文末記号（. ! ?）で分割する。略語では区切らない。
    空文・記号のみの文は除外し、残った文に 1 始まりの通し番号を付ける。

    Args:
        transcript: transcriber の出力 dict（"segments" キーを持つ）。

    Returns:
        [{"no": 1, "en": "...", "start": 0.0, "end": 3.2}, ...] のリスト。
    """
    segments = transcript.get("segments") or []
    all_words: list[dict] = []
    for segment in segments:
        all_words.extend(_words_from_segment(segment))

    raw_sentences: list[dict] = []
    current: list[dict] = []
    for word in all_words:
        current.append(word)
        if _is_sentence_end(word["text"]):
            sentence = _build_sentence(current)
            if sentence is not None:
                raw_sentences.append(sentence)
            current = []
    if current:
        sentence = _build_sentence(current)
        if sentence is not None:
            raw_sentences.append(sentence)

    return [
        {"no": i, "en": s["en"], "start": s["start"], "end": s["end"]}
        for i, s in enumerate(raw_sentences, start=1)
    ]


def save_sentences(sentences: list[dict], work_dir: Path) -> Path:
    """文リストを sentences.json に保存する。

    Args:
        sentences: split_sentences の戻り値。
        work_dir: 作業ディレクトリ。

    Returns:
        保存した sentences.json のパス。
    """
    path = work_dir / "sentences.json"
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"sentences": sentences}, f, ensure_ascii=False, indent=2)
    except OSError as e:
        raise GeneratorError(
            "文データ（sentences.json）の保存に失敗しました。",
            f"failed to write sentences.json to {work_dir}: {e}",
        ) from e
    return path


def load_sentences(work_dir: Path) -> list[dict]:
    """sentences.json から文リストを読み込む。

    Args:
        work_dir: 作業ディレクトリ。

    Returns:
        文の dict のリスト。

    Raises:
        GeneratorError: ファイルが無い、または読み込みに失敗した場合。
    """
    path = work_dir / "sentences.json"
    if not path.is_file():
        raise GeneratorError(
            "文データ（sentences.json）が見つかりません。先に文字起こしと文分割を実行してください。",
            f"sentences.json not found in {work_dir}",
        )
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise GeneratorError(
            "文データ（sentences.json）の読み込みに失敗しました。",
            f"failed to read sentences.json from {work_dir}: {e}",
        ) from e
    sentences = data.get("sentences")
    if not isinstance(sentences, list):
        raise GeneratorError(
            "文データ（sentences.json）の形式が不正です。",
            f"invalid sentences.json format in {work_dir}: 'sentences' is not a list",
        )
    return sentences
