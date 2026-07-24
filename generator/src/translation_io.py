"""和訳プロンプト生成と貼り戻しテキストのパースを行うモジュール。

AIチャットに貼り付けるための和訳依頼プロンプトを組み立て、
操作者が貼り戻した「番号. 訳文」形式のテキストをパース・検証して
translations.json への保存・読み込みを行う。
"""

import json
import re
from pathlib import Path

from errors import GeneratorError

# 受理する訳文行の正規表現（INTERFACES.md §3 で規定）
_LINE_RE: re.Pattern[str] = re.compile(r"^\s*(\d+)[\.．。:：、)）]?\s*(.+?)\s*$")

_TRANSLATIONS_FILENAME: str = "translations.json"


def _format_numbers(numbers: list[int]) -> str:
    """番号リストを「1, 2, 3」形式の文字列に整形する。

    Args:
        numbers: 整形対象の番号リスト。

    Returns:
        カンマ区切りの番号文字列。
    """
    return ", ".join(str(n) for n in sorted(numbers))


def build_prompt(sentences: list[dict]) -> str:
    """AIチャット貼り付け用の和訳依頼プロンプトを組み立てる。

    「番号. 訳文」形式のみで全N文を出力させる明確な日本語指示に、
    番号付きの英文リストを続けたテキストを返す。

    Args:
        sentences: `{"no": int, "en": str, ...}` を要素とする文リスト。

    Returns:
        AIチャットにそのまま貼り付けられるプロンプト文字列。
    """
    n: int = len(sentences)
    header_lines: list[str] = [
        "以下の英文を1文ずつ自然な日本語に訳してください。",
        f"出力は「番号. 訳文」の形式のみとし、1行につき1文、全{n}文を番号順にもれなく出力してください。",
        "前置き・解説・補足・記号装飾など、訳文以外の余計な説明は一切書かないでください。",
        "",
        "出力例:",
        "1. これは最初の文の訳です。",
        "2. これは2番目の文の訳です。",
        "",
        "--- 英文リスト ---",
    ]
    body_lines: list[str] = [f"{s['no']}. {s['en']}" for s in sentences]
    return "\n".join(header_lines + body_lines)


def parse_translations(pasted_text: str, expected_count: int) -> dict[int, str]:
    """貼り戻しテキストをパースし、番号→訳文の辞書を返す。

    「番号. 訳文」形式（区切り記号は . ． 。 : ： 、 ) ） または省略）の行を
    抽出し、番号が 1..expected_count をちょうど1回ずつカバーすることを検証する。
    正規表現にマッチしない行（前置き文など）は無視する。

    Args:
        pasted_text: AIチャットから貼り戻されたテキスト。
        expected_count: 期待される文数N。

    Returns:
        番号（1..expected_count）をキー、訳文を値とする辞書。

    Raises:
        GeneratorError: 欠番・重複・範囲外番号・訳文行なしの場合。
            どの番号に問題があるかを日本語で具体的に示す。
    """
    found: dict[int, str] = {}
    duplicates: set[int] = set()
    out_of_range: set[int] = set()

    for line in pasted_text.splitlines():
        m = _LINE_RE.match(line)
        if m is None:
            continue  # 前置き文などのマッチしない行は無視する
        no: int = int(m.group(1))
        text: str = m.group(2).strip()
        if not text:
            continue  # 番号のみで訳文が空の行は欠番として扱う
        if no < 1 or no > expected_count:
            out_of_range.add(no)
            continue
        if no in found:
            duplicates.add(no)
            continue
        found[no] = text

    if not found and not duplicates and not out_of_range:
        raise GeneratorError(
            "貼り付けたテキストから訳文の行が見つかりませんでした。"
            f"「番号. 訳文」の形式で全{expected_count}文を貼り付けてください。",
            "no translation lines matched the expected pattern",
        )

    missing: list[int] = [n for n in range(1, expected_count + 1) if n not in found]

    problems: list[str] = []
    if missing:
        problems.append(f"欠けている番号: {_format_numbers(missing)}")
    if duplicates:
        problems.append(f"重複している番号: {_format_numbers(sorted(duplicates))}")
    if out_of_range:
        problems.append(
            f"範囲外の番号（1〜{expected_count}以外）: {_format_numbers(sorted(out_of_range))}"
        )

    if problems:
        raise GeneratorError(
            "訳文の貼り付け内容に問題があります。" + "／".join(problems) + "。"
            f"全{expected_count}文が「番号. 訳文」形式で1回ずつ含まれるように修正して、"
            "もう一度貼り付けてください。",
            "translation parse failed: "
            f"missing={missing}, duplicates={sorted(duplicates)}, "
            f"out_of_range={sorted(out_of_range)}",
        )

    return found


def save_translations(translations: dict[int, str], work_dir: Path) -> Path:
    """訳文辞書を work_dir/translations.json に保存する。

    Args:
        translations: 番号→訳文の辞書。
        work_dir: 教材の作業ディレクトリ。

    Returns:
        保存した translations.json のパス。
    """
    path: Path = work_dir / _TRANSLATIONS_FILENAME
    data: dict = {
        "translations": {str(no): text for no, text in sorted(translations.items())}
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def load_translations(work_dir: Path) -> dict[int, str]:
    """work_dir/translations.json を読み込み、番号→訳文の辞書を返す。

    Args:
        work_dir: 教材の作業ディレクトリ。

    Returns:
        番号をキー、訳文を値とする辞書。

    Raises:
        GeneratorError: ファイルが存在しない、または内容が不正な場合。
    """
    path: Path = work_dir / _TRANSLATIONS_FILENAME
    if not path.exists():
        raise GeneratorError(
            "翻訳データ（translations.json）が見つかりません。"
            "先に訳文の貼り付け（ステップ3）を完了してください。",
            f"translations.json not found in {work_dir}",
        )
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        raw: dict = data["translations"]
        return {int(no): str(text) for no, text in raw.items()}
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
        raise GeneratorError(
            "翻訳データ（translations.json）の読み込みに失敗しました。"
            "ファイルが壊れている可能性があります。訳文の貼り付けをやり直してください。",
            f"failed to load translations.json: {e}",
        ) from e
