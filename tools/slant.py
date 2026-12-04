#!/usr/bin/env python3
"""
Apply parametric italic slant across all 8 Cau Italic UFO masters.

Shears every italic glyph (contours, component offsets, anchors) horizontally
around y_c = pivot_x_height_ratio * xHeight (default: x-height / 2) to achieve
a target total slant angle T (degrees, rightward lean).

Idempotency:
  - Records the applied total slant angle (float degrees) in each UFO's lib.plist
    under key `com.cau.slant`.
  - On first run (key absent), measures each master's baseline stem slant from
    I, H (left/right stems), and l centerlines.
  - On reruns with the same target angle T, performs a strict no-op (0 saves).
  - On reruns with a different T, converts smoothly from the stored angle using
    exact slope difference k = tan(T) - tan(prev), so switching between 7.0 and
    8.5 requires no backup restores.

Extrema:
  - Skips cubic extrema insertion in UFOs (`add_extrema: false`) because >500
    segments gain interior horizontal extrema in only a subset of the 8 masters
    (breaking universal interpolation compatibility) and in-place splitting would
    accumulate duplicate points when toggling between target angles. TrueType
    outlines are converted smoothly by fontmake/cu2qu (<1 u error).

Usage:
  python tools/slant.py
  python tools/slant.py --config sources/config/slant.json --ufo-root sources/ufo/italic
  python tools/slant.py --angle 7.0
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import ufoLib2
from fontTools.misc.transform import Transform
from fontTools.pens.basePen import BasePen

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


LIB_SLANT_KEY = "com.cau.slant"


class _FlattenPen(BasePen):
    def __init__(self, glyph_set, steps: int = 20):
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
            self._cur.append((
                mt**3 * x0 + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0],
                mt**3 * y0 + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1],
            ))

    def _qCurveToOne(self, p1, p2):
        x0, y0 = self._cur[-1]
        for i in range(1, self.steps + 1):
            t = i / self.steps
            mt = 1.0 - t
            self._cur.append((
                mt * mt * x0 + 2 * mt * t * p1[0] + t * t * p2[0],
                mt * mt * y0 + 2 * mt * t * p1[1] + t * t * p2[1],
            ))

    def _closePath(self):
        if self._cur:
            self.contours.append(self._cur)
            self._cur = []

    def _endPath(self):
        self._closePath()


def _x_intersections_at_y(contours: Sequence[Sequence[Tuple[float, float]]], yt: float) -> List[float]:
    xs: List[float] = []
    for c in contours:
        n = len(c)
        for i in range(n):
            x0, y0 = c[i]
            x1, y1 = c[(i + 1) % n]
            if (y0 <= yt <= y1) or (y1 <= yt <= y0):
                if abs(y1 - y0) > 1e-6:
                    xs.append(x0 + (yt - y0) / (y1 - y0) * (x1 - x0))
    return sorted(xs)


def _stem_centerline_angle(
    ufo: ufoLib2.Font,
    gname: str,
    y1: float,
    y2: float,
    stem_idx: int = 0,
) -> Optional[float]:
    if gname not in ufo:
        return None
    fp = _FlattenPen(ufo, steps=16)
    ufo[gname].draw(fp)
    xs1 = _x_intersections_at_y(fp.contours, y1)
    xs2 = _x_intersections_at_y(fp.contours, y2)
    need = 2 * (stem_idx + 1)
    if len(xs1) < need or len(xs2) < need:
        return None
    c1 = 0.5 * (xs1[2 * stem_idx] + xs1[2 * stem_idx + 1])
    c2 = 0.5 * (xs2[2 * stem_idx] + xs2[2 * stem_idx + 1])
    return math.degrees(math.atan2(c2 - c1, y2 - y1))


def measure_stem_slant(ufo: ufoLib2.Font) -> float:
    """Measure average stem slant (degrees, positive = rightward lean) from I, H, l."""
    probes = (
        ("I", 150.0, 550.0, 0),
        ("H", 150.0, 550.0, 0),
        ("H", 150.0, 550.0, 1),
        ("l", 150.0, 620.0, 0),
    )
    vals: List[float] = []
    for gn, y1, y2, sidx in probes:
        ang = _stem_centerline_angle(ufo, gn, y1, y2, sidx)
        if ang is not None:
            vals.append(ang)
    if not vals:
        return float(-(ufo.info.italicAngle or 0.0))
    return sum(vals) / len(vals)


def _nearly_eq(a: Optional[float], b: float, tol: float = 1e-6) -> bool:
    if a is None:
        return False
    return abs(float(a) - b) <= tol


def slant_master(
    ufo_path: Path,
    target_angle: float,
    pivot_ratio: float = 0.5,
) -> dict:
    """Apply parametric shear and italic metadata update to one UFO master."""
    ufo = ufoLib2.Font.open(ufo_path, lazy=False)

    had_key = LIB_SLANT_KEY in ufo.lib
    if had_key:
        prev_angle = float(ufo.lib[LIB_SLANT_KEY])
    else:
        prev_angle = measure_stem_slant(ufo)

    x_height = float(ufo.info.xHeight or 507.0)
    y_c = x_height * pivot_ratio
    delta_deg = target_angle - prev_angle
    k = math.tan(math.radians(target_angle)) - math.tan(math.radians(prev_angle))

    dirty = False
    n_contours_glyphs = 0
    n_comp_glyphs = 0
    n_anchors = 0

    if abs(delta_deg) > 1e-6:
        s_mat = Transform(1.0, 0.0, k, 1.0, -k * y_c, 0.0)
        s_inv = Transform(1.0, 0.0, -k, 1.0, k * y_c, 0.0)

        for gn in ufo.keys():
            g = ufo[gn]
            if g.contours:
                n_contours_glyphs += 1
                for contour in g.contours:
                    for pt in contour:
                        pt.x = int(round(pt.x + k * (pt.y - y_c)))
            if g.components:
                n_comp_glyphs += 1
                for comp in g.components:
                    t = comp.transformation
                    if (
                        abs(t.xx - 1.0) < 1e-9
                        and abs(t.xy) < 1e-9
                        and abs(t.yx) < 1e-9
                        and abs(t.yy - 1.0) < 1e-9
                    ):
                        new_dx = int(round(t.dx + k * t.dy))
                        comp.transformation = Transform(1, 0, 0, 1, new_dx, t.dy)
                    else:
                        tn = s_mat.transform(t).transform(s_inv)
                        # Preserve exact linear matrix entries when xx == yy and xy == 0
                        if abs(t.xy) < 1e-9 and abs(t.xx - t.yy) < 1e-9:
                            comp.transformation = Transform(
                                t.xx, t.xy, t.yx, t.yy, int(round(tn.dx)), t.dy
                            )
                        else:
                            comp.transformation = Transform(
                                tn.xx, tn.xy, tn.yx, tn.yy, int(round(tn.dx)), int(round(tn.dy))
                            )
            if g.anchors:
                for a in g.anchors:
                    a.x = int(round(a.x + k * (a.y - y_c)))
                    n_anchors += 1
        dirty = True

    # Metadata updates (always verified even if geometry was already at target_angle)
    want_italic = -float(target_angle)
    if not _nearly_eq(ufo.info.italicAngle, want_italic):
        ufo.info.italicAngle = want_italic
        dirty = True

    if hasattr(ufo.info, "postscriptSlantAngle") and ufo.info.postscriptSlantAngle is not None:
        if not _nearly_eq(ufo.info.postscriptSlantAngle, want_italic):
            ufo.info.postscriptSlantAngle = want_italic
            dirty = True

    upm = int(ufo.info.unitsPerEm or 1000)
    want_rise = upm
    want_run = int(round(math.tan(math.radians(target_angle)) * upm))
    want_offset = 0

    if ufo.info.openTypeHheaCaretSlopeRise != want_rise:
        ufo.info.openTypeHheaCaretSlopeRise = want_rise
        dirty = True
    if ufo.info.openTypeHheaCaretSlopeRun != want_run:
        ufo.info.openTypeHheaCaretSlopeRun = want_run
        dirty = True
    if ufo.info.openTypeHheaCaretOffset != want_offset:
        ufo.info.openTypeHheaCaretOffset = want_offset
        dirty = True

    if (not had_key) or (not _nearly_eq(float(ufo.lib[LIB_SLANT_KEY]), float(target_angle))):
        ufo.lib[LIB_SLANT_KEY] = float(target_angle)
        dirty = True

    measured_after = measure_stem_slant(ufo) if dirty else prev_angle
    if dirty:
        ufo.save()

    return {
        "master": ufo_path.name,
        "prev_angle": prev_angle,
        "target_angle": target_angle,
        "delta_deg": delta_deg,
        "k": k,
        "y_c": y_c,
        "measured_after": measured_after,
        "caret": (want_rise, want_run, want_offset),
        "contours_g": n_contours_glyphs,
        "comp_g": n_comp_glyphs,
        "anchors": n_anchors,
        "saved": dirty,
    }


def _worker(args_tuple):
    return slant_master(*args_tuple)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Apply parametric slant to Cau Italic UFO masters.")
    parser.add_argument("--config", type=Path, default=Path("sources/config/slant.json"))
    parser.add_argument("--ufo-root", type=Path, default=Path("sources/ufo/italic"))
    parser.add_argument("--angle", type=float, default=None, help="Override target_angle from config (degrees)")
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 4))
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    target_angle = float(args.angle) if args.angle is not None else float(cfg["target_angle"])
    pivot_ratio = float(cfg.get("pivot_x_height_ratio", 0.5))

    ufos = sorted(args.ufo_root.glob("*.ufo"))
    if not ufos:
        print(f"No .ufo masters found in {args.ufo_root}", file=sys.stderr)
        return 2

    jobs = [(up, target_angle, pivot_ratio) for up in ufos]
    if args.workers <= 1 or len(jobs) == 1:
        results = [_worker(j) for j in jobs]
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers) as ex:
            results = list(ex.map(_worker, jobs))

    print(
        f"{'Master':22s} | {'Prev':>6s} | {'Target':>6s} | {'Delta':>7s} | {'k':>8s} | "
        f"{'y_c':>5s} | {'After':>6s} | {'Caret':>11s} | {'Chg':>3s}"
    )
    print("-" * 96)
    for r in results:
        cr, cu, co = r["caret"]
        print(
            f"{r['master']:22s} | {r['prev_angle']:6.3f} | {r['target_angle']:6.2f} | "
            f"{r['delta_deg']:+7.3f} | {r['k']:+8.5f} | {r['y_c']:5.1f} | "
            f"{r['measured_after']:6.3f} | {cr}/{cu}/{co:d} | {'yes' if r['saved'] else 'no':>3s}"
        )
    n_saved = sum(1 for r in results if r["saved"])
    print(f"\nDone: {len(results)} italic masters processed, {n_saved} updated in {time.perf_counter() - t0:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
