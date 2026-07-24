"""pytest 共通設定。

generator/src をフラット import（例: import segmenter）できるように
sys.path の先頭へ追加する。リポジトリ直下から
「python -m pytest generator/tests」で実行できる。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
