"""Zero-dependency pure-Python PNG grouped bar-chart renderer for ablation results (step 26)."""

from __future__ import annotations

import struct
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from plumbline.eval.runner import EvalRunReport

# Minimal 5x7 uppercase/digit/symbol bitmap font (each row is a 5-bit mask).
_FONT_5X7: dict[str, tuple[int, ...]] = {
    " ": (0, 0, 0, 0, 0, 0, 0),
    ".": (0, 0, 0, 0, 0, 0, 4),
    "-": (0, 0, 0, 14, 0, 0, 0),
    "_": (0, 0, 0, 0, 0, 0, 31),
    ":": (0, 4, 0, 0, 0, 4, 0),
    "/": (1, 2, 2, 4, 8, 8, 16),
    "@": (14, 17, 23, 21, 23, 16, 14),
    "(": (2, 4, 8, 8, 8, 4, 2),
    ")": (8, 4, 2, 2, 2, 4, 8),
    "+": (0, 4, 4, 31, 4, 4, 0),
    "0": (14, 17, 19, 21, 25, 17, 14),
    "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (14, 17, 1, 6, 1, 17, 14),
    "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (6, 8, 16, 30, 17, 17, 14),
    "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 2, 12),
    "A": (14, 17, 17, 31, 17, 17, 17),
    "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (14, 17, 16, 16, 16, 17, 14),
    "D": (28, 18, 17, 17, 17, 18, 28),
    "E": (31, 16, 16, 30, 16, 16, 31),
    "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15),
    "H": (17, 17, 17, 31, 17, 17, 17),
    "I": (14, 4, 4, 4, 4, 4, 14),
    "J": (7, 2, 2, 2, 2, 18, 12),
    "K": (17, 18, 20, 24, 20, 18, 17),
    "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17),
    "N": (17, 25, 21, 19, 17, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14),
    "P": (30, 17, 17, 30, 16, 16, 16),
    "Q": (14, 17, 17, 17, 21, 18, 13),
    "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30),
    "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14),
    "V": (17, 17, 17, 17, 17, 10, 4),
    "W": (17, 17, 17, 21, 21, 27, 17),
    "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4),
    "Z": (31, 1, 2, 4, 8, 16, 31),
}

_SHORT_LABELS: dict[str, str] = {
    "naive": "A:NAIVE",
    "lexical": "B:LEXICAL",
    "vector": "C:VECTOR",
    "hybrid": "D:HYBRID",
    "hybrid_graph": "E:HYB+GRP",
    "hybrid_graph_code": "F:HYB+COD",
}


def _draw_rect(
    canvas: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    color: tuple[int, int, int],
) -> None:
    h, w, _ = canvas.shape
    cx0, cx1 = max(0, min(x0, x1)), min(w, max(x0, x1))
    cy0, cy1 = max(0, min(y0, y1)), min(h, max(y0, y1))
    if cx0 < cx1 and cy0 < cy1:
        canvas[cy0:cy1, cx0:cx1] = color


def _draw_text(
    canvas: np.ndarray,
    x: int,
    y: int,
    text: str,
    color: tuple[int, int, int],
    *,
    scale: int = 1,
) -> None:
    cursor_x = x
    for ch in text.upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for row_idx, row_bits in enumerate(glyph):
            for col_idx in range(5):
                if row_bits & (1 << (4 - col_idx)):
                    px = cursor_x + col_idx * scale
                    py = y + row_idx * scale
                    _draw_rect(canvas, px, py, px + scale, py + scale, color)
        cursor_x += 6 * scale


def _encode_png(rgb: np.ndarray) -> bytes:
    height, width, _ = rgb.shape
    raw_rows = b"".join(b"\x00" + rgb[y].tobytes() for y in range(height))

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(raw_rows, level=6)
    return (
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )


def render_ablation_bar_chart(
    reports: Sequence[EvalRunReport],
    output_path: Path,
    *,
    title: str | None = None,
) -> Path:
    """Render a grouped Recall@5 / Recall@10 / MRR bar chart for Configs A-F as a PNG."""
    width, height = 960, 480
    canvas = np.full((height, width, 3), 255, dtype=np.uint8)

    ink = (30, 41, 59)
    muted = (100, 116, 139)
    grid = (226, 232, 240)
    bar_colors = (
        (37, 99, 235),  # Recall@5 (blue)
        (13, 148, 136),  # Recall@10 (teal)
        (217, 119, 6),  # MRR (amber)
    )
    legend_names = ("RECALL@5", "RECALL@10", "MRR")

    chart_title = title or (
        f"PLUMBLINE ABLATION ({reports[0].repo_name} {reports[0].split} SPLIT)"
        if reports
        else "PLUMBLINE ABLATION"
    )
    _draw_text(canvas, 40, 22, chart_title, ink, scale=2)

    # Legend in top-right
    lx = 620
    for idx, (label, col) in enumerate(zip(legend_names, bar_colors, strict=True)):
        bx = lx + idx * 110
        _draw_rect(canvas, bx, 26, bx + 14, 38, col)
        _draw_text(canvas, bx + 20, 28, label, ink, scale=1)

    plot_left, plot_right = 80, width - 40
    plot_top, plot_bottom = 75, height - 75
    plot_w = plot_right - plot_left
    plot_h = plot_bottom - plot_top

    # Horizontal gridlines and y-axis ticks (0.00 to 1.00)
    for step in range(5):
        val = step * 0.25
        y = int(plot_bottom - val * plot_h)
        _draw_rect(canvas, plot_left, y, plot_right, y + 1, grid)
        _draw_text(canvas, 34, y - 3, f"{val:.2f}", muted, scale=1)

    # Axes
    _draw_rect(canvas, plot_left, plot_top, plot_left + 2, plot_bottom + 1, ink)
    _draw_rect(canvas, plot_left, plot_bottom, plot_right, plot_bottom + 2, ink)

    if reports:
        n = len(reports)
        group_w = plot_w // n
        bar_w = max(14, min(32, (group_w - 28) // 3))
        gap = 5

        for idx, rep in enumerate(reports):
            group_center = plot_left + idx * group_w + group_w // 2
            total_bars_w = 3 * bar_w + 2 * gap
            start_x = group_center - total_bars_w // 2

            metrics = (
                rep.file_metrics.recall_at_5,
                rep.file_metrics.recall_at_10,
                rep.file_metrics.mrr,
            )
            for m_idx, (val, col) in enumerate(zip(metrics, bar_colors, strict=True)):
                clamped = max(0.0, min(1.0, val))
                bh = round(clamped * plot_h)
                x0 = start_x + m_idx * (bar_w + gap)
                y0 = plot_bottom - bh
                _draw_rect(canvas, x0, y0, x0 + bar_w, plot_bottom, col)
                _draw_text(canvas, x0, max(plot_top - 12, y0 - 11), f"{clamped:.2f}", ink, scale=1)

            label = _SHORT_LABELS.get(rep.config, rep.config)
            label_w = len(label) * 6
            _draw_text(canvas, group_center - label_w // 2, plot_bottom + 14, label, ink, scale=1)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(_encode_png(canvas))
    return output_path
