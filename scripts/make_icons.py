#!/usr/bin/env python3
"""PWA用アイコンPNG生成スクリプト。

Python 標準ライブラリ（zlib / struct）のみで PNG を直接エンコードし、
瞬間英作文プレーヤーのアイコンを生成する。

デザイン: 濃紺（#1d4ed8）の角丸正方形背景 ＋ 白い再生三角形。
アンチエイリアスなしの単純なピクセル塗り。

出力:
    player/icons/icon-192.png
    player/icons/icon-512.png

実行方法:
    python3 scripts/make_icons.py
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

# 背景色 #1d4ed8（濃紺）
BG_COLOR: tuple[int, int, int, int] = (29, 78, 216, 255)
# 前景色（再生三角形）: 白
FG_COLOR: tuple[int, int, int, int] = (255, 255, 255, 255)
# 完全透明（角丸の外側）
TRANSPARENT: tuple[int, int, int, int] = (0, 0, 0, 0)

# 生成するアイコンサイズ
ICON_SIZES: tuple[int, ...] = (192, 512)


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    """PNG チャンク（length + type + data + CRC32）を組み立てて返す。

    Args:
        chunk_type: 4バイトのチャンク種別（例: b"IHDR"）。
        data: チャンクのペイロード。

    Returns:
        チャンク全体のバイト列。
    """
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _encode_png(width: int, height: int, pixels: list[list[tuple[int, int, int, int]]]) -> bytes:
    """RGBA ピクセル配列を PNG バイト列にエンコードする。

    Args:
        width: 画像の幅（ピクセル）。
        height: 画像の高さ（ピクセル）。
        pixels: pixels[y][x] = (R, G, B, A) の2次元リスト。

    Returns:
        PNG ファイル全体のバイト列。
    """
    signature = b"\x89PNG\r\n\x1a\n"
    # IHDR: bit depth 8, color type 6 (truecolor + alpha)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)

    raw = bytearray()
    for y in range(height):
        raw.append(0)  # フィルタタイプ 0（None）
        for x in range(width):
            raw.extend(pixels[y][x])

    idat = zlib.compress(bytes(raw), level=9)
    return (
        signature
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _in_rounded_rect(px: float, py: float, size: int, radius: float) -> bool:
    """点 (px, py) が角丸正方形（キャンバス全面）の内側かを判定する。

    Args:
        px: 判定する点の x 座標（ピクセル中心）。
        py: 判定する点の y 座標（ピクセル中心）。
        size: 正方形の一辺の長さ。
        radius: 角丸の半径。

    Returns:
        内側なら True。
    """
    if radius <= px <= size - radius or radius <= py <= size - radius:
        return 0.0 <= px <= size and 0.0 <= py <= size
    # 四隅の角丸領域: 最寄りの角丸中心からの距離で判定
    cx = radius if px < radius else size - radius
    cy = radius if py < radius else size - radius
    return (px - cx) ** 2 + (py - cy) ** 2 <= radius**2


def _in_play_triangle(px: float, py: float, size: int) -> bool:
    """点 (px, py) が右向き再生三角形の内側かを判定する。

    三角形は左辺が垂直で、右に頂点を持つ。視覚的な重心補正のため
    やや右寄りに配置する。

    Args:
        px: 判定する点の x 座標（ピクセル中心）。
        py: 判定する点の y 座標（ピクセル中心）。
        size: キャンバスの一辺の長さ。

    Returns:
        内側なら True。
    """
    x0 = size * 0.39  # 左辺の x
    x1 = size * 0.73  # 右頂点の x
    cy = size * 0.5  # 垂直中心
    half_h = size * 0.21  # 左辺での半分の高さ

    dy = abs(py - cy)
    if dy > half_h:
        return False
    # 行 py における右端: 中心から離れるほど左に狭まる
    right = x0 + (x1 - x0) * (1.0 - dy / half_h)
    return x0 <= px <= right


def render_icon(size: int) -> bytes:
    """指定サイズのアイコン PNG を描画してバイト列で返す。

    Args:
        size: アイコンの一辺の長さ（ピクセル）。

    Returns:
        PNG ファイルのバイト列。
    """
    radius = size * 0.2
    pixels: list[list[tuple[int, int, int, int]]] = []
    for y in range(size):
        row: list[tuple[int, int, int, int]] = []
        py = y + 0.5
        for x in range(size):
            px = x + 0.5
            if not _in_rounded_rect(px, py, size, radius):
                row.append(TRANSPARENT)
            elif _in_play_triangle(px, py, size):
                row.append(FG_COLOR)
            else:
                row.append(BG_COLOR)
        pixels.append(row)
    return _encode_png(size, size, pixels)


def main() -> None:
    """アイコン PNG（192px / 512px）を player/icons/ に生成する。"""
    icons_dir = Path(__file__).resolve().parents[1] / "player" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)
    for size in ICON_SIZES:
        out_path = icons_dir / f"icon-{size}.png"
        out_path.write_bytes(render_icon(size))
        print(f"[make_icons] wrote {out_path} ({size}x{size})")


if __name__ == "__main__":
    main()
