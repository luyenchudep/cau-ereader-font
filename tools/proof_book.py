#!/usr/bin/env python3
"""
Render e-ink comparison proofs (300 ppi 16-greyscale & 500 ppi OLED dark mode),
diacritic & spacing-pair closeups, and 72 px Vietnamese 134-letter proof sheets
for TrueType (.ttf) and OpenType (.otf) fonts.

Rasterizer:
  - Primary: FreeType (freetype-py) analytic grayscale rendering on uharfbuzz-shaped
    glyph IDs (direction-independent, matches real Kindle/Kobo/KOReader e-ink rendering).
  - Fallback (when freetype-py is unavailable): skia-pathops simplify(fix_winding=True)
    + supersampled Pillow polygon fill (resolves TrueType CW / CFF CCW winding & VF overlaps).

Usage:
  python tools/proof_book.py
  python tools/proof_book.py --fonts-dir build/ttf --out-dir build/proof
  python tools/proof_book.py --fonts-dir fonts/ttf --out-dir proof/tmp
  python tools/proof_book.py --sheet fonts/ttf/Cau/Cau-Regular.ttf proof/tmp/Cau-Regular.png
"""

from __future__ import annotations

import argparse
import io
import math
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import uharfbuzz as hb
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from PIL import Image, ImageDraw

try:
    import freetype  # type: ignore

    HAS_FREETYPE = True
except ImportError:
    freetype = None
    HAS_FREETYPE = False

try:
    import pathops  # type: ignore

    HAS_PATHOPS = True
except ImportError:
    pathops = None
    HAS_PATHOPS = False


PROOF_LINES_72PX: List[str] = [
    "Người Việt Nam đẹp lắm.",
    "ƯỚC MƠ, ĐẶNG THỊ Ỷ, Quyển sử ký ngữ âm.",
    "Giá 250.000₫ — Ăn ở hiền lành, Ước mơ bình yên.",
]

TABLE_ROWS_134: List[Tuple[str, str]] = [
    ("A/a:", "À à  Á á  Ả ả  Ã ã  Ạ ạ"),
    ("Ă/ă:", "Ă ă  Ằ ằ  Ắ ắ  Ẳ ẳ  Ẵ ẵ  Ặ ặ"),
    ("Â/â:", "Â â  Ầ ầ  Ấ ấ  Ẩ ẩ  Ẫ ẫ  Ậ ậ"),
    ("E/e:", "È è  É é  Ẻ ẻ  Ẽ ẽ  Ẹ ẹ"),
    ("Ê/ê:", "Ê ê  Ề ề  Ế ế  Ể ể  Ễ ễ  Ệ ệ"),
    ("I/i:", "Ì ì  Í í  Ỉ ỉ  Ĩ ĩ  Ị ị"),
    ("O/o:", "Ò ò  Ó ó  Ỏ ỏ  Õ õ  Ọ ọ"),
    ("Ô/ô:", "Ô ô  Ồ ồ  Ố ố  Ổ ổ  Ỗ ỗ  Ộ ộ"),
    ("Ơ/ơ:", "Ơ ơ  Ờ ờ  Ớ ớ  Ở ở  Ỡ ỡ  Ợ ợ"),
    ("U/u:", "Ù ù  Ú ú  Ủ ủ  Ũ ũ  Ụ ụ"),
    ("Ư/ư:", "Ư ư  Ừ ừ  Ứ ứ  Ử ử  Ữ ữ  Ự ự"),
    ("Y/y:", "Ỳ ỳ  Ý ý  Ỷ ỷ  Ỹ ỹ  Ỵ ỵ"),
    ("Đ/₫:", "Đ đ  ₫"),
]

VN_COMPARE_RUNS: List[Tuple[str, str]] = [
    ("R", "Những người yêu sách thường mong tìm "),
    ("B", "được một quyển truyện"),
    ("R", " in chữ đều và êm mắt để đọc hàng giờ mà không mỏi. "),
    ("I", "Trong trang ký sự chép chuyện miền Thượng du,"),
    ("R", " tác giả ghi lại bốn mục cổ "),
    ("B", "Ấ Ẫ Ặ Ể"),
    ("R", " cùng lời dặn giữ gìn tiếng nước mình sao cho từng vần ươ, từng thanh dấu hỏi ngã đều sáng rõ dưới ánh đèn vàng."),
]

EN_COMPARE_RUNS: List[Tuple[str, str]] = [
    ("R", "Long-form reading depends less on dramatic letterforms than on a calm, even page texture. When a "),
    ("I", "well-proportioned serif"),
    ("R", " balances sturdy stems with open counters, the eye glides across words like "),
    ("B", "return, clarity, vivid, and 1842"),
    ("R", " without stumbling over cramped spacing. Every line should breathe naturally—inviting the reader to forget the screen and stay inside the story."),
]

MARKS_CLOSEUP_TEXT = (
    "Ấ Ầ Ẩ Ẫ Ậ Ắ Ằ Ẳ Ẵ Ặ Ế Ề Ể Ễ Ố Ồ Ổ Ỗ "
    "ấ ầ ẩ ẫ ắ ằ ẳ ẵ ế ề ể ễ ố ồ ổ ỗ"
)

PAIRS_CLOSEUP_TEXT = "ươ ưc ơc ưa ơi người được nước thương rn rm cl vv Il1 O0"
ITALIC_COMPARE_TEXT = "người được nước thương — Thượng du, quyển truyện, Ấ Ẩ Ẫ Ắ Ẳ ẫ ẳ — rn rm cl vv; oe nc ao"
GRAD_RAMP_TEXT = "người được nước thương — Thượng du, quyển truyện, Ấ Ẩ Ẫ ẳ"
DISAMBIG_LINE = "Il1| O0o rn m cl d vv w"

STRESS_LINES: List[List[Tuple[str, str]]] = [
    [("R", "gặp người quý giá, gọi thuyền")],
    [("R", "ẤN TƯỢNG ẨN SỐ ẮT HẲN ỔN ĐỊNH")],
    [("B", "gặp người quý giá, gọi thuyền")],
    [("B", "ẤN TƯỢNG ẨN SỐ ẮT HẲN ỔN ĐỊNH")],
]


def load_font_bytes(font_path: Path, variations: Optional[Dict[str, float]] = None) -> bytes:
    if not variations:
        return font_path.read_bytes()
    tt = TTFont(str(font_path))
    if "fvar" in tt:
        axes = {a.axisTag for a in tt["fvar"].axes}
        coords = {k: v for k, v in variations.items() if k in axes}
        if coords:
            instantiateVariableFont(tt, coords, inplace=True)
    buf = io.BytesIO()
    tt.save(buf)
    return buf.getvalue()


class FlattenContoursPen(BasePen):
    def __init__(self, glyph_set, steps: int = 16):
        super().__init__(glyph_set)
        self.steps = steps
        self.contours: List[List[Tuple[float, float]]] = []
        self._cur: List[Tuple[float, float]] = []

    def _moveTo(self, p0):
        if self._cur:
            self.contours.append(self._cur)
        self._cur = [(float(p0[0]), float(p0[1]))]

    def _lineTo(self, p1):
        self._cur.append((float(p1[0]), float(p1[1])))

    def _curveToOne(self, p1, p2, p3):
        x0, y0 = self._cur[-1]
        x1, y1 = float(p1[0]), float(p1[1])
        x2, y2 = float(p2[0]), float(p2[1])
        x3, y3 = float(p3[0]), float(p3[1])
        n = self.steps
        for i in range(1, n + 1):
            t = i / n
            mt = 1.0 - t
            x = mt**3 * x0 + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x3
            y = mt**3 * y0 + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y3
            self._cur.append((x, y))

    def _qCurveToOne(self, p1, p2):
        x0, y0 = self._cur[-1]
        x1, y1 = float(p1[0]), float(p1[1])
        x2, y2 = float(p2[0]), float(p2[1])
        n = self.steps
        for i in range(1, n + 1):
            t = i / n
            mt = 1.0 - t
            x = mt * mt * x0 + 2 * mt * t * x1 + t * t * x2
            y = mt * mt * y0 + 2 * mt * t * y1 + t * t * y2
            self._cur.append((x, y))

    def _closePath(self):
        if self._cur:
            self.contours.append(self._cur)
            self._cur = []

    def _endPath(self):
        self._closePath()


def signed_area(pts: Sequence[Tuple[float, float]]) -> float:
    if len(pts) < 3:
        return 0.0
    a = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return 0.5 * a


class FontRenderer:
    """Direction-independent font shaper + rasterizer supporting TrueType (.ttf) and CFF (.otf)."""

    def __init__(
        self,
        font_path: Path,
        variations: Optional[Dict[str, float]] = None,
        prefer_freetype: bool = True,
    ):
        self.font_path = font_path
        self.variations = variations
        self.font_bytes = load_font_bytes(font_path, variations)
        self.tt = TTFont(io.BytesIO(self.font_bytes))
        self.glyph_order = self.tt.getGlyphOrder()
        self.glyph_set = self.tt.getGlyphSet()
        self.is_truetype = "glyf" in self.tt

        self.upm = int(self.tt["head"].unitsPerEm)
        self.hhea_ascent = int(self.tt["hhea"].ascent)
        self.hhea_descent = int(self.tt["hhea"].descent)
        self.hhea_line_gap = int(self.tt["hhea"].lineGap)
        self.win_ascent = int(self.tt["OS/2"].usWinAscent)
        self.win_descent = int(self.tt["OS/2"].usWinDescent)
        self.cap_h = int(getattr(self.tt["OS/2"], "sCapHeight", 700))
        self.x_h = int(getattr(self.tt["OS/2"], "sxHeight", 500))

        blob = hb.Blob(self.font_bytes)
        face = hb.Face(blob)
        self.hb_font = hb.Font(face)
        self.hb_font.scale = (self.upm, self.upm)

        self.use_freetype = bool(prefer_freetype and HAS_FREETYPE)
        self.ft_face = freetype.Face(io.BytesIO(self.font_bytes)) if self.use_freetype else None
        self._ft_px_size: Optional[float] = None
        self._contour_cache: Dict[int, List[Tuple[float, List[Tuple[float, float]]]]] = {}

    @property
    def hhea_line_height_em(self) -> float:
        return (self.hhea_ascent - self.hhea_descent + self.hhea_line_gap) / self.upm

    def shape(self, text: str, features: Optional[Dict[str, bool]] = None):
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.hb_font, buf, features or {})
        return list(zip(buf.glyph_infos, buf.glyph_positions))

    def measure_width(self, text: str, px_size: float, features: Optional[Dict[str, bool]] = None) -> float:
        scale = px_size / self.upm
        shaped = self.shape(text, features)
        return sum(pos.x_advance for _, pos in shaped) * scale

    def _set_ft_size(self, px_size: float) -> None:
        if self._ft_px_size != px_size:
            self.ft_face.set_char_size(0, int(round(px_size * 64.0)), 72, 72)
            self._ft_px_size = px_size

    def _get_fallback_contours(self, gid: int) -> List[Tuple[float, List[Tuple[float, float]]]]:
        if gid in self._contour_cache:
            return self._contour_cache[gid]
        gname = self.glyph_order[gid]
        pen = FlattenContoursPen(self.glyph_set, steps=18)

        if HAS_PATHOPS:
            p = pathops.Path()
            self.glyph_set[gname].draw(p.getPen())
            simplified = pathops.simplify(p, clockwise=False, fix_winding=True)
            simplified.draw(pen)
            outer_is_positive = True
        else:
            self.glyph_set[gname].draw(pen)
            outer_is_positive = not self.is_truetype

        items = []
        for c in pen.contours:
            if len(c) >= 3:
                area = signed_area(c)
                if not outer_is_positive:
                    area = -area
                items.append((area, c))
        items.sort(key=lambda x: abs(x[0]), reverse=True)
        self._contour_cache[gid] = items
        return items

    def draw_text(
        self,
        img: Image.Image,
        text: str,
        x_px: float,
        baseline_y_px: float,
        px_size: float,
        color: Tuple[int, int, int] = (0, 0, 0),
        features: Optional[Dict[str, bool]] = None,
    ) -> float:
        shaped = self.shape(text, features)
        scale = px_size / self.upm
        total_adv_px = sum(pos.x_advance for _, pos in shaped) * scale

        if self.use_freetype:
            self._draw_text_freetype(img, shaped, x_px, baseline_y_px, px_size, color)
        else:
            self._draw_text_fallback(img, shaped, x_px, baseline_y_px, px_size, color)
        return total_adv_px

    def _draw_text_freetype(
        self,
        img: Image.Image,
        shaped,
        x_px: float,
        baseline_y_px: float,
        px_size: float,
        color: Tuple[int, int, int],
    ) -> None:
        self._set_ft_size(px_size)
        scale = px_size / self.upm
        flags = freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_AUTOHINT
        identity = freetype.FT_Matrix(0x10000, 0, 0, 0x10000)
        img_w, img_h = img.size

        pen_x = x_px
        pen_y = baseline_y_px

        for info, pos in shaped:
            gx = pen_x + pos.x_offset * scale
            gy = pen_y - pos.y_offset * scale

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

                if dst_x < img_w and dst_y < img_h and dst_x + bw > 0 and dst_y + bh > 0:
                    raw = bytes(bm.buffer)
                    if pitch == bw:
                        glyph_mask = Image.frombytes("L", (bw, bh), raw)
                    else:
                        rows = b"".join(raw[r * pitch : r * pitch + bw] for r in range(bh))
                        glyph_mask = Image.frombytes("L", (bw, bh), rows)

                    ink = Image.new("RGB", (bw, bh), color)
                    img.paste(ink, (dst_x, dst_y), glyph_mask)

            pen_x += pos.x_advance * scale
            pen_y -= pos.y_advance * scale

        self.ft_face.set_transform(identity, freetype.FT_Vector(0, 0))

    def _draw_text_fallback(
        self,
        img: Image.Image,
        shaped,
        x_px: float,
        baseline_y_px: float,
        px_size: float,
        color: Tuple[int, int, int],
        ss: int = 4,
    ) -> None:
        scale_1x = px_size / self.upm
        total_adv = sum(pos.x_advance for _, pos in shaped) * scale_1x

        pad = max(12, int(math.ceil(px_size * 0.6)))
        x0 = max(0, int(math.floor(x_px)) - pad)
        x1 = min(img.width, int(math.ceil(x_px + total_adv)) + pad * 2)
        y0 = max(0, int(math.floor(baseline_y_px - self.win_ascent * 1.3 * scale_1x)) - 4)
        y1 = min(img.height, int(math.ceil(baseline_y_px + self.win_descent * 1.4 * scale_1x)) + 4)
        if x1 <= x0 or y1 <= y0:
            return

        w = x1 - x0
        h = y1 - y0
        mask_hi = Image.new("L", (w * ss, h * ss), 0)
        mdraw = ImageDraw.Draw(mask_hi)

        scale_hi = scale_1x * ss
        pen_x = (x_px - x0) * ss
        pen_y = (baseline_y_px - y0) * ss

        for info, pos in shaped:
            gx = pen_x + pos.x_offset * scale_hi
            gy = pen_y - pos.y_offset * scale_hi
            for area, pts in self._get_fallback_contours(info.codepoint):
                poly = [(gx + px * scale_hi, gy - py * scale_hi) for px, py in pts]
                mdraw.polygon(poly, fill=255 if area > 0 else 0)
            pen_x += pos.x_advance * scale_hi
            pen_y -= pos.y_advance * scale_hi

        mask = mask_hi.resize((w, h), Image.Resampling.LANCZOS)
        ink = Image.new("RGB", (w, h), color)
        img.paste(ink, (x0, y0), mask)


def quantize_16_grey(img: Image.Image) -> Image.Image:
    gray = img.convert("L")
    lut = [round(v / 255.0 * 15.0) * 17 for v in range(256)]
    return gray.point(lut)


def wrap_styled_runs(
    runs: Sequence[Tuple[str, str]],
    renderers: Dict[str, FontRenderer],
    px_size: float,
    max_width_px: float,
) -> List[List[Tuple[str, str]]]:
    tokens: List[Tuple[str, str, bool]] = []
    for style, text in runs:
        i = 0
        n = len(text)
        while i < n:
            if text[i].isspace():
                j = i
                while j < n and text[j].isspace():
                    j += 1
                tokens.append((style, " ", True))
                i = j
            else:
                j = i
                while j < n and not text[j].isspace():
                    j += 1
                tokens.append((style, text[i:j], False))
                i = j

    def merge_segments(tok_list: Sequence[Tuple[str, str, bool]]) -> List[Tuple[str, str]]:
        trimmed = list(tok_list)
        while trimmed and trimmed[0][2]:
            trimmed.pop(0)
        while trimmed and trimmed[-1][2]:
            trimmed.pop()
        merged: List[Tuple[str, str]] = []
        for st, txt, _ in trimmed:
            if merged and merged[-1][0] == st:
                merged[-1] = (st, merged[-1][1] + txt)
            else:
                merged.append((st, txt))
        return merged

    def line_width(tok_list: Sequence[Tuple[str, str, bool]]) -> float:
        segs = merge_segments(tok_list)
        return sum(renderers[st].measure_width(txt, px_size) for st, txt in segs)

    lines: List[List[Tuple[str, str]]] = []
    cur: List[Tuple[str, str, bool]] = []

    for tok in tokens:
        if not cur and tok[2]:
            continue
        candidate = cur + [tok]
        if cur and (not tok[2]) and line_width(candidate) > max_width_px:
            lines.append(merge_segments(cur))
            cur = [tok]
        else:
            cur = candidate

    if cur:
        segs = merge_segments(cur)
        if segs:
            lines.append(segs)
    return lines


def render_comparison(
    columns: Sequence[Dict[str, object]],
    out_path: Path,
    ppi: int,
    pt_size: float = 10.0,
    extra_vn_lines: Optional[Sequence[List[Tuple[str, str]]]] = None,
    extra_en_lines: Optional[Sequence[List[Tuple[str, str]]]] = None,
    check_line_9pt: Optional[str] = None,
    dark_mode: bool = False,
    quantize_grey: bool = True,
    fg_color: Optional[Tuple[int, int, int]] = None,
    bg_color: Optional[Tuple[int, int, int]] = None,
) -> None:
    px_size = pt_size * ppi / 72.0
    col_w = int(round(3.55 * ppi))
    gutter = max(24, int(round(0.24 * ppi)))
    margin = max(24, int(round(0.25 * ppi)))
    box_pad_x = max(10, int(round(0.08 * ppi)))
    text_w = col_w - 2 * box_pad_x

    bg_col = bg_color if bg_color is not None else ((0x1E, 0x1E, 0x1E) if dark_mode else (255, 255, 255))
    fg_col = fg_color if fg_color is not None else ((0xE0, 0xDC, 0xD2) if dark_mode else (0, 0, 0))
    sub_col = (168, 164, 156) if dark_mode else (68, 68, 68)
    sec_col = (196, 192, 184) if dark_mode else (51, 51, 51)
    rule_col = (80, 78, 74) if dark_mode else (170, 170, 170)
    box_col = (68, 66, 62) if dark_mode else (204, 204, 204)
    sep_col = (44, 43, 41) if dark_mode else (238, 238, 238)

    col_data = []
    for col in columns:
        r_reg = FontRenderer(Path(col["regular"]), variations=col.get("reg_var"))
        r_ita = FontRenderer(Path(col["italic"]), variations=col.get("ita_var"))
        r_bld = FontRenderer(Path(col["bold"]), variations=col.get("bld_var"))
        if col.get("override_hhea"):
            ov_asc, ov_desc = col["override_hhea"]
            for rr in (r_reg, r_ita, r_bld):
                rr.hhea_ascent = int(ov_asc)
                rr.hhea_descent = int(ov_desc)
                rr.hhea_line_gap = 0
        renderers = {"R": r_reg, "I": r_ita, "B": r_bld}

        vn_lines = wrap_styled_runs(VN_COMPARE_RUNS, renderers, px_size, text_w)
        if extra_vn_lines:
            vn_lines.extend(extra_vn_lines)
        en_lines = wrap_styled_runs(EN_COMPARE_RUNS, renderers, px_size, text_w)
        if extra_en_lines:
            en_lines.extend(extra_en_lines)

        lh_px = r_reg.hhea_line_height_em * px_size
        asc_px = (r_reg.hhea_ascent / r_reg.upm) * px_size
        desc_px = (-r_reg.hhea_descent / r_reg.upm) * px_size

        col_data.append(
            {
                "title": str(col["title"]),
                "subtitle": str(col["subtitle"]),
                "renderers": renderers,
                "reg": r_reg,
                "vn_lines": vn_lines,
                "en_lines": en_lines,
                "lh_px": lh_px,
                "asc_px": asc_px,
                "desc_px": desc_px,
                "vn_box_h": len(vn_lines) * lh_px,
                "en_box_h": len(en_lines) * lh_px,
            }
        )

    ui_font = col_data[0]["reg"]
    title_px = max(16.0, px_size * 0.92)
    sub_px = max(13.0, px_size * 0.72)
    sec_px = max(13.0, px_size * 0.74)

    header_h = int(math.ceil(title_px * 1.4 + sub_px * 1.5 + 14))
    col_label_h = int(math.ceil(title_px * 1.25 + sub_px * 1.35 + 10))
    sec_label_h = int(math.ceil(sec_px * 1.6))

    max_vn_h = max(c["vn_box_h"] for c in col_data)
    max_en_h = max(c["en_box_h"] for c in col_data)
    section_gap = max(24, int(round(0.24 * ppi)))
    check9_px = 9.0 * ppi / 72.0
    check9_h = int(math.ceil(sec_label_h + check9_px * 3.6 + section_gap)) if check_line_9pt else 0

    total_w = margin * 2 + len(col_data) * col_w + (len(col_data) - 1) * gutter
    total_h = int(
        math.ceil(
            margin
            + header_h
            + col_label_h
            + sec_label_h
            + max_vn_h
            + section_gap
            + sec_label_h
            + max_en_h
            + check9_h
            + margin
            + px_size * 0.5
        )
    )

    canvas = Image.new("RGB", (total_w, total_h), bg_col)
    draw = ImageDraw.Draw(canvas)

    backend_tag = "FreeType" if ui_font.use_freetype else "Pathops"
    fg_hex = f"#{fg_col[0]:02X}{fg_col[1]:02X}{fg_col[2]:02X}"
    bg_hex = f"#{bg_col[0]:02X}{bg_col[1]:02X}{bg_col[2]:02X}"
    mode_tag = f"Dark Mode ({fg_hex} on {bg_hex})" if dark_mode else ("16 grey levels" if quantize_grey else "RGB")
    banner = f"{'OLED Dark Mode' if dark_mode else 'E-Ink'} Comparison — {pt_size:g} pt @ {ppi} ppi ({px_size:.1f} px/em, {mode_tag}, {backend_tag})"
    banner_sub = "Each column uses its own hhea line height (1.0x slider). Subtle border marks exact hhea text box (no artificial clipping)."
    max_banner_w = float(total_w - 2 * margin)
    b_w = ui_font.measure_width(banner, title_px)
    banner_title_px = title_px * min(1.0, max_banner_w / b_w) if b_w > 0 else title_px
    bs_w = ui_font.measure_width(banner_sub, sub_px)
    banner_sub_px = sub_px * min(1.0, max_banner_w / bs_w) if bs_w > 0 else sub_px
    by = margin + banner_title_px
    ui_font.draw_text(canvas, banner, margin, by, banner_title_px, color=fg_col)
    ui_font.draw_text(canvas, banner_sub, margin, by + banner_sub_px * 1.45, banner_sub_px, color=sub_col)
    rule_y = margin + header_h - 6
    draw.line([(margin, rule_y), (total_w - margin, rule_y)], fill=rule_col, width=1)

    col_label_y = margin + header_h
    vn_sec_y = col_label_y + col_label_h
    vn_box_top = vn_sec_y + sec_label_h
    en_sec_y = int(math.ceil(vn_box_top + max_vn_h + section_gap))
    en_box_top = en_sec_y + sec_label_h

    ui_font.draw_text(canvas, f"Vietnamese ({pt_size:g} pt, Regular / Italic / Bold + descender/tall-caps stress lines)", margin, vn_sec_y + sec_px, sec_px, color=sec_col)
    ui_font.draw_text(canvas, f"English ({pt_size:g} pt, Regular / Italic / Bold)", margin, en_sec_y + sec_px, sec_px, color=sec_col)

    for idx, c in enumerate(col_data):
        cx = margin + idx * (col_w + gutter)
        r_reg: FontRenderer = c["reg"]
        renderers: Dict[str, FontRenderer] = c["renderers"]

        ui_font.draw_text(canvas, c["title"], cx, col_label_y + title_px, title_px, color=fg_col)
        metrics_lbl = (
            f"{c['subtitle']} | hhea {r_reg.hhea_ascent}/{r_reg.hhea_descent} "
            f"({r_reg.hhea_line_height_em:.3f}em = {c['lh_px']:.1f}px)"
        )
        ui_font.draw_text(canvas, metrics_lbl, cx, col_label_y + title_px + sub_px * 1.3, sub_px * 0.92, color=sub_col)

        for box_top, lines, box_h in (
            (vn_box_top, c["vn_lines"], c["vn_box_h"]),
            (en_box_top, c["en_lines"], c["en_box_h"]),
        ):
            y0 = int(round(box_top))
            y1 = int(round(box_top + box_h))
            draw.rectangle([(cx, y0), (cx + col_w, y1)], outline=box_col, width=1)

            for line_i, segs in enumerate(lines):
                baseline_y = box_top + line_i * c["lh_px"] + c["asc_px"]
                if line_i > 0:
                    sep_y = int(round(box_top + line_i * c["lh_px"]))
                    draw.line([(cx + 1, sep_y), (cx + col_w - 1, sep_y)], fill=sep_col, width=1)
                pen_x = float(cx + box_pad_x)
                for st_key, seg_txt in segs:
                    adv = renderers[st_key].draw_text(canvas, seg_txt, pen_x, baseline_y, px_size, color=fg_col)
                    pen_x += adv

    if check_line_9pt:
        c9_sec_y = int(math.ceil(en_box_top + max_en_h + section_gap))
        c9_box_top = c9_sec_y + sec_label_h
        ui_font.draw_text(
            canvas,
            f"Disambiguation Check — 9 pt @ {ppi} ppi ({check9_px:.1f} px/em, Regular / Italic / Bold)",
            margin,
            c9_sec_y + sec_px,
            sec_px,
            color=sec_col,
        )
        for idx, c in enumerate(col_data):
            cx = margin + idx * (col_w + gutter)
            r_reg: FontRenderer = c["reg"]
            renderers: Dict[str, FontRenderer] = c["renderers"]
            lh9 = r_reg.hhea_line_height_em * check9_px
            asc9 = (r_reg.hhea_ascent / r_reg.upm) * check9_px
            box9_h = lh9 * 3
            draw.rectangle([(cx, int(round(c9_box_top))), (cx + col_w, int(round(c9_box_top + box9_h)))], outline=box_col, width=1)
            for li, st_key in enumerate(("R", "I", "B")):
                by9 = c9_box_top + li * lh9 + asc9
                renderers[st_key].draw_text(canvas, check_line_9pt, float(cx + box_pad_x), by9, check9_px, color=fg_col)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if quantize_grey and not dark_mode:
        out_img = quantize_16_grey(canvas)
        out_img.save(str(out_path))
        pixels = out_img.get_flattened_data() if hasattr(out_img, "get_flattened_data") else out_img.getdata()
        n_levels = len(set(pixels))
        print(f"Saved comparison proof: {out_path} ({total_w}x{total_h}px, {ppi}ppi, {n_levels} grey levels)")
    else:
        canvas.save(str(out_path))
        print(f"Saved comparison proof: {out_path} ({total_w}x{total_h}px, {ppi}ppi, dark_mode={dark_mode})")


def render_sheet(font_path: Path, out_path: Path, px_size: int = 72) -> None:
    """Render 72 px proof sheet with 134-letter Vietnamese table, proof lines, and NFD check."""
    r = FontRenderer(font_path)

    margin = 48
    header_px = 26
    line_step = int(px_size * 1.56)
    table_step = int(px_size * 1.50)
    label_col_w = 180.0

    max_w = 1550.0
    for line in PROOF_LINES_72PX:
        max_w = max(max_w, r.measure_width(line, px_size))
    for _, row_text in TABLE_ROWS_134:
        max_w = max(max_w, label_col_w + r.measure_width(row_text, px_size))

    nfd_sample = "a\u0300 a\u0301 a\u0309 a\u0303 a\u0323   A\u0302\u0301 A\u0302\u0303 A\u0306\u0323 E\u0302\u0309   u\u031b\u0301 o\u031b\u0300   ng\u01b0\u01a1\u0300i \u0111\u01b0\u01a1\u0323c"
    sub_px = int(px_size * 0.78)
    max_w = max(max_w, label_col_w + r.measure_width(nfd_sample, sub_px))

    width = int(math.ceil(max_w + margin * 2 + 40))

    y = margin
    y += 58
    y += len(PROOF_LINES_72PX) * line_step + 32
    y += 46
    y += len(TABLE_ROWS_134) * table_step + 32
    y += 46
    y += int(px_size * 1.35) + margin
    height = int(y)

    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    def draw_guides(x0: float, baseline_y: float, text_w: float, sz: float) -> None:
        gx0 = int(x0)
        gx1 = int(x0 + max(text_w, 400))
        by = int(round(baseline_y))
        scale = sz / r.upm
        draw.line([(gx0, by), (gx1, by)], fill=(215, 225, 240), width=1)
        cy = int(round(baseline_y - r.cap_h * scale))
        draw.line([(gx0, cy), (gx1, cy)], fill=(236, 239, 243), width=1)
        hy = int(round(baseline_y - r.hhea_ascent * scale))
        draw.line([(gx0, hy), (gx1, hy)], fill=(208, 236, 218), width=1)
        wy = int(round(baseline_y - r.win_ascent * scale))
        draw.line([(gx0, wy), (gx1, wy)], fill=(244, 210, 210), width=1)

    ps_name = r.tt["name"].getDebugName(6) or font_path.stem
    fam_name = r.tt["name"].getDebugName(1) or ""
    header_txt = (
        f"{font_path.name}  |  Family: {fam_name}  |  PS: {ps_name}  |  "
        f"Glyphs: {r.tt['maxp'].numGlyphs}  |  hhea: {r.hhea_ascent}/{r.hhea_descent}  |  "
        f"win: {r.win_ascent}/-{r.win_descent}"
    )
    cy = margin + 30
    r.draw_text(canvas, header_txt, margin, cy, header_px, color=(80, 85, 95))
    draw.line([(margin, cy + 16), (width - margin, cy + 16)], fill=(210, 215, 222), width=1)

    cy += int(px_size * 1.38)
    for line in PROOF_LINES_72PX:
        w = r.measure_width(line, px_size)
        draw_guides(margin, cy, w, px_size)
        r.draw_text(canvas, line, margin, cy, px_size, color=(15, 15, 15))
        cy += line_step

    cy += 10
    r.draw_text(
        canvas,
        "134 Vietnamese Letters + Dong Sign (72px — green: hhea.ascent, red: usWinAscent)",
        margin,
        cy,
        24,
        color=(80, 85, 95),
    )
    draw.line([(margin, cy + 14), (width - margin, cy + 14)], fill=(210, 215, 222), width=1)
    cy += int(px_size * 1.38)

    for label, row_text in TABLE_ROWS_134:
        r.draw_text(canvas, label, margin, cy, 36, color=(110, 115, 125))
        w = r.measure_width(row_text, px_size)
        draw_guides(margin + label_col_w, cy, w, px_size)
        r.draw_text(canvas, row_text, margin + label_col_w, cy, px_size, color=(15, 15, 15))
        cy += table_step

    cy += 10
    r.draw_text(canvas, "NFD Decomposed Vietnamese Shaping Check (uharfbuzz)", margin, cy, 24, color=(80, 85, 95))
    draw.line([(margin, cy + 14), (width - margin, cy + 14)], fill=(210, 215, 222), width=1)
    cy += int(px_size * 1.25)

    r.draw_text(canvas, "NFD:", margin, cy, 34, color=(110, 115, 125))
    w = r.measure_width(nfd_sample, sub_px)
    draw_guides(margin + label_col_w, cy, w, sub_px)
    r.draw_text(canvas, nfd_sample, margin + label_col_w, cy, sub_px, color=(15, 15, 15))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path))
    print(f"Saved 72px sheet: {out_path} ({width}x{height}px, backend={'FreeType' if r.use_freetype else 'Pathops'})")


def render_marks_closeup(
    fonts_dir: Path,
    out_path: Path,
    px_size: int = 120,
    baseline_dir: Optional[Path] = None,
) -> None:
    """Render 120 px Vietnamese diacritics closeup (optionally paired with baseline_dir)."""
    targets = [
        ("Cau Regular", "Cau/Cau-Regular.ttf"),
        ("Cau Bold", "Cau/Cau-Bold.ttf"),
        ("Cau Italic", "Cau/Cau-Italic.ttf"),
        ("Comfort Bold", "CauComfort/CauComfort-Bold.ttf"),
    ]
    row_specs: List[Tuple[str, Path, bool]] = []
    for lbl, rel in targets:
        if baseline_dir is not None and (baseline_dir / rel).exists():
            row_specs.append((f"{lbl} (base)", baseline_dir / rel, False))
            row_specs.append((f"{lbl} (current)", fonts_dir / rel, True))
        else:
            row_specs.append((lbl, fonts_dir / rel, True))

    renderers = [(lbl, FontRenderer(fp), is_cur) for lbl, fp, is_cur in row_specs]
    ui_font = next(r for _, r, is_cur in renderers if is_cur)

    paired = baseline_dir is not None
    margin = 40
    label_w = 270
    row_step = int(px_size * 1.82)
    pair_gap = 28 if paired else 0
    n_gaps = (len(targets) - 1) if paired else 0
    header_h = 84

    max_text_w = max(r.measure_width(MARKS_CLOSEUP_TEXT, px_size) for _, r, _ in renderers)
    width = int(math.ceil(margin * 2 + label_w + max_text_w + 40))
    height = int(margin + header_h + len(renderers) * row_step + n_gaps * pair_gap + margin)

    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    title = (
        f"Vietnamese Diacritics Closeup ({px_size} px) — Baseline vs Current"
        if paired
        else f"Vietnamese Diacritics Closeup ({px_size} px) — Cau & Cau Comfort"
    )
    ui_font.draw_text(canvas, title, margin, margin + 32, 34, color=(0, 0, 0))
    legend = "Guide lines:  blue = baseline (0)   |   grey = x-height   |   orange = cap height   |   green = hhea ascender"
    ui_font.draw_text(canvas, legend, margin, margin + 64, 22, color=(70, 75, 85))
    draw.line([(margin, margin + header_h - 6), (width - margin, margin + header_h - 6)], fill=(195, 200, 210), width=1)

    x_text = margin + label_w
    baseline_y = float(margin + header_h + int(px_size * 1.32))

    for idx, (lbl, r, is_cur) in enumerate(renderers):
        scale = px_size / r.upm
        gx0 = x_text - 12
        gx1 = width - margin

        if (paired and is_cur) or ((not paired) and idx % 2 == 1):
            band_top = int(round(baseline_y - 1.30 * px_size))
            band_bot = int(round(baseline_y + 0.36 * px_size))
            draw.rectangle([(margin, band_top), (width - margin, band_bot)], fill=(248, 250, 253))

        for gy_u, col in (
            (0, (130, 165, 230)),
            (r.x_h, (185, 185, 185)),
            (r.cap_h, (225, 165, 95)),
            (r.hhea_ascent, (70, 175, 100)),
        ):
            yy = int(round(baseline_y - gy_u * scale))
            draw.line([(gx0, yy), (gx1, yy)], fill=col, width=1)

        lbl_col = (15, 70, 145) if is_cur else (85, 85, 95)
        ui_font.draw_text(canvas, lbl, margin + 6, baseline_y - 34, 24, color=lbl_col)
        meta = f"hhea={r.hhea_ascent} cap={r.cap_h} x={r.x_h}"
        ui_font.draw_text(canvas, meta, margin + 6, baseline_y - 6, 17, color=(110, 115, 125))

        r.draw_text(canvas, MARKS_CLOSEUP_TEXT, x_text, baseline_y, px_size, color=(12, 12, 12))

        baseline_y += row_step
        if paired and idx % 2 == 1 and idx < len(renderers) - 1:
            sep_y = int(round(baseline_y - row_step + 0.44 * px_size))
            draw.line([(margin, sep_y), (width - margin, sep_y)], fill=(215, 220, 228), width=1)
            baseline_y += pair_gap

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path))
    print(f"Saved marks closeup: {out_path} ({width}x{height}px, {px_size}px)")


def render_pairs_closeup(
    fonts_dir: Path,
    out_path: Path,
    px_size: int = 100,
    baseline_dir: Optional[Path] = None,
) -> None:
    """Render 100 px horn & confusable-pair closeup (optionally paired with baseline_dir)."""
    targets = [
        ("Cau Regular", "Cau/Cau-Regular.ttf"),
        ("Cau Italic", "Cau/Cau-Italic.ttf"),
        ("Comfort Regular", "CauComfort/CauComfort-Regular.ttf"),
    ]
    row_specs: List[Tuple[str, Path, bool]] = []
    for lbl, rel in targets:
        if baseline_dir is not None and (baseline_dir / rel).exists():
            row_specs.append((f"{lbl} (base)", baseline_dir / rel, False))
            row_specs.append((f"{lbl} (current)", fonts_dir / rel, True))
        else:
            row_specs.append((lbl, fonts_dir / rel, True))

    renderers = [(lbl, FontRenderer(fp), is_cur) for lbl, fp, is_cur in row_specs]
    ui_font = next(r for _, r, is_cur in renderers if is_cur)

    paired = baseline_dir is not None
    margin = 40
    label_w = 290
    row_step = int(px_size * 1.72)
    pair_gap = 26 if paired else 0
    n_gaps = (len(targets) - 1) if paired else 0
    header_h = 80

    max_text_w = max(r.measure_width(PAIRS_CLOSEUP_TEXT, px_size) for _, r, _ in renderers)
    width = int(math.ceil(margin * 2 + label_w + max_text_w + 40))
    height = int(margin + header_h + len(renderers) * row_step + n_gaps * pair_gap + margin)

    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    title = (
        f"Horn & Confusable Pairs Closeup ({px_size} px) — Baseline vs Current"
        if paired
        else f"Horn & Confusable Pairs Closeup ({px_size} px) — Cau & Cau Comfort"
    )
    ui_font.draw_text(canvas, title, margin, margin + 30, 32, color=(0, 0, 0))
    legend = "Guide lines:  blue = baseline (0)   |   grey = x-height   |   orange = cap height"
    ui_font.draw_text(canvas, legend, margin, margin + 60, 20, color=(70, 75, 85))
    draw.line([(margin, margin + header_h - 6), (width - margin, margin + header_h - 6)], fill=(195, 200, 210), width=1)

    x_text = margin + label_w
    baseline_y = float(margin + header_h + int(px_size * 1.24))

    for idx, (lbl, r, is_cur) in enumerate(renderers):
        scale = px_size / r.upm
        gx0 = x_text - 12
        gx1 = width - margin

        if (paired and is_cur) or ((not paired) and idx % 2 == 1):
            band_top = int(round(baseline_y - 1.15 * px_size))
            band_bot = int(round(baseline_y + 0.36 * px_size))
            draw.rectangle([(margin, band_top), (width - margin, band_bot)], fill=(248, 250, 253))

        for gy_u, col in (
            (0, (130, 165, 230)),
            (r.x_h, (185, 185, 185)),
            (r.cap_h, (225, 165, 95)),
        ):
            yy = int(round(baseline_y - gy_u * scale))
            draw.line([(gx0, yy), (gx1, yy)], fill=col, width=1)

        lbl_col = (15, 70, 145) if is_cur else (85, 85, 95)
        ui_font.draw_text(canvas, lbl, margin + 6, baseline_y - 30, 23, color=lbl_col)
        meta = f"x={r.x_h} sp={r.tt['hmtx']['space'][0]}"
        ui_font.draw_text(canvas, meta, margin + 6, baseline_y - 4, 17, color=(110, 115, 125))

        r.draw_text(canvas, PAIRS_CLOSEUP_TEXT, x_text, baseline_y, px_size, color=(12, 12, 12))

        baseline_y += row_step
        if paired and idx % 2 == 1 and idx < len(renderers) - 1:
            sep_y = int(round(baseline_y - row_step + 0.42 * px_size))
            draw.line([(margin, sep_y), (width - margin, sep_y)], fill=(215, 220, 228), width=1)
            baseline_y += pair_gap

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path))
    print(f"Saved pairs closeup: {out_path} ({width}x{height}px, {px_size}px)")


def render_italic_compare(
    v03_dir: Path,
    it7_dir: Path,
    it85_dir: Path,
    out_path: Path,
    px_size: int = 100,
) -> None:
    """Render 100 px italic slant comparison (v0.3 2 deg, 7 deg, 8.5 deg, BoldItalic 7/8.5)."""
    row_specs: List[Tuple[str, Path, bool]] = [
        ("Cau Italic v0.3 (2°)", v03_dir / "Cau/Cau-Italic.ttf", False),
        ("Cau Italic 7°", it7_dir / "Cau/Cau-Italic.ttf", True),
        ("Cau Italic 8.5°", it85_dir / "Cau/Cau-Italic.ttf", True),
        ("Cau BoldItalic 7°", it7_dir / "Cau/Cau-BoldItalic.ttf", True),
        ("Cau BoldItalic 8.5°", it85_dir / "Cau/Cau-BoldItalic.ttf", True),
    ]
    renderers = [(lbl, FontRenderer(fp), is_new) for lbl, fp, is_new in row_specs]
    ui_font = FontRenderer(it85_dir / "Cau/Cau-Regular.ttf")

    margin = 40
    label_w = 320
    row_step = int(px_size * 1.80)
    group_gap = 28
    header_h = 84

    max_text_w = max(r.measure_width(ITALIC_COMPARE_TEXT, px_size) for _, r, _ in renderers)
    width = int(math.ceil(margin * 2 + label_w + max_text_w + 48))
    height = int(margin + header_h + len(renderers) * row_step + group_gap + margin)

    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    title = f"Cau Italic Slant Comparison ({px_size} px) — v0.3 (2°) vs 7° vs 8.5°"
    ui_font.draw_text(canvas, title, margin, margin + 32, 34, color=(0, 0, 0))
    legend = "Guide lines:  blue = baseline (0)   |   grey = x-height   |   orange = cap height   |   green = hhea ascender"
    ui_font.draw_text(canvas, legend, margin, margin + 64, 21, color=(70, 75, 85))
    draw.line([(margin, margin + header_h - 6), (width - margin, margin + header_h - 6)], fill=(195, 200, 210), width=1)

    x_text = margin + label_w
    baseline_y = float(margin + header_h + int(px_size * 1.28))

    for idx, (lbl, r, is_new) in enumerate(renderers):
        scale = px_size / r.upm
        gx0 = x_text - 12
        gx1 = width - margin

        if idx % 2 == 1:
            band_top = int(round(baseline_y - 1.24 * px_size))
            band_bot = int(round(baseline_y + 0.36 * px_size))
            draw.rectangle([(margin, band_top), (width - margin, band_bot)], fill=(248, 250, 253))

        for gy_u, col in (
            (0, (130, 165, 230)),
            (r.x_h, (185, 185, 185)),
            (r.cap_h, (225, 165, 95)),
            (r.hhea_ascent, (70, 175, 100)),
        ):
            yy = int(round(baseline_y - gy_u * scale))
            draw.line([(gx0, yy), (gx1, yy)], fill=col, width=1)

        ital_ang = float(r.tt["post"].italicAngle)
        c_rise = int(r.tt["hhea"].caretSlopeRise)
        c_run = int(r.tt["hhea"].caretSlopeRun)
        lbl_col = (15, 70, 145) if is_new else (85, 85, 95)
        ui_font.draw_text(canvas, lbl, margin + 6, baseline_y - 32, 24, color=lbl_col)
        meta = f"ital={ital_ang:.1f}° caret={c_rise}/{c_run}"
        ui_font.draw_text(canvas, meta, margin + 6, baseline_y - 4, 17, color=(110, 115, 125))

        r.draw_text(canvas, ITALIC_COMPARE_TEXT, x_text, baseline_y, px_size, color=(12, 12, 12))

        baseline_y += row_step
        if idx == 2:
            sep_y = int(round(baseline_y - row_step + 0.44 * px_size))
            draw.line([(margin, sep_y), (width - margin, sep_y)], fill=(205, 212, 222), width=1)
            baseline_y += group_gap

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path))
    print(f"Saved italic compare: {out_path} ({width}x{height}px, {px_size}px)")


def render_v04_proofs(
    v03_dir: Path,
    it7_dir: Path,
    it85_dir: Path,
    out_dir: Path,
) -> None:
    """Render the 3 v0.4 italic slant evaluation proofs."""
    render_italic_compare(v03_dir, it7_dir, it85_dir, out_dir / "italic_compare.png", px_size=100)

    italic_stress: List[List[Tuple[str, str]]] = [
        [("I", "gặp người quý giá, gọi thuyền")],
        [("I", "ẤN TƯỢNG ẨN SỐ ẮT HẲN ỔN ĐỊNH")],
    ]
    extra_en = [
        [("R", DISAMBIG_LINE)],
        [("I", DISAMBIG_LINE)],
    ]

    cols_300: List[Dict[str, object]] = [
        {
            "title": "Cau v0.3 (2°)",
            "subtitle": "opsz 9.5, w430/700, ital -2.0°",
            "regular": v03_dir / "Cau/Cau-Regular.ttf",
            "italic": v03_dir / "Cau/Cau-Italic.ttf",
            "bold": v03_dir / "Cau/Cau-Bold.ttf",
        },
        {
            "title": "Cau 7°",
            "subtitle": "opsz 9.5, w430/700, ital -7.0°",
            "regular": it7_dir / "Cau/Cau-Regular.ttf",
            "italic": it7_dir / "Cau/Cau-Italic.ttf",
            "bold": it7_dir / "Cau/Cau-Bold.ttf",
        },
        {
            "title": "Cau 8.5°",
            "subtitle": "opsz 9.5, w430/700, ital -8.5°",
            "regular": it85_dir / "Cau/Cau-Regular.ttf",
            "italic": it85_dir / "Cau/Cau-Italic.ttf",
            "bold": it85_dir / "Cau/Cau-Bold.ttf",
        },
    ]
    render_comparison(
        cols_300,
        out_dir / "compare_300ppi.png",
        ppi=300,
        pt_size=10.0,
        extra_vn_lines=italic_stress,
        extra_en_lines=extra_en,
        check_line_9pt=DISAMBIG_LINE,
        dark_mode=False,
        quantize_grey=True,
    )

    cols_dark: List[Dict[str, object]] = [
        {
            "title": "Cau Comfort 8.5°",
            "subtitle": "opsz 8.0, w470/730, ital -8.5°",
            "regular": it85_dir / "CauComfort/CauComfort-Regular.ttf",
            "italic": it85_dir / "CauComfort/CauComfort-Italic.ttf",
            "bold": it85_dir / "CauComfort/CauComfort-Bold.ttf",
        },
    ]
    render_comparison(
        cols_dark,
        out_dir / "dark_500ppi.png",
        ppi=500,
        pt_size=9.0,
        extra_vn_lines=italic_stress,
        extra_en_lines=extra_en,
        dark_mode=True,
        quantize_grey=False,
    )


def render_grad_ramp(
    vf_path: Path,
    out_path: Path,
    px_size: int = 100,
    opsz: float = 9.5,
    wght: float = 430.0,
) -> None:
    """Render 100 px GRAD ramp (-50, -40, 0, +50, +100) with end-of-line alignment markers."""
    grad_stops = [
        ("GRAD -50", -50.0),
        ("GRAD -40 (Dark)", -40.0),
        ("GRAD 0 (Normal)", 0.0),
        ("GRAD +50", 50.0),
        ("GRAD +100", 100.0),
    ]
    rows: List[Tuple[str, float, FontRenderer, float, int]] = []
    for lbl, gv in grad_stops:
        r = FontRenderer(vf_path, variations={"opsz": opsz, "wght": wght, "GRAD": gv})
        shaped = r.shape(GRAD_RAMP_TEXT)
        adv_u = int(sum(pos.x_advance for _, pos in shaped))
        adv_px = adv_u * (px_size / r.upm)
        rows.append((lbl, gv, r, adv_px, adv_u))

    ui_font = rows[2][2]  # GRAD 0
    margin = 40
    label_w = 270
    row_step = int(px_size * 1.82)
    header_h = 88

    max_text_w = max(adv_px for _, _, _, adv_px, _ in rows)
    width = int(math.ceil(margin * 2 + label_w + max_text_w + 80))
    height = int(margin + header_h + len(rows) * row_step + margin)

    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    title = f"Cau Regular GRAD Ramp ({px_size} px, opsz={opsz:g}, wght={wght:g}) — Zero-Reflow Verification"
    ui_font.draw_text(canvas, title, margin, margin + 32, 33, color=(0, 0, 0))
    legend = "Red vertical rule at the exact end of each row confirms identical line length across GRAD -50 .. +100."
    ui_font.draw_text(canvas, legend, margin, margin + 64, 21, color=(70, 75, 85))
    draw.line([(margin, margin + header_h - 6), (width - margin, margin + header_h - 6)], fill=(195, 200, 210), width=1)

    x_text = float(margin + label_w)
    baseline_y = float(margin + header_h + int(px_size * 1.28))

    # Faint vertical reference guides at start and end across all rows
    ref_end_x = int(round(x_text + rows[2][3]))
    top_guide_y = int(round(margin + header_h + 6))
    bot_guide_y = int(round(height - margin))
    draw.line([(int(round(x_text)), top_guide_y), (int(round(x_text)), bot_guide_y)], fill=(220, 228, 240), width=1)
    draw.line([(ref_end_x, top_guide_y), (ref_end_x, bot_guide_y)], fill=(245, 205, 205), width=1)

    for idx, (lbl, gv, r, adv_px, adv_u) in enumerate(rows):
        scale = px_size / r.upm
        gx0 = int(x_text - 10)
        gx1 = width - margin

        if idx % 2 == 1:
            band_top = int(round(baseline_y - 1.22 * px_size))
            band_bot = int(round(baseline_y + 0.36 * px_size))
            draw.rectangle([(margin, band_top), (width - margin, band_bot)], fill=(248, 250, 253))

        for gy_u, col in (
            (0, (130, 165, 230)),
            (r.x_h, (195, 195, 195)),
            (r.cap_h, (230, 180, 120)),
        ):
            yy = int(round(baseline_y - gy_u * scale))
            draw.line([(gx0, yy), (gx1, yy)], fill=col, width=1)

        lbl_col = (15, 70, 145) if gv in (-40.0, 0.0) else (45, 50, 60)
        ui_font.draw_text(canvas, lbl, margin + 6, baseline_y - 32, 24, color=lbl_col)
        meta = f"adv={adv_u}u ({adv_px:.2f}px)"
        ui_font.draw_text(canvas, meta, margin + 6, baseline_y - 4, 17, color=(105, 110, 120))

        actual_adv = r.draw_text(canvas, GRAD_RAMP_TEXT, x_text, baseline_y, px_size, color=(12, 12, 12))
        end_x = int(round(x_text + actual_adv))
        line_top = int(round(baseline_y - 1.12 * px_size))
        line_bot = int(round(baseline_y + 0.30 * px_size))
        draw.line([(end_x, line_top), (end_x, line_bot)], fill=(205, 35, 35), width=2)

        baseline_y += row_step

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path))
    print(f"Saved GRAD ramp: {out_path} ({width}x{height}px, {px_size}px)")


def render_v05_proofs(
    fonts_dir: Path,
    var_dir: Path,
    out_dir: Path,
) -> None:
    """Render the 3 v0.5 GRAD & Cau Dark proofs into out_dir."""
    cau_vf = var_dir / "Cau-VF.ttf"
    cau_it_vf = var_dir / "Cau-Italic-VF.ttf"

    # 1. grad_ramp.png: Cau Regular, 100 px, rows GRAD -50, -40, 0, +50, +100
    render_grad_ramp(cau_vf, out_dir / "grad_ramp.png", px_size=100, opsz=9.5, wght=430.0)

    # 2. dark_500ppi.png: 9 pt, 500 ppi, #E0DCD2 on #1E1E1E, Cau (GRAD 0) | Cau Dark (GRAD -40) | Cau Comfort
    cols_dark = [
        {
            "title": "Cau (GRAD 0)",
            "subtitle": "opsz 9.5, w430/700, GRAD 0",
            "regular": fonts_dir / "Cau/Cau-Regular.ttf",
            "italic": fonts_dir / "Cau/Cau-Italic.ttf",
            "bold": fonts_dir / "Cau/Cau-Bold.ttf",
        },
        {
            "title": "Cau Dark (GRAD -40)",
            "subtitle": "opsz 9.5, w430/700, GRAD -40",
            "regular": fonts_dir / "CauDark/CauDark-Regular.ttf",
            "italic": fonts_dir / "CauDark/CauDark-Italic.ttf",
            "bold": fonts_dir / "CauDark/CauDark-Bold.ttf",
        },
        {
            "title": "Cau Comfort",
            "subtitle": "opsz 8.0, w470/730, GRAD 0",
            "regular": fonts_dir / "CauComfort/CauComfort-Regular.ttf",
            "italic": fonts_dir / "CauComfort/CauComfort-Italic.ttf",
            "bold": fonts_dir / "CauComfort/CauComfort-Bold.ttf",
        },
    ]
    render_comparison(
        cols_dark,
        out_dir / "dark_500ppi.png",
        ppi=500,
        pt_size=9.0,
        extra_vn_lines=STRESS_LINES,
        dark_mode=True,
        quantize_grey=False,
        fg_color=(0xE0, 0xDC, 0xD2),
        bg_color=(0x1E, 0x1E, 0x1E),
    )

    # 3. eink_dim_300ppi.png: 10 pt, 300 ppi, 16 grey levels, Cau GRAD 0 | GRAD +50 | GRAD +100
    cols_eink = [
        {
            "title": "Cau GRAD 0",
            "subtitle": "opsz 9.5, w430/700, GRAD 0",
            "regular": cau_vf,
            "italic": cau_it_vf,
            "bold": cau_vf,
            "reg_var": {"opsz": 9.5, "wght": 430.0, "GRAD": 0.0},
            "ita_var": {"opsz": 9.5, "wght": 430.0, "GRAD": 0.0},
            "bld_var": {"opsz": 9.5, "wght": 700.0, "GRAD": 0.0},
            "override_hhea": (980, -280),
        },
        {
            "title": "Cau GRAD +50",
            "subtitle": "opsz 9.5, w430/700, GRAD +50",
            "regular": cau_vf,
            "italic": cau_it_vf,
            "bold": cau_vf,
            "reg_var": {"opsz": 9.5, "wght": 430.0, "GRAD": 50.0},
            "ita_var": {"opsz": 9.5, "wght": 430.0, "GRAD": 50.0},
            "bld_var": {"opsz": 9.5, "wght": 700.0, "GRAD": 50.0},
            "override_hhea": (980, -280),
        },
        {
            "title": "Cau GRAD +100",
            "subtitle": "opsz 9.5, w430/700, GRAD +100",
            "regular": cau_vf,
            "italic": cau_it_vf,
            "bold": cau_vf,
            "reg_var": {"opsz": 9.5, "wght": 430.0, "GRAD": 100.0},
            "ita_var": {"opsz": 9.5, "wght": 430.0, "GRAD": 100.0},
            "bld_var": {"opsz": 9.5, "wght": 700.0, "GRAD": 100.0},
            "override_hhea": (980, -280),
        },
    ]
    render_comparison(
        cols_eink,
        out_dir / "eink_dim_300ppi.png",
        ppi=300,
        pt_size=10.0,
        extra_vn_lines=STRESS_LINES,
        dark_mode=False,
        quantize_grey=True,
    )


def render_proof_suite(
    fonts_dir: Path,
    out_dir: Path,
    baseline_dir: Optional[Path] = None,
    var_dir: Optional[Path] = None,
) -> None:
    """Render the full Cau proof suite (including v0.5 GRAD proofs when var_dir is present)."""
    if var_dir is not None and (var_dir / "Cau-VF.ttf").exists():
        render_v05_proofs(fonts_dir, var_dir, out_dir)
        return
    render_marks_closeup(fonts_dir, out_dir / "marks_closeup.png", px_size=120, baseline_dir=baseline_dir)
    render_pairs_closeup(fonts_dir, out_dir / "pairs_closeup.png", px_size=100, baseline_dir=baseline_dir)

    extra_en = [
        [("R", DISAMBIG_LINE)],
        [("I", DISAMBIG_LINE)],
    ]

    cols_300: List[Dict[str, object]] = []
    if baseline_dir is not None and (baseline_dir / "Cau/Cau-Regular.ttf").exists():
        cols_300.append(
            {
                "title": "Cau (baseline)",
                "subtitle": "opsz 9.5, w430/700",
                "regular": baseline_dir / "Cau/Cau-Regular.ttf",
                "italic": baseline_dir / "Cau/Cau-Italic.ttf",
                "bold": baseline_dir / "Cau/Cau-Bold.ttf",
            }
        )
    cols_300.extend(
        [
            {
                "title": "Cau",
                "subtitle": "opsz 9.5, w430/700",
                "regular": fonts_dir / "Cau/Cau-Regular.ttf",
                "italic": fonts_dir / "Cau/Cau-Italic.ttf",
                "bold": fonts_dir / "Cau/Cau-Bold.ttf",
            },
            {
                "title": "Cau Comfort",
                "subtitle": "opsz 8.0, w470/730 (xH+2%, +7sb, marks+)",
                "regular": fonts_dir / "CauComfort/CauComfort-Regular.ttf",
                "italic": fonts_dir / "CauComfort/CauComfort-Italic.ttf",
                "bold": fonts_dir / "CauComfort/CauComfort-Bold.ttf",
            },
        ]
    )
    render_comparison(
        cols_300,
        out_dir / "compare_300ppi.png",
        ppi=300,
        pt_size=10.0,
        extra_vn_lines=STRESS_LINES,
        extra_en_lines=extra_en,
        check_line_9pt=DISAMBIG_LINE,
        dark_mode=False,
        quantize_grey=True,
    )

    cols_dark = [
        {
            "title": "Cau",
            "subtitle": "opsz 9.5, w430/700",
            "regular": fonts_dir / "Cau/Cau-Regular.ttf",
            "italic": fonts_dir / "Cau/Cau-Italic.ttf",
            "bold": fonts_dir / "Cau/Cau-Bold.ttf",
        },
        {
            "title": "Cau Comfort",
            "subtitle": "opsz 8.0, w470/730",
            "regular": fonts_dir / "CauComfort/CauComfort-Regular.ttf",
            "italic": fonts_dir / "CauComfort/CauComfort-Italic.ttf",
            "bold": fonts_dir / "CauComfort/CauComfort-Bold.ttf",
        },
    ]
    render_comparison(
        cols_dark,
        out_dir / "dark_500ppi.png",
        ppi=500,
        pt_size=9.0,
        extra_vn_lines=STRESS_LINES,
        extra_en_lines=extra_en,
        dark_mode=True,
        quantize_grey=False,
    )


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Render Vietnamese e-ink and 72px font proofs.")
    parser.add_argument(
        "--fonts-dir",
        type=Path,
        default=Path("build/ttf"),
        help="Directory containing Cau/ and CauComfort/ static TTFs (default: build/ttf)",
    )
    parser.add_argument(
        "--var-dir",
        type=Path,
        default=None,
        help="Directory containing Variable Fonts (Cau-VF.ttf, Cau-Italic-VF.ttf) for GRAD proofs",
    )
    parser.add_argument(
        "--baseline-dir",
        type=Path,
        default=None,
        help="Optional baseline TTF directory for before/after comparison rows",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("build/proof"),
        help="Output directory for rendered PNG proofs (default: build/proof)",
    )
    parser.add_argument(
        "--v05",
        action="store_true",
        help="Render the 3 v0.5 GRAD & Cau Dark proofs (grad_ramp.png, dark_500ppi.png, eink_dim_300ppi.png)",
    )
    parser.add_argument(
        "--sheet",
        nargs=2,
        metavar=("FONT", "OUT_PNG"),
        help="Render one 72px Vietnamese 134-letter sheet for FONT -> OUT_PNG",
    )
    parser.add_argument(
        "--all-sheets",
        action="store_true",
        help="Also render 72px sheets for every .ttf under --fonts-dir",
    )
    parser.add_argument("--size", type=int, default=72, help="Pixel size for --sheet (default: 72)")
    parser.add_argument("--v04-compare", action="store_true", help="Render v0.4 italic slant proof suite")
    parser.add_argument("--v03-dir", type=Path, default=None, help="v0.3 fonts dir for --v04-compare")
    parser.add_argument("--it7-dir", type=Path, default=None, help="7.0 deg fonts dir for --v04-compare")
    parser.add_argument("--it85-dir", type=Path, default=None, help="8.5 deg fonts dir for --v04-compare")
    args = parser.parse_args(argv)

    if args.sheet:
        render_sheet(Path(args.sheet[0]), Path(args.sheet[1]), px_size=args.size)
        return 0

    if args.v04_compare:
        if not (args.v03_dir and args.it7_dir and args.it85_dir):
            parser.error("--v04-compare requires --v03-dir, --it7-dir, and --it85-dir")
        render_v04_proofs(args.v03_dir, args.it7_dir, args.it85_dir, args.out_dir)
        return 0

    if args.v05:
        vdir = args.var_dir or Path("build/variable")
        render_v05_proofs(args.fonts_dir, vdir, args.out_dir)
        return 0

    render_proof_suite(args.fonts_dir, args.out_dir, baseline_dir=args.baseline_dir, var_dir=args.var_dir)

    if args.all_sheets:
        for fp in sorted(args.fonts_dir.rglob("*.ttf")):
            render_sheet(fp, args.out_dir / f"{fp.stem}.png", px_size=args.size)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
