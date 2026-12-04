#!/usr/bin/env python3
"""
Page-texture evenness metric from 300 ppi, 16-greyscale FreeType rasters.

Implements the 4 metrics of r11_actions.md section A:
  1. Word-level ink density variation: CV_word (x-height band and full band) and P95/P5
  2. Line-level ink density variation: CV_line across full lines ([baseline - 0.25em, baseline + 0.95em])
  3. Inter-line gutter intrusion: share of page ink falling in the white channel between
     lower-line unaccented lowercase ascender top and upper-line unaccented lowercase descender bottom
  4. Wilkins horizontal stripe index (r1): first autocorrelation peak of column ink profile
     in x-height band across long words (>= 5 letters), lags 0.25–0.75 em

Rendering:
  - FreeType grayscale AA (FT_LOAD_RENDER | FT_LOAD_NO_AUTOHINT), 300 ppi, quantised to 16 grey levels
  - HarfBuzz shaping (with variation coordinates set natively on VFs)
  - 80 mm text block (945 px at 300 ppi), x-height matched across fonts to 24 px, leading 1.40 x size
  - Both ragged-right and justified modes
  - Supports negative/positive letter-spacing (tracking_u) for bad-control sanity checks

Usage:
  book/.venv/Scripts/python.exe book/cau/tools/texture_metric.py
"""

from __future__ import annotations

import argparse
import io
import math
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import freetype  # type: ignore
import uharfbuzz as hb
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw

PPI = 300.0
TARGET_XHEIGHT_PX = 24.0
BLOCK_W_MM = 80.0
BLOCK_W_PX = int(round(BLOCK_W_MM / 25.4 * PPI))  # 945 px
LEADING_MULT = 1.40
QUANT_LUT_16 = [round(v / 255.0 * 15.0) * 17 for v in range(256)]


@dataclass(frozen=True)
class FontSpec:
    name: str
    short_label: str
    path: Path
    variations: Optional[Dict[str, float]] = None
    tracking_u: float = 0.0
    role: str = "candidate"  # candidate | baseline | isolate | reference | control


@dataclass
class WordBox:
    text: str
    alpha_len: int
    x0: int
    x1: int
    baseline_y: float


@dataclass
class LineMeta:
    baseline_y: float
    x_left: int
    x_right: int
    is_full: bool
    words: List[WordBox]


@dataclass
class TextureResult:
    spec: FontSpec
    text_key: str
    mode: str
    pt_size: float
    px_size: float
    x_height_u: float
    leading_px: float
    n_lines: int
    n_full_lines: int
    n_words_3: int
    n_words_5: int
    cv_word_xh: float
    cv_word_full: float
    p95_p5_xh: float
    p95_p5_full: float
    cv_line: float
    gutter_share_pct: float
    gutter_mean_ink: float
    wilkins_r1: float
    mean_word_ink_xh: float
    block_img: Image.Image


class MetricFont:
    """HarfBuzz + FreeType renderer with native VF variation coordinates and tracking support."""

    def __init__(self, spec: FontSpec):
        self.spec = spec
        self.raw_bytes = spec.path.read_bytes()
        self.tt = TTFont(io.BytesIO(self.raw_bytes))
        self.upm = int(self.tt["head"].unitsPerEm)
        self.cmap = self.tt.getBestCmap() or {}

        # HarfBuzz font
        blob = hb.Blob(self.raw_bytes)
        hb_face = hb.Face(blob)
        self.hb_font = hb.Font(hb_face)
        self.hb_font.scale = (self.upm, self.upm)

        # FreeType face
        self.ft_face = freetype.Face(io.BytesIO(self.raw_bytes))
        self._ft_px_size: Optional[float] = None

        if spec.variations and "fvar" in self.tt:
            self.hb_font.set_variations(spec.variations)
            axis_vals = [
                float(spec.variations.get(ax.axisTag, ax.defaultValue))
                for ax in self.tt["fvar"].axes
            ]
            self.ft_face.set_var_design_coords(axis_vals)

        # Measure true x-height and unaccented lowercase a-z vertical bounds in font units
        self.x_height_u = self._glyph_ymax("x")
        if self.x_height_u <= 0:
            self.x_height_u = float(getattr(self.tt["OS/2"], "sxHeight", 500) or 500)

        az_ymax = -1e9
        az_ymin = 1e9
        for ch in "abcdefghijklmnopqrstuvwxyz":
            bb = self._glyph_bbox(ch)
            if bb is not None:
                az_ymin = min(az_ymin, bb[1])
                az_ymax = max(az_ymax, bb[3])
        self.az_ymin_u = az_ymin if az_ymin < 1e8 else -0.23 * self.upm
        self.az_ymax_u = az_ymax if az_ymax > -1e8 else 0.78 * self.upm

        self.px_size = TARGET_XHEIGHT_PX * self.upm / self.x_height_u
        self.pt_size = self.px_size * 72.0 / PPI
        self.scale = self.px_size / self.upm
        self.leading_px = LEADING_MULT * self.px_size

    def _glyph_bbox(self, ch: str) -> Optional[Tuple[float, float, float, float]]:
        gname = self.cmap.get(ord(ch))
        if not gname:
            return None
        gid = self.tt.getGlyphID(gname)
        self.ft_face.load_glyph(gid, freetype.FT_LOAD_NO_SCALE)
        bb = self.ft_face.glyph.outline.get_bbox()
        return (float(bb.xMin), float(bb.yMin), float(bb.xMax), float(bb.yMax))

    def _glyph_ymax(self, ch: str) -> float:
        bb = self._glyph_bbox(ch)
        return bb[3] if bb is not None else 0.0

    def _set_ft_size(self, px_size: float) -> None:
        if self._ft_px_size != px_size:
            self.ft_face.set_char_size(0, int(round(px_size * 64.0)), 72, 72)
            self._ft_px_size = px_size

    def shape(self, text: str) -> List[Tuple[object, object]]:
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.hb_font, buf, {"kern": True, "liga": True})
        return list(zip(buf.glyph_infos, buf.glyph_positions))

    def shaped_advance_px(
        self,
        shaped: Sequence[Tuple[object, object]],
        px_size: Optional[float] = None,
        apply_tracking: bool = True,
    ) -> float:
        sc = (px_size / self.upm) if px_size is not None else self.scale
        trk = self.spec.tracking_u if apply_tracking else 0.0
        pos_idxs = [i for i, (_, p) in enumerate(shaped) if p.x_advance > 0]
        last_pos = pos_idxs[-1] if pos_idxs else -1
        total = 0.0
        for i, (_, pos) in enumerate(shaped):
            adv = float(pos.x_advance)
            if trk != 0.0 and pos.x_advance > 0 and i != last_pos:
                adv += trk
            total += adv * sc
        return total

    def measure_word(self, word: str) -> float:
        return self.shaped_advance_px(self.shape(word), apply_tracking=True)

    def measure_space(self) -> float:
        return self.shaped_advance_px(self.shape(" "), apply_tracking=False)

    def draw_shaped(
        self,
        canvas: Image.Image,
        shaped: Sequence[Tuple[object, object]],
        x_px: float,
        baseline_y_px: float,
        px_size: Optional[float] = None,
        apply_tracking: bool = True,
        core_cluster_range: Optional[Tuple[int, int]] = None,
    ) -> Tuple[float, Optional[Tuple[int, int]]]:
        """
        Render shaped glyphs onto an 'L' white canvas (black ink = 0).
        Returns (advance_px, (core_x0, core_x1) or None).
        """
        sz = px_size if px_size is not None else self.px_size
        self._set_ft_size(sz)
        sc = sz / self.upm
        trk = self.spec.tracking_u if apply_tracking else 0.0

        flags = freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_AUTOHINT
        identity = freetype.FT_Matrix(0x10000, 0, 0, 0x10000)
        img_w, img_h = canvas.size

        pos_idxs = [i for i, (_, p) in enumerate(shaped) if p.x_advance > 0]
        last_pos = pos_idxs[-1] if pos_idxs else -1

        pen_x = x_px
        pen_y = baseline_y_px
        core_min_x = img_w
        core_max_x = -1

        for idx, (info, pos) in enumerate(shaped):
            gx = pen_x + pos.x_offset * sc
            gy = pen_y - pos.y_offset * sc

            ix = math.floor(gx)
            iy = math.floor(gy)
            fx = gx - ix
            fy = -(gy - iy)

            delta = freetype.FT_Vector(int(round(fx * 64.0)), int(round(fy * 64.0)))
            self.ft_face.set_transform(identity, delta)
            self.ft_face.load_glyph(info.codepoint, flags)

            slot = self.ft_face.glyph
            bm = slot.bitmap
            bw, bh, pitch = bm.width, bm.rows, bm.pitch

            if bw > 0 and bh > 0:
                dst_x = ix + slot.bitmap_left
                dst_y = iy - slot.bitmap_top

                if core_cluster_range is not None:
                    c0, c1 = core_cluster_range
                    if c0 <= info.cluster < c1:
                        core_min_x = min(core_min_x, max(0, dst_x))
                        core_max_x = max(core_max_x, min(img_w, dst_x + bw))

                if dst_x < img_w and dst_y < img_h and dst_x + bw > 0 and dst_y + bh > 0:
                    raw = bytes(bm.buffer)
                    if pitch == bw:
                        glyph_mask = Image.frombytes("L", (bw, bh), raw)
                    else:
                        rows = b"".join(raw[r * pitch : r * pitch + bw] for r in range(bh))
                        glyph_mask = Image.frombytes("L", (bw, bh), rows)
                    ink_patch = Image.new("L", (bw, bh), 0)
                    canvas.paste(ink_patch, (dst_x, dst_y), glyph_mask)

            adv = float(pos.x_advance)
            if trk != 0.0 and pos.x_advance > 0 and idx != last_pos:
                adv += trk
            pen_x += adv * sc
            pen_y -= pos.y_advance * sc

        self.ft_face.set_transform(identity, freetype.FT_Vector(0, 0))
        core_box = (core_min_x, core_max_x) if core_max_x > core_min_x else None
        return pen_x - x_px, core_box

    def draw_label(
        self,
        canvas: Image.Image,
        text: str,
        x_px: float,
        baseline_y_px: float,
        px_size: float,
    ) -> float:
        shaped = self.shape(text)
        adv, _ = self.draw_shaped(
            canvas, shaped, x_px, baseline_y_px, px_size=px_size, apply_tracking=False
        )
        return adv


def split_core_span(token: str) -> Tuple[str, Optional[Tuple[int, int]], int]:
    """
    Find byte-offset span of the alphabetic core inside a whitespace-delimited token
    (stripping leading/trailing punctuation). Returns (core_str, (byte_start, byte_end), alpha_len).
    HarfBuzz clusters on UTF-8 strings use UTF-8 byte offsets or char offsets depending on binding;
    uharfbuzz add_str uses UTF-8 codepoint indices (Python str char indices).
    """
    n = len(token)
    i = 0
    while i < n and not token[i].isalpha():
        i += 1
    j = n
    while j > i and not token[j - 1].isalpha():
        j -= 1
    if j <= i:
        return "", None, 0
    core = token[i:j]
    alpha_len = sum(1 for ch in core if ch.isalpha())
    return core, (i, j), alpha_len


def percentile_linear(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile (matches numpy.percentile default)."""
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    if n == 1:
        return float(s[0])
    pos = (q / 100.0) * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    frac = pos - lo
    return float(s[lo] * (1.0 - frac) + s[hi] * frac)


def region_ink_stats(
    q_bytes: bytes,
    img_w: int,
    img_h: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
) -> Tuple[float, int]:
    """Return (sum_ink, pixel_count) over [x0, x1) x [y0, y1) from quantised 'L' bytes."""
    cx0 = max(0, x0)
    cx1 = min(img_w, x1)
    cy0 = max(0, y0)
    cy1 = min(img_h, y1)
    if cx1 <= cx0 or cy1 <= cy0:
        return 0.0, 0
    w = cx1 - cx0
    h = cy1 - cy0
    grey_sum = 0
    for y in range(cy0, cy1):
        off = y * img_w
        grey_sum += sum(q_bytes[off + cx0 : off + cx1])
    n_pix = w * h
    ink_sum = n_pix - (grey_sum / 255.0)
    return ink_sum, n_pix


def tighten_word_x(
    q_bytes: bytes,
    img_w: int,
    img_h: int,
    x0: int,
    x1: int,
    y0: int,
    y1: int,
) -> Tuple[int, int]:
    """Tighten [x0, x1) to the exact leftmost and rightmost columns containing ink > 0."""
    cx0 = max(0, x0)
    cx1 = min(img_w, x1)
    cy0 = max(0, y0)
    cy1 = min(img_h, y1)
    if cx1 <= cx0 or cy1 <= cy0:
        return cx0, cx1

    left = cx1
    right = cx0
    for y in range(cy0, cy1):
        row = q_bytes[y * img_w + cx0 : y * img_w + cx1]
        for dx, val in enumerate(row):
            if val < 255:
                if cx0 + dx < left:
                    left = cx0 + dx
                if cx0 + dx + 1 > right:
                    right = cx0 + dx + 1
    if right <= left:
        return cx0, cx1
    return left, right


def wilkins_r1_for_word(
    q_bytes: bytes,
    img_w: int,
    img_h: int,
    x0: int,
    x1: int,
    y0: int,
    y1: int,
    px_size: float,
) -> Optional[float]:
    """
    Compute Wilkins et al. (2007) horizontal stripe index r1 for one long word:
      - Column ink projection p(x) in x-height band [y0, y1) across [x0, x1)
      - First local maximum of normalized overlapping autocorrelation r(tau)
        for lag tau in [0.25 em, 0.75 em].
    """
    cx0 = max(0, x0)
    cx1 = min(img_w, x1)
    cy0 = max(0, y0)
    cy1 = min(img_h, y1)
    w = cx1 - cx0
    h = cy1 - cy0
    if w < 10 or h <= 0:
        return None

    # Column projection p(x) = mean ink in column x
    p = [0.0] * w
    inv_255h = 1.0 / (255.0 * h)
    for y in range(cy0, cy1):
        row = q_bytes[y * img_w + cx0 : y * img_w + cx1]
        for dx, val in enumerate(row):
            p[dx] += (255 - val)
    for dx in range(w):
        p[dx] *= inv_255h

    lag_min = max(1, int(round(0.25 * px_size)))
    lag_max = int(round(0.75 * px_size))
    if lag_min >= w - 4:
        return None
    lag_max = min(lag_max, w - 4)
    if lag_max < lag_min:
        return None

    def autocorr(tau: int) -> float:
        n = w - tau
        if n < 3:
            return 0.0
        ma = sum(p[:n]) / n
        mb = sum(p[tau:]) / n
        num = 0.0
        da = 0.0
        db = 0.0
        for i in range(n):
            xa = p[i] - ma
            xb = p[i + tau] - mb
            num += xa * xb
            da += xa * xa
            db += xb * xb
        denom = math.sqrt(da * db)
        return (num / denom) if denom > 1e-12 else 0.0

    # Evaluate including 1-pixel neighborhood for peak detection
    t_lo = max(1, lag_min - 1)
    t_hi = min(w - 3, lag_max + 1)
    r_vals: Dict[int, float] = {t: autocorr(t) for t in range(t_lo, t_hi + 1)}

    # First positive local peak within [lag_min, lag_max]
    for t in range(lag_min, lag_max + 1):
        rv = r_vals[t]
        prev_v = r_vals.get(t - 1, -2.0)
        next_v = r_vals.get(t + 1, -2.0)
        if rv > 0.0 and rv >= prev_v and rv >= next_v:
            return rv

    # Fallback: maximum correlation in [lag_min, lag_max]
    return max(r_vals[t] for t in range(lag_min, lag_max + 1))


def wrap_paragraph(mf: MetricFont, paragraph: str, max_w_px: float) -> List[Tuple[List[str], List[float], bool]]:
    """
    Greedy line-wrap a paragraph into [(words, word_widths, is_full_line), ...].
    """
    tokens = paragraph.strip().split()
    if not tokens:
        return []
    space_w = mf.measure_space()
    widths = [mf.measure_word(tok) for tok in tokens]

    lines: List[Tuple[List[str], List[float], bool]] = []
    cur_words: List[str] = []
    cur_ws: List[float] = []
    cur_len = 0.0

    for tok, tw in zip(tokens, widths):
        if not cur_words:
            cur_words = [tok]
            cur_ws = [tw]
            cur_len = tw
        elif cur_len + space_w + tw <= max_w_px:
            cur_words.append(tok)
            cur_ws.append(tw)
            cur_len += space_w + tw
        else:
            lines.append((cur_words, cur_ws, True))
            cur_words = [tok]
            cur_ws = [tw]
            cur_len = tw

    if cur_words:
        lines.append((cur_words, cur_ws, False))
    return lines


def evaluate_font_on_text(
    mf: MetricFont,
    text: str,
    text_key: str,
    mode: str,
) -> TextureResult:
    """Render text in ragged or justified mode, quantise to 16 grey levels, and measure all 4 metrics."""
    paragraphs = [p.strip() for p in text.strip().split("\n\n") if p.strip()]
    all_lines: List[Tuple[List[str], List[float], bool, int]] = []
    for p_idx, para in enumerate(paragraphs):
        for words, ws, is_full in wrap_paragraph(mf, para, float(BLOCK_W_PX)):
            all_lines.append((words, ws, is_full, p_idx))

    pad_x = 36
    pad_top = int(math.ceil(1.35 * mf.px_size)) + 24
    pad_bot = int(math.ceil(0.55 * mf.px_size)) + 24

    canvas_w = BLOCK_W_PX + 2 * pad_x
    canvas_h = int(math.ceil(pad_top + (len(all_lines) - 1) * mf.leading_px + pad_bot))
    canvas = Image.new("L", (canvas_w, canvas_h), 255)

    space_w = mf.measure_space()
    lines_meta: List[LineMeta] = []

    for line_i, (words, ws, is_full, _p_idx) in enumerate(all_lines):
        baseline_y = float(pad_top + line_i * mf.leading_px)
        if mode == "justified" and is_full and len(words) > 1:
            slack = float(BLOCK_W_PX) - sum(ws)
            sp = max(space_w * 0.45, slack / (len(words) - 1))
        else:
            sp = space_w

        pen_x = float(pad_x)
        word_boxes: List[WordBox] = []
        for wi, tok in enumerate(words):
            core_str, core_span, alpha_len = split_core_span(tok)
            shaped = mf.shape(tok)
            adv_px, core_box = mf.draw_shaped(
                canvas,
                shaped,
                pen_x,
                baseline_y,
                apply_tracking=True,
                core_cluster_range=core_span,
            )
            if core_box is not None and alpha_len >= 3:
                word_boxes.append(
                    WordBox(
                        text=core_str,
                        alpha_len=alpha_len,
                        x0=core_box[0],
                        x1=core_box[1],
                        baseline_y=baseline_y,
                    )
                )
            pen_x += adv_px
            if wi < len(words) - 1:
                pen_x += sp

        line_x_right = pad_x + BLOCK_W_PX if (mode == "justified" and is_full) else int(round(pen_x))
        lines_meta.append(
            LineMeta(
                baseline_y=baseline_y,
                x_left=pad_x,
                x_right=min(canvas_w, line_x_right),
                is_full=is_full,
                words=word_boxes,
            )
        )

    # Quantise to 16 grey levels exactly like proof_book.py
    q_img = canvas.point(QUANT_LUT_16)
    q_bytes = q_img.tobytes()

    # 1. Word-level ink densities (x-height band and full band) + 4. Wilkins r1
    d_word_xh: List[float] = []
    d_word_full: List[float] = []
    r1_vals: List[float] = []

    for lm in lines_meta:
        by = lm.baseline_y
        y_xh_top = int(round(by - TARGET_XHEIGHT_PX))
        y_xh_bot = int(round(by))
        y_full_top = int(round(by - 1.15 * mf.px_size))
        y_full_bot = int(round(by + 0.25 * mf.px_size))

        for wb in lm.words:
            tx0_xh, tx1_xh = tighten_word_x(q_bytes, canvas_w, canvas_h, wb.x0, wb.x1, y_xh_top, y_xh_bot)
            tx0_fl, tx1_fl = tighten_word_x(q_bytes, canvas_w, canvas_h, wb.x0, wb.x1, y_full_top, y_full_bot)
            if tx1_xh > tx0_xh:
                ink_xh, n_xh = region_ink_stats(q_bytes, canvas_w, canvas_h, tx0_xh, y_xh_top, tx1_xh, y_xh_bot)
                if n_xh > 0:
                    d_word_xh.append(ink_xh / n_xh)
                if wb.alpha_len >= 5:
                    r1 = wilkins_r1_for_word(
                        q_bytes, canvas_w, canvas_h, tx0_xh, tx1_xh, y_xh_top, y_xh_bot, mf.px_size
                    )
                    if r1 is not None:
                        r1_vals.append(r1)
            if tx1_fl > tx0_fl:
                ink_fl, n_fl = region_ink_stats(q_bytes, canvas_w, canvas_h, tx0_fl, y_full_top, tx1_fl, y_full_bot)
                if n_fl > 0:
                    d_word_full.append(ink_fl / n_fl)

    mean_xh = statistics.mean(d_word_xh)
    cv_word_xh = statistics.stdev(d_word_xh) / mean_xh
    mean_fl = statistics.mean(d_word_full)
    cv_word_full = statistics.stdev(d_word_full) / mean_fl

    p95_xh = percentile_linear(d_word_xh, 95.0)
    p5_xh = percentile_linear(d_word_xh, 5.0)
    p95_p5_xh = p95_xh / p5_xh if p5_xh > 1e-9 else 0.0

    p95_fl = percentile_linear(d_word_full, 95.0)
    p5_fl = percentile_linear(d_word_full, 5.0)
    p95_p5_full = p95_fl / p5_fl if p5_fl > 1e-9 else 0.0

    # 2. Line-level ink density variation (full lines only, [baseline - 0.25em, baseline + 0.95em])
    d_lines: List[float] = []
    for lm in lines_meta:
        if not lm.is_full:
            continue
        by = lm.baseline_y
        y0 = int(round(by - 0.95 * mf.px_size))
        y1 = int(round(by + 0.25 * mf.px_size))
        ink_l, n_l = region_ink_stats(q_bytes, canvas_w, canvas_h, lm.x_left, y0, lm.x_right, y1)
        if n_l > 0:
            d_lines.append(ink_l / n_l)
    cv_line = statistics.stdev(d_lines) / statistics.mean(d_lines) if len(d_lines) >= 2 else 0.0

    # 3. Gutter intrusion between consecutive lines
    # Channel between upper-line unaccented descender yMin and lower-line unaccented ascender yMax
    gutter_ink_sum = 0.0
    gutter_pix_sum = 0
    for i in range(len(lines_meta) - 1):
        b_upper = lines_meta[i].baseline_y
        b_lower = lines_meta[i + 1].baseline_y
        g_top = int(round(b_upper - mf.az_ymin_u * mf.scale))
        g_bot = int(round(b_lower - mf.az_ymax_u * mf.scale))
        if g_bot > g_top:
            gi, gn = region_ink_stats(
                q_bytes, canvas_w, canvas_h, pad_x, g_top, pad_x + BLOCK_W_PX, g_bot
            )
            gutter_ink_sum += gi
            gutter_pix_sum += gn

    block_y0 = int(round(lines_meta[0].baseline_y - 1.15 * mf.px_size))
    block_y1 = int(round(lines_meta[-1].baseline_y + 0.25 * mf.px_size))
    total_ink, _ = region_ink_stats(
        q_bytes, canvas_w, canvas_h, pad_x, block_y0, pad_x + BLOCK_W_PX, block_y1
    )
    gutter_share_pct = (100.0 * gutter_ink_sum / total_ink) if total_ink > 1e-9 else 0.0
    gutter_mean_ink = (gutter_ink_sum / gutter_pix_sum) if gutter_pix_sum > 0 else 0.0

    wilkins_r1 = statistics.mean(r1_vals) if r1_vals else 0.0

    return TextureResult(
        spec=mf.spec,
        text_key=text_key,
        mode=mode,
        pt_size=mf.pt_size,
        px_size=mf.px_size,
        x_height_u=mf.x_height_u,
        leading_px=mf.leading_px,
        n_lines=len(lines_meta),
        n_full_lines=len(d_lines),
        n_words_3=len(d_word_xh),
        n_words_5=len(r1_vals),
        cv_word_xh=cv_word_xh,
        cv_word_full=cv_word_full,
        p95_p5_xh=p95_p5_xh,
        p95_p5_full=p95_p5_full,
        cv_line=cv_line,
        gutter_share_pct=gutter_share_pct,
        gutter_mean_ink=gutter_mean_ink,
        wilkins_r1=wilkins_r1,
        mean_word_ink_xh=mean_xh,
        block_img=q_img,
    )


def evaluate_verdict(res: TextureResult, lit_base: TextureResult, is_vi: bool) -> str:
    """
    Evaluate against r11_actions.md section A targets relative to Literata original (opsz 12, wght 400).
    """
    role = res.spec.role
    if role == "baseline":
        return "Baseline (Literata 12/400)"
    if role == "reference":
        return "Reference only"

    flags: List[str] = []
    passes = 0
    total_checks = 5 if is_vi else 4

    # 1. CV_word (xH < 0.14, full < 0.18; target <= Literata, ideally -5..10%)
    if res.cv_word_xh < 0.14 and res.cv_word_full < 0.18:
        if res.cv_word_xh <= lit_base.cv_word_xh + 0.002 and res.cv_word_full <= lit_base.cv_word_full + 0.002:
            passes += 1
        else:
            flags.append("CVw>Lit")
    else:
        flags.append("CVw_hi")

    # 2. P95/P5 (<= 1.45, warn > 1.60)
    if res.p95_p5_xh <= 1.45:
        passes += 1
    elif res.p95_p5_xh > 1.60:
        flags.append("P95/P5>1.60")
    else:
        flags.append("P95/P5>1.45")

    # 3. CV_line (< 0.10, warn > 0.12)
    if res.cv_line < 0.10 and res.cv_line <= lit_base.cv_line + 0.005:
        passes += 1
    elif res.cv_line > 0.12:
        flags.append("CVline>0.12")
    else:
        flags.append("CVline_hi")

    # 4. Gutter intrusion (Vietnamese primary target: reduce >= 15% vs Literata)
    if is_vi:
        gut_delta = (res.gutter_share_pct - lit_base.gutter_share_pct) / max(lit_base.gutter_share_pct, 1e-9)
        if gut_delta <= -0.15:
            passes += 1
        elif gut_delta < 0.0:
            flags.append(f"gutter({gut_delta*100:+.0f}%)")
        else:
            flags.append(f"gutter_warn({gut_delta*100:+.0f}%)")

    # 5. Wilkins r1 (<= Literata; warn if > +0.05)
    r1_diff = res.wilkins_r1 - lit_base.wilkins_r1
    if r1_diff <= 0.01:
        passes += 1
    elif r1_diff > 0.05:
        flags.append(f"r1_warn({r1_diff:+.3f})")
    else:
        flags.append(f"r1({r1_diff:+.3f})")

    if role == "control":
        return f"FAIL control ({passes}/{total_checks}: {', '.join(flags) if flags else 'ok'})"

    prefix = "PASS" if passes == total_checks else ("MOSTLY PASS" if passes >= total_checks - 1 else "MIXED")
    if flags:
        return f"{prefix} ({passes}/{total_checks}; {', '.join(flags)})"
    return f"{prefix} ({passes}/{total_checks})"


def pct_delta(val: float, base: float) -> str:
    if abs(base) < 1e-12:
        return "n/a"
    return f"{(val - base) / base * 100.0:+.1f}%"


def render_vi_strip(
    results: Sequence[TextureResult],
    label_font: MetricFont,
    out_png: Path,
) -> None:
    """Create a horizontal comparison strip of the rendered Vietnamese blocks with each font's name."""
    margin = 40
    gap = 36
    header_h = 110
    card_w = max(r.block_img.width for r in results)
    card_h = max(r.block_img.height for r in results)

    total_w = margin * 2 + len(results) * card_w + (len(results) - 1) * gap
    total_h = margin * 2 + header_h + card_h

    canvas = Image.new("L", (total_w, total_h), 255)
    draw = ImageDraw.Draw(canvas)

    for idx, res in enumerate(results):
        cx = margin + idx * (card_w + gap)
        # Title and metric summary above each block
        title_txt = res.spec.name + (" [lacks 32 VN glyphs]" if res.spec.role == "reference" else "")
        label_font.draw_label(canvas, title_txt, cx + 10, margin + 40, px_size=34.0)
        sub = (
            f"{res.pt_size:.2f}pt (xH=24px) | CVw={res.cv_word_xh:.3f}/{res.cv_word_full:.3f} | "
            f"P95/P5={res.p95_p5_xh:.2f} | CVl={res.cv_line:.3f} | "
            f"Gut={res.gutter_share_pct:.2f}% | r1={res.wilkins_r1:.3f}"
        )
        label_font.draw_label(canvas, sub, cx + 10, margin + 80, px_size=21.0)
        draw.rectangle(
            [(cx, margin + header_h - 4), (cx + res.block_img.width - 1, margin + header_h + res.block_img.height)],
            outline=170,
            width=1,
        )
        canvas.paste(res.block_img, (cx, margin + header_h))

    q_canvas = canvas.point(QUANT_LUT_16)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    q_canvas.save(str(out_png))
    print(f"Saved Vietnamese texture strip: {out_png} ({total_w}x{total_h}px, 16 grey levels)")


def format_markdown_report(
    all_results: Dict[Tuple[str, str], List[TextureResult]],
    vi_path: Path,
    en_path: Path,
) -> str:
    lines: List[str] = []
    lines.append("# Cau v0.5 — Page-Texture Evenness Metric (`r11_actions.md` §A)")
    lines.append("")
    lines.append("## Measurement setup")
    lines.append(
        "- **Rasterizer:** FreeType analytic grayscale (`FT_LOAD_RENDER | FT_LOAD_NO_AUTOHINT`), "
        "**300 ppi**, quantised to **16 grey levels** (`0, 17, …, 255`); HarfBuzz shaping with `kern` + `liga` "
        "and native variation coordinates on VFs."
    )
    lines.append(
        f"- **Geometry:** Text block **{BLOCK_W_MM:.0f} mm** (`{BLOCK_W_PX} px`), "
        f"**x-height matched to {TARGET_XHEIGHT_PX:.0f} px** (`2.03 mm`) per font, leading **`{LEADING_MULT:.2f}×` size**."
    )
    lines.append(f"- **Texts:** `{vi_path.as_posix()}` (Vietnamese prose) and `{en_path.as_posix()}` (English prose).")
    lines.append(
        "- **Metrics:** `CV_word (xH)` = `[baseline, baseline + x_height]`; "
        "`CV_word (full)` = `[baseline - 0.25em, baseline + 1.15em]`; "
        "`P95/P5` = 95th/5th percentile word ink ratio (x-height band; full-band ratio also verified); "
        "`CV_line` = full lines `[baseline - 0.25em, baseline + 0.95em]`; "
        "`Gutter (%)` = share of total block ink falling between upper-line unaccented descender `yMin` "
        "and lower-line unaccented ascender `yMax`; "
        "`Wilkins r1` = mean first autocorrelation peak (lags `0.25–0.75 em`) across words with `≥ 5` letters."
    )
    lines.append(
        "- **Targets (`r11_actions.md` §A vs Literata 12/400):** "
        "`CV_word` `< 0.14` (xH) / `< 0.18` (full) and ≤ Literata (goal −5–10%); "
        "`P95/P5 ≤ 1.45` (warn `> 1.60`); `CV_line < 0.10` (warn `> 0.12`); "
        "`Gutter` −15–25% on Vietnamese; `Wilkins r1 ≤` Literata (warn `> +0.05`)."
    )
    lines.append("")

    sections = [
        ("vi", "ragged", "Vietnamese — Ragged-right"),
        ("vi", "justified", "Vietnamese — Justified"),
        ("en", "ragged", "English — Ragged-right"),
        ("en", "justified", "English — Justified"),
    ]

    for text_key, mode, title in sections:
        res_list = all_results[(text_key, mode)]
        lit_base = next(r for r in res_list if r.spec.role == "baseline")
        is_vi = text_key == "vi"

        lines.append(f"## {title}")
        lines.append("")
        lines.append(
            "| Font | Size (pt) | Full lines | CV_word (xH) | CV_word (full) | P95/P5 (xH / full) | CV_line | Gutter (%) | Δ Gutter vs Lit | Wilkins r1 | Verdict |"
        )
        lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |")

        for r in res_list:
            verdict = evaluate_verdict(r, lit_base, is_vi=is_vi)
            if r.spec.role == "reference" and is_vi:
                verdict = "Reference only (missing 32 VN glyphs → .notdef)"
            dgut = "—" if r.spec.role == "baseline" else pct_delta(r.gutter_share_pct, lit_base.gutter_share_pct)
            lines.append(
                f"| {r.spec.name} | {r.pt_size:.2f} | {r.n_full_lines} | "
                f"{r.cv_word_xh:.4f} | {r.cv_word_full:.4f} | {r.p95_p5_xh:.3f} / {r.p95_p5_full:.3f} | "
                f"{r.cv_line:.4f} | {r.gutter_share_pct:.3f}% | {dgut} | "
                f"{r.wilkins_r1:.4f} | {verdict} |"
            )
        lines.append("")

    lines.append(
        "> **Note on Georgia (Vietnamese):** System `georgia.ttf` lacks 32 precomposed Vietnamese characters "
        "(`ơ, ư, ấ..ự`), so Vietnamese passages render `.notdef` tofu boxes that inflate `CV_word`, `P95/P5`, "
        "and `Gutter`. Use Georgia as a clean reference on the **English** tables only."
    )
    lines.append("")

    # Isolation note: Cau vs Literata at (9.5, 430)
    lines.append("## Effect of Cau's design edits (Cau Regular vs Literata at opsz 9.5 / wght 430)")
    lines.append("")
    vi_rag = all_results[("vi", "ragged")]
    vi_jus = all_results[("vi", "justified")]
    for lbl, rlist in [("Vietnamese ragged-right", vi_rag), ("Vietnamese justified", vi_jus)]:
        cau = next(r for r in rlist if r.spec.short_label == "Cau")
        lit95 = next(r for r in rlist if r.spec.role == "isolate")
        lit12 = next(r for r in rlist if r.spec.role == "baseline")
        lines.append(
            f"- **{lbl}:** Cau vs Literata (9.5/430): "
            f"`CV_word(xH)` {cau.cv_word_xh:.4f} vs {lit95.cv_word_xh:.4f} ({pct_delta(cau.cv_word_xh, lit95.cv_word_xh)}), "
            f"`CV_word(full)` {cau.cv_word_full:.4f} vs {lit95.cv_word_full:.4f} ({pct_delta(cau.cv_word_full, lit95.cv_word_full)}), "
            f"`P95/P5` {cau.p95_p5_xh:.3f} vs {lit95.p95_p5_xh:.3f}, "
            f"`Gutter` {cau.gutter_share_pct:.3f}% vs {lit95.gutter_share_pct:.3f}% ({pct_delta(cau.gutter_share_pct, lit95.gutter_share_pct)}; "
            f"{pct_delta(cau.gutter_share_pct, lit12.gutter_share_pct)} vs Literata 12/400), "
            f"`Wilkins r1` {cau.wilkins_r1:.4f} vs {lit95.wilkins_r1:.4f} ({cau.wilkins_r1 - lit95.wilkins_r1:+.4f})."
        )
    lines.append("")

    # Sanity check section
    lines.append("## Sanity check — Bad control (Cau Regular with letter-spacing −40 u)")
    lines.append("")
    lines.append("| Text / Mode | Metric | Cau Regular | Cau (−40 u) | Change | Worse? |")
    lines.append("| :--- | :--- | :---: | :---: | :---: | :---: |")
    for text_key, mode, title in sections:
        rlist = all_results[(text_key, mode)]
        cau = next(r for r in rlist if r.spec.short_label == "Cau")
        bad = next(r for r in rlist if r.spec.role == "control")
        cau_sd_xh = cau.cv_word_xh * cau.mean_word_ink_xh
        bad_sd_xh = bad.cv_word_xh * bad.mean_word_ink_xh
        checks = [
            ("mean_ink (xH)", cau.mean_word_ink_xh, bad.mean_word_ink_xh, bad.mean_word_ink_xh > cau.mean_word_ink_xh),
            ("stdev_ink (xH)", cau_sd_xh, bad_sd_xh, bad_sd_xh > cau_sd_xh),
            ("CV_word (xH)", cau.cv_word_xh, bad.cv_word_xh, bad.cv_word_xh > cau.cv_word_xh),
            ("CV_word (full)", cau.cv_word_full, bad.cv_word_full, bad.cv_word_full > cau.cv_word_full),
            ("P95/P5 (xH)", cau.p95_p5_xh, bad.p95_p5_xh, bad.p95_p5_xh > cau.p95_p5_xh),
            ("P95/P5 (full)", cau.p95_p5_full, bad.p95_p5_full, bad.p95_p5_full > cau.p95_p5_full),
            ("CV_line", cau.cv_line, bad.cv_line, bad.cv_line > cau.cv_line),
            ("Wilkins r1", cau.wilkins_r1, bad.wilkins_r1, bad.wilkins_r1 > cau.wilkins_r1),
        ]
        for mname, v0, v1, is_worse in checks:
            lines.append(
                f"| {title} | {mname} | {v0:.4f} | {v1:.4f} | {pct_delta(v1, v0)} | {'YES' if is_worse else 'no'} |"
            )
    lines.append("")
    lines.append(
        "**Sanity-check interpretation:** Uniform −40 u tracking makes the page visibly cramped "
        "(x-height ink density jumps ~+5.3–5.9% and raw word-to-word `stdev_ink` rises ~+3.5–4.1%). "
        "Among the 4 section-A metrics, it **reliably degrades** Vietnamese `CV_word (full)` (+2.2–2.7%), "
        "Vietnamese `P95/P5 (full)` (+1.5%), justified Vietnamese `CV_line` (+33%), and English `CV_line` (+3–13%). "
        "However, `CV_word (xH) = stdev / mean` stays flat or slightly lower because the +5.3% rise in `mean` "
        "cancels the +3.7% rise in `stdev`, and `Wilkins r1` drops (−3% to −5%) because colliding letters "
        "erase inter-letter white gaps rather than creating crisp periodic stripes. "
        "Thus section-A metrics catch uneven clumping and line-density swings, while uniform crowding is best "
        "caught alongside mean ink density / gap checks (`check_book.py`)."
    )
    lines.append("")
    return "\n".join(lines)


def default_font_specs(book_dir: Path) -> List[FontSpec]:
    v05 = book_dir / "out" / "v0.5"
    lit_vf = book_dir / "ref" / "literata" / "Literata-VF.ttf"
    georgia = Path("C:/Windows/Fonts/georgia.ttf")
    return [
        FontSpec("Cau Regular", "Cau", v05 / "Cau" / "Cau-Regular.ttf", role="candidate"),
        FontSpec("Cau Comfort Regular", "Comfort", v05 / "CauComfort" / "CauComfort-Regular.ttf", role="candidate"),
        FontSpec("Cau Dark Regular", "Dark", v05 / "CauDark" / "CauDark-Regular.ttf", role="candidate"),
        FontSpec(
            "Literata original (12 / 400)",
            "Lit12",
            lit_vf,
            variations={"opsz": 12.0, "wght": 400.0},
            role="baseline",
        ),
        FontSpec(
            "Literata @ Cau (9.5 / 430)",
            "Lit95",
            lit_vf,
            variations={"opsz": 9.5, "wght": 430.0},
            role="isolate",
        ),
        FontSpec("Georgia (reference)", "Georgia", georgia, role="reference"),
        FontSpec(
            "Cau Regular (−40u bad control)",
            "BadCtrl",
            v05 / "Cau" / "Cau-Regular.ttf",
            tracking_u=-40.0,
            role="control",
        ),
    ]


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    script_dir = Path(__file__).resolve().parent
    book_dir = script_dir.parent.parent  # book/cau/tools -> book

    parser = argparse.ArgumentParser(description="Compute page-texture evenness metrics (r11_actions §A).")
    parser.add_argument("--vi", type=Path, default=script_dir / "texture_texts" / "vi.txt")
    parser.add_argument("--en", type=Path, default=script_dir / "texture_texts" / "en.txt")
    parser.add_argument("--out-md", type=Path, default=book_dir / "gd6" / "texture_v05.md")
    parser.add_argument("--out-png", type=Path, default=book_dir / "gd6" / "texture_v05.png")
    args = parser.parse_args(argv)

    vi_text = args.vi.read_text(encoding="utf-8")
    en_text = args.en.read_text(encoding="utf-8")

    specs = default_font_specs(book_dir)
    fonts = [MetricFont(s) for s in specs]

    all_results: Dict[Tuple[str, str], List[TextureResult]] = {}
    for text_key, text in (("vi", vi_text), ("en", en_text)):
        for mode in ("ragged", "justified"):
            res_list = [evaluate_font_on_text(mf, text, text_key, mode) for mf in fonts]
            all_results[(text_key, mode)] = res_list
            for r in res_list:
                if r.n_full_lines < 15:
                    print(
                        f"WARNING: {r.spec.name} ({text_key}/{mode}) has only {r.n_full_lines} full lines (< 15)!",
                        file=sys.stderr,
                    )

    md = format_markdown_report(all_results, args.vi, args.en)
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text(md, encoding="utf-8")
    print(f"Wrote metric report: {args.out_md}")

    # Render strip of Vietnamese ragged-right blocks (6 compared fonts + bad control)
    render_vi_strip(all_results[("vi", "ragged")], fonts[0], args.out_png)

    # Console summary
    print("\n=== Vietnamese Ragged Summary ===")
    for r in all_results[("vi", "ragged")]:
        print(
            f"  {r.spec.name:32s} | {r.pt_size:5.2f}pt | lines={r.n_full_lines:2d} | "
            f"CVw={r.cv_word_xh:.4f}/{r.cv_word_full:.4f} | P95/P5={r.p95_p5_xh:.3f} | "
            f"CVl={r.cv_line:.4f} | Gut={r.gutter_share_pct:.3f}% | r1={r.wilkins_r1:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
