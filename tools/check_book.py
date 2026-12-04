#!/usr/bin/env python3
"""
Validate e-reader Vietnamese book fonts (.ttf and .otf).

Checks per font:
  - All 134 Vietnamese letters + 8 combining marks (U+0300,0301,0302,0303,0306,0309,031B,0323) + U+20AB present
  - No glyph yMax > usWinAscent or yMin < -usWinDescent (checked via BoundsPen & glyf bbox)
  - Legacy Format 0 `kern` table present and <= 10,920 pairs
  - No GPOS `cpsp` feature
  - PANOSE non-zero
  - OS/2.fsSelection bit 7 (USE_TYPO_METRICS) enabled
  - RIBBI naming / fsSelection / macStyle / usWeightClass consistency (per font and across 4-style family)
  - NFD Vietnamese strings shape with uharfbuzz to the exact same glyph advances as NFC
  - Vietnamese mark height targets (side-by-side and stacked) and outline ink-distance checks
  - Horn and confusable-pair shaped bbox gaps and Comfort x-height target

Usage:
  python tools/check_book.py
  python tools/check_book.py build/ttf
  python tools/check_book.py fonts/ttf
"""

from __future__ import annotations

import argparse
import io
import math
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import pathops
import uharfbuzz as hb
from fontTools.pens.basePen import BasePen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont


# 134 Vietnamese precomposed letters
VN_LETTERS_134: Tuple[str, ...] = tuple(
    sorted(
        set(
            "ĂÂĐÊÔƠƯăâđêôơư"
            "ÀÁÃÈÉÌÍÒÓÕÙÚÝàáãèéìíòóõùúý"
            "ĨĩŨũ"
            + "".join(chr(c) for c in range(0x1EA0, 0x1EFA))
        )
    )
)
assert len(VN_LETTERS_134) == 134, f"Expected 134 VN letters, got {len(VN_LETTERS_134)}"

VN_COMBINING_8: Tuple[str, ...] = (
    "\u0300",  # grave
    "\u0301",  # acute
    "\u0302",  # circumflex
    "\u0303",  # tilde
    "\u0306",  # breve
    "\u0309",  # hook above
    "\u031B",  # horn
    "\u0323",  # dot below
)

VN_REQUIRED_ALL: Tuple[str, ...] = VN_LETTERS_134 + VN_COMBINING_8 + ("\u20AB",)
PRINTABLE_ASCII: Tuple[int, ...] = tuple(range(0x0020, 0x007F))
DISALLOWED_SCRIPT_RANGES: Tuple[Tuple[str, int, int], ...] = (
    ("Greek", 0x0370, 0x03FF),
    ("Cyrillic", 0x0400, 0x052F),
    ("GreekExt", 0x1F00, 0x1FFF),
)
# OS/2 ulUnicodeRange bits: 7=Greek&Coptic, 9=Cyrillic, 30=GreekExt
DISALLOWED_OS2_UR_BITS: Tuple[int, ...] = (7, 9, 30)
# OS/2 ulCodePageRange bits: 2=Cyrillic(1251), 3=Greek(1253)
DISALLOWED_OS2_CP_BITS: Tuple[int, ...] = (2, 3)


def check_latin_vn_charset(tt: TTFont, cmap: Dict[int, str]) -> List[str]:
    """Verify all 134 VN letters (incl. đ/Đ), printable ASCII, and zero Greek/Cyrillic codepoints."""
    errs: List[str] = []
    missing_ascii = [cp for cp in PRINTABLE_ASCII if cp not in cmap]
    if missing_ascii:
        errs.append(f"missing_ascii={len(missing_ascii)}({','.join(hex(c) for c in missing_ascii[:6])})")
    for ch in ("đ", "Đ"):
        if ord(ch) not in cmap:
            errs.append(f"missing_{hex(ord(ch))}")
    for script_name, lo, hi in DISALLOWED_SCRIPT_RANGES:
        found = [cp for cp in cmap if lo <= cp <= hi]
        if found:
            errs.append(f"remaining_{script_name}={len(found)}({hex(min(found))}..{hex(max(found))})")
    if "OS/2" in tt:
        os2 = tt["OS/2"]
        ur_bits = set(os2.getUnicodeRanges())
        bad_ur = [b for b in DISALLOWED_OS2_UR_BITS if b in ur_bits]
        if bad_ur:
            errs.append(f"os2_unicode_range_greek_cyr={bad_ur}")
        cp_bits = set(os2.getCodePageRanges())
        bad_cp = [b for b in DISALLOWED_OS2_CP_BITS if b in cp_bits]
        if bad_cp:
            errs.append(f"os2_codepage_range_greek_cyr={bad_cp}")
    return errs

NFD_TEST_STRINGS: Tuple[str, ...] = (
    "Người Việt Nam đẹp lắm, được Thượng đế ban quyển sử ký ngữ âm.",
    "Ấ Ầ Ẩ Ẫ Ậ Ắ Ằ Ẳ Ẵ Ặ Ế Ề Ể Ễ Ệ Ố Ồ Ổ Ỗ Ộ Ớ Ờ Ở Ỡ Ợ Ứ Ừ Ử Ữ Ự",
    "ấ ầ ẩ ẫ ậ ắ ằ ẳ ẵ ặ ế ề ể ễ ệ ố ồ ổ ỗ ộ ớ ờ ở ỡ ợ ứ ừ ử ữ ự",
    "À Á Ả Ã Ạ à á ả ã ạ È É Ẻ Ẽ Ẹ è é ẻ ẽ ẹ Ì Í Ỉ Ĩ Ị ì í ỉ ĩ ị",
    "Ò Ó Ỏ Õ Ọ ò ó ỏ õ ọ Ù Ú Ủ Ũ Ụ ù ú ủ ũ ụ Ỳ Ý Ỷ Ỹ Ỵ ỳ ý ỷ ỹ ỵ Đ đ",
)

PANOSE_FIELDS = (
    "bFamilyType",
    "bSerifStyle",
    "bWeight",
    "bProportion",
    "bContrast",
    "bStrokeVariation",
    "bArmStyle",
    "bLetterForm",
    "bMidline",
    "bXHeight",
)

EXPECTED_RIBBI: Dict[str, Dict[str, int]] = {
    "Regular": {"fs_style": 1 << 6, "mac": 0, "weight": 400},
    "Italic": {"fs_style": 1 << 0, "mac": 1 << 1, "weight": 400},
    "Bold": {"fs_style": 1 << 5, "mac": 1 << 0, "weight": 700},
    "Bold Italic": {"fs_style": (1 << 0) | (1 << 5), "mac": (1 << 0) | (1 << 1), "weight": 700},
}

MAX_LEGACY_KERN = 10920

CAP_SIDE_BY_SIDE = "ẤẦẨẾỀỂỐỒỔ"
CAP_STACKED = "ẪỄỖẮẰẲẴ"
LC_SIDE_BY_SIDE = "ấầẩếềểốồổ"
LC_STACKED = "ẫễỗắằẳẵ"

SIDE_BY_SIDE_BASE_MAP: Dict[str, str] = {
    "Ấ": "A", "Ầ": "A", "Ẩ": "A",
    "Ế": "E", "Ề": "E", "Ể": "E",
    "Ố": "O", "Ồ": "O", "Ổ": "O",
    "ấ": "a", "ầ": "a", "ẩ": "a",
    "ế": "e", "ề": "e", "ể": "e",
    "ố": "o", "ồ": "o", "ổ": "o",
}

SC_SIDE_BY_SIDE_MAP: List[Tuple[str, str]] = [
    ("acircumflexacute.sc", "a.sc"),
    ("acircumflexgrave.sc", "a.sc"),
    ("acircumflexhookabove.sc", "a.sc"),
    ("ecircumflexacute.sc", "e.sc"),
    ("ecircumflexgrave.sc", "e.sc"),
    ("ecircumflexhookabove.sc", "e.sc"),
    ("ocircumflexacute.sc", "o.sc"),
    ("ocircumflexgrave.sc", "o.sc"),
    ("ocircumflexhookabove.sc", "o.sc"),
]

# Vietnamese mark height targets keyed by (family_name, is_bold)
HEIGHT_TARGETS: Dict[Tuple[str, bool], Dict[str, Optional[int]]] = {
    ("Cau", False): {"cap_side": 1000, "cap_stack": 1060, "lc_side": 860, "lc_stack": 940},
    ("Cau", True): {"cap_side": 1030, "cap_stack": 1090, "lc_side": 890, "lc_stack": 975},
    ("Cau Dark", False): {"cap_side": 1000, "cap_stack": 1060, "lc_side": 860, "lc_stack": 940},
    ("Cau Dark", True): {"cap_side": 1030, "cap_stack": 1090, "lc_side": 890, "lc_stack": 975},
    ("Cau Comfort", False): {"cap_side": 1050, "cap_stack": 1110, "lc_side": None, "lc_stack": 990},
    ("Cau Comfort", True): {"cap_side": 1050, "cap_stack": 1110, "lc_side": None, "lc_stack": 990},
}

GRAD_TEST_VALUES: Tuple[float, ...] = (-50.0, -40.0, 0.0, 50.0, 100.0)

STACKED_BASE_MAP: Dict[str, str] = {
    "Ẫ": "A", "Ễ": "E", "Ỗ": "O",
    "Ắ": "A", "Ằ": "A", "Ẳ": "A", "Ẵ": "A",
    "ẫ": "a", "ễ": "e", "ỗ": "o",
    "ắ": "a", "ằ": "a", "ẳ": "a", "ẵ": "a",
}

ASCII_LC_ALL = "abcdefghijklmnopqrstuvwxyz"
ASCII_LC_NO_FJ = "abcdeghiklmnopqrstuvwxyz"
ASCII_UC_ALL = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
CONFUSABLE_PAIRS: Tuple[str, ...] = ("rn", "rm", "ru", "cl", "cb", "ch", "ck", "vv", "wv")


class _FlattenPen(BasePen):
    def __init__(self, glyph_set, steps: int = 12):
        super().__init__(glyph_set)
        self.steps = steps
        self.contours: List[List[Tuple[float, float]]] = []
        self._cur: List[Tuple[float, float]] = []

    def _moveTo(self, p):
        if self._cur:
            self.contours.append(self._cur)
        self._cur = [(float(p[0]), float(p[1]))]

    def _lineTo(self, p):
        self._cur.append((float(p[0]), float(p[1])))

    def _curveToOne(self, p1, p2, p3):
        x0, y0 = self._cur[-1]
        for i in range(1, self.steps + 1):
            t = i / self.steps
            mt = 1.0 - t
            x = mt**3 * x0 + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0]
            y = mt**3 * y0 + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]
            self._cur.append((x, y))

    def _qCurveToOne(self, p1, p2):
        x0, y0 = self._cur[-1]
        for i in range(1, self.steps + 1):
            t = i / self.steps
            mt = 1.0 - t
            x = mt * mt * x0 + 2 * mt * t * p1[0] + t * t * p2[0]
            y = mt * mt * y0 + 2 * mt * t * p1[1] + t * t * p2[1]
            self._cur.append((x, y))

    def _closePath(self):
        if self._cur:
            self.contours.append(self._cur)
            self._cur = []

    def _endPath(self):
        self._closePath()


def _seg_dist_sq(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    c1 = vx * wx + vy * wy
    if c1 <= 0.0:
        return (px - ax) ** 2 + (py - ay) ** 2
    c2 = vx * vx + vy * vy
    if c2 <= c1:
        return (px - bx) ** 2 + (py - by) ** 2
    t = c1 / c2
    qx, qy = ax + t * vx, ay + t * vy
    return (px - qx) ** 2 + (py - qy) ** 2


def _extract_contour_paths(gset, gname: str) -> List[Tuple[pathops.Path, Tuple[float, float, float, float]]]:
    """Split a glyph's decomposed drawing into individual closed pathops.Paths with bboxes."""
    rp = DecomposingRecordingPen(gset)
    gset[gname].draw(rp)
    out: List[Tuple[pathops.Path, Tuple[float, float, float, float]]] = []
    cur: List[Tuple[str, tuple]] = []
    for op, args in rp.value:
        cur.append((op, args))
        if op in ("closePath", "endPath"):
            p = pathops.Path()
            pen = p.getPen()
            for cop, cargs in cur:
                getattr(pen, cop)(*cargs)
            bp = BoundsPen(None)
            p.draw(bp)
            if bp.bounds is not None:
                out.append((p, tuple(float(v) for v in bp.bounds)))  # type: ignore
            cur = []
    return out


def _min_path_ink_dist(p1: pathops.Path, p2: pathops.Path) -> float:
    inter = pathops.Path()
    pathops.intersection([p1], [p2], inter.getPen())
    if len(inter) > 0:
        return 0.0
    f1 = _FlattenPen(None, steps=12)
    p1.draw(f1)
    f2 = _FlattenPen(None, steps=12)
    p2.draw(f2)
    pts1 = [pt for c in f1.contours for pt in c]
    pts2 = [pt for c in f2.contours for pt in c]
    best = 1e18
    for c in f1.contours:
        n = len(c)
        for i in range(n):
            ax, ay = c[i]
            bx, by = c[(i + 1) % n]
            for px, py in pts2:
                d2 = _seg_dist_sq(px, py, ax, ay, bx, by)
                if d2 < best:
                    best = d2
    for c in f2.contours:
        n = len(c)
        for i in range(n):
            ax, ay = c[i]
            bx, by = c[(i + 1) % n]
            for px, py in pts1:
                d2 = _seg_dist_sq(px, py, ax, ay, bx, by)
                if d2 < best:
                    best = d2
    return math.sqrt(best)


def check_side_by_side_ink_gaps(tt: TTFont, cmap: Dict[int, str], gset) -> Tuple[float, List[str]]:
    glyph_set_names = set(tt.getGlyphOrder())
    pairs_to_check: List[Tuple[str, str, str]] = []
    for ch, base_ch in SIDE_BY_SIDE_BASE_MAP.items():
        gn = cmap.get(ord(ch))
        bgn = cmap.get(ord(base_ch))
        if gn and bgn:
            pairs_to_check.append((ch, gn, bgn))
    for sc_gn, sc_base in SC_SIDE_BY_SIDE_MAP:
        if sc_gn in glyph_set_names and sc_base in glyph_set_names:
            pairs_to_check.append((sc_gn, sc_gn, sc_base))

    min_gap = 999999.0
    col_errors: List[str] = []
    base_ymax_cache: Dict[str, float] = {}

    for label, gn, bgn in pairs_to_check:
        if bgn not in base_ymax_cache:
            bp = BoundsPen(gset)
            gset[bgn].draw(bp)
            base_ymax_cache[bgn] = float(bp.bounds[3]) if bp.bounds else 0.0
        base_ymax = base_ymax_cache[bgn]

        cpaths = _extract_contour_paths(gset, gn)
        mark_paths = [(p, b) for p, b in cpaths if b[1] >= base_ymax - 5.0]
        if len(mark_paths) < 2:
            col_errors.append(f"{label}(merged_or_missing_marks:{len(mark_paths)})")
            min_gap = 0.0
            continue
        mark_paths.sort(key=lambda pb: 0.5 * (pb[1][0] + pb[1][2]))
        d = _min_path_ink_dist(mark_paths[0][0], mark_paths[-1][0])
        min_gap = min(min_gap, d)
        if d <= 0.5:
            col_errors.append(f"{label}(touch/overlap:gap={d:.1f})")
        elif d < 25.0:
            col_errors.append(f"{label}(gap={d:.1f}<25)")

    if min_gap == 999999.0:
        min_gap = 0.0
    return min_gap, col_errors


def check_stacked_ink_gaps(cmap: Dict[int, str], gset) -> Tuple[float, List[str]]:
    min_gap = 999999.0
    col_errors: List[str] = []
    base_ymax_cache: Dict[str, float] = {}

    for ch, base_ch in STACKED_BASE_MAP.items():
        gn = cmap.get(ord(ch))
        bgn = cmap.get(ord(base_ch))
        if not gn or not bgn:
            continue
        if bgn not in base_ymax_cache:
            bp = BoundsPen(gset)
            gset[bgn].draw(bp)
            base_ymax_cache[bgn] = float(bp.bounds[3]) if bp.bounds else 0.0
        base_ymax = base_ymax_cache[bgn]

        cpaths = _extract_contour_paths(gset, gn)
        mark_paths = [(p, b) for p, b in cpaths if b[1] >= base_ymax - 5.0]
        if len(mark_paths) < 2:
            col_errors.append(f"{ch}(merged_or_missing:{len(mark_paths)})")
            min_gap = 0.0
            continue
        mark_paths.sort(key=lambda pb: 0.5 * (pb[1][1] + pb[1][3]))
        d = _min_path_ink_dist(mark_paths[0][0], mark_paths[-1][0])
        min_gap = min(min_gap, d)
        if d < 25.0:
            col_errors.append(f"{ch}(gap={d:.1f}<25)")

    if min_gap == 999999.0:
        min_gap = 0.0
    return min_gap, col_errors


def measure_shaped_bbox_gap(
    hb_font: hb.Font,
    gset,
    gorder: Sequence[str],
    pair: str,
    bounds_cache: Dict[str, Tuple[float, float, float, float]],
) -> Optional[Tuple[float, int]]:
    buf = hb.Buffer()
    buf.add_str(pair)
    buf.guess_segment_properties()
    hb.shape(hb_font, buf, {"kern": True})
    if len(buf.glyph_infos) != 2:
        return None
    i1, i2 = buf.glyph_infos[0], buf.glyph_infos[1]
    p1, p2 = buf.glyph_positions[0], buf.glyph_positions[1]

    buf0 = hb.Buffer()
    buf0.add_str(pair)
    buf0.guess_segment_properties()
    hb.shape(hb_font, buf0, {"kern": False})
    kern_val = int(p1.x_advance - buf0.glyph_positions[0].x_advance)

    gn1 = gorder[i1.codepoint]
    gn2 = gorder[i2.codepoint]
    for gn in (gn1, gn2):
        if gn not in bounds_cache:
            bp = BoundsPen(gset)
            gset[gn].draw(bp)
            bounds_cache[gn] = tuple(float(v) for v in bp.bounds) if bp.bounds else (0.0, 0.0, 0.0, 0.0)
    b1 = bounds_cache[gn1]
    b2 = bounds_cache[gn2]
    gap = (p1.x_advance + p2.x_offset + b2[0]) - (p1.x_offset + b1[2])
    return gap, kern_val


_INK_SCAN_YS: Tuple[float, ...] = tuple(float(y) for y in range(-260, 825, 5))


def _get_glyph_scan_extents(
    gset,
    gn: str,
    scan_cache: Dict[str, Dict[float, Tuple[float, float]]],
) -> Dict[float, Tuple[float, float]]:
    if gn in scan_cache:
        return scan_cache[gn]
    fp = _FlattenPen(gset, steps=12)
    gset[gn].draw(fp)
    ext: Dict[float, Tuple[float, float]] = {}
    if fp.contours:
        ys_all = [pt[1] for c in fp.contours for pt in c]
        y_lo, y_hi = min(ys_all), max(ys_all)
        for yt in _INK_SCAN_YS:
            if yt < y_lo or yt > y_hi:
                continue
            xs: List[float] = []
            for c in fp.contours:
                n = len(c)
                for i in range(n):
                    x0, y0 = c[i]
                    x1, y1 = c[(i + 1) % n]
                    if (y0 <= yt <= y1) or (y1 <= yt <= y0):
                        if abs(y1 - y0) > 1e-6:
                            xs.append(x0 + (yt - y0) / (y1 - y0) * (x1 - x0))
                        else:
                            xs.extend([x0, x1])
            if xs:
                ext[yt] = (min(xs), max(xs))
    scan_cache[gn] = ext
    return ext


def measure_shaped_horiz_ink_gap(
    hb_font: hb.Font,
    gset,
    gorder: Sequence[str],
    pair: str,
    scan_cache: Dict[str, Dict[float, Tuple[float, float]]],
    bounds_cache: Dict[str, Tuple[float, float, float, float]],
) -> Optional[Tuple[float, int]]:
    """
    Measure true minimum horizontal ink distance across scanline heights (5 u step)
    for a shaped glyph pair. Accurate on slanted/italic outlines where bboxes distort gaps.
    """
    buf = hb.Buffer()
    buf.add_str(pair)
    buf.guess_segment_properties()
    hb.shape(hb_font, buf, {"kern": True})
    if len(buf.glyph_infos) != 2:
        return None
    i1, i2 = buf.glyph_infos[0], buf.glyph_infos[1]
    p1, p2 = buf.glyph_positions[0], buf.glyph_positions[1]

    buf0 = hb.Buffer()
    buf0.add_str(pair)
    buf0.guess_segment_properties()
    hb.shape(hb_font, buf0, {"kern": False})
    kern_val = int(p1.x_advance - buf0.glyph_positions[0].x_advance)

    gn1 = gorder[i1.codepoint]
    gn2 = gorder[i2.codepoint]
    dx2 = float(p1.x_advance + p2.x_offset - p1.x_offset)
    ext1 = _get_glyph_scan_extents(gset, gn1, scan_cache)
    ext2 = _get_glyph_scan_extents(gset, gn2, scan_cache)

    best: Optional[float] = None
    if p1.y_offset == 0 and p2.y_offset == 0:
        for y, (_l1, r1) in ext1.items():
            e2 = ext2.get(y)
            if e2 is not None:
                g = (dx2 + e2[0]) - r1
                if best is None or g < best:
                    best = g
    else:
        dy = float(p2.y_offset - p1.y_offset)
        for y, (_l1, r1) in ext1.items():
            y2 = round((y - dy) / 5.0) * 5.0
            e2 = ext2.get(y2)
            if e2 is not None:
                g = (dx2 + e2[0]) - r1
                if best is None or g < best:
                    best = g

    if best is None:
        return measure_shaped_bbox_gap(hb_font, gset, gorder, pair, bounds_cache)
    return best, kern_val


def check_spacing_gaps(
    hb_font: hb.Font,
    gset,
    gorder: Sequence[str],
    subfamily: str,
) -> Tuple[Dict[str, object], List[str]]:
    is_italic = "Italic" in subfamily
    is_bold = "Bold" in subfamily
    bcache: Dict[str, Tuple[float, float, float, float]] = {}
    scache: Dict[str, Dict[float, Tuple[float, float]]] = {}

    def measure_pair(pair: str) -> Optional[Tuple[float, int]]:
        if is_italic:
            return measure_shaped_horiz_ink_gap(hb_font, gset, gorder, pair, scache, bcache)
        return measure_shaped_bbox_gap(hb_font, gset, gorder, pair, bcache)

    lc_horn_target = 40.0 if is_italic else 45.0
    cap_horn_target = 40.0
    conf_target = 52.0 if is_italic else 72.0
    lc_set = (ASCII_LC_NO_FJ if is_italic else ASCII_LC_ALL) + "ơư"
    cap_follow_set = lc_set + ASCII_UC_ALL + "ƠƯ"

    gap_over: List[str] = []

    lc_min = (9999.0, "")
    lc_fails = []
    for h in ("ư", "ơ"):
        for ch in lc_set:
            m = measure_pair(h + ch)
            if m is None:
                continue
            g, _ = m
            if g < lc_min[0]:
                lc_min = (g, h + ch)
            if g < lc_horn_target - 0.01:
                lc_fails.append(f"{h}{ch}={g:.0f}<{lc_horn_target:.0f}")
    if lc_fails:
        gap_over.append(f"A1_lc({len(lc_fails)}):{','.join(lc_fails[:5])}")

    cap_min = (9999.0, "")
    cap_fails = []
    for h in ("Ư", "Ơ"):
        for ch in cap_follow_set:
            m = measure_pair(h + ch)
            if m is None:
                continue
            g, _ = m
            if g < cap_min[0]:
                cap_min = (g, h + ch)
            if g < cap_horn_target - 0.01:
                cap_fails.append(f"{h}{ch}={g:.0f}<{cap_horn_target:.0f}")
    if cap_fails:
        gap_over.append(f"A1_cap({len(cap_fails)}):{','.join(cap_fails[:5])}")

    conf_vals: Dict[str, Tuple[float, int]] = {}
    conf_fails = []
    for pr in CONFUSABLE_PAIRS:
        m = measure_pair(pr)
        if m is None:
            continue
        g, kv = m
        conf_vals[pr] = (g, kv)
        if pr in ("vv", "wv"):
            if g < 20.0:
                conf_fails.append(f"{pr}={g:.0f}<20")
        elif not is_bold:
            if g < conf_target - 0.01:
                conf_fails.append(f"{pr}={g:.0f}<{conf_target:.0f}")
    if conf_fails:
        gap_over.append(f"A2:{','.join(conf_fails)}")

    key_pairs = {}
    for pr in ("ươ", "ưc", "ơc", "ưa", "rn", "rm", "ru", "cl", "cb", "ch", "ck", "vv", "wv"):
        m = measure_pair(pr)
        if m is not None:
            key_pairs[pr] = m

    info = {
        "method": "ink" if is_italic else "bbox",
        "lc_horn_min": lc_min,
        "cap_horn_min": cap_min,
        "conf_vals": conf_vals,
        "key_pairs": key_pairs,
    }
    return info, gap_over


def check_height_targets(
    cmap: Dict[int, str],
    gset,
    family: str,
    subfamily: str,
) -> Tuple[Dict[str, Tuple[int, str, Optional[int]]], List[str]]:
    is_bold = "Bold" in subfamily
    targets = HEIGHT_TARGETS.get((family, is_bold), {})
    groups = (
        ("cap_side", CAP_SIDE_BY_SIDE),
        ("cap_stack", CAP_STACKED),
        ("lc_side", LC_SIDE_BY_SIDE),
        ("lc_stack", LC_STACKED),
    )
    summary: Dict[str, Tuple[int, str, Optional[int]]] = {}
    over_list: List[str] = []

    for key, chars in groups:
        lim = targets.get(key)
        best_y = 0
        best_ch = ""
        for ch in chars:
            gn = cmap.get(ord(ch))
            if not gn:
                continue
            bp = BoundsPen(gset)
            gset[gn].draw(bp)
            if bp.bounds is not None:
                y1 = int(math.ceil(bp.bounds[3]))
                if y1 > best_y:
                    best_y, best_ch = y1, ch
                if lim is not None and y1 > lim:
                    over_list.append(f"{ch}={y1}>{lim}")
        summary[key] = (best_y, best_ch, lim)
    return summary, over_list


def get_name_str(tt: TTFont, name_id: int) -> str:
    rec = tt["name"].getName(name_id, 3, 1, 0x409)
    if rec is not None:
        return rec.toUnicode()
    return tt["name"].getDebugName(name_id) or ""


def check_no_literata_names(tt: TTFont) -> List[str]:
    """Fail if 'Literata' appears in any name record other than ID 0 (copyright) and ID 9/10 (credits)."""
    bad: List[str] = []
    for rec in tt["name"].names:
        if rec.nameID in (0, 9, 10):
            continue
        try:
            txt = rec.toUnicode()
        except Exception:
            continue
        if "literata" in txt.lower():
            bad.append(f"literata_in_nameID_{rec.nameID}({txt!r})")
    return bad


def _horiz_intersections(gset, gn: str, y_target: float) -> List[float]:
    fp = _FlattenPen(gset, steps=24)
    gset[gn].draw(fp)
    xs: List[float] = []
    for c in fp.contours:
        n = len(c)
        for i in range(n):
            x0, y0 = c[i]
            x1, y1 = c[(i + 1) % n]
            if (y0 <= y_target < y1) or (y1 <= y_target < y0):
                xs.append(x0 + (y_target - y0) / (y1 - y0) * (x1 - x0))
    xs.sort()
    return xs


def measure_n_stem_and_o_counter(tt: TTFont) -> Tuple[float, float]:
    """Measure horizontal stem width of `n` and counter width of `o` at y = x-height / 2."""
    gset = tt.getGlyphSet()
    xh = float(getattr(tt["OS/2"], "sxHeight", 0) or 0)
    if xh <= 0:
        bp = BoundsPen(gset)
        gset["x"].draw(bp)
        xh = float(bp.bounds[3]) if bp.bounds else 500.0
    ymid = xh / 2.0

    xn = _horiz_intersections(gset, "n", ymid)
    if len(xn) >= 4:
        n_stem = float(xn[1] - xn[0])
    elif len(xn) >= 2:
        n_stem = float(xn[1] - xn[0])
    else:
        n_stem = 0.0

    xo = _horiz_intersections(gset, "o", ymid)
    if len(xo) >= 4:
        o_counter = float(xo[2] - xo[1])
    else:
        o_counter = 0.0

    return n_stem, o_counter


def _val_record_tuple(vr) -> Tuple[int, int, int, int]:
    if vr is None:
        return (0, 0, 0, 0)
    return (
        int(getattr(vr, "XPlacement", 0) or 0),
        int(getattr(vr, "YPlacement", 0) or 0),
        int(getattr(vr, "XAdvance", 0) or 0),
        int(getattr(vr, "YAdvance", 0) or 0),
    )


def extract_gpos_kern_snapshot(tt: TTFont) -> Tuple[tuple, ...]:
    """Extract an exhaustive canonical snapshot of every GPOS `kern` PairPos value in the font."""
    if "GPOS" not in tt:
        return ()
    gpos = tt["GPOS"].table
    if not gpos.FeatureList or not gpos.LookupList:
        return ()

    lk_idxs: List[int] = []
    seen = set()
    for fr in gpos.FeatureList.FeatureRecord:
        if fr.FeatureTag == "kern":
            for idx in fr.Feature.LookupListIndex:
                if idx not in seen:
                    seen.add(idx)
                    lk_idxs.append(idx)
    lk_idxs.sort()

    snap: List[tuple] = []
    for lidx in lk_idxs:
        lk = gpos.LookupList.Lookup[lidx]
        for sidx, raw_st in enumerate(lk.SubTable):
            st = raw_st.ExtSubTable if lk.LookupType == 9 else raw_st
            if type(st).__name__ != "PairPos":
                continue
            cov = tuple(st.Coverage.glyphs) if st.Coverage else ()
            if st.Format == 1:
                p_list = []
                for g1, pset in zip(cov, st.PairSet):
                    for pvr in pset.PairValueRecord:
                        p_list.append(
                            (
                                g1,
                                pvr.SecondGlyph,
                                _val_record_tuple(getattr(pvr, "Value1", None)),
                                _val_record_tuple(getattr(pvr, "Value2", None)),
                            )
                        )
                snap.append((lidx, sidx, 1, tuple(p_list)))
            elif st.Format == 2:
                cd1 = tuple(sorted((st.ClassDef1.classDefs if st.ClassDef1 else {}).items()))
                cd2 = tuple(sorted((st.ClassDef2.classDefs if st.ClassDef2 else {}).items()))
                mat = []
                for c1, c1r in enumerate(st.Class1Record):
                    for c2, c2r in enumerate(c1r.Class2Record):
                        v1 = _val_record_tuple(getattr(c2r, "Value1", None))
                        v2 = _val_record_tuple(getattr(c2r, "Value2", None))
                        if v1 != (0, 0, 0, 0) or v2 != (0, 0, 0, 0):
                            mat.append((c1, c2, v1, v2))
                snap.append((lidx, sidx, 2, cov, cd1, cd2, tuple(mat)))
    return tuple(snap)


def check_vf_hvar_and_gvar_grad(tt: TTFont) -> Tuple[int, int]:
    """
    Directly inspect HVAR and gvar tables for any nonzero GRAD advance / phantom-point deltas.
    Returns (hvar_grad_nonzero_count, gvar_phantom_nonzero_count).
    """
    axes = [a.axisTag for a in tt["fvar"].axes]
    if "GRAD" not in axes:
        return 0, 0
    grad_idx = axes.index("GRAD")

    hvar_nonzero = 0
    if "HVAR" in tt:
        vs = tt["HVAR"].table.VarStore
        regions = vs.VarRegionList.Region
        grad_region_idxs = {
            ri
            for ri, reg in enumerate(regions)
            if abs(float(reg.VarRegionAxis[grad_idx].PeakCoord)) > 1e-6
        }
        if grad_region_idxs:
            for vd in vs.VarData:
                grad_cols = [ci for ci, ri in enumerate(vd.VarRegionIndex) if ri in grad_region_idxs]
                if not grad_cols:
                    continue
                for row in vd.Item:
                    for ci in grad_cols:
                        if row[ci] != 0:
                            hvar_nonzero += 1

    gvar_phantom_nonzero = 0
    if "gvar" in tt:
        for _gn, tv_list in tt["gvar"].variations.items():
            for tv in tv_list:
                grad_tent = tv.axes.get("GRAD")
                if not grad_tent or abs(float(grad_tent[1])) <= 1e-6:
                    continue
                coords = tv.coordinates
                if len(coords) >= 4:
                    # Phantom points: [-4] = lsb origin, [-3] = advance width
                    for pp in (coords[-4], coords[-3]):
                        if pp is not None and (pp[0] != 0 or pp[1] != 0):
                            gvar_phantom_nonzero += 1
                            break

    return hvar_nonzero, gvar_phantom_nonzero


def check_variable_font(path: Path) -> Dict[str, object]:
    """Validate a Cau / Cau Comfort Variable Font (naming, STAT, HVAR/gvar, and GRAD checks)."""
    raw_bytes = path.read_bytes()
    tt = TTFont(io.BytesIO(raw_bytes))
    errors: List[str] = []

    errors.extend(check_no_literata_names(tt))

    cmap = tt.getBestCmap() or {}
    missing = [ch for ch in VN_REQUIRED_ALL if ord(ch) not in cmap]
    if missing:
        errors.append(f"missing_vn={len(missing)}({''.join(missing[:8])})")
    errors.extend(check_latin_vn_charset(tt, cmap))

    fam_id1 = get_name_str(tt, 1)
    sub_id2 = get_name_str(tt, 2)
    ps_id6 = get_name_str(tt, 6)
    ver_id5 = get_name_str(tt, 5)
    is_italic = "Italic" in sub_id2 or "Italic" in path.stem
    is_comfort = "Comfort" in fam_id1 or "Comfort" in path.stem

    fvar_axes = {a.axisTag: (float(a.minValue), float(a.defaultValue), float(a.maxValue)) for a in tt["fvar"].axes}
    if "GRAD" not in fvar_axes:
        errors.append("missing_GRAD_axis")
    else:
        gmin, gdef, gmax = fvar_axes["GRAD"]
        if (gmin, gdef, gmax) != (-50.0, 0.0, 100.0):
            errors.append(f"GRAD_range=({gmin:g},{gdef:g},{gmax:g})_exp=(-50,0,100)")

    # Verify STAT has GRAD axis with elidable "Normal" at 0
    has_stat_grad_normal = False
    if "STAT" not in tt:
        errors.append("missing_STAT")
    else:
        st = tt["STAT"].table
        stat_axes = [a.AxisTag for a in st.DesignAxisRecord.Axis] if st.DesignAxisRecord else []
        if "GRAD" in stat_axes and st.AxisValueArray:
            g_ax_idx = stat_axes.index("GRAD")
            for av in st.AxisValueArray.AxisValue:
                if getattr(av, "AxisIndex", None) == g_ax_idx:
                    val = getattr(av, "Value", getattr(av, "NominalValue", None))
                    lbl = get_name_str(tt, av.ValueNameID)
                    if val == 0.0 and lbl == "Normal" and (av.Flags & 0x2):
                        has_stat_grad_normal = True
        if not has_stat_grad_normal:
            errors.append("STAT_missing_elidable_GRAD_Normal_0")

    hvar_nz, gvar_pp_nz = check_vf_hvar_and_gvar_grad(tt)
    if hvar_nz:
        errors.append(f"HVAR_grad_nonzero={hvar_nz}")
    if gvar_pp_nz:
        errors.append(f"gvar_phantom_grad_nonzero={gvar_pp_nz}")

    # Test coordinates for this VF
    if is_comfort:
        style_coords = [
            ("Comfort Italic" if is_italic else "Comfort Regular", 8.0, 470.0, False),
            ("Comfort BoldItalic" if is_italic else "Comfort Bold", 8.0, 730.0, True),
        ]
    else:
        style_coords = [
            ("Cau Italic" if is_italic else "Cau Regular", 9.5, 430.0, False),
            ("Cau BoldItalic" if is_italic else "Cau Bold", 9.5, 700.0, True),
        ]

    glyph_order = tt.getGlyphOrder()
    upm = int(tt["head"].unitsPerEm)
    coord_reports: List[Dict[str, object]] = []

    if "GRAD" in fvar_axes:
        for label, opsz_v, wght_v, is_bold in style_coords:
            adv_by_grad: Dict[float, List[int]] = {}
            kern_by_grad: Dict[float, Tuple[tuple, ...]] = {}
            stems: Dict[float, float] = {}
            counters: Dict[float, float] = {}
            inst_100: Optional[TTFont] = None
            inst_100_bytes: Optional[bytes] = None

            for gv in GRAD_TEST_VALUES:
                inst = TTFont(io.BytesIO(raw_bytes))
                instantiateVariableFont(
                    inst,
                    {"opsz": opsz_v, "wght": wght_v, "GRAD": gv},
                    inplace=True,
                )
                buf = io.BytesIO()
                inst.save(buf)
                ibytes = buf.getvalue()
                inst = TTFont(io.BytesIO(ibytes))

                adv_by_grad[gv] = [int(inst["hmtx"][gn][0]) for gn in glyph_order]
                kern_by_grad[gv] = extract_gpos_kern_snapshot(inst)
                n_stem, o_cnt = measure_n_stem_and_o_counter(inst)
                stems[gv] = n_stem
                counters[gv] = o_cnt
                if gv == 100.0:
                    inst_100 = inst
                    inst_100_bytes = ibytes

            adv_mismatches = 0
            kern_mismatches = 0
            for gv in GRAD_TEST_VALUES:
                if gv == 0.0:
                    continue
                if adv_by_grad[gv] != adv_by_grad[0.0]:
                    diff_cnt = sum(1 for a, b in zip(adv_by_grad[gv], adv_by_grad[0.0]) if a != b)
                    adv_mismatches += diff_cnt
                    errors.append(f"{label}@GRAD{gv:+g}:adv_mismatch={diff_cnt}")
                if kern_by_grad[gv] != kern_by_grad[0.0]:
                    kern_mismatches += 1
                    errors.append(f"{label}@GRAD{gv:+g}:gpos_kern_mismatch")

            stem_seq = [stems[gv] for gv in GRAD_TEST_VALUES]
            monotonic = all(stem_seq[i] < stem_seq[i + 1] for i in range(len(stem_seq) - 1))
            if not monotonic:
                errors.append(f"{label}:n_stem_not_monotonic({[round(x, 1) for x in stem_seq]})")

            # Check ink gaps (side-by-side marks >= 25, stacked marks >= 25, horn gaps) at GRAD +100
            assert inst_100 is not None and inst_100_bytes is not None
            icmap = inst_100.getBestCmap() or {}
            igset = inst_100.getGlyphSet()
            sbs_min, sbs_errs = check_side_by_side_ink_gaps(inst_100, icmap, igset)
            stk_min, stk_errs = check_stacked_ink_gaps(icmap, igset)
            if sbs_errs:
                errors.append(f"{label}@GRAD+100:sbs={','.join(sbs_errs[:4])}")
            if stk_errs:
                errors.append(f"{label}@GRAD+100:stk={','.join(stk_errs[:4])}")

            hb_blob = hb.Blob(inst_100_bytes)
            hb_face = hb.Face(hb_blob)
            hb_font = hb.Font(hb_face)
            hb_font.scale = (upm, upm)
            sub_tag = ("Bold Italic" if is_bold else "Italic") if is_italic else ("Bold" if is_bold else "Regular")
            gap_info, gap_over = check_spacing_gaps(hb_font, igset, inst_100.getGlyphOrder(), sub_tag)
            lc_horn_min = gap_info["lc_horn_min"]
            cap_horn_min = gap_info["cap_horn_min"]
            if lc_horn_min[0] <= 0.0:
                errors.append(f"{label}@GRAD+100:horn_lc_collision({lc_horn_min[1]}={lc_horn_min[0]:.1f})")
            if cap_horn_min[0] <= 0.0:
                errors.append(f"{label}@GRAD+100:horn_cap_collision({cap_horn_min[1]}={cap_horn_min[0]:.1f})")

            coord_reports.append(
                {
                    "label": label,
                    "opsz": opsz_v,
                    "wght": wght_v,
                    "stems": stems,
                    "counters": counters,
                    "monotonic": monotonic,
                    "adv_ok": adv_mismatches == 0,
                    "kern_ok": kern_mismatches == 0,
                    "sbs_min_100": sbs_min,
                    "stk_min_100": stk_min,
                    "gap_info_100": gap_info,
                    "gap_over_100": gap_over,
                }
            )

    return {
        "is_vf": True,
        "path": path,
        "family": fam_id1,
        "subfamily": sub_id2,
        "ps_name": ps_id6,
        "version": ver_id5,
        "missing_vn": len(missing),
        "axes": fvar_axes,
        "hvar_nz": hvar_nz,
        "gvar_pp_nz": gvar_pp_nz,
        "stat_grad_ok": has_stat_grad_normal,
        "coord_reports": coord_reports,
        "errors": errors,
    }


def shape_advances(hb_font: hb.Font, text: str) -> List[int]:
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(hb_font, buf, {})
    return [pos.x_advance for pos in buf.glyph_positions]


def check_font(path: Path) -> Dict[str, object]:
    tt = TTFont(str(path))
    if "fvar" in tt:
        return check_variable_font(path)

    errors: List[str] = []
    errors.extend(check_no_literata_names(tt))

    cmap = tt.getBestCmap() or {}
    missing = [ch for ch in VN_REQUIRED_ALL if ord(ch) not in cmap]
    if missing:
        errors.append(f"missing_vn={len(missing)}({''.join(missing[:8])})")
    errors.extend(check_latin_vn_charset(tt, cmap))

    os2 = tt["OS/2"]
    win_asc = int(os2.usWinAscent)
    win_desc = int(os2.usWinDescent)
    max_y = -999999.0
    min_y = 999999.0
    worst_hi = ""
    worst_lo = ""

    glyph_order = tt.getGlyphOrder()
    if "glyf" in tt:
        glyf = tt["glyf"]
        for gn in glyph_order:
            g = glyf[gn]
            if g.numberOfContours != 0:
                if g.yMax > max_y:
                    max_y, worst_hi = float(g.yMax), gn
                if g.yMin < min_y:
                    min_y, worst_lo = float(g.yMin), gn

    gset = tt.getGlyphSet()
    for gn in glyph_order:
        bp = BoundsPen(gset)
        gset[gn].draw(bp)
        if bp.bounds is not None:
            _, y0, _, y1 = bp.bounds
            if y1 > max_y:
                max_y, worst_hi = float(y1), gn
            if y0 < min_y:
                min_y, worst_lo = float(y0), gn

    if max_y > win_asc:
        errors.append(f"yMax({max_y:.1f}:{worst_hi})>winAsc({win_asc})")
    if min_y < -win_desc:
        errors.append(f"yMin({min_y:.1f}:{worst_lo})<-winDesc(-{win_desc})")

    kern_pairs = -1
    if "kern" not in tt:
        errors.append("no_legacy_kern")
    else:
        fmt0_tables = [st for st in tt["kern"].kernTables if getattr(st, "format", None) == 0]
        if not fmt0_tables:
            errors.append("no_kern_fmt0")
            kern_pairs = 0
        else:
            kern_pairs = sum(len(st.kernTable) for st in fmt0_tables)
            if kern_pairs == 0:
                errors.append("kern_empty")
            elif kern_pairs > MAX_LEGACY_KERN:
                errors.append(f"kern_pairs({kern_pairs})>{MAX_LEGACY_KERN}")

    has_cpsp = False
    if "GPOS" in tt and tt["GPOS"].table.FeatureList:
        for fr in tt["GPOS"].table.FeatureList.FeatureRecord:
            if fr.FeatureTag == "cpsp":
                has_cpsp = True
                break
    if has_cpsp:
        errors.append("has_cpsp")

    panose_vals = [int(getattr(os2.panose, f)) for f in PANOSE_FIELDS]
    if not any(panose_vals):
        errors.append("panose_zero")

    fs_sel = int(os2.fsSelection)
    use_typo = bool(fs_sel & (1 << 7))
    if not use_typo:
        errors.append("USE_TYPO_METRICS_off")

    fam_id1 = get_name_str(tt, 1)
    sub_id2 = get_name_str(tt, 2)
    full_id4 = get_name_str(tt, 4)
    ps_id6 = get_name_str(tt, 6)
    mac_style = int(tt["head"].macStyle)
    weight_cls = int(os2.usWeightClass)
    italic_angle = float(tt["post"].italicAngle)
    caret_rise = int(tt["hhea"].caretSlopeRise)
    caret_run = int(tt["hhea"].caretSlopeRun)
    caret_offset = int(tt["hhea"].caretOffset)

    present_ids = {r.nameID for r in tt["name"].names}
    bad_ids = sorted(present_ids & {16, 17, 21, 22, 25})
    if bad_ids:
        errors.append(f"unexpected_nameIDs={bad_ids}")

    var_tables = [t for t in ("fvar", "gvar", "STAT", "avar", "MVAR") if t in tt]
    if var_tables:
        errors.append(f"var_tables={var_tables}")

    if sub_id2 not in EXPECTED_RIBBI:
        errors.append(f"bad_subfamily={sub_id2!r}")
    else:
        exp = EXPECTED_RIBBI[sub_id2]
        style_bits = fs_sel & ((1 << 0) | (1 << 5) | (1 << 6))
        if style_bits != exp["fs_style"]:
            errors.append(f"fsSelection={fs_sel:#x}_exp_style={exp['fs_style']:#x}")
        if (mac_style & 0x3) != exp["mac"]:
            errors.append(f"macStyle={mac_style:#x}_exp={exp['mac']:#x}")
        if weight_cls != exp["weight"]:
            errors.append(f"usWeightClass={weight_cls}_exp={exp['weight']}")
        is_italic = "Italic" in sub_id2
        if is_italic and italic_angle == 0.0:
            errors.append("italic_angle_zero")
        if (not is_italic) and italic_angle != 0.0:
            errors.append(f"roman_italic_angle={italic_angle}")
        if caret_rise <= 0:
            errors.append(f"caret_rise={caret_rise}")
        else:
            caret_deg = math.degrees(math.atan2(caret_run, caret_rise))
            if abs(caret_deg - (-italic_angle)) > 0.15:
                errors.append(f"caret_mismatch={caret_deg:.2f}vs{-italic_angle:.2f}")
            if (not is_italic) and (caret_run != 0 or caret_offset != 0):
                errors.append(f"roman_caret={caret_rise}/{caret_run}/{caret_offset}")

    blob = hb.Blob.from_file_path(str(path))
    face = hb.Face(blob)
    hb_font = hb.Font(face)
    upm = int(tt["head"].unitsPerEm)
    hb_font.scale = (upm, upm)

    nfd_mismatches = 0
    for s in NFD_TEST_STRINGS:
        nfc_s = unicodedata.normalize("NFC", s)
        nfd_s = unicodedata.normalize("NFD", s)
        adv_nfc = shape_advances(hb_font, nfc_s)
        adv_nfd = shape_advances(hb_font, nfd_s)
        if adv_nfc != adv_nfd:
            nfd_mismatches += 1
    if nfd_mismatches:
        errors.append(f"nfd_mismatch={nfd_mismatches}/{len(NFD_TEST_STRINGS)}")

    sbs_min_gap, sbs_errors = check_side_by_side_ink_gaps(tt, cmap, gset)
    if sbs_errors:
        errors.append(f"sbs_collision={','.join(sbs_errors[:6])}")

    stk_min_gap, stk_errors = check_stacked_ink_gaps(cmap, gset)
    if stk_errors:
        errors.append(f"stk_gap={','.join(stk_errors[:6])}")

    height_summary, height_over = check_height_targets(cmap, gset, fam_id1, sub_id2)
    gap_info, gap_over = check_spacing_gaps(hb_font, gset, glyph_order, sub_id2)

    sx_height = int(getattr(os2, "sxHeight", 0))
    bp_x = BoundsPen(gset)
    gset["x"].draw(bp_x)
    x_ymax = int(round(bp_x.bounds[3])) if bp_x.bounds else 0
    comfort_xh_ok = True
    if fam_id1 == "Cau Comfort" and sub_id2 == "Regular":
        if not (526 <= sx_height <= 530 and 526 <= x_ymax <= 530):
            comfort_xh_ok = False
            errors.append(f"comfort_xh={sx_height}/x={x_ymax}_not_in_526..530")

    return {
        "is_vf": False,
        "path": path,
        "family": fam_id1,
        "subfamily": sub_id2,
        "full_name": full_id4,
        "ps_name": ps_id6,
        "missing_vn": len(missing),
        "max_y": int(math.ceil(max_y)),
        "min_y": int(math.floor(min_y)),
        "win_asc": win_asc,
        "win_desc": win_desc,
        "hhea_asc": int(tt["hhea"].ascent),
        "hhea_desc": int(tt["hhea"].descent),
        "typo_asc": int(os2.sTypoAscender),
        "typo_desc": int(os2.sTypoDescender),
        "sx_height": sx_height,
        "x_ymax": x_ymax,
        "comfort_xh_ok": comfort_xh_ok,
        "kern_pairs": kern_pairs,
        "has_cpsp": has_cpsp,
        "panose": panose_vals,
        "use_typo": use_typo,
        "fs_sel": fs_sel,
        "mac_style": mac_style,
        "weight_cls": weight_cls,
        "italic_angle": italic_angle,
        "caret_rise": caret_rise,
        "caret_run": caret_run,
        "caret_offset": caret_offset,
        "nfd_ok": nfd_mismatches == 0,
        "sbs_min_gap": sbs_min_gap,
        "stk_min_gap": stk_min_gap,
        "height_summary": height_summary,
        "height_over": height_over,
        "gap_info": gap_info,
        "gap_over": gap_over,
        "errors": errors,
    }


def check_family_consistency(results: Sequence[Dict[str, object]]) -> List[str]:
    fam_groups: Dict[str, List[Dict[str, object]]] = defaultdict(list)
    for r in results:
        fam_groups[str(r["family"])].append(r)

    fam_errors: List[str] = []
    for fam, items in sorted(fam_groups.items()):
        subfamilies = [str(r["subfamily"]) for r in items]
        expected_set = set(EXPECTED_RIBBI.keys())
        if len(items) != 4 or set(subfamilies) != expected_set:
            fam_errors.append(
                f"Family {fam!r}: expected 4 RIBBI styles {sorted(expected_set)}, got {subfamilies}"
            )
        win_pairs = {(r["win_asc"], r["win_desc"]) for r in items}
        if len(win_pairs) != 1:
            fam_errors.append(f"Family {fam!r}: inconsistent usWin metrics across styles: {win_pairs}")
        v_metrics = {
            (r["hhea_asc"], r["hhea_desc"], r["typo_asc"], r["typo_desc"]) for r in items
        }
        if len(v_metrics) != 1:
            fam_errors.append(f"Family {fam!r}: inconsistent hhea/sTypo metrics across styles: {v_metrics}")
        ps_names = [str(r["ps_name"]) for r in items]
        if len(set(ps_names)) != len(ps_names):
            fam_errors.append(f"Family {fam!r}: duplicate PostScript names: {ps_names}")
    return fam_errors


def collect_fonts(targets: Sequence[Path]) -> List[Path]:
    fonts: List[Path] = []
    seen = set()
    for target in targets:
        if target.is_file():
            rp = target.resolve()
            if rp not in seen:
                seen.add(rp)
                fonts.append(target)
        elif target.is_dir():
            for p in sorted(target.rglob("*")):
                if p.is_file() and p.suffix.lower() in (".ttf", ".otf"):
                    rp = p.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        fonts.append(p)
    return fonts


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Check Vietnamese & e-reader compliance of static and variable TTF/OTF fonts.")
    parser.add_argument(
        "targets",
        nargs="*",
        type=Path,
        default=[Path("build/ttf")],
        help="Folder(s) (searched recursively) or font file(s) (default: build/ttf)",
    )
    args = parser.parse_args(argv)
    targets = args.targets if args.targets else [Path("build/ttf")]

    fonts = collect_fonts(targets)
    if not fonts:
        print(f"No .ttf/.otf fonts found in {', '.join(str(t) for t in targets)}", file=sys.stderr)
        return 2

    results = [check_font(p) for p in fonts]
    static_results = [r for r in results if not r.get("is_vf")]
    vf_results = [r for r in results if r.get("is_vf")]
    fam_errors = check_family_consistency(static_results) if static_results else []

    for r in static_results:
        status = "PASS" if not r["errors"] else "FAIL"
        rel = Path(r["path"]).name
        for t in targets:
            if t.is_dir():
                try:
                    rel = str(Path(r["path"]).relative_to(t))
                    break
                except ValueError:
                    pass
        hs = r["height_summary"]
        def fmt_h(k: str) -> str:
            y, _ch, lim = hs[k]
            return f"{y}/{lim}" if lim is not None else f"{y}/-"
        h_str = f"cS={fmt_h('cap_side')} cSt={fmt_h('cap_stack')} lS={fmt_h('lc_side')} lSt={fmt_h('lc_stack')}"
        gi = r["gap_info"]
        lc_m_g, lc_m_p = gi["lc_horn_min"]
        cp_m_g, cp_m_p = gi["cap_horn_min"]
        kp = gi["key_pairs"]
        gmeth = gi.get("method", "bbox")
        kp_str = (
            f"[{gmeth}] h_lc={lc_m_g:.0f}({lc_m_p}) h_uc={cp_m_g:.0f}({cp_m_p}) "
            f"ươ={kp['ươ'][0]:.0f} ơc={kp['ơc'][0]:.0f} "
            f"rn={kp['rn'][0]:.0f} cl={kp['cl'][0]:.0f} cb={kp['cb'][0]:.0f} vv={kp['vv'][0]:.0f}"
        )
        ital_str = (
            f" | ital={r['italic_angle']:.1f} caret={r['caret_rise']}/{r['caret_run']}/{r['caret_offset']}"
            if r["italic_angle"] != 0.0
            else ""
        )
        err_str = f" | ERR: {'; '.join(r['errors'])}" if r["errors"] else ""
        print(
            f"[{status}] {str(rel):34s} | vn={r['missing_vn']:2d} | xH={r['sx_height']}/{r['x_ymax']} | "
            f"y=[{r['min_y']:4d},{r['max_y']:4d}] win=[-{r['win_desc']},{r['win_asc']}] | "
            f"kern={r['kern_pairs']:5d} | nfd={'OK' if r['nfd_ok'] else 'BAD'} | "
            f"gap(sbs/stk)={r['sbs_min_gap']:4.1f}/{r['stk_min_gap']:4.1f}u | {h_str}{ital_str}{err_str}"
        )
        print(f"       gaps: {kp_str}")
        if r["height_over"]:
            print(f"       Height over-target: {', '.join(r['height_over'])}")
        if r["gap_over"]:
            print(f"       Gap over-target:    {' | '.join(r['gap_over'])}")

    for r in vf_results:
        status = "PASS" if not r["errors"] else "FAIL"
        ax_str = ",".join(f"{t}[{mn:g}..{df:g}..{mx:g}]" for t, (mn, df, mx) in r["axes"].items())
        err_str = f" | ERR: {'; '.join(r['errors'])}" if r["errors"] else ""
        print(
            f"[{status}] [VF] {Path(r['path']).name:28s} | fam={r['family']!r} ps={r['ps_name']} | "
            f"{r['version']} | vn={r['missing_vn']} | HVAR_grad_nz={r['hvar_nz']} gvar_pp_nz={r['gvar_pp_nz']} | "
            f"STAT_GRAD={'OK' if r['stat_grad_ok'] else 'BAD'} | {ax_str}{err_str}"
        )
        for cr in r["coord_reports"]:
            st_s = " ".join(f"{gv:+g}:{cr['stems'][gv]:.1f}" for gv in GRAD_TEST_VALUES)
            cn_s = " ".join(f"{gv:+g}:{cr['counters'][gv]:.1f}" for gv in GRAD_TEST_VALUES)
            gi = cr["gap_info_100"]
            lc_g, lc_p = gi["lc_horn_min"]
            uc_g, uc_p = gi["cap_horn_min"]
            kp = gi["key_pairs"]
            print(
                f"       {cr['label']:18s} (opsz={cr['opsz']}, wght={int(cr['wght'])}) | "
                f"adv={'OK' if cr['adv_ok'] else 'BAD'} kern={'OK' if cr['kern_ok'] else 'BAD'} mono={'OK' if cr['monotonic'] else 'BAD'}"
            )
            print(f"         n_stem:    {st_s}")
            print(f"         o_counter: {cn_s}")
            print(
                f"         @GRAD+100: sbs={cr['sbs_min_100']:.1f}u stk={cr['stk_min_100']:.1f}u "
                f"[{gi['method']}] h_lc={lc_g:.0f}({lc_p}) h_uc={uc_g:.0f}({uc_p}) "
                f"ươ={kp['ươ'][0]:.0f} ưc={kp['ưc'][0]:.0f} ơc={kp['ơc'][0]:.0f}"
            )
            if cr["gap_over_100"]:
                print(f"         @GRAD+100 gap notes: {' | '.join(cr['gap_over_100'])}")

    for fe in fam_errors:
        print(f"[FAIL] FAMILY: {fe}")

    n_pass = sum(1 for r in results if not r["errors"])
    n_fail = len(results) - n_pass
    parts = [f"{n_pass}/{len(results)} fonts passed ({len(static_results)} static, {len(vf_results)} VF, {n_fail} failures, {len(fam_errors)} family RIBBI errors)"]
    if static_results:
        min_sbs_all = min(r["sbs_min_gap"] for r in static_results)
        min_stk_all = min(r["stk_min_gap"] for r in static_results)
        n_h_fonts = sum(1 for r in static_results if r["height_over"])
        n_g_fonts = sum(1 for r in static_results if r["gap_over"])
        parts.append(
            f"static min sbs/stk={min_sbs_all:.1f}/{min_stk_all:.1f}u, "
            f"height notes={n_h_fonts}/{len(static_results)}, gap notes={n_g_fonts}/{len(static_results)}"
        )
    if vf_results:
        all_cr = [cr for r in vf_results for cr in r["coord_reports"]]
        if all_cr:
            vf_sbs = min(cr["sbs_min_100"] for cr in all_cr)
            vf_stk = min(cr["stk_min_100"] for cr in all_cr)
            vf_hlc = min((cr["gap_info_100"]["lc_horn_min"][0], cr["gap_info_100"]["lc_horn_min"][1], cr["label"]) for cr in all_cr)
            vf_huc = min((cr["gap_info_100"]["cap_horn_min"][0], cr["gap_info_100"]["cap_horn_min"][1], cr["label"]) for cr in all_cr)
            parts.append(
                f"VF@GRAD+100 min sbs/stk={vf_sbs:.1f}/{vf_stk:.1f}u, "
                f"worst horn lc={vf_hlc[0]:.0f}({vf_hlc[1]}@{vf_hlc[2]}) uc={vf_huc[0]:.0f}({vf_huc[1]}@{vf_huc[2]})"
            )
    print("Summary: " + "; ".join(parts) + ".")
    return 0 if (n_fail == 0 and not fam_errors) else 1


if __name__ == "__main__":
    raise SystemExit(main())
