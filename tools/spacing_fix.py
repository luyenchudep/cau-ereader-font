#!/usr/bin/env python3
"""
Apply Cau spacing fixes, confusable-pair kerning, and flattened stack marks
across all 16 Cau UFO masters (8 Roman + 8 Italic).

Idempotent without requiring external backups:
  - Tracks applied delta state in UFO lib (`com.cau.spacing_fix`) so repeated runs
    with the same config are strict no-ops, and config edits apply only the delta.
  - Also detects already-processed v0.3 UFOs (when `.stack` marks and dedicated
    horn kern groups already exist without a lib record) so horn sidebearings,
    confusable kerns, and Roman's contour-only circumflex+hook ligature are never
    double-applied.
  - Optionally accepts `--backup-root` to compute against an explicit pre-edit backup.

Usage:
  python tools/spacing_fix.py
  python tools/spacing_fix.py --config sources/config/spacing_fix.json --ufo-root sources/ufo
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import shutil
import sys
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

import ufoLib2
from fontTools.pens.basePen import BasePen
from fontTools.pens.boundsPen import BoundsPen
from ufoLib2.objects import Anchor, Contour, Glyph

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


LIB_STATE_KEY = "com.cau.spacing_fix"

# 36 Vietnamese horn glyphs (6 families x 6 glyphs)
HORN_FAMILIES: Dict[str, List[str]] = {
    "Ohorn": ["Ohorn", "Ohornacute", "Ohorndotbelow", "Ohorngrave", "Ohornhookabove", "Ohorntilde"],
    "Uhorn": ["Uhorn", "Uhornacute", "Uhorndotbelow", "Uhorngrave", "Uhornhookabove", "Uhorntilde"],
    "ohorn": ["ohorn", "ohornacute", "ohorndotbelow", "ohorngrave", "ohornhookabove", "ohorntilde"],
    "uhorn": ["uhorn", "uhornacute", "uhorndotbelow", "uhorngrave", "uhornhookabove", "uhorntilde"],
    "ohorn.sc": ["ohorn.sc", "ohornacute.sc", "ohorndotbelow.sc", "ohorngrave.sc", "ohornhookabove.sc", "ohorntilde.sc"],
    "uhorn.sc": ["uhorn.sc", "uhornacute.sc", "uhorndotbelow.sc", "uhorngrave.sc", "uhornhookabove.sc", "uhorntilde.sc"],
}

ALL_HORN_GLYPHS: Set[str] = {g for fam in HORN_FAMILIES.values() for g in fam}

# Stacked composites where tilde / hook marks are swapped to *.stack
TILDE_STACK_TARGETS: Tuple[str, ...] = (
    "Acircumflextilde", "Ecircumflextilde", "Ocircumflextilde", "Abrevetilde",
    "acircumflextilde", "ecircumflextilde", "ocircumflextilde", "abrevetilde",
    "acircumflextilde.sc", "ecircumflextilde.sc", "ocircumflextilde.sc", "abrevetilde.sc",
)

HOOK_STACK_TARGETS: Tuple[str, ...] = (
    "Abrevehookabove",
    "abrevehookabove",
    "abrevehookabove.sc",
)

CAP_SBS_HOOK_TARGETS: Tuple[str, ...] = (
    "Acircumflexhookabove", "Ecircumflexhookabove", "Ocircumflexhookabove",
)

ASCII_LC: Tuple[str, ...] = tuple("abcdefghijklmnopqrstuvwxyz")
ASCII_UC: Tuple[str, ...] = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def backup_ufo_once(ufo_path: Path, backup_root: Path, family_sub: str) -> bool:
    dst = backup_root / family_sub / ufo_path.name
    if dst.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ufo_path, dst)
    return True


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


_SCAN_YS: Tuple[float, ...] = tuple(float(y) for y in range(-250, 825, 10))


def _glyph_scan_extents(
    ufo: ufoLib2.Font,
    gname: str,
    cache: Dict[str, Dict[float, Tuple[float, float]]],
) -> Dict[float, Tuple[float, float]]:
    if gname in cache:
        return cache[gname]
    fp = _FlattenPen(ufo, steps=10)
    ufo[gname].draw(fp)
    ext: Dict[float, Tuple[float, float]] = {}
    if fp.contours:
        ys_all = [pt[1] for c in fp.contours for pt in c]
        y_lo, y_hi = min(ys_all), max(ys_all)
        for yt in _SCAN_YS:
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
    cache[gname] = ext
    return ext


def _min_horiz_ink_gap_at_adv(
    ext1: Dict[float, Tuple[float, float]],
    ext2: Dict[float, Tuple[float, float]],
    adv1: float,
) -> Optional[float]:
    best: Optional[float] = None
    for y, (l1, r1) in ext1.items():
        e2 = ext2.get(y)
        if e2 is not None:
            g = (adv1 + e2[0]) - r1
            if best is None or g < best:
                best = g
    return best


def glyph_bounds(ufo: ufoLib2.Font, gname: str) -> Optional[Tuple[float, float, float, float]]:
    bp = BoundsPen(ufo)
    ufo[gname].draw(bp)
    if bp.bounds is None:
        return None
    return tuple(float(v) for v in bp.bounds)  # type: ignore


def is_letter_glyph(ufo: ufoLib2.Font, gname: str) -> bool:
    if gname not in ufo:
        return False
    g = ufo[gname]
    if g.unicode is not None:
        return unicodedata.category(chr(g.unicode)) in ("Ll", "Lu", "Lt")
    if gname.endswith(".sc") or ".sc." in gname:
        return True
    base = gname.split(".")[0]
    if base in ufo and ufo[base].unicode is not None:
        return unicodedata.category(chr(ufo[base].unicode)) in ("Ll", "Lu", "Lt")
    return False


def is_letter_right_key(ufo: ufoLib2.Font, rkey: str) -> bool:
    if rkey.startswith("public.kern2."):
        members = ufo.groups.get(rkey, [])
        return any(is_letter_glyph(ufo, m) for m in members)
    return is_letter_glyph(ufo, rkey)


def horn_kern1_name(fam_key: str, is_italic: bool) -> str:
    if fam_key.endswith(".sc") and is_italic:
        return f"public.kern1.{fam_key[:-3]}.smcp"
    return f"public.kern1.{fam_key}"


def fix_horn_groups(ufo: ufoLib2.Font, is_italic: bool) -> Tuple[int, bool]:
    """Ensure every horn glyph belongs exclusively to its dedicated public.kern1.* group."""
    moved = 0
    changed = False
    target_groups: Dict[str, List[str]] = {
        horn_kern1_name(k, is_italic): list(v) for k, v in HORN_FAMILIES.items()
    }
    target_group_names = set(target_groups.keys())

    # Remove horn glyphs from any non-horn public.kern1.* group
    for grp_name in list(ufo.groups.keys()):
        if grp_name.startswith("public.kern1.") and grp_name not in target_group_names:
            old_members = list(ufo.groups[grp_name])
            new_members = [m for m in old_members if m not in ALL_HORN_GLYPHS]
            if len(new_members) != len(old_members):
                moved += len(old_members) - len(new_members)
                ufo.groups[grp_name] = new_members
                changed = True

    # Set exact horn groups (only including glyphs present in the UFO)
    for grp_name, members in target_groups.items():
        present = [m for m in members if m in ufo]
        if list(ufo.groups.get(grp_name, [])) != present:
            ufo.groups[grp_name] = present
            changed = True

    return moved, changed


def build_kern2_map(ufo: ufoLib2.Font) -> Dict[str, str]:
    g2k2: Dict[str, str] = {}
    for grp, members in ufo.groups.items():
        if grp.startswith("public.kern2."):
            for m in members:
                g2k2[m] = grp
    return g2k2


def build_kern1_map(ufo: ufoLib2.Font) -> Dict[str, str]:
    g2k1: Dict[str, str] = {}
    for grp, members in ufo.groups.items():
        if grp.startswith("public.kern1."):
            for m in members:
                g2k1[m] = grp
    return g2k1


def get_effective_kern(
    kerning: Dict[Tuple[str, str], float],
    g1: str,
    g2: str,
    g2k1: Dict[str, str],
    g2k2: Dict[str, str],
) -> int:
    k1 = g2k1.get(g1)
    k2 = g2k2.get(g2)
    for lk, rk in ((g1, g2), (g1, k2), (k1, g2), (k1, k2)):
        if lk and rk and (lk, rk) in kerning:
            return int(round(kerning[(lk, rk)]))
    return 0


def make_flattened_mark(
    base_ufo: ufoLib2.Font,
    src_name: str,
    dst_name: str,
    y_scale: float,
    zero_width: bool = True,
) -> Glyph:
    """
    Create a vertically flattened mark glyph from base_ufo[src_name] by scaling Y by
    y_scale about its own bbox bottom (yMin), preserving exact contour point topology
    across all masters (handling single-component combining marks like Italic tildecomb).
    """
    src_g = base_ufo[src_name]
    b = glyph_bounds(base_ufo, src_name)
    if b is None:
        raise ValueError(f"Empty bounds for mark {src_name}")
    y0 = b[1]
    slant_tan = math.tan(math.radians(-(base_ufo.info.italicAngle or 0.0)))

    new_g = Glyph(name=dst_name, width=0 if zero_width else src_g.width)

    if src_g.contours:
        for contour in src_g.contours:
            nc = copy.deepcopy(contour)
            for pt in nc:
                dy = pt.y - y0
                pt.x = int(round(pt.x - slant_tan * (1.0 - y_scale) * dy))
                pt.y = int(round(y0 + y_scale * dy))
            new_g.contours.append(nc)
    elif src_g.components:
        for comp in src_g.components:
            ref_g = base_ufo[comp.baseGlyph]
            t = comp.transformation
            for contour in ref_g.contours:
                nc = copy.deepcopy(contour)
                for pt in nc:
                    px, py = t.transformPoint((pt.x, pt.y))
                    dy = py - y0
                    pt.x = int(round(px - slant_tan * (1.0 - y_scale) * dy))
                    pt.y = int(round(y0 + y_scale * dy))
                new_g.contours.append(nc)
    else:
        raise ValueError(f"Mark {src_name} has neither contours nor components")

    for a in src_g.anchors:
        new_g.anchors.append(Anchor(x=a.x, y=a.y, name=a.name))

    return new_g


def _glyph_geometry_equal(g1: Glyph, g2: Glyph) -> bool:
    if g1.width != g2.width:
        return False
    if len(g1.contours) != len(g2.contours):
        return False
    for c1, c2 in zip(g1.contours, g2.contours):
        if len(c1) != len(c2):
            return False
        for p1, p2 in zip(c1, c2):
            if (p1.x, p1.y, p1.type, p1.smooth) != (p2.x, p2.y, p2.type, p2.smooth):
                return False
    if len(g1.anchors) != len(g2.anchors):
        return False
    for a1, a2 in zip(g1.anchors, g2.anchors):
        if (a1.name, a1.x, a1.y) != (a2.name, a2.x, a2.y):
            return False
    return True


def scale_contour_about_bottom(contour: Contour, y_scale: float) -> None:
    ys = [pt.y for pt in contour]
    if not ys:
        return
    y0 = float(min(ys))
    for pt in contour:
        pt.y = int(round(y0 + y_scale * (pt.y - y0)))


def _detect_already_applied_without_state(ufo: ufoLib2.Font, is_italic: bool) -> bool:
    """
    Detect if a UFO already has spacing_fix applied even when `com.cau.spacing_fix`
    is not yet recorded in lib.plist (e.g. legacy v0.3 UFOs).
    """
    has_stack_marks = all(
        gn in ufo for gn in ("hook.case.stack", "tilde.case.stack", "hookabovecomb.stack", "tildecomb.stack")
    )
    ohorn_grp = horn_kern1_name("ohorn", is_italic)
    has_horn_group = ohorn_grp in ufo.groups and "ohorn" in ufo.groups[ohorn_grp]
    return has_stack_marks and has_horn_group


def _infer_c1_already_flattened(ufo: ufoLib2.Font) -> bool:
    lig_name = "circumflexcomb_hookabovecomb.case"
    if lig_name not in ufo or "hook.case" not in ufo:
        return False
    g_lig = ufo[lig_name]
    if len(g_lig.contours) != 2 or g_lig.components:
        return False
    ys = [pt.y for pt in g_lig.contours[1]]
    bh = glyph_bounds(ufo, "hook.case")
    if not ys or bh is None or (bh[3] - bh[1]) <= 0:
        return False
    ratio = (max(ys) - min(ys)) / (bh[3] - bh[1])
    return ratio < 0.90


def process_master(
    ufo_path: Path,
    base_path: Optional[Path],
    family_sub: str,
    cfg: dict,
) -> dict:
    is_italic = family_sub == "italic"
    ufo = ufoLib2.Font.open(ufo_path, lazy=True)
    use_external_base = base_path is not None and base_path.exists()
    base_ufo = ufoLib2.Font.open(base_path, lazy=True) if use_external_base else ufo
    dirty = False

    # Load or initialize applied-delta state for in-place idempotency
    rsb_cfg = cfg["horn_rsb_add"][family_sub]
    ccfg = cfg["confusables"][family_sub]
    max_delta = int(cfg["confusables"]["max_delta"])
    scfg = cfg["stack_marks"]
    y_scales: Dict[str, float] = scfg["y_scale"]

    had_state = LIB_STATE_KEY in ufo.lib
    if use_external_base:
        # Reset kerning fresh from external backup baseline
        ufo.kerning.clear()
        for pair, val in base_ufo.kerning.items():
            ufo.kerning[pair] = val
        applied_rsb = {"lc": 0, "cap": 0, "sc": 0}
        applied_conf: Dict[str, int] = {}
        applied_c1_scale = 1.0
        dirty = True
    elif had_state:
        raw_state = dict(ufo.lib[LIB_STATE_KEY])
        applied_rsb = {k: int(v) for k, v in raw_state.get("horn_rsb_add", {"lc": 0, "cap": 0, "sc": 0}).items()}
        applied_conf = {k: int(v) for k, v in raw_state.get("confusables", {}).items()}
        applied_c1_scale = float(raw_state.get("cap_sbs_hook_c1_scale", 1.0))
    elif _detect_already_applied_without_state(ufo, is_italic):
        # Already-processed v0.3 UFO without lib marker: assume current config deltas are in place
        applied_rsb = {k: int(rsb_cfg[k]) for k in ("lc", "cap", "sc")}
        applied_conf = {
            k: min(int(ccfg[k]), max_delta) if int(ccfg[k]) > 0 else 0
            for k in ("rn_rm_delta", "ru_delta", "c_asc_delta", "cb_delta", "vv_delta", "wv_delta")
        }
        applied_c1_scale = float(y_scales["hook.case"]) if _infer_c1_already_flattened(ufo) else 1.0
    else:
        applied_rsb = {"lc": 0, "cap": 0, "sc": 0}
        applied_conf = {}
        applied_c1_scale = 1.0

    # 1. Fix horn right-side kern groups (A.1)
    moved_group_members, grp_changed = fix_horn_groups(ufo, is_italic)
    if grp_changed:
        dirty = True

    # 2. Add right sidebearing to all 36 horn glyphs by increasing advance width (delta-idempotent)
    rsb_edited = 0
    new_applied_rsb = dict(applied_rsb)
    for fam_key, members in HORN_FAMILIES.items():
        if fam_key.endswith(".sc"):
            cat = "sc"
        elif fam_key[0].isupper():
            cat = "cap"
        else:
            cat = "lc"
        target_add = int(rsb_cfg[cat])
        step_w = target_add - int(applied_rsb.get(cat, 0))
        if use_external_base:
            for gn in members:
                if gn in ufo and gn in base_ufo:
                    new_w = int(round(base_ufo[gn].width)) + target_add
                    if ufo[gn].width != new_w:
                        ufo[gn].width = new_w
                        dirty = True
                    rsb_edited += 1
        elif step_w != 0:
            for gn in members:
                if gn in ufo:
                    ufo[gn].width = int(round(ufo[gn].width)) + step_w
                    rsb_edited += 1
                    dirty = True
        new_applied_rsb[cat] = target_add

    # 3. Fix horn kerning in kerning.plist (A.1)
    g2k2 = build_kern2_map(ufo)
    g2k1 = build_kern1_map(ufo)
    horn_k1_groups = {horn_kern1_name(k, is_italic) for k in HORN_FAMILIES}
    horn_left_keys = horn_k1_groups | ALL_HORN_GLYPHS

    removed_horn_kerns = 0
    soft_caps = cfg["horn_soft_neg_kern"][family_sub]

    for (lk, rk) in list(ufo.kerning.keys()):
        if lk in horn_left_keys and is_letter_right_key(ufo, rk):
            val = ufo.kerning[(lk, rk)]
            if val < 0:
                if lk in (horn_kern1_name("uhorn", is_italic), horn_kern1_name("ohorn", is_italic)) and rk in soft_caps:
                    capped = max(int(round(val)), int(soft_caps[rk]))
                    if capped != int(round(val)):
                        ufo.kerning[(lk, rk)] = capped
                        removed_horn_kerns += 1
                        dirty = True
                else:
                    del ufo.kerning[(lk, rk)]
                    removed_horn_kerns += 1
                    dirty = True

    skip_pos = set(cfg.get("horn_italic_skip_pos_kern_right", [])) if is_italic else set()
    min_gap_cfg = cfg["horn_min_gap"][family_sub]
    added_horn_pos_kerns = 0
    scan_cache: Dict[str, Dict[float, Tuple[float, float]]] = {}

    def ensure_horn_min_gaps(left_base: str, left_grp: str, followers: Sequence[str], target_gap: int) -> None:
        nonlocal added_horn_pos_kerns, dirty
        b1 = glyph_bounds(ufo, left_base)
        if b1 is None:
            return
        adv1 = float(ufo[left_base].width)
        rsb1 = adv1 - b1[2]
        ext1 = _glyph_scan_extents(ufo, left_base, scan_cache) if is_italic else None

        by_rkey: Dict[str, List[str]] = {}
        for fgn in followers:
            if fgn not in ufo:
                continue
            rk = g2k2.get(fgn, fgn)
            by_rkey.setdefault(rk, []).append(fgn)

        for rk, f_list in sorted(by_rkey.items()):
            if rk in skip_pos:
                continue
            # base_gaps: (fgn, unkerned_gap)
            base_gaps: List[Tuple[str, float]] = []
            for fgn in f_list:
                if is_italic and ext1 is not None:
                    ext2 = _glyph_scan_extents(ufo, fgn, scan_cache)
                    bg = _min_horiz_ink_gap_at_adv(ext1, ext2, adv1)
                    if bg is not None:
                        base_gaps.append((fgn, bg))
                else:
                    b2 = glyph_bounds(ufo, fgn)
                    if b2 is not None:
                        base_gaps.append((fgn, rsb1 + b2[0]))
            if not base_gaps:
                continue
            _worst_gn, worst_base_gap = min(base_gaps, key=lambda x: x[1])
            cur_k = int(round(ufo.kerning.get((left_grp, rk), 0)))
            cur_gap = worst_base_gap + cur_k
            if cur_gap < target_gap:
                need_k = int(math.ceil(target_gap - worst_base_gap))
                if rk.startswith("public.kern2.") and len(base_gaps) > 1:
                    other_gaps = [g for _gn, g in base_gaps if g > worst_base_gap + 10.0]
                    if other_gaps:
                        for fgn, fbase_gap in base_gaps:
                            ex_k = int(round(ufo.kerning.get((left_grp, fgn), cur_k)))
                            fgap = fbase_gap + ex_k
                            if fgap < target_gap:
                                fk = int(math.ceil(target_gap - fbase_gap))
                                if ufo.kerning.get((left_grp, fgn)) != fk:
                                    ufo.kerning[(left_grp, fgn)] = fk
                                    added_horn_pos_kerns += 1
                                    dirty = True
                        continue
                if ufo.kerning.get((left_grp, rk)) != need_k:
                    ufo.kerning[(left_grp, rk)] = need_k
                    added_horn_pos_kerns += 1
                    dirty = True

    lc_followers = list(ASCII_LC) + ["ohorn", "uhorn", "dcroat", "abreve", "acircumflex", "ecircumflex", "ocircumflex"]
    cap_followers = list(ASCII_LC) + list(ASCII_UC) + ["ohorn", "uhorn", "Ohorn", "Uhorn", "Dcroat"]

    ensure_horn_min_gaps("uhorn", horn_kern1_name("uhorn", is_italic), lc_followers, int(min_gap_cfg["lc"]))
    ensure_horn_min_gaps("ohorn", horn_kern1_name("ohorn", is_italic), lc_followers, int(min_gap_cfg["lc"]))
    ensure_horn_min_gaps("Uhorn", horn_kern1_name("Uhorn", is_italic), cap_followers, int(min_gap_cfg["cap"]))
    ensure_horn_min_gaps("Ohorn", horn_kern1_name("Ohorn", is_italic), cap_followers, int(min_gap_cfg["cap"]))

    # 4. Confusable pairs (A.2), strictly capped at <= max_delta (+25) over baseline (delta-idempotent)
    conf_changed = 0
    new_applied_conf = dict(applied_conf)
    base_k1 = build_kern1_map(base_ufo) if use_external_base else g2k1
    base_k2 = build_kern2_map(base_ufo) if use_external_base else g2k2

    def bump_pair(
        cfg_key: str,
        lk: str,
        rk: str,
        delta: int,
        base_effective_g1: Optional[str] = None,
        base_effective_g2: Optional[str] = None,
    ) -> None:
        nonlocal conf_changed, dirty
        target_d = min(delta, max_delta) if delta > 0 else 0
        prev_d = int(applied_conf.get(cfg_key, 0))
        step_d = target_d - prev_d
        new_applied_conf[cfg_key] = target_d
        if step_d == 0:
            return
        if use_external_base:
            if base_effective_g1 and base_effective_g2:
                orig = get_effective_kern(base_ufo.kerning, base_effective_g1, base_effective_g2, base_k1, base_k2)
            else:
                orig = int(round(base_ufo.kerning.get((lk, rk), 0)))
            new_val = orig + target_d
        else:
            if prev_d == 0 and base_effective_g1 and base_effective_g2:
                orig = get_effective_kern(ufo.kerning, base_effective_g1, base_effective_g2, g2k1, g2k2)
            else:
                orig = int(round(ufo.kerning.get((lk, rk), 0)))
            new_val = orig + step_d
        if new_val == 0 and (lk, rk) in ufo.kerning and not (base_effective_g1 and base_effective_g2):
            del ufo.kerning[(lk, rk)]
        else:
            ufo.kerning[(lk, rk)] = new_val
        conf_changed += 1
        dirty = True

    bump_pair("rn_rm_delta", "public.kern1.r", "public.kern2.n", int(ccfg["rn_rm_delta"]))
    bump_pair("ru_delta", "public.kern1.r", "public.kern2.u", int(ccfg["ru_delta"]))
    bump_pair("c_asc_delta", "public.kern1.c", "public.kern2.k", int(ccfg["c_asc_delta"]))
    if not is_italic:
        bump_pair("cb_delta", "public.kern1.c", "b", int(ccfg["cb_delta"]), "c", "b")
    else:
        if ("public.kern1.c", "b") in (base_ufo.kerning if use_external_base else ufo.kerning):
            bump_pair("cb_delta", "public.kern1.c", "b", int(ccfg["cb_delta"]), "c", "b")
        else:
            new_applied_conf["cb_delta"] = min(int(ccfg["cb_delta"]), max_delta) if int(ccfg["cb_delta"]) > 0 else 0
    bump_pair("vv_delta", "v", "v", int(ccfg["vv_delta"]), "v", "v")
    bump_pair("wv_delta", "w", "v", int(ccfg["wv_delta"]), "w", "v")

    # 5. Flatter marks for stacks (A.3)
    glyph_order = list(ufo.lib.get("public.glyphOrder", []))
    ot_cats = dict(ufo.lib.get("public.openTypeCategories", {}))

    created_marks: List[str] = []
    zero_width_stacks = bool(scfg.get("zero_width", True))
    for src_name, sy in y_scales.items():
        dst_name = f"{src_name}.stack"
        new_g = make_flattened_mark(base_ufo, src_name, dst_name, float(sy), zero_width=zero_width_stacks)
        if dst_name in ufo and _glyph_geometry_equal(ufo[dst_name], new_g):
            pass
        else:
            if dst_name in ufo:
                del ufo[dst_name]
            ufo.addGlyph(new_g)
            created_marks.append(dst_name)
            dirty = True
        if glyph_order and dst_name not in glyph_order:
            glyph_order.append(dst_name)
            dirty = True
        if ot_cats.get(dst_name) != "mark":
            ot_cats[dst_name] = "mark"
            dirty = True

    # Swap component base names in stacked composites ONLY (same in every master)
    swapped_glyphs = 0
    for gn in TILDE_STACK_TARGETS:
        if gn not in ufo:
            continue
        changed = False
        for c in ufo[gn].components:
            if c.baseGlyph == "tilde.case":
                c.baseGlyph = "tilde.case.stack"
                changed = True
            elif c.baseGlyph in ("tildecomb", "tilde"):
                c.baseGlyph = "tildecomb.stack"
                changed = True
        if changed:
            swapped_glyphs += 1
            dirty = True

    for gn in HOOK_STACK_TARGETS:
        if gn not in ufo:
            continue
        changed = False
        for c in ufo[gn].components:
            if c.baseGlyph == "hook.case":
                c.baseGlyph = "hook.case.stack"
                changed = True
            elif c.baseGlyph == "hookabovecomb":
                c.baseGlyph = "hookabovecomb.stack"
                changed = True
        if changed:
            swapped_glyphs += 1
            dirty = True

    # Optionally use hook.case.stack in side-by-side Ẩ Ể Ổ too
    new_applied_c1_scale = applied_c1_scale
    if scfg.get("use_hook_stack_in_cap_side_by_side", True):
        if is_italic:
            for gn in CAP_SBS_HOOK_TARGETS:
                if gn not in ufo:
                    continue
                for c in ufo[gn].components:
                    if c.baseGlyph == "hook.case":
                        c.baseGlyph = "hook.case.stack"
                        swapped_glyphs += 1
                        dirty = True
        else:
            lig_name = "circumflexcomb_hookabovecomb.case"
            target_sy = float(y_scales["hook.case"])
            if lig_name in ufo:
                g_lig = ufo[lig_name]
                if len(g_lig.contours) == 2 and len(g_lig.components) == 0:
                    if use_external_base and lig_name in base_ufo:
                        base_lig = base_ufo[lig_name]
                        g_lig.clearContours()
                        for ci, bc in enumerate(base_lig.contours):
                            nc = copy.deepcopy(bc)
                            if ci == 1:
                                scale_contour_about_bottom(nc, target_sy)
                            g_lig.contours.append(nc)
                        swapped_glyphs += 1
                        new_applied_c1_scale = target_sy
                        dirty = True
                    elif abs(target_sy - applied_c1_scale) > 1e-6:
                        rel_scale = target_sy / applied_c1_scale
                        scale_contour_about_bottom(g_lig.contours[1], rel_scale)
                        swapped_glyphs += 1
                        new_applied_c1_scale = target_sy
                        dirty = True

    # Persist idempotency state into UFO lib when state changed or is missing
    new_state = {
        "horn_rsb_add": new_applied_rsb,
        "confusables": new_applied_conf,
        "cap_sbs_hook_c1_scale": new_applied_c1_scale,
    }
    if ufo.lib.get(LIB_STATE_KEY) != new_state:
        ufo.lib[LIB_STATE_KEY] = new_state
        dirty = True

    if dirty:
        if glyph_order:
            ufo.lib["public.glyphOrder"] = glyph_order
        ufo.lib["public.openTypeCategories"] = ot_cats
        ufo.save()

    return {
        "master": f"{family_sub}/{ufo_path.stem}",
        "moved_group_members": moved_group_members,
        "rsb_edited": rsb_edited,
        "removed_horn_kerns": removed_horn_kerns,
        "added_horn_pos_kerns": added_horn_pos_kerns,
        "conf_changed": conf_changed,
        "created_marks": len(created_marks),
        "swapped_glyphs": swapped_glyphs,
        "saved": dirty,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Apply Cau spacing, kerning, and stack mark fixes.")
    parser.add_argument("--config", type=Path, default=Path("sources/config/spacing_fix.json"))
    parser.add_argument("--ufo-root", type=Path, default=Path("sources/ufo"))
    parser.add_argument("--backup-root", type=Path, default=None, help="Optional pre-edit UFO baseline dir")
    args = parser.parse_args(argv)

    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    backed_up = 0
    summaries = []

    for fam in ("roman", "italic"):
        ufos = sorted((args.ufo_root / fam).glob("*.ufo"))
        if not ufos:
            print(f"No UFOs found in {args.ufo_root / fam}", file=sys.stderr)
            return 2
        for up in ufos:
            bp: Optional[Path] = None
            if args.backup_root is not None:
                if backup_ufo_once(up, args.backup_root, fam):
                    backed_up += 1
                bp = args.backup_root / fam / up.name
            res = process_master(up, bp, fam, cfg)
            summaries.append(res)

        # Verify groups.plist identical across all 8 masters in designspace
        grp_sets = [
            (up / "groups.plist").read_text(encoding="utf-8")
            for up in ufos
            if (up / "groups.plist").exists()
        ]
        if len(set(grp_sets)) != 1:
            print(f"ERROR: groups.plist differs across {fam} masters!", file=sys.stderr)
            return 1

    print(f"{'Master':26s} | {'GrpMv':>5s} | {'RSB':>3s} | {'HKrm':>4s} | {'HK+':>3s} | {'Conf':>4s} | {'Mk+':>3s} | {'Swap':>4s} | {'Chg':>3s}")
    print("-" * 80)
    for r in summaries:
        print(
            f"{r['master']:26s} | {r['moved_group_members']:5d} | {r['rsb_edited']:3d} | "
            f"{r['removed_horn_kerns']:4d} | {r['added_horn_pos_kerns']:3d} | "
            f"{r['conf_changed']:4d} | {r['created_marks']:3d} | {r['swapped_glyphs']:4d} | "
            f"{'yes' if r['saved'] else 'no':>3s}"
        )
    n_saved = sum(1 for r in summaries if r["saved"])
    backup_msg = f" ({backed_up} newly backed up to {args.backup_root})" if args.backup_root else ""
    print(f"\nDone: {len(summaries)} masters checked, {n_saved} updated{backup_msg}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
