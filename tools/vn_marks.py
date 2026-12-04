#!/usr/bin/env python3
"""
Rule-based Vietnamese double-diacritic placement across all 16 Cau UFO masters
(8 Roman + 8 Italic), plus NFD ccmp ligature glyphs & features.fea consistency.

Rules are stored in sources/config/vn_marks.json (one value per rule, not per master).
Each master's offsets are computed from that master's own mark/base bounds and outlines,
so the script stays interpolation-compatible and idempotent on already-processed sources.

Usage:
  python tools/vn_marks.py
  python tools/vn_marks.py --config sources/config/vn_marks.json --ufo-root sources/ufo
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import pathops
import ufoLib2
from fontTools.misc.transform import Identity, Transform
from fontTools.pens.basePen import BasePen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.transformPen import TransformPen
from ufoLib2.objects import Anchor, Component, Glyph

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


# ---------------------------------------------------------------------------
# Target composite specifications (48 precomposed glyphs per master)
# ---------------------------------------------------------------------------

# (glyph_name, base_glyph, base_mark_kind, tone_kind, case_kind)
# base_mark_kind: "circumflex" | "breve"
# tone_kind: "acute" | "grave" | "hook" | "tilde"
# case_kind: "cap" | "lc" | "sc"
TARGET_GLYPHS: List[Tuple[str, str, str, str, str]] = [
    # Side-by-side: Caps (9)
    ("Acircumflexacute", "A", "circumflex", "acute", "cap"),
    ("Acircumflexgrave", "A", "circumflex", "grave", "cap"),
    ("Acircumflexhookabove", "A", "circumflex", "hook", "cap"),
    ("Ecircumflexacute", "E", "circumflex", "acute", "cap"),
    ("Ecircumflexgrave", "E", "circumflex", "grave", "cap"),
    ("Ecircumflexhookabove", "E", "circumflex", "hook", "cap"),
    ("Ocircumflexacute", "O", "circumflex", "acute", "cap"),
    ("Ocircumflexgrave", "O", "circumflex", "grave", "cap"),
    ("Ocircumflexhookabove", "O", "circumflex", "hook", "cap"),
    # Side-by-side: Lowercase (9)
    ("acircumflexacute", "a", "circumflex", "acute", "lc"),
    ("acircumflexgrave", "a", "circumflex", "grave", "lc"),
    ("acircumflexhookabove", "a", "circumflex", "hook", "lc"),
    ("ecircumflexacute", "e", "circumflex", "acute", "lc"),
    ("ecircumflexgrave", "e", "circumflex", "grave", "lc"),
    ("ecircumflexhookabove", "e", "circumflex", "hook", "lc"),
    ("ocircumflexacute", "o", "circumflex", "acute", "lc"),
    ("ocircumflexgrave", "o", "circumflex", "grave", "lc"),
    ("ocircumflexhookabove", "o", "circumflex", "hook", "lc"),
    # Side-by-side: Small caps (9)
    ("acircumflexacute.sc", "a.sc", "circumflex", "acute", "sc"),
    ("acircumflexgrave.sc", "a.sc", "circumflex", "grave", "sc"),
    ("acircumflexhookabove.sc", "a.sc", "circumflex", "hook", "sc"),
    ("ecircumflexacute.sc", "e.sc", "circumflex", "acute", "sc"),
    ("ecircumflexgrave.sc", "e.sc", "circumflex", "grave", "sc"),
    ("ecircumflexhookabove.sc", "e.sc", "circumflex", "hook", "sc"),
    ("ocircumflexacute.sc", "o.sc", "circumflex", "acute", "sc"),
    ("ocircumflexgrave.sc", "o.sc", "circumflex", "grave", "sc"),
    ("ocircumflexhookabove.sc", "o.sc", "circumflex", "hook", "sc"),
    # Compact stacks: circumflex + tilde (9)
    ("Acircumflextilde", "A", "circumflex", "tilde", "cap"),
    ("Ecircumflextilde", "E", "circumflex", "tilde", "cap"),
    ("Ocircumflextilde", "O", "circumflex", "tilde", "cap"),
    ("acircumflextilde", "a", "circumflex", "tilde", "lc"),
    ("ecircumflextilde", "e", "circumflex", "tilde", "lc"),
    ("ocircumflextilde", "o", "circumflex", "tilde", "lc"),
    ("acircumflextilde.sc", "a.sc", "circumflex", "tilde", "sc"),
    ("ecircumflextilde.sc", "e.sc", "circumflex", "tilde", "sc"),
    ("ocircumflextilde.sc", "o.sc", "circumflex", "tilde", "sc"),
    # Compact stacks: breve + any tone (12)
    ("Abreveacute", "A", "breve", "acute", "cap"),
    ("Abrevegrave", "A", "breve", "grave", "cap"),
    ("Abrevehookabove", "A", "breve", "hook", "cap"),
    ("Abrevetilde", "A", "breve", "tilde", "cap"),
    ("abreveacute", "a", "breve", "acute", "lc"),
    ("abrevegrave", "a", "breve", "grave", "lc"),
    ("abrevehookabove", "a", "breve", "hook", "lc"),
    ("abrevetilde", "a", "breve", "tilde", "lc"),
    ("abreveacute.sc", "a.sc", "breve", "acute", "sc"),
    ("abrevegrave.sc", "a.sc", "breve", "grave", "sc"),
    ("abrevehookabove.sc", "a.sc", "breve", "hook", "sc"),
    ("abrevetilde.sc", "a.sc", "breve", "tilde", "sc"),
]

# 16 NFD mark ligature glyphs (8 lowercase + 8 uppercase .case)
# (lig_name, ccmp_m1, ccmp_m2, base_mark_kind, tone_kind, is_case, comp_m1, comp_m2)
CCMP_LIGATURES: List[Tuple[str, str, str, str, str, bool, str, str]] = [
    ("circumflexcomb_acutecomb", "circumflexcomb", "acutecomb", "circumflex", "acute", False, "circumflex", "acute.case"),
    ("circumflexcomb_gravecomb", "circumflexcomb", "gravecomb", "circumflex", "grave", False, "circumflex", "grave.case"),
    ("circumflexcomb_hookabovecomb", "circumflexcomb", "hookabovecomb", "circumflex", "hook", False, "circumflex", "hook.case"),
    ("circumflexcomb_tildecomb", "circumflexcomb", "tildecomb", "circumflex", "tilde", False, "circumflex", "tilde.case"),
    ("brevecomb_acutecomb", "brevecomb", "acutecomb", "breve", "acute", False, "breve", "acute.case"),
    ("brevecomb_gravecomb", "brevecomb", "gravecomb", "breve", "grave", False, "breve", "grave.case"),
    ("brevecomb_hookabovecomb", "brevecomb", "hookabovecomb", "breve", "hook", False, "breve", "hook.case"),
    ("brevecomb_tildecomb", "brevecomb", "tildecomb", "breve", "tilde", False, "breve", "tilde.case"),
    ("circumflexcomb_acutecomb.case", "circumflexcomb", "acutecomb", "circumflex", "acute", True, "circumflex.case", "acute.case"),
    ("circumflexcomb_gravecomb.case", "circumflexcomb", "gravecomb", "circumflex", "grave", True, "circumflex.case", "grave.case"),
    ("circumflexcomb_hookabovecomb.case", "circumflexcomb", "hookabovecomb", "circumflex", "hook", True, "circumflex.case", "hook.case"),
    ("circumflexcomb_tildecomb.case", "circumflexcomb", "tildecomb", "circumflex", "tilde", True, "circumflex.case", "tilde.case"),
    ("brevecomb_acutecomb.case", "brevecomb", "acutecomb", "breve", "acute", True, "breve.case", "acute.case"),
    ("brevecomb_gravecomb.case", "brevecomb", "gravecomb", "breve", "grave", True, "breve.case", "grave.case"),
    ("brevecomb_hookabovecomb.case", "brevecomb", "hookabovecomb", "breve", "hook", True, "breve.case", "hook.case"),
    ("brevecomb_tildecomb.case", "brevecomb", "tildecomb", "breve", "tilde", True, "breve.case", "tilde.case"),
]

BASE_MARK_NAMES = {"circumflex", "circumflex.case", "circumflexcomb", "breve", "breve.case", "brevecomb"}
TONE_MARK_NAMES = {
    "acute", "acute.case", "grave", "grave.case",
    "hook", "hook.case", "hook.case.stack", "hookabovecomb", "hookabovecomb.stack",
    "tilde", "tilde.case", "tilde.case.stack", "tildecomb", "tildecomb.stack",
}
LIG_MARK_NAMES = {"circumflexcomb_hookabovecomb", "circumflexcomb_hookabovecomb.case"}


# ---------------------------------------------------------------------------
# Geometry & outline-distance helpers
# ---------------------------------------------------------------------------

class FlattenPen(BasePen):
    """Flattens cubic/quadratic glyph contours into polylines."""

    def __init__(self, glyph_set, steps: int = 14):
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


def glyph_to_path(ufo: ufoLib2.Font, gname: str, transform: Transform = Identity) -> pathops.Path:
    p_raw = pathops.Path()
    ufo[gname].draw(p_raw.getPen(glyphSet=ufo))
    if transform == Identity:
        return p_raw
    p = pathops.Path()
    tp = TransformPen(p.getPen(), transform)
    p_raw.draw(tp)
    return p


def contour_to_path(contour, dx: float = 0.0, dy: float = 0.0) -> pathops.Path:
    p = pathops.Path()
    if dx == 0.0 and dy == 0.0:
        contour.draw(p.getPen())
    else:
        tp = TransformPen(p.getPen(), Identity.translate(dx, dy))
        contour.draw(tp)
    return p


def translate_path(p: pathops.Path, dx: float, dy: float) -> pathops.Path:
    out = pathops.Path()
    tp = TransformPen(out.getPen(), Identity.translate(dx, dy))
    p.draw(tp)
    return out


def path_bounds(p: pathops.Path) -> Tuple[float, float, float, float]:
    bp = BoundsPen(None)
    p.draw(bp)
    if bp.bounds is None:
        return (0.0, 0.0, 0.0, 0.0)
    return tuple(float(v) for v in bp.bounds)  # type: ignore


def glyph_bounds(ufo: ufoLib2.Font, gname: str) -> Tuple[float, float, float, float]:
    bp = BoundsPen(ufo)
    ufo[gname].draw(bp)
    if bp.bounds is None:
        return (0.0, 0.0, 0.0, 0.0)
    return tuple(float(v) for v in bp.bounds)  # type: ignore


def flatten_path(p: pathops.Path, steps: int = 14) -> List[List[Tuple[float, float]]]:
    fp = FlattenPen(None, steps=steps)
    p.draw(fp)
    return fp.contours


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


def min_ink_distance(p1: pathops.Path, p2: pathops.Path) -> float:
    """Exact-ish minimum Euclidean distance between two outline paths (0.0 if overlapping)."""
    inter = pathops.Path()
    pathops.intersection([p1], [p2], inter.getPen())
    if len(inter) > 0:
        return 0.0
    c1 = flatten_path(p1, steps=12)
    c2 = flatten_path(p2, steps=12)
    pts1 = [pt for c in c1 for pt in c]
    pts2 = [pt for c in c2 for pt in c]
    best = 1e18
    for c in c1:
        n = len(c)
        for i in range(n):
            ax, ay = c[i]
            bx, by = c[(i + 1) % n]
            for px, py in pts2:
                d2 = _seg_dist_sq(px, py, ax, ay, bx, by)
                if d2 < best:
                    best = d2
    for c in c2:
        n = len(c)
        for i in range(n):
            ax, ay = c[i]
            bx, by = c[(i + 1) % n]
            for px, py in pts1:
                d2 = _seg_dist_sq(px, py, ax, ay, bx, by)
                if d2 < best:
                    best = d2
    return math.sqrt(best)


def x_extents_at_y(contours: Sequence[Sequence[Tuple[float, float]]], y_target: float) -> Optional[Tuple[float, float]]:
    xs: List[float] = []
    for c in contours:
        n = len(c)
        for i in range(n):
            x0, y0 = c[i]
            x1, y1 = c[(i + 1) % n]
            if (y0 <= y_target <= y1) or (y1 <= y_target <= y0):
                if abs(y1 - y0) > 1e-6:
                    u = (y_target - y0) / (y1 - y0)
                    xs.append(x0 + u * (x1 - x0))
                else:
                    xs.extend([x0, x1])
    if not xs:
        return None
    return (min(xs), max(xs))


def min_horizontal_gap_in_band(
    c_left: Sequence[Sequence[Tuple[float, float]]],
    c_right: Sequence[Sequence[Tuple[float, float]]],
    y_lo: float,
    y_hi: float,
    samples: int = 12,
) -> Optional[float]:
    """Minimum horizontal gap (right.xMin - left.xMax) across scanlines in [y_lo, y_hi]."""
    gaps: List[float] = []
    for i in range(samples + 1):
        y = y_lo + (y_hi - y_lo) * (i / samples)
        el = x_extents_at_y(c_left, y)
        er = x_extents_at_y(c_right, y)
        if el is not None and er is not None:
            gaps.append(er[0] - el[1])
    return min(gaps) if gaps else None


def bottom_band_cx(p: pathops.Path, band_frac: float) -> float:
    cs = flatten_path(p, steps=16)
    pts = [pt for c in cs for pt in c]
    ys = [pt[1] for pt in pts]
    ymin, ymax = min(ys), max(ys)
    cutoff = ymin + band_frac * (ymax - ymin)
    xs = [pt[0] for pt in pts if pt[1] <= cutoff]
    if not xs:
        b = path_bounds(p)
        return 0.5 * (b[0] + b[2])
    return 0.5 * (min(xs) + max(xs))


def get_anchor(ufo: ufoLib2.Font, gname: str, name: str) -> Optional[Tuple[float, float]]:
    for a in ufo[gname].anchors:
        if a.name == name:
            return (float(a.x), float(a.y))
    return None


def set_anchor(glyph: Glyph, name: str, x: float, y: float) -> None:
    rx, ry = int(round(x)), int(round(y))
    for a in glyph.anchors:
        if a.name == name:
            a.x = rx
            a.y = ry
            return
    glyph.anchors.append(Anchor(x=rx, y=ry, name=name))


# ---------------------------------------------------------------------------
# Rule solvers (per-pair relative placement)
# ---------------------------------------------------------------------------

def solve_side_by_side_pair(
    p_circ: pathops.Path,
    p_tone: pathops.Path,
    tone_kind: str,
    is_cap: bool,
    cfg: dict,
) -> Tuple[float, float, float]:
    """
    Given circumflex path p_circ and tone path p_tone (at their own natural coordinates),
    return (rel_dx, rel_dy, shift_left):
      - tone translated by (rel_dx, rel_dy) sits on the right shoulder of p_circ
      - shift_left is the leftward optical centering shift for the whole pair
    """
    scfg = cfg["side_by_side"]
    y_frac_map = scfg["cap_y_frac"] if is_cap else scfg["lc_y_frac"]
    y_frac = float(y_frac_map[tone_kind])
    target_ink_gap = float(scfg["ink_gap"])
    target_h_gap = float(scfg["bottom_edge_h_gap"])
    band_frac = float(scfg["bottom_edge_band_frac"])
    shift_ratio = min(float(scfg["center_shift_ratio"]), float(scfg["max_shift_ratio"]))

    bc = path_bounds(p_circ)
    bt0 = path_bounds(p_tone)
    ch = bc[3] - bc[1]
    th = bt0[3] - bt0[1]

    # Target tone bottom at y_frac of circumflex height
    target_tone_ymin = bc[1] + y_frac * ch
    rel_dy = target_tone_ymin - bt0[1]
    p_tone_y = translate_path(p_tone, 0.0, rel_dy)
    c_circ = flatten_path(p_circ, steps=14)
    c_tone_y = flatten_path(p_tone_y, steps=14)

    y_band_lo = target_tone_ymin + 1.0
    y_band_hi = min(bc[3] - 1.0, target_tone_ymin + band_frac * th)

    def ok(dx: float) -> bool:
        pt = translate_path(p_tone_y, dx, 0.0)
        if min_ink_distance(p_circ, pt) < target_ink_gap:
            return False
        if y_band_hi > y_band_lo:
            c_t = [[(x + dx, y) for x, y in cont] for cont in c_tone_y]
            hgap = min_horizontal_gap_in_band(c_circ, c_t, y_band_lo, y_band_hi, samples=10)
            if hgap is not None and hgap < target_h_gap:
                return False
        return True

    # Start clearly to the right of circumflex, scan left to tightest valid dx
    hi = (bc[2] - bt0[0]) + max(target_ink_gap, target_h_gap) + 50.0
    x = hi
    min_x = bc[0] - bt0[0]
    while x > min_x:
        if not ok(x):
            break
        hi = x
        x -= 8.0
    lo = x
    for _ in range(14):
        mid = 0.5 * (lo + hi)
        if ok(mid):
            hi = mid
        else:
            lo = mid

    # Round outward to integer so ink gap never shrinks below target
    rel_dx = float(math.ceil(hi))
    rel_dy = float(round(rel_dy))

    bt_final = path_bounds(translate_path(p_tone, rel_dx, rel_dy))
    overhang = max(0.0, bt_final[2] - bc[2])
    shift_left = float(round(shift_ratio * overhang))
    return rel_dx, rel_dy, shift_left


def solve_stacked_pair(
    p_base_mark: pathops.Path,
    p_tone: pathops.Path,
    base_mark_kind: str,
    tone_kind: str,
    slant_tan: float,
    cfg: dict,
) -> Tuple[float, float]:
    """
    Return (rel_dx, rel_dy) placing p_tone cleanly above p_base_mark with ink gap = stacked.ink_gap.
    """
    stcfg = cfg["stacked"]
    target_gap = float(stcfg["ink_gap"])

    b1 = path_bounds(p_base_mark)
    b2 = path_bounds(p_tone)
    cx1 = 0.5 * (b1[0] + b1[2])
    cy1 = 0.5 * (b1[1] + b1[3])

    # Horizontal alignment rule per combination, plus the exact Y coordinate
    # (y_ref2_local) on p_tone where that horizontal anchor point is measured.
    cy2 = 0.5 * (b2[1] + b2[3])
    if base_mark_kind == "breve" and tone_kind in ("acute", "grave"):
        # Blend bbox center and narrow bottom tip so the mark sits centered in the breve bowl
        tip_frac = float(stcfg["breve_tip_band_frac"])
        tip_cx = bottom_band_cx(p_tone, tip_frac)
        bbox_cx = 0.5 * (b2[0] + b2[2])
        w_tip = float(stcfg.get("breve_tip_align_weight", 0.45))
        dx_upright = cx1 - ((1.0 - w_tip) * bbox_cx + w_tip * tip_cx)
        y_tip = b2[1] + 0.5 * tip_frac * (b2[3] - b2[1])
        y_ref2_local = (1.0 - w_tip) * cy2 + w_tip * y_tip
    elif base_mark_kind == "breve" and tone_kind == "hook":
        # Align hook's lower stem into the breve bowl with optional small optical right nudge
        stem_frac = float(stcfg["breve_hook_stem_band_frac"])
        stem_cx = bottom_band_cx(p_tone, stem_frac)
        dx_upright = (cx1 - stem_cx) + float(stcfg["breve_hook_x_nudge"])
        y_ref2_local = b2[1] + 0.5 * stem_frac * (b2[3] - b2[1])
    else:
        # Center tilde over circumflex or breve
        dx_upright = cx1 - 0.5 * (b2[0] + b2[2])
        y_ref2_local = cy2

    # Estimate vertical offset of the aligned reference point for italic slant follow-through
    approx_dy = (b1[3] + target_gap) - b2[1]
    approx_yref2 = y_ref2_local + approx_dy
    slant_dx = slant_tan * (approx_yref2 - cy1)
    rel_dx = float(round(dx_upright + slant_dx))

    # Scan downward from clearly separated height until ink distance < target_gap
    hi = (b1[3] - b2[1]) + target_gap + 80.0
    y = hi
    min_y = (b1[1] - b2[1]) - 80.0
    while y > min_y:
        if min_ink_distance(p_base_mark, translate_path(p_tone, rel_dx, y)) < target_gap:
            break
        hi = y
        y -= 8.0
    lo = y
    for _ in range(14):
        mid = 0.5 * (lo + hi)
        if min_ink_distance(p_base_mark, translate_path(p_tone, rel_dx, mid)) >= target_gap:
            hi = mid
        else:
            lo = mid

    # Refine slant_dx once with actual dy if slant is significant (> 1 deg)
    rel_dy = float(math.ceil(hi))
    if abs(slant_tan) > 0.02:
        actual_yref2 = y_ref2_local + rel_dy
        rel_dx2 = float(round(dx_upright + slant_tan * (actual_yref2 - cy1)))
        if rel_dx2 != rel_dx:
            rel_dx = rel_dx2
            hi2 = rel_dy + 40.0
            y2 = hi2
            while y2 > rel_dy - 40.0:
                if min_ink_distance(p_base_mark, translate_path(p_tone, rel_dx, y2)) < target_gap:
                    break
                hi2 = y2
                y2 -= 4.0
            lo2 = y2
            for _ in range(12):
                mid = 0.5 * (lo2 + hi2)
                if min_ink_distance(p_base_mark, translate_path(p_tone, rel_dx, mid)) >= target_gap:
                    hi2 = mid
                else:
                    lo2 = mid
            rel_dy = float(math.ceil(hi2))

    return rel_dx, rel_dy


# ---------------------------------------------------------------------------
# features.fea update (NFD ccmp + case consistency, idempotent)
# ---------------------------------------------------------------------------

NEW_CCMP_RULES = [
    ("circumflexcomb", "acutecomb", "circumflexcomb_acutecomb"),
    ("circumflexcomb", "gravecomb", "circumflexcomb_gravecomb"),
    ("circumflexcomb", "hookabovecomb", "circumflexcomb_hookabovecomb"),
    ("circumflexcomb", "tildecomb", "circumflexcomb_tildecomb"),
    ("brevecomb", "acutecomb", "brevecomb_acutecomb"),
    ("brevecomb", "gravecomb", "brevecomb_gravecomb"),
    ("brevecomb", "hookabovecomb", "brevecomb_hookabovecomb"),
    ("brevecomb", "tildecomb", "brevecomb_tildecomb"),
]

ALL_LIG_LC = [r[2] for r in NEW_CCMP_RULES]
ALL_LIG_CASE = [f"{r[2]}.case" for r in NEW_CCMP_RULES]


def update_features_fea(fea_text: str) -> str:
    """
    Idempotently update feature ccmp and feature case so all 8 Vietnamese double-mark
    decomposed sequences form ccmp ligatures and map to .case over @Uppercase.
    """
    # 1. Build canonical ccmp_DFLT_1 lookup
    dflt_lines = ["lookup ccmp_DFLT_1 {", "\tlookupflag 0;"]
    for m1, m2, lig in NEW_CCMP_RULES:
        dflt_lines.append(f"\tsub {m1} {m2} by {lig};")
    dflt_lines.append("} ccmp_DFLT_1;")
    dflt_block = "\n".join(dflt_lines)

    if re.search(r"lookup ccmp_DFLT_1\s*\{.*?\}\s*ccmp_DFLT_1;", fea_text, flags=re.DOTALL):
        fea_text = re.sub(
            r"lookup ccmp_DFLT_1\s*\{.*?\}\s*ccmp_DFLT_1;",
            dflt_block,
            fea_text,
            count=1,
            flags=re.DOTALL,
        )
    else:
        fea_text = re.sub(
            r"(feature ccmp\s*\{\s*\n)",
            r"\1" + dflt_block + "\n\n",
            fea_text,
            count=1,
        )

    # 2. Ensure all 8 lowercase ligatures are in @CombiningTopAccents (so UseMarkFilteringSet sees them!)
    def add_to_class(text: str, cls_name: str, items: Sequence[str]) -> str:
        pat = rf"(@{cls_name}\s*=\s*\[)([^\]]*)(\];)"
        m = re.search(pat, text)
        if not m:
            raise ValueError(f"Could not find class @{cls_name} in features.fea")
        existing = m.group(2).split()
        updated = list(existing)
        for it in items:
            if it not in updated:
                updated.append(it)
        replacement = m.group(1) + " ".join(updated) + m.group(3)
        return text[: m.start()] + replacement + text[m.end() :]

    fea_text = add_to_class(fea_text, "CombiningTopAccents", ALL_LIG_LC)

    # 3. Synchronize @Markscomb and @MarkscombCase in exact 1-to-1 order!
    m_lc = re.search(r"(@Markscomb\s*=\s*\[)([^\]]*)(\];)", fea_text)
    m_cs = re.search(r"(@MarkscombCase\s*=\s*\[)([^\]]*)(\];)", fea_text)
    if not m_lc or not m_cs:
        raise ValueError("Could not find @Markscomb / @MarkscombCase in features.fea")
    lc_list = m_lc.group(2).split()
    cs_list = m_cs.group(2).split()
    if len(lc_list) != len(cs_list):
        raise ValueError(f"@Markscomb ({len(lc_list)}) != @MarkscombCase ({len(cs_list)})")

    for lig_lc, lig_cs in zip(ALL_LIG_LC, ALL_LIG_CASE):
        if lig_lc not in lc_list:
            lc_list.append(lig_lc)
            cs_list.append(lig_cs)
        else:
            idx = lc_list.index(lig_lc)
            if cs_list[idx] != lig_cs:
                raise ValueError(f"Mismatched @MarkscombCase at {idx}: {cs_list[idx]} != {lig_cs}")

    # Replace @Markscomb and @MarkscombCase
    fea_text = re.sub(
        r"(@Markscomb\s*=\s*\[)[^\]]*(\];)",
        r"\1" + " ".join(lc_list) + r"\2",
        fea_text,
        count=1,
    )
    fea_text = re.sub(
        r"(@MarkscombCase\s*=\s*\[)[^\]]*(\];)",
        r"\1" + " ".join(cs_list) + r"\2",
        fea_text,
        count=1,
    )

    # 4. Ensure feature case also maps all 8 ligatures -> .case
    m_case = re.search(r"(feature case\s*\{)(.*?)(\}\s*case;)", fea_text, flags=re.DOTALL)
    if m_case:
        body = m_case.group(2)
        adds = []
        for lig_lc, lig_cs in zip(ALL_LIG_LC, ALL_LIG_CASE):
            rule_line = f"sub {lig_lc} by {lig_cs};"
            if rule_line not in body:
                adds.append(rule_line)
        if adds:
            anchor_str = "sub circumflex by circumflex.case;"
            if anchor_str in body:
                body = body.replace(anchor_str, anchor_str + "\n" + "\n".join(adds), 1)
            else:
                body = body.rstrip() + "\n" + "\n".join(adds) + "\n"
            fea_text = fea_text[: m_case.start(2)] + body + fea_text[m_case.end(2) :]

    return fea_text


# ---------------------------------------------------------------------------
# Optional backup helper (once, never overwrite)
# ---------------------------------------------------------------------------

def backup_ufo_once(ufo_path: Path, backup_root: Path, family_sub: str) -> bool:
    dst = backup_root / family_sub / ufo_path.name
    if dst.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ufo_path, dst)
    return True


# ---------------------------------------------------------------------------
# Per-master processing
# ---------------------------------------------------------------------------

def process_master(
    ufo_path: Path,
    family_sub: str,
    cfg: dict,
) -> Tuple[List[dict], int]:
    """
    Update Vietnamese double-mark offsets, anchors, NFD ccmp ligature glyphs,
    mkmk top anchors, and features.fea in one UFO master.
    Returns (report_rows, n_edited_glyphs).
    """
    ufo = ufoLib2.Font.open(ufo_path, lazy=True)
    italic_angle = float(ufo.info.italicAngle or 0.0)
    slant_tan = math.tan(math.radians(-italic_angle))
    top_clear = float(cfg["anchors"]["top_clearance"])
    max_right_ovh = float(cfg["side_by_side"]["max_right_overhang"])
    max_right_ovh_st = float(cfg["stacked"]["max_right_overhang"])

    # Cache solved relative offsets per (m1_name, m1_mat, m2_name, m2_mat, base_mark_kind, tone_kind, is_cap)
    pair_cache: Dict[tuple, Tuple[float, float, float]] = {}

    def get_pair_solution(
        m1_name: str,
        m1_mat: Tuple[float, float, float, float],
        m2_name: str,
        m2_mat: Tuple[float, float, float, float],
        base_mark_kind: str,
        tone_kind: str,
        is_cap: bool,
    ) -> Tuple[float, float, float]:
        key = (m1_name, m1_mat, m2_name, m2_mat, base_mark_kind, tone_kind, is_cap)
        if key not in pair_cache:
            p1 = glyph_to_path(ufo, m1_name, Transform(*m1_mat, 0, 0))
            p2 = glyph_to_path(ufo, m2_name, Transform(*m2_mat, 0, 0))
            if base_mark_kind == "circumflex" and tone_kind in ("acute", "grave", "hook"):
                rel_dx, rel_dy, shift_left = solve_side_by_side_pair(p1, p2, tone_kind, is_cap, cfg)
            else:
                rel_dx, rel_dy = solve_stacked_pair(p1, p2, base_mark_kind, tone_kind, slant_tan, cfg)
                shift_left = 0.0
            pair_cache[key] = (rel_dx, rel_dy, shift_left)
        return pair_cache[key]

    report_rows: List[dict] = []
    edited_glyphs = 0

    # ------------------------------------------------------------------
    # Step 1: Build / update the 16 NFD ccmp mark ligature glyphs FIRST
    # (Roman's *circumflexhookabove glyphs reference circumflexcomb_hookabovecomb(.case)!)
    # ------------------------------------------------------------------
    glyph_order = list(ufo.lib.get("public.glyphOrder", []))
    ot_cats = dict(ufo.lib.get("public.openTypeCategories", {}))
    id_mat = (1.0, 0.0, 0.0, 1.0)
    cap_h = float(ufo.info.capHeight or 700.0)
    a_ymax = glyph_bounds(ufo, "a")[3] if "a" in ufo else float(ufo.info.xHeight or 507.0) + 14.0
    cap_base_max_gap = cfg["stacked"].get("cap_base_max_gap")
    lc_base_max_gap = cfg["stacked"].get("lc_base_max_gap")
    stack_cfg = cfg.get("stack_marks", {})
    use_stack_ccmp = bool(stack_cfg.get("use_stack_in_ccmp", True))
    use_hook_stack_cap_sbs = bool(stack_cfg.get("use_hook_stack_in_cap_side_by_side", True))

    def compute_stack_base_dy(m1_name: str, is_cap_stack: bool, is_lc_stack: bool) -> float:
        if is_cap_stack and cap_base_max_gap is not None:
            b1 = glyph_bounds(ufo, m1_name)
            return min(0.0, float(round((cap_h + float(cap_base_max_gap)) - b1[1])))
        if is_lc_stack and lc_base_max_gap is not None:
            b1 = glyph_bounds(ufo, m1_name)
            # Measure natural bottom on 'a' (relative to _top vs a.top)
            m1_t = get_anchor(ufo, m1_name, "_top")
            a_t = get_anchor(ufo, "a", "top")
            nat_ymin = b1[1] + ((a_t[1] - m1_t[1]) if (m1_t and a_t) else 0.0)
            return min(0.0, float(round((a_ymax + float(lc_base_max_gap)) - nat_ymin)))
        return 0.0

    def resolve_ccmp_tone_mark(comp_m2: str, bm_kind: str, t_kind: str, is_case: bool) -> str:
        is_stacked = not (bm_kind == "circumflex" and t_kind in ("acute", "grave", "hook"))
        if use_stack_ccmp and is_stacked and t_kind in ("hook", "tilde"):
            cand = f"{comp_m2}.stack"
            if cand in ufo:
                return cand
        if use_hook_stack_cap_sbs and is_case and bm_kind == "circumflex" and t_kind == "hook":
            cand = f"{comp_m2}.stack"
            if cand in ufo:
                return cand
        return comp_m2

    for lig_name, _cm1, _cm2, bm_kind, t_kind, is_case, comp_m1, orig_comp_m2 in CCMP_LIGATURES:
        comp_m2 = resolve_ccmp_tone_mark(orig_comp_m2, bm_kind, t_kind, is_case)
        m1_top = get_anchor(ufo, comp_m1, "_top")
        if m1_top is None:
            raise ValueError(f"{ufo_path.name}: missing _top anchor on {comp_m1}")
        m1_tx, m1_ty = m1_top

        if lig_name in ufo and len(ufo[lig_name].contours) == 2 and len(ufo[lig_name].components) == 0:
            # Special case: Roman's existing contour-only circumflexcomb_hookabovecomb.case
            # Keep its exact 2 contours (interpolation-compatible) and translate rigidly.
            g = ufo[lig_name]
            old_b = glyph_bounds(ufo, lig_name)
            c0, c1 = g.contours[0], g.contours[1]
            p0_raw = contour_to_path(c0)
            p1_raw = contour_to_path(c1)
            b0_raw = path_bounds(p0_raw)
            b1_raw = path_bounds(p1_raw)

            # Reference circumflex.case yMin and center relative to _top (invariant across reruns)
            ref_b = glyph_bounds(ufo, comp_m1)
            ref_cx_rel = 0.5 * (ref_b[0] + ref_b[2]) - m1_tx
            ref_ymin = ref_b[1]

            # Normalize both contours to (0, 0) so the solver is 100% invariant across reruns
            p0_norm = translate_path(p0_raw, -b0_raw[0], -b0_raw[1])
            p1_norm = translate_path(p1_raw, -b1_raw[0], -b1_raw[1])
            rel_dx_n, rel_dy_n, shift_left = solve_side_by_side_pair(p0_norm, p1_norm, t_kind, is_case, cfg)

            # Place contour 0 so its center is at (ref_cx_rel - shift_left) and yMin = ref_ymin
            c0_w = b0_raw[2] - b0_raw[0]
            target_c0_x0 = int(round((ref_cx_rel - shift_left) - 0.5 * c0_w))
            target_c0_y0 = int(round(ref_ymin))
            move0_x = int(round(target_c0_x0 - b0_raw[0]))
            move0_y = int(round(target_c0_y0 - b0_raw[1]))

            # Place contour 1 at exact target offset relative to contour 0's target origin
            target_c1_x0 = target_c0_x0 + int(round(rel_dx_n))
            target_c1_y0 = target_c0_y0 + int(round(rel_dy_n))
            move1_x = int(round(target_c1_x0 - b1_raw[0]))
            move1_y = int(round(target_c1_y0 - b1_raw[1]))

            for pt in c0:
                pt.x = int(round(pt.x + move0_x))
                pt.y = int(round(pt.y + move0_y))
            for pt in c1:
                pt.x = int(round(pt.x + move1_x))
                pt.y = int(round(pt.y + move1_y))

            g.width = 0
            set_anchor(g, "_top", 0.0, m1_ty)
            ot_cats[lig_name] = "mark"
            new_b = glyph_bounds(ufo, lig_name)
            report_rows.append(
                {
                    "master": f"{family_sub}/{ufo_path.stem}",
                    "glyph": lig_name,
                    "old_offsets": f"contours yMax={round(old_b[3])}",
                    "new_offsets": f"c0({move0_x:+d},{move0_y:+d}) c1({move1_x:+d},{move1_y:+d})",
                    "yMax": round(new_b[3]),
                }
            )
            edited_glyphs += 1
        else:
            # Composite ligature glyph
            is_stacked_lig = not (bm_kind == "circumflex" and t_kind in ("acute", "grave", "hook"))
            stack_base_dy = compute_stack_base_dy(comp_m1, is_case and is_stacked_lig, (not is_case) and is_stacked_lig)
            rel_dx, rel_dy, shift_left = get_pair_solution(
                comp_m1, id_mat, comp_m2, id_mat, bm_kind, t_kind, is_case
            )
            dx1 = int(round(-m1_tx - shift_left))
            dy1 = int(round(stack_base_dy))
            dx2 = int(round(dx1 + rel_dx))
            dy2 = int(round(dy1 + rel_dy))

            if lig_name in ufo:
                g = ufo[lig_name]
                old_str = ", ".join(
                    f"{c.baseGlyph}({round(c.transformation.dx)},{round(c.transformation.dy)})"
                    for c in g.components
                )
                for c in g.components:
                    t = c.transformation
                    if c.baseGlyph in BASE_MARK_NAMES:
                        c.baseGlyph = comp_m1
                        c.transformation = Transform(t.xx, t.xy, t.yx, t.yy, dx1, dy1)
                    elif c.baseGlyph in TONE_MARK_NAMES:
                        c.baseGlyph = comp_m2
                        c.transformation = Transform(t.xx, t.xy, t.yx, t.yy, dx2, dy2)
            else:
                old_str = "NEW"
                g = Glyph(name=lig_name, width=0)
                g.components.append(Component(baseGlyph=comp_m1, transformation=Transform(1, 0, 0, 1, dx1, dy1)))
                g.components.append(Component(baseGlyph=comp_m2, transformation=Transform(1, 0, 0, 1, dx2, dy2)))
                ufo.addGlyph(g)
                if glyph_order and lig_name not in glyph_order:
                    glyph_order.append(lig_name)

            g.width = 0
            set_anchor(g, "_top", 0.0, m1_ty)
            ot_cats[lig_name] = "mark"
            new_b = glyph_bounds(ufo, lig_name)
            report_rows.append(
                {
                    "master": f"{family_sub}/{ufo_path.stem}",
                    "glyph": lig_name,
                    "old_offsets": old_str,
                    "new_offsets": f"{comp_m1}({dx1},{dy1}), {comp_m2}({dx2},{dy2})",
                    "yMax": round(new_b[3]),
                }
            )
            edited_glyphs += 1

    # ------------------------------------------------------------------
    # Step 2: Update all 48 precomposed Vietnamese composite glyphs
    # (ONLY component offsets + top anchors; never add/remove/reorder!)
    # ------------------------------------------------------------------
    for gname, base_g, bm_kind, t_kind, case_kind in TARGET_GLYPHS:
        g = ufo[gname]
        base_top = get_anchor(ufo, base_g, "top")
        if base_top is None:
            raise ValueError(f"{ufo_path.name}: missing top anchor on base {base_g}")
        bx, by = base_top
        adv_w = float(g.width)
        is_cap = case_kind == "cap"
        is_side = bm_kind == "circumflex" and t_kind in ("acute", "grave", "hook")

        old_str = ", ".join(
            f"{c.baseGlyph}({round(c.transformation.dx)},{round(c.transformation.dy)})"
            for c in g.components
            if c.baseGlyph != base_g
        )

        # Case A: Composite uses a pre-built ligature component (Roman *circumflexhookabove*)
        lig_comp = next((c for c in g.components if c.baseGlyph in LIG_MARK_NAMES), None)
        if lig_comp is not None:
            lig_name = lig_comp.baseGlyph
            lig_top = get_anchor(ufo, lig_name, "_top")
            if lig_top is None:
                raise ValueError(f"{ufo_path.name}: missing _top anchor on {lig_name}")
            lt = lig_comp.transformation
            lmat = (lt.xx, lt.xy, lt.yx, lt.yy)
            dx_l = float(round(bx - lig_top[0]))
            dy_l = float(round(by - lig_top[1]))

            # Enforce right-edge overhang <= slanted advance_width + 60 u
            p_lig = glyph_to_path(ufo, lig_name, Transform(*lmat, dx_l, dy_l))
            bl = path_bounds(p_lig)
            yc = 0.5 * float(ufo.info.xHeight or 507.0)
            slant_ovh = max(0.0, slant_tan * (0.5 * (bl[1] + bl[3]) - yc))
            if bl[2] > adv_w + slant_ovh + max_right_ovh:
                extra_left = math.ceil(bl[2] - (adv_w + slant_ovh + max_right_ovh))
                dx_l -= extra_left
                p_lig = glyph_to_path(ufo, lig_name, Transform(*lmat, dx_l, dy_l))
                bl = path_bounds(p_lig)

            lig_comp.transformation = Transform(*lmat, int(round(dx_l)), int(round(dy_l)))
            grp_cx = 0.5 * (bl[0] + bl[2])
            grp_ymax = bl[3]
            set_anchor(g, "top", grp_cx, grp_ymax + top_clear)

            new_b = glyph_bounds(ufo, gname)
            report_rows.append(
                {
                    "master": f"{family_sub}/{ufo_path.stem}",
                    "glyph": gname,
                    "old_offsets": old_str,
                    "new_offsets": f"{lig_name}({int(round(dx_l))},{int(round(dy_l))})",
                    "yMax": round(new_b[3]),
                }
            )
            edited_glyphs += 1
            continue

        # Case B: Composite has base + base_mark + tone_mark (any order!)
        m1_comp = next((c for c in g.components if c.baseGlyph in BASE_MARK_NAMES), None)
        m2_comp = next((c for c in g.components if c.baseGlyph in TONE_MARK_NAMES), None)
        if m1_comp is None or m2_comp is None:
            raise ValueError(
                f"{ufo_path.name}/{gname}: unexpected components {[c.baseGlyph for c in g.components]}"
            )

        m1_name = m1_comp.baseGlyph
        m2_name = m2_comp.baseGlyph
        t1 = m1_comp.transformation
        t2 = m2_comp.transformation
        mat1 = (t1.xx, t1.xy, t1.yx, t1.yy)
        mat2 = (t2.xx, t2.xy, t2.yx, t2.yy)

        m1_top = get_anchor(ufo, m1_name, "_top")
        if m1_top is None:
            raise ValueError(f"{ufo_path.name}: missing _top anchor on {m1_name}")

        dx1_0 = bx - m1_top[0]
        dy1_0 = by - m1_top[1]
        is_lc = case_kind == "lc"
        stack_base_dy = compute_stack_base_dy(m1_name, is_cap and (not is_side), is_lc and (not is_side))

        rel_dx, rel_dy, shift_left = get_pair_solution(
            m1_name, mat1, m2_name, mat2, bm_kind, t_kind, is_cap
        )

        dx1 = float(round(dx1_0 - shift_left))
        dy1 = float(round(dy1_0 + stack_base_dy))
        dx2 = float(round(dx1 + rel_dx))
        dy2 = float(round(dy1 + rel_dy))

        # Check right-edge overhang <= slanted advance_width + 60 u
        p1_placed = glyph_to_path(ufo, m1_name, Transform(*mat1, dx1, dy1))
        p2_placed = glyph_to_path(ufo, m2_name, Transform(*mat2, dx2, dy2))
        b1p = path_bounds(p1_placed)
        b2p = path_bounds(p2_placed)
        grp_xmax = max(b1p[2], b2p[2])
        yc = 0.5 * float(ufo.info.xHeight or 507.0)
        grp_cy = 0.5 * (min(b1p[1], b2p[1]) + max(b1p[3], b2p[3]))
        slant_ovh = max(0.0, slant_tan * (grp_cy - yc))
        lim = adv_w + slant_ovh + (max_right_ovh if is_side else max_right_ovh_st)
        if grp_xmax > lim:
            extra_left = float(math.ceil(grp_xmax - lim))
            dx1 -= extra_left
            dx2 -= extra_left
            b1p = (b1p[0] - extra_left, b1p[1], b1p[2] - extra_left, b1p[3])
            b2p = (b2p[0] - extra_left, b2p[1], b2p[2] - extra_left, b2p[3])

        # Write offsets in place (preserving exact component order and linear matrix!)
        m1_comp.transformation = Transform(*mat1, int(round(dx1)), int(round(dy1)))
        m2_comp.transformation = Transform(*mat2, int(round(dx2)), int(round(dy2)))

        # Update top anchor of composite
        grp_cx = 0.5 * (min(b1p[0], b2p[0]) + max(b1p[2], b2p[2]))
        grp_ymax = max(b1p[3], b2p[3])
        set_anchor(g, "top", grp_cx, grp_ymax + top_clear)

        new_b = glyph_bounds(ufo, gname)
        new_str = ", ".join(
            f"{c.baseGlyph}({round(c.transformation.dx)},{round(c.transformation.dy)})"
            for c in g.components
            if c.baseGlyph != base_g
        )
        report_rows.append(
            {
                "master": f"{family_sub}/{ufo_path.stem}",
                "glyph": gname,
                "old_offsets": old_str,
                "new_offsets": new_str,
                "yMax": round(new_b[3]),
            }
        )
        edited_glyphs += 1

    # ------------------------------------------------------------------
    # Step 3: Add `top` anchor on circumflexcomb & brevecomb for GPOS mkmk
    # ------------------------------------------------------------------
    for mk_comb in ("circumflexcomb", "brevecomb"):
        if mk_comb in ufo:
            bmk = glyph_bounds(ufo, mk_comb)
            mk_t = get_anchor(ufo, mk_comb, "_top")
            tx = mk_t[0] if mk_t else 0.5 * (bmk[0] + bmk[2])
            set_anchor(ufo[mk_comb], "top", tx + slant_tan * (bmk[3] - bmk[1]), bmk[3] + top_clear)

    # ------------------------------------------------------------------
    # Step 4: Save lib metadata & update features.fea
    # ------------------------------------------------------------------
    if glyph_order:
        ufo.lib["public.glyphOrder"] = glyph_order
    ufo.lib["public.openTypeCategories"] = ot_cats

    if ufo.features.text:
        ufo.features.text = update_features_fea(ufo.features.text)

    ufo.save()
    return report_rows, edited_glyphs


def _worker_process_master(args_tuple):
    up, family_sub, cfg = args_tuple
    rows, n_edited = process_master(up, family_sub, cfg)
    return f"{family_sub}/{up.name}", rows, n_edited


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Reposition Vietnamese marks in Cau UFO masters.")
    parser.add_argument("--config", type=Path, default=Path("sources/config/vn_marks.json"), help="Rule JSON config")
    parser.add_argument("--ufo-root", type=Path, default=Path("sources/ufo"), help="UFO root (roman/, italic/)")
    parser.add_argument("--backup-root", type=Path, default=None, help="Optional one-time backup dir")
    parser.add_argument("--no-backup", action="store_true", help="Skip one-time backup")
    parser.add_argument("--quiet-table", action="store_true", help="Print summary instead of full table")
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 4), help="Parallel workers")
    args = parser.parse_args(argv)

    cfg = json.loads(args.config.read_text(encoding="utf-8"))

    all_rows: List[dict] = []
    backed_up = 0
    master_counts: Dict[str, int] = {}
    fam_ufos: Dict[str, List[Path]] = {}
    jobs = []

    for family_sub in ("roman", "italic"):
        fam_dir = args.ufo_root / family_sub
        ufos = sorted(fam_dir.glob("*.ufo"))
        if not ufos:
            print(f"No UFOs found in {fam_dir}", file=sys.stderr)
            return 2
        fam_ufos[family_sub] = ufos
        for up in ufos:
            if args.backup_root and (not args.no_backup) and backup_ufo_once(up, args.backup_root, family_sub):
                backed_up += 1
            jobs.append((up, family_sub, cfg))

    if args.workers <= 1 or len(jobs) == 1:
        results = [_worker_process_master(j) for j in jobs]
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers) as ex:
            results = list(ex.map(_worker_process_master, jobs))

    for key, rows, n_edited in results:
        all_rows.extend(rows)
        master_counts[key] = n_edited

    for family_sub, ufos in fam_ufos.items():
        # Sanity-check identical features.fea across all masters of this designspace
        fea_texts = {
            (up / "features.fea").read_text(encoding="utf-8")
            for up in ufos
            if (up / "features.fea").exists()
        }
        if len(fea_texts) != 1:
            print(f"ERROR: features.fea differs across {family_sub} masters!", file=sys.stderr)
            return 1

    if not args.quiet_table:
        print(f"{'Glyph':34s} | {'Master':24s} | {'Old Offsets':36s} | {'New Offsets':36s} | {'yMax':>5s}")
        print("-" * 147)
        for r in all_rows:
            print(
                f"{r['glyph']:34s} | {r['master']:24s} | {r['old_offsets']:36s} | "
                f"{r['new_offsets']:36s} | {r['yMax']:5d}"
            )

    backup_msg = f" ({backed_up} newly backed up to {args.backup_root})" if args.backup_root else ""
    print(
        f"\nDone: {len(master_counts)} masters processed{backup_msg}. "
        f"Edited per master: {sorted(set(master_counts.values()))} glyphs "
        f"(48 VN composites + 16 ccmp mark ligatures)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
