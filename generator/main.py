"""瞬間英作文教材ジェネレーター GUI。

動画URLから文単位の瞬間英作文教材（zip）を作成する customtkinter 製 GUI。
処理本体は generator/src/pipeline.py の step1〜step5 関数に委譲し、
本モジュールは画面表示・スレッド管理・クリップボード操作のみを担当する。
"""

from __future__ import annotations

import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import Any, Callable

import customtkinter as ctk

# generator/src をパスに追加してフラット import する（INTERFACES.md の規約）
SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from errors import GeneratorError  # noqa: E402
from pipeline import (  # noqa: E402
    step1_fetch_and_transcribe,
    step2_get_prompt,
    step3_apply_translations,
    step4_synthesize,
    step5_package,
)

#: 教材ワークディレクトリの親ディレクトリ（プロジェクトルート基準で導出）
OUTPUT_ROOT = Path(__file__).resolve().parents[1] / "output"

#: 作業フォルダ未選択時にプルダウンへ表示するプレースホルダ
PLACEHOLDER_NO_WORK_DIR = "（未選択）"


class GeneratorApp(ctk.CTk):
    """瞬間英作文教材ジェネレーターのメインウィンドウ。"""

    def __init__(self) -> None:
        """ウィンドウとウィジェットを初期化する。"""
        super().__init__()
        self.title("瞬間英作文教材ジェネレーター")
        self.geometry("820x900")
        self.minsize(680, 640)

        self.work_dir: Path | None = None
        self.zip_path: Path | None = None
        self._busy: bool = False
        self._action_buttons: list[ctk.CTkButton] = []

        OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)

        self._build_ui()
        self._refresh_work_dir_menu()

    # ------------------------------------------------------------------
    # UI 構築
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        """全ウィジェットを構築して配置する。"""
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        body = ctk.CTkScrollableFrame(self)
        body.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10, 0))
        body.grid_columnconfigure(0, weight=1)
        self._body = body

        row = 0

        # --- (a) URL 入力 + ステップ1 ---
        url_frame = ctk.CTkFrame(body)
        url_frame.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        url_frame.grid_columnconfigure(1, weight=1)
        row += 1

        ctk.CTkLabel(url_frame, text="動画URL:").grid(
            row=0, column=0, padx=(10, 6), pady=10, sticky="w"
        )
        self.url_entry = ctk.CTkEntry(
            url_frame, placeholder_text="https://... （動画ページのURLを貼り付け）"
        )
        self.url_entry.grid(row=0, column=1, padx=(0, 6), pady=10, sticky="ew")
        self.step1_button = ctk.CTkButton(
            url_frame,
            text="① 動画取得〜音声切り出し",
            command=self._on_step1,
            width=210,
        )
        self.step1_button.grid(row=0, column=2, padx=(0, 10), pady=10)
        self._action_buttons.append(self.step1_button)

        # --- (b) 作業フォルダ表示・選択 ---
        dir_frame = ctk.CTkFrame(body)
        dir_frame.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        dir_frame.grid_columnconfigure(1, weight=1)
        row += 1

        ctk.CTkLabel(dir_frame, text="作業フォルダ:").grid(
            row=0, column=0, padx=(10, 6), pady=10, sticky="w"
        )
        self.work_dir_var = ctk.StringVar(value=PLACEHOLDER_NO_WORK_DIR)
        self.work_dir_menu = ctk.CTkOptionMenu(
            dir_frame,
            variable=self.work_dir_var,
            values=[PLACEHOLDER_NO_WORK_DIR],
            command=self._on_work_dir_selected,
        )
        self.work_dir_menu.grid(row=0, column=1, padx=(0, 6), pady=10, sticky="ew")
        self.refresh_button = ctk.CTkButton(
            dir_frame, text="一覧を更新", width=100, command=self._refresh_work_dir_menu
        )
        self.refresh_button.grid(row=0, column=2, padx=(0, 10), pady=10)
        self._action_buttons.append(self.refresh_button)

        # --- (c) 和訳プロンプト生成 ---
        prompt_frame = ctk.CTkFrame(body)
        prompt_frame.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        prompt_frame.grid_columnconfigure(0, weight=1)
        row += 1

        prompt_header = ctk.CTkFrame(prompt_frame, fg_color="transparent")
        prompt_header.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        prompt_header.grid_columnconfigure(2, weight=1)

        self.step2_button = ctk.CTkButton(
            prompt_header,
            text="② 和訳プロンプトを生成",
            command=self._on_step2,
            width=190,
        )
        self.step2_button.grid(row=0, column=0, padx=(0, 6), sticky="w")
        self._action_buttons.append(self.step2_button)

        self.copy_button = ctk.CTkButton(
            prompt_header, text="コピー", width=80, command=self._on_copy_prompt
        )
        self.copy_button.grid(row=0, column=1, sticky="w")
        self._action_buttons.append(self.copy_button)

        ctk.CTkLabel(
            prompt_header,
            text="生成されたプロンプトをAIチャットに貼り付けてください",
            anchor="e",
        ).grid(row=0, column=2, sticky="e")

        self.prompt_box = ctk.CTkTextbox(prompt_frame, height=150, wrap="word")
        self.prompt_box.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))
        self.prompt_box.configure(state="disabled")

        # --- (d) 和訳貼り付け + 取り込み ---
        paste_frame = ctk.CTkFrame(body)
        paste_frame.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        paste_frame.grid_columnconfigure(0, weight=1)
        row += 1

        paste_header = ctk.CTkFrame(paste_frame, fg_color="transparent")
        paste_header.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        paste_header.grid_columnconfigure(2, weight=1)

        self.paste_button = ctk.CTkButton(
            paste_header, text="ペースト", width=80, command=self._on_paste_translation
        )
        self.paste_button.grid(row=0, column=0, padx=(0, 6), sticky="w")
        self._action_buttons.append(self.paste_button)

        self.step3_button = ctk.CTkButton(
            paste_header,
            text="③ 和訳を取り込む",
            command=self._on_step3,
            width=160,
        )
        self.step3_button.grid(row=0, column=1, sticky="w")
        self._action_buttons.append(self.step3_button)

        ctk.CTkLabel(
            paste_header,
            text="AIチャットの回答（番号. 訳文）をここに貼り付けてください",
            anchor="e",
        ).grid(row=0, column=2, sticky="e")

        self.translation_box = ctk.CTkTextbox(paste_frame, height=150, wrap="word")
        self.translation_box.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))

        # --- (e) 日本語音声合成 / (f) zip 作成 ---
        build_frame = ctk.CTkFrame(body)
        build_frame.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        build_frame.grid_columnconfigure(2, weight=1)
        row += 1

        self.step4_button = ctk.CTkButton(
            build_frame,
            text="④ 日本語音声を合成",
            command=self._on_step4,
            width=180,
        )
        self.step4_button.grid(row=0, column=0, padx=(10, 6), pady=(10, 4), sticky="w")
        self._action_buttons.append(self.step4_button)

        self.step5_button = ctk.CTkButton(
            build_frame,
            text="⑤ 教材zipを作成",
            command=self._on_step5,
            width=160,
        )
        self.step5_button.grid(row=0, column=1, padx=(0, 6), pady=(10, 4), sticky="w")
        self._action_buttons.append(self.step5_button)

        self.finder_button = ctk.CTkButton(
            build_frame,
            text="Finderで表示",
            width=110,
            command=self._on_show_in_finder,
            state="disabled",
        )
        self.finder_button.grid(row=0, column=3, padx=(0, 10), pady=(10, 4), sticky="e")

        self.zip_path_label = ctk.CTkLabel(
            build_frame, text="出力: （未作成）", anchor="w", wraplength=760
        )
        self.zip_path_label.grid(
            row=1, column=0, columnspan=4, padx=10, pady=(0, 10), sticky="ew"
        )

        # --- (g) プログレスバー + ステータス ---
        status_frame = ctk.CTkFrame(self)
        status_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=10)
        status_frame.grid_columnconfigure(0, weight=1)

        self.progress_bar = ctk.CTkProgressBar(status_frame, mode="determinate")
        self.progress_bar.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        self.progress_bar.set(0)

        self.status_label = ctk.CTkLabel(
            status_frame,
            text="動画URLを入力して「① 動画取得〜音声切り出し」を押してください。",
            anchor="w",
        )
        self.status_label.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 10))

    # ------------------------------------------------------------------
    # 共通ヘルパー
    # ------------------------------------------------------------------

    def _set_busy(self, busy: bool) -> None:
        """処理中フラグを切り替え、操作ボタンの有効/無効を更新する。

        Args:
            busy: True なら全操作ボタンを無効化する。
        """
        self._busy = busy
        state = "disabled" if busy else "normal"
        for button in self._action_buttons:
            button.configure(state=state)
        self.work_dir_menu.configure(state=state)
        if not busy:
            self._update_finder_button()

    def _update_finder_button(self) -> None:
        """zip の有無に応じて「Finderで表示」ボタンの状態を更新する。"""
        exists = self.zip_path is not None and self.zip_path.exists()
        self.finder_button.configure(state="normal" if exists else "disabled")

    def _set_status(self, text: str) -> None:
        """ステータスラベルの文言を更新する。

        Args:
            text: 表示する日本語メッセージ。
        """
        self.status_label.configure(text=text)

    def _set_prompt_text(self, text: str) -> None:
        """読み取り専用のプロンプト欄にテキストを設定する。

        Args:
            text: 表示するプロンプト文字列。
        """
        self.prompt_box.configure(state="normal")
        self.prompt_box.delete("1.0", "end")
        self.prompt_box.insert("1.0", text)
        self.prompt_box.configure(state="disabled")

    def _report_progress(self, *args: Any) -> None:
        """パイプラインの進捗コールバック（ワーカースレッドから呼ばれる）。

        文字列1個（メッセージ）または整数2個（done, total）を受け取り、
        ``self.after(0, ...)`` でUIスレッドに反映する。

        Args:
            *args: 進捗情報（str または (int, int)）。
        """
        self.after(0, lambda: self._apply_progress(*args))

    def _apply_progress(self, *args: Any) -> None:
        """進捗情報をUIスレッド上でプログレスバー・ラベルへ反映する。

        Args:
            *args: 進捗情報（str または (int, int)）。
        """
        if len(args) == 1 and isinstance(args[0], str):
            self._set_status(str(args[0]))
        elif (
            len(args) == 2
            and isinstance(args[0], int)
            and isinstance(args[1], int)
        ):
            done, total = args
            if total > 0:
                self.progress_bar.set(done / total)
            self._set_status(f"処理中... {done}/{total}")

    def _run_task(
        self,
        work: Callable[[], Any],
        on_success: Callable[[Any], None],
        busy_message: str,
        indeterminate: bool = False,
    ) -> None:
        """長時間処理を別スレッドで実行する（GUIフリーズ防止）。

        Args:
            work: ワーカースレッドで実行する処理。戻り値は on_success に渡される。
            on_success: 成功時にUIスレッドで呼ばれるコールバック。
            busy_message: 実行開始時に表示するステータス文言。
            indeterminate: True ならプログレスバーを不確定モードで動かす。
        """
        if self._busy:
            return
        self._set_busy(True)
        self._set_status(busy_message)
        if indeterminate:
            self.progress_bar.configure(mode="indeterminate")
            self.progress_bar.start()
        else:
            self.progress_bar.configure(mode="determinate")
            self.progress_bar.set(0)

        def worker() -> None:
            """ワーカースレッド本体。例外はUIスレッドでダイアログ表示する。"""
            try:
                result = work()
            except GeneratorError as exc:
                message = exc.user_message
                self.after(0, lambda m=message: self._finish_error("エラー", m))
            except Exception as exc:  # noqa: BLE001
                message = f"予期しないエラーが発生しました。\n{exc}"
                self.after(
                    0, lambda m=message: self._finish_error("予期しないエラー", m)
                )
            else:
                self.after(0, lambda r=result: self._finish_success(r, on_success))

        threading.Thread(target=worker, daemon=True).start()

    def _stop_progress(self, fraction: float) -> None:
        """プログレスバーを確定モードに戻し、指定値を表示する。

        Args:
            fraction: 表示する進捗率（0.0〜1.0）。
        """
        self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate")
        self.progress_bar.set(fraction)

    def _finish_success(self, result: Any, on_success: Callable[[Any], None]) -> None:
        """タスク成功時のUI後処理（UIスレッドで実行）。

        Args:
            result: ワーカー処理の戻り値。
            on_success: 結果を受け取るコールバック。
        """
        self._stop_progress(1.0)
        self._set_busy(False)
        on_success(result)

    def _finish_error(self, title: str, message: str) -> None:
        """タスク失敗時のUI後処理（UIスレッドで実行）。

        Args:
            title: ダイアログのタイトル。
            message: 表示する日本語エラーメッセージ。
        """
        self._stop_progress(0.0)
        self._set_busy(False)
        self._set_status("エラーが発生しました。内容を確認してください。")
        messagebox.showerror(title, message, parent=self)

    def _require_work_dir(self) -> Path | None:
        """作業フォルダが選択済みか確認し、未選択なら警告を表示する。

        Returns:
            選択済みの作業フォルダ。未選択なら None。
        """
        if self.work_dir is None:
            messagebox.showwarning(
                "作業フォルダ未選択",
                "作業フォルダが設定されていません。\n"
                "「① 動画取得〜音声切り出し」を実行するか、"
                "プルダウンから既存の教材を選択してください。",
                parent=self,
            )
            return None
        return self.work_dir

    # ------------------------------------------------------------------
    # 作業フォルダ選択
    # ------------------------------------------------------------------

    def _list_work_dirs(self) -> list[str]:
        """output 配下の教材サブディレクトリ名一覧を返す。

        Returns:
            ディレクトリ名のソート済みリスト。
        """
        if not OUTPUT_ROOT.is_dir():
            return []
        return sorted(p.name for p in OUTPUT_ROOT.iterdir() if p.is_dir())

    def _refresh_work_dir_menu(self) -> None:
        """作業フォルダのプルダウン一覧を最新状態に更新する。"""
        names = self._list_work_dirs()
        if names:
            self.work_dir_menu.configure(values=names)
            if self.work_dir is not None and self.work_dir.name in names:
                self.work_dir_var.set(self.work_dir.name)
            elif self.work_dir_var.get() not in names:
                self.work_dir_var.set(PLACEHOLDER_NO_WORK_DIR)
        else:
            self.work_dir_menu.configure(values=[PLACEHOLDER_NO_WORK_DIR])
            self.work_dir_var.set(PLACEHOLDER_NO_WORK_DIR)

    def _on_work_dir_selected(self, name: str) -> None:
        """プルダウンで教材フォルダが選択されたときの処理。

        Args:
            name: 選択されたディレクトリ名。
        """
        if name == PLACEHOLDER_NO_WORK_DIR:
            return
        selected = OUTPUT_ROOT / name
        if not selected.is_dir():
            messagebox.showwarning(
                "フォルダなし",
                f"フォルダが見つかりません: {name}\n一覧を更新してください。",
                parent=self,
            )
            self._refresh_work_dir_menu()
            return
        self.work_dir = selected
        self._set_prompt_text("")
        candidate_zip = selected / f"{selected.name}.zip"
        self.zip_path = candidate_zip if candidate_zip.exists() else None
        if self.zip_path is not None:
            self.zip_path_label.configure(text=f"出力: {self.zip_path}")
        else:
            self.zip_path_label.configure(text="出力: （未作成）")
        self._update_finder_button()
        self._set_status(f"作業フォルダを選択しました: {selected.name}")

    def _set_work_dir(self, work_dir: Path) -> None:
        """step1 完了後などに作業フォルダを設定し、表示を更新する。

        Args:
            work_dir: 新しい作業フォルダのパス。
        """
        self.work_dir = work_dir
        self.zip_path = None
        self.zip_path_label.configure(text="出力: （未作成）")
        self._update_finder_button()
        self._refresh_work_dir_menu()
        self.work_dir_var.set(work_dir.name)

    # ------------------------------------------------------------------
    # 各ステップのハンドラ
    # ------------------------------------------------------------------

    def _on_step1(self) -> None:
        """「① 動画取得〜音声切り出し」ボタンの処理。"""
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning(
                "入力エラー", "動画URLを入力してください。", parent=self
            )
            return

        def work() -> Path:
            """動画取得〜文字起こし〜音声切り出しを実行する。"""
            return step1_fetch_and_transcribe(
                url, OUTPUT_ROOT, progress_cb=self._report_progress
            )

        def on_success(result: Any) -> None:
            """作業フォルダを設定して完了を表示する。"""
            work_dir = Path(result)
            self._set_work_dir(work_dir)
            self._set_status(
                f"① 完了: {work_dir.name} — 続けて「② 和訳プロンプトを生成」を押してください。"
            )

        self._run_task(
            work,
            on_success,
            "① 動画取得〜音声切り出しを実行中...（数分かかることがあります）",
            indeterminate=True,
        )

    def _on_step2(self) -> None:
        """「② 和訳プロンプトを生成」ボタンの処理。"""
        work_dir = self._require_work_dir()
        if work_dir is None:
            return

        def work() -> str:
            """和訳プロンプトを生成する。"""
            return step2_get_prompt(work_dir)

        def on_success(result: Any) -> None:
            """プロンプトを表示欄に反映する。"""
            self._set_prompt_text(str(result))
            self._set_status(
                "② 和訳プロンプトを生成しました。「コピー」してAIチャットに貼り付けてください。"
            )

        self._run_task(work, on_success, "② 和訳プロンプトを生成中...", indeterminate=True)

    def _on_copy_prompt(self) -> None:
        """「コピー」ボタン: プロンプト欄の内容をクリップボードへコピーする。"""
        text = self.prompt_box.get("1.0", "end-1c")
        if not text.strip():
            messagebox.showwarning(
                "コピーできません",
                "プロンプトが空です。先に「② 和訳プロンプトを生成」を実行してください。",
                parent=self,
            )
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()
        self._set_status("プロンプトをクリップボードにコピーしました。")

    def _on_paste_translation(self) -> None:
        """「ペースト」ボタン: クリップボードの内容を和訳欄に貼り付ける。"""
        try:
            text = self.clipboard_get()
        except tk.TclError:
            messagebox.showwarning(
                "ペーストできません",
                "クリップボードにテキストがありません。",
                parent=self,
            )
            return
        self.translation_box.delete("1.0", "end")
        self.translation_box.insert("1.0", text)
        self._set_status("和訳を貼り付けました。「③ 和訳を取り込む」を押してください。")

    def _on_step3(self) -> None:
        """「③ 和訳を取り込む」ボタンの処理。"""
        work_dir = self._require_work_dir()
        if work_dir is None:
            return
        pasted_text = self.translation_box.get("1.0", "end-1c")
        if not pasted_text.strip():
            messagebox.showwarning(
                "入力エラー",
                "和訳テキストが空です。AIチャットの回答を貼り付けてください。",
                parent=self,
            )
            return

        def work() -> int:
            """和訳テキストをパースして保存する。"""
            return step3_apply_translations(work_dir, pasted_text)

        def on_success(result: Any) -> None:
            """取り込み結果を表示する。"""
            self._set_status(
                f"③ 和訳を取り込みました（全{int(result)}文）。"
                "続けて「④ 日本語音声を合成」を押してください。"
            )

        self._run_task(work, on_success, "③ 和訳を取り込み中...", indeterminate=True)

    def _on_step4(self) -> None:
        """「④ 日本語音声を合成」ボタンの処理。"""
        work_dir = self._require_work_dir()
        if work_dir is None:
            return

        def work() -> None:
            """edge-tts による日本語音声合成を実行する。"""
            step4_synthesize(work_dir, progress_cb=self._report_progress)

        def on_success(result: Any) -> None:
            """完了を表示する。"""
            self._set_status(
                "④ 日本語音声の合成が完了しました。続けて「⑤ 教材zipを作成」を押してください。"
            )

        self._run_task(
            work,
            on_success,
            "④ 日本語音声を合成中...（ネットワーク接続が必要です）",
        )

    def _on_step5(self) -> None:
        """「⑤ 教材zipを作成」ボタンの処理。"""
        work_dir = self._require_work_dir()
        if work_dir is None:
            return

        def work() -> Path:
            """教材 zip パッケージを作成する。"""
            return step5_package(work_dir)

        def on_success(result: Any) -> None:
            """zip パスを表示して完了を通知する。"""
            self.zip_path = Path(result)
            self.zip_path_label.configure(text=f"出力: {self.zip_path}")
            self._update_finder_button()
            self._set_status(
                "⑤ 教材zipを作成しました。「Finderで表示」からiPhoneへ転送してください。"
            )

        self._run_task(work, on_success, "⑤ 教材zipを作成中...", indeterminate=True)

    def _on_show_in_finder(self) -> None:
        """「Finderで表示」ボタン: 作成済み zip を Finder で表示する。"""
        if self.zip_path is None or not self.zip_path.exists():
            messagebox.showwarning(
                "ファイルなし",
                "zipファイルが見つかりません。先に「⑤ 教材zipを作成」を実行してください。",
                parent=self,
            )
            self._update_finder_button()
            return
        subprocess.run(["open", "-R", str(self.zip_path)], shell=False, check=False)


def main() -> None:
    """アプリケーションを起動する。"""
    ctk.set_appearance_mode("system")
    ctk.set_default_color_theme("blue")
    app = GeneratorApp()
    app.mainloop()


if __name__ == "__main__":
    main()
