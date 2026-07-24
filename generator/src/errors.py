"""パイプライン共通例外モジュール。

generator/src 配下の全モジュールは、失敗時に GeneratorError を送出する。
内部例外をラップする場合は `raise GeneratorError(...) from e` とすること。
"""

from __future__ import annotations


class GeneratorError(Exception):
    """パイプライン共通例外。user_message は日本語でGUIダイアログに表示される。

    Attributes:
        user_message: ユーザー向けの日本語エラーメッセージ（GUIダイアログ表示用）。
        log_message: ログ向けの英語メッセージ（省略時は空文字列）。
    """

    def __init__(self, user_message: str, log_message: str = "") -> None:
        """例外を初期化する。

        Args:
            user_message: ユーザー向けの日本語メッセージ。
            log_message: ログ向けの英語メッセージ（任意）。
        """
        super().__init__(user_message)
        self.user_message: str = user_message
        self.log_message: str = log_message
