#!/usr/bin/env python3
"""
Derive the Cau Comfort UFO sources (build/sources_comfort/roman/ and italic/)
freshly from the edited Cau UFOs (sources/ufo/) every run.

Transforms applied uniformly across all 16 masters (preserving interpolation compatibility):
  1. Piecewise-linear Y transform on lowercase glyphs (+~2% x-height, proportional overshoot,
     unchanged ascender & descenders), raising lowercase top anchors & top mark components by Δ.
  2. Spacing: +7 u per side on all letters (lc, caps, .sc, VN composites), +5 u per side on figures,
     space +15 u (252 at Comfort Regular), kerning scaled by 0.9.
  3. Larger Vietnamese marks (configured in sources/config/comfort.json).
  4. Updates designspaces & UFO familyName to "Cau Comfort", then re-runs vn_marks.py.

Usage:
  python tools/make_comfort.py
  python tools/make_comfort.py --config sources/config/comfort.json --src-root sources/ufo --dst-root build/sources_comfort
"""

from __future__ import annotations

import argparse
import concurrent.futures
import copy
import json
import math
import os
import shutil
import subprocess
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

import ufoLib2
from fontTools.pens.boundsPen import BoundsPen

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


FIGURE_PREFIXES: Tuple[str, ...] = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
)

FIGURE_GLYPHS: Set[str] = (
    set(FIGURE_PREFIXES)
    | {f"{d}.osf" for d in FIGURE_PREFIXES}
    | {f"{d}.tf" for d in FIGURE_PREFIXES}
    | {"zero.tf.zero"}
)

# Explicit lowercase ligatures / base-only unencoded glyphs
EXTRA_LC_NAMES: Set[str] = {
    "idotless", "jdotless", "dotlessi",
    "fi", "fl", "f_f", "f_i", "f_l", "f_f_i", "f_f_l",
    "f_b.liga", "f_f_b.liga", "f_f_k.liga", "f_f_t.liga", "f_h.liga", "f_k.liga", "f_t.liga",
    "c_h.dlig", "c_t.dlig", "s_t.dlig",
    "idotless_dotbelowcomb", "idotless_ogonekcomb",
    "ij_acutecomb",
}


def glyph_bounds(ufo: ufoLib2.Font, gname: str) -> Optional[Tuple[float, float, float, float]]:
    bp = BoundsPen(ufo)
    ufo[gname].draw(bp)
    if bp.bounds is None:
        return None
    return tuple(float(v) for v in bp.bounds)  # type: ignore


def is_mark_glyph(ufo: ufoLib2.Font, gn: str, ot_cats: Dict[str, str]) -> bool:
    if ot_cats.get(gn) == "mark":
        return True
    if gn not in ufo:
        return False
    g = ufo[gn]
    if g.unicode is not None:
        cat = unicodedata.category(chr(g.unicode))
        if cat in ("Mn", "Mc", "Me", "Sk"):
            return True
        if cat in ("Ll", "Lu", "Lt", "Lo", "Nd"):
            return False
    low = gn.lower()
    if low.endswith(("comb", "comb.case", ".stack")):
        return True
    if low.endswith(".case") and any(low.startswith(tok) for tok in (
        "acute", "grave", "circumflex", "breve", "tilde", "hook", "caron", "dieresis",
        "macron", "dotaccent", "ring", "dasia", "psili", "oxia", "varia", "perispomeni", "dialytika",
    )):
        return True
    if low in ("acute", "grave", "circumflex", "breve", "tilde", "hook", "caron",
               "dieresis", "macron", "dotaccent", "ring", "cedilla", "ogonek",
               "hungarumlaut", "tonos", "dieresistonos", "caron.alt", "breve.ell.case", "macron.ell.case"):
        return True
    return False


def classify_glyphs(ref_ufo: ufoLib2.Font) -> Tuple[Set[str], Set[str], Set[str], Set[str]]:
    """
    Classify glyphs consistently from the default master of a designspace:
      - lc_glyphs: lowercase glyphs (and their base components) for piecewise-linear x-height lift
      - letter_glyphs: all letters (lc, caps, .sc, alternates, composites) for +7 SB spacing
      - figure_glyphs: lining/oldstyle/tabular figures for +5 SB spacing
      - mark_glyphs: marks (never shifted horizontally or y-stretched as lowercase)
    """
    ot_cats = dict(ref_ufo.lib.get("public.openTypeCategories", {}))
    all_names = set(ref_ufo.keys())

    mark_glyphs = {gn for gn in all_names if is_mark_glyph(ref_ufo, gn, ot_cats)}
    figure_glyphs = {gn for gn in FIGURE_GLYPHS if gn in all_names}

    # Lowercase glyphs (NOT .sc because Literata .sc is small-cap height ~568, not x-height ~518)
    lc_glyphs: Set[str] = set()
    for gn in all_names:
        if gn in mark_glyphs or gn in figure_glyphs:
            continue
        if ".sc" in gn or gn == "T_h.liga":
            continue
        g = ref_ufo[gn]
        if g.unicode is not None:
            if unicodedata.category(chr(g.unicode)) == "Ll":
                lc_glyphs.add(gn)
                continue
        if gn in EXTRA_LC_NAMES:
            lc_glyphs.add(gn)
            continue
        if "." in gn:
            base = gn.split(".")[0]
            if base in ref_ufo and base not in mark_glyphs:
                bu = ref_ufo[base].unicode
                if bu is not None and unicodedata.category(chr(bu)) == "Ll":
                    lc_glyphs.add(gn)
                    continue
        if "_" in gn and gn[0].islower() and not gn.startswith(("breve", "circumflex", "hook", "tilde", "acute", "grave")):
            first_part = gn.split("_")[0]
            if first_part in ref_ufo and first_part not in mark_glyphs:
                bu = ref_ufo[first_part].unicode
                if (bu is not None and unicodedata.category(chr(bu)) == "Ll") or first_part in EXTRA_LC_NAMES:
                    lc_glyphs.add(gn)

    # Recursively add any non-mark base glyphs referenced by lowercase composites
    changed = True
    while changed:
        changed = False
        for gn in list(lc_glyphs):
            for c in ref_ufo[gn].components:
                bg = c.baseGlyph
                if bg in all_names and bg not in mark_glyphs and bg not in lc_glyphs and ".sc" not in bg:
                    bu = ref_ufo[bg].unicode
                    if bu is None or unicodedata.category(chr(bu)) == "Ll":
                        lc_glyphs.add(bg)
                        changed = True

    # All letters (lowercase + uppercase + titlecase + .sc + letter alternates/ligatures)
    letter_glyphs: Set[str] = set(lc_glyphs)
    for gn in all_names:
        if gn in mark_glyphs or gn in figure_glyphs or gn in letter_glyphs:
            continue
        if gn == ".notdef":
            continue
        g = ref_ufo[gn]
        if g.unicode is not None:
            if unicodedata.category(chr(g.unicode)) in ("Ll", "Lu", "Lt"):
                letter_glyphs.add(gn)
                continue
        if gn.endswith(".sc") or ".sc." in gn:
            base = gn.split(".")[0]
            if base in ref_ufo and ref_ufo[base].unicode is not None:
                if unicodedata.category(chr(ref_ufo[base].unicode)) in ("Ll", "Lu", "Lt"):
                    letter_glyphs.add(gn)
                    continue
            elif base.endswith("-cy") or base in EXTRA_LC_NAMES or "_" in base:
                letter_glyphs.add(gn)
                continue
        if gn == "T_h.liga":
            letter_glyphs.add(gn)
            continue
        if "." in gn:
            base = gn.split(".")[0]
            if base in ref_ufo and ref_ufo[base].unicode is not None:
                if unicodedata.category(chr(ref_ufo[base].unicode)) in ("Ll", "Lu", "Lt"):
                    letter_glyphs.add(gn)
                    continue
        if "_" in gn and not gn.startswith(("breve", "circumflex")):
            first_part = gn.split("_")[0]
            if first_part in ref_ufo and ref_ufo[first_part].unicode is not None:
                if unicodedata.category(chr(ref_ufo[first_part].unicode)) in ("Ll", "Lu", "Lt"):
                    letter_glyphs.add(gn)
                    continue

    if "prosgegrammeni" in all_names and "prosgegrammeni" not in mark_glyphs:
        letter_glyphs.add("prosgegrammeni")

    return lc_glyphs, letter_glyphs, figure_glyphs, mark_glyphs


def scale_glyph_contours_about_center(g: ufoLib2.objects.Glyph, scale: float) -> None:
    if not g.contours or abs(scale - 1.0) < 1e-6:
        return
    xs = [pt.x for c in g.contours for pt in c]
    ys = [pt.y for c in g.contours for pt in c]
    if not xs or not ys:
        return
    cx = 0.5 * (min(xs) + max(xs))
    cy = 0.5 * (min(ys) + max(ys))
    for c in g.contours:
        for pt in c:
            pt.x = int(round(cx + scale * (pt.x - cx)))
            pt.y = int(round(cy + scale * (pt.y - cy)))


def scale_contour_about_center(contour, scale: float) -> None:
    if abs(scale - 1.0) < 1e-6:
        return
    xs = [pt.x for pt in contour]
    ys = [pt.y for pt in contour]
    if not xs or not ys:
        return
    cx = 0.5 * (min(xs) + max(xs))
    cy = 0.5 * (min(ys) + max(ys))
    for pt in contour:
        pt.x = int(round(cx + scale * (pt.x - cx)))
        pt.y = int(round(cy + scale * (pt.y - cy)))


def decompose_single_component_glyph(ufo: ufoLib2.Font, gn: str) -> None:
    """Replace a single-component glyph (like Italic dotbelowcomb -> dotaccent) with its contours."""
    g = ufo[gn]
    if g.contours or not g.components:
        return
    new_contours = []
    for comp in g.components:
        ref = ufo[comp.baseGlyph]
        t = comp.transformation
        for c in ref.contours:
            nc = copy.deepcopy(c)
            for pt in nc:
                px, py = t.transformPoint((pt.x, pt.y))
                pt.x = int(round(px))
                pt.y = int(round(py))
            new_contours.append(nc)
    g.clearComponents()
    for nc in new_contours:
        g.contours.append(nc)


def transform_master(
    src_path: Path,
    dst_path: Path,
    family_sub: str,
    cfg: dict,
    lc_glyphs: Set[str],
    letter_glyphs: Set[str],
    figure_glyphs: Set[str],
    mark_glyphs: Set[str],
) -> dict:
    is_italic = family_sub == "italic"
    ufo = ufoLib2.Font.open(src_path, lazy=False)

    # Update family name metadata
    fam_name = cfg["family_name"]
    ufo.info.familyName = fam_name
    if getattr(ufo.info, "openTypeNamePreferredFamilyName", None):
        ufo.info.openTypeNamePreferredFamilyName = fam_name
    if getattr(ufo.info, "styleMapFamilyName", None):
        ufo.info.styleMapFamilyName = fam_name
    if getattr(ufo.info, "postscriptFontName", None):
        ufo.info.postscriptFontName = None
    if getattr(ufo.info, "trademark", None):
        ufo.info.trademark = None

    # ------------------------------------------------------------------
    # B.1: Piecewise-linear Y transform on lowercase glyphs (+~2% x-height)
    # ------------------------------------------------------------------
    xh = float(ufo.info.xHeight)
    xh_scale = float(cfg["x_height"]["scale"])
    xh_new = int(round(xh * xh_scale))
    delta_y = xh_new - int(round(xh))
    over_margin = float(cfg["x_height"]["overshoot_margin"])
    xh_hi = xh + over_margin
    xh_hi_new = xh_hi * xh_scale

    bh = glyph_bounds(ufo, "h")
    asc = bh[3] if bh else 766.0

    def map_y(y: float) -> int:
        if y <= 0.0:
            return int(round(y))
        if y <= xh_hi:
            return int(round(y * xh_scale))
        if y < asc:
            t = (y - xh_hi) / (asc - xh_hi)
            return int(round(xh_hi_new + t * (asc - xh_hi_new)))
        return int(round(y))

    # Pre-check which mark components in lowercase composites sit at or above x-height
    lc_mark_raises: Dict[str, List[int]] = {}
    for gn in lc_glyphs:
        if gn not in ufo:
            continue
        g = ufo[gn]
        if not g.components:
            continue
        idxs: List[int] = []
        for ci, comp in enumerate(g.components):
            if comp.baseGlyph in mark_glyphs and comp.baseGlyph != "caron.alt":
                bp = BoundsPen(ufo)
                comp.draw(bp)
                if bp.bounds is not None and bp.bounds[1] >= xh - 20.0:
                    idxs.append(ci)
        if idxs:
            lc_mark_raises[gn] = idxs

    # Apply piecewise-linear Y transform to contours of lowercase glyphs + raise top anchors
    slant_tan = math.tan(math.radians(-(ufo.info.italicAngle or 0.0)))
    slant_dx = int(round(delta_y * slant_tan))
    lc_contour_count = 0
    for gn in lc_glyphs:
        if gn not in ufo:
            continue
        g = ufo[gn]
        if g.contours:
            for c in g.contours:
                for pt in c:
                    pt.y = map_y(float(pt.y))
            lc_contour_count += 1
        for a in g.anchors:
            if (a.name == "top" or (a.name and a.name.startswith("top"))) and a.y >= xh - 20.0:
                a.x = int(round(a.x + slant_dx))
                a.y = int(round(a.y + delta_y))

    # Raise top mark component offsets on lowercase composites
    lc_comp_raised = 0
    for gn, idxs in lc_mark_raises.items():
        g = ufo[gn]
        for ci in idxs:
            comp = g.components[ci]
            t = comp.transformation
            comp.transformation = type(t)(
                t.xx, t.xy, t.yx, t.yy, int(round(t.dx + slant_dx)), int(round(t.dy + delta_y))
            )
            lc_comp_raised += 1

    ufo.info.xHeight = xh_new

    # ------------------------------------------------------------------
    # B.2: Spacing (+7/side letters, +5/side figures, space 252, kern * 0.9)
    # ------------------------------------------------------------------
    let_sb = int(cfg["spacing"]["letter_sb_add"])
    fig_sb = int(cfg["spacing"]["figure_sb_add"])

    for gn in letter_glyphs:
        if gn not in ufo:
            continue
        g = ufo[gn]
        for c in g.contours:
            for pt in c:
                pt.x = int(round(pt.x + let_sb))
        for a in g.anchors:
            a.x = int(round(a.x + let_sb))

        let_comp_idxs = [i for i, c in enumerate(g.components) if c.baseGlyph in letter_glyphs]
        if len(let_comp_idxs) <= 1:
            for i, comp in enumerate(g.components):
                if i not in let_comp_idxs:
                    t = comp.transformation
                    comp.transformation = type(t)(t.xx, t.xy, t.yx, t.yy, int(round(t.dx + let_sb)), t.dy)
            g.width = int(round(g.width + 2 * let_sb))
        else:
            ordered = sorted(let_comp_idxs, key=lambda idx: g.components[idx].transformation.dx)
            for rank, idx in enumerate(ordered):
                if rank > 0:
                    comp = g.components[idx]
                    t = comp.transformation
                    comp.transformation = type(t)(t.xx, t.xy, t.yx, t.yy, int(round(t.dx + 2 * let_sb * rank)), t.dy)
            for i, comp in enumerate(g.components):
                if i not in let_comp_idxs:
                    t = comp.transformation
                    comp.transformation = type(t)(t.xx, t.xy, t.yx, t.yy, int(round(t.dx + let_sb)), t.dy)
            g.width = int(round(g.width + 2 * let_sb * len(let_comp_idxs)))

    for gn in figure_glyphs:
        if gn not in ufo:
            continue
        g = ufo[gn]
        for c in g.contours:
            for pt in c:
                pt.x = int(round(pt.x + fig_sb))
        for a in g.anchors:
            a.x = int(round(a.x + fig_sb))
        fig_comp_idxs = [i for i, c in enumerate(g.components) if c.baseGlyph in figure_glyphs]
        for i, comp in enumerate(g.components):
            if i not in fig_comp_idxs:
                t = comp.transformation
                comp.transformation = type(t)(t.xx, t.xy, t.yx, t.yy, int(round(t.dx + fig_sb)), t.dy)
        g.width = int(round(g.width + 2 * fig_sb))

    for gn in ufo.keys():
        if gn in letter_glyphs or gn in figure_glyphs or gn in mark_glyphs:
            continue
        g = ufo[gn]
        if not g.components:
            continue
        ref_lets = [i for i, c in enumerate(g.components) if c.baseGlyph in letter_glyphs]
        if len(ref_lets) >= 2:
            ordered = sorted(ref_lets, key=lambda idx: g.components[idx].transformation.dx)
            for rank, idx in enumerate(ordered):
                if rank > 0:
                    comp = g.components[idx]
                    t = comp.transformation
                    comp.transformation = type(t)(t.xx, t.xy, t.yx, t.yy, int(round(t.dx + 2 * let_sb * rank)), t.dy)
            g.width = int(round(g.width + 2 * let_sb * len(ref_lets)))

    sp_add = int(cfg["spacing"]["space_add"][family_sub])
    for sp_gn in ("space", "nbspace"):
        if sp_gn in ufo:
            ufo[sp_gn].width = int(round(ufo[sp_gn].width + sp_add))
    if "figurespace" in ufo:
        ufo["figurespace"].width = int(round(ufo["figurespace"].width + 2 * fig_sb))

    k_scale = float(cfg["spacing"]["kern_scale"])
    for pair in list(ufo.kerning.keys()):
        ufo.kerning[pair] = int(round(ufo.kerning[pair] * k_scale))

    # ------------------------------------------------------------------
    # B.3: Larger Vietnamese marks for 45+ eyes (scaled about bbox center)
    # ------------------------------------------------------------------
    mcfg = cfg["marks"]
    s_acute = float(mcfg["acute"])
    s_grave = float(mcfg["grave"])
    s_tilde = float(mcfg["tilde"])
    s_tilde_st = float(mcfg.get("tilde_stack", s_tilde))
    s_hook = float(mcfg["hook"])
    s_hook_st = float(mcfg.get("hook_stack", s_hook))
    s_dot = float(mcfg["dotbelow"])

    if "dotbelowcomb" in ufo and not ufo["dotbelowcomb"].contours and ufo["dotbelowcomb"].components:
        decompose_single_component_glyph(ufo, "dotbelowcomb")

    mark_scale_map: Dict[str, float] = {
        "acute": s_acute,
        "acute.case": s_acute,
        "acutecomb": s_acute,
        "grave": s_grave,
        "grave.case": s_grave,
        "gravecomb": s_grave,
        "tilde": s_tilde,
        "tilde.case": s_tilde,
        "tildecomb": s_tilde,
        "tilde.case.stack": s_tilde_st,
        "tildecomb.stack": s_tilde_st,
        "hook.case": s_hook,
        "hookabovecomb": s_hook,
        "hook.case.stack": s_hook_st,
        "hookabovecomb.stack": s_hook_st,
        "dotbelowcomb": s_dot,
    }
    marks_scaled = 0
    for mgn, sc in mark_scale_map.items():
        if mgn in ufo and ufo[mgn].contours:
            scale_glyph_contours_about_center(ufo[mgn], sc)
            marks_scaled += 1

    lig_case = "circumflexcomb_hookabovecomb.case"
    if not is_italic and lig_case in ufo:
        g_lig = ufo[lig_case]
        if len(g_lig.contours) == 2 and len(g_lig.components) == 0:
            scale_contour_about_center(g_lig.contours[1], s_hook_st)
            marks_scaled += 1

    ufo.save(dst_path, overwrite=True)
    return {
        "master": f"{family_sub}/{src_path.stem}",
        "xh_old": int(round(xh)),
        "xh_new": xh_new,
        "delta_y": delta_y,
        "lc_cnt": lc_contour_count,
        "lc_comp_up": lc_comp_raised,
        "marks_scaled": marks_scaled,
        "space": int(round(ufo["space"].width)),
    }


def update_designspace(src_ds: Path, dst_ds: Path, family_name: str) -> None:
    tree = ET.parse(src_ds)
    root = tree.getroot()

    orig_fam = "Cau"
    for src in root.findall("./sources/source"):
        if src.attrib.get("familyname"):
            orig_fam = src.attrib["familyname"]
            break

    if orig_fam != family_name:
        def swap_prefix(val: str, old: str, new: str) -> str:
            if val == old:
                return new
            if val.startswith(old + " "):
                return new + val[len(old):]
            return val.replace(old, new)

        old_compact = orig_fam.replace(" ", "")
        new_compact = family_name.replace(" ", "")

        for src in root.findall("./sources/source"):
            if "familyname" in src.attrib:
                src.attrib["familyname"] = family_name
            if "name" in src.attrib:
                src.attrib["name"] = swap_prefix(src.attrib["name"], orig_fam, family_name)

        for inst in root.findall("./instances/instance"):
            for attr in ("name", "familyname", "stylemapfamilyname"):
                if attr in inst.attrib:
                    inst.attrib[attr] = swap_prefix(inst.attrib[attr], orig_fam, family_name)
            if "filename" in inst.attrib:
                inst.attrib["filename"] = inst.attrib["filename"].replace(old_compact, new_compact)

    tree.write(dst_ds, encoding="UTF-8", xml_declaration=True)


def _worker_transform(args_tuple):
    return transform_master(*args_tuple)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate derived Cau Comfort UFOs from Cau UFOs.")
    parser.add_argument("--config", type=Path, default=Path("sources/config/comfort.json"))
    parser.add_argument("--src-root", type=Path, default=Path("sources/ufo"))
    parser.add_argument("--dst-root", type=Path, default=Path("build/sources_comfort"))
    parser.add_argument("--workers", type=int, default=min(6, os.cpu_count() or 4))
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    fam_name = cfg["family_name"]

    # Always regenerate Comfort UFOs cleanly from the edited Cau UFOs
    if args.dst_root.exists():
        shutil.rmtree(args.dst_root)
    args.dst_root.mkdir(parents=True, exist_ok=True)

    jobs = []
    for fam, src_ds_name, dst_ds_name, default_ufo_name in (
        ("roman", "Literata.designspace", "CauComfort.designspace", "Literata-Regular.ufo"),
        ("italic", "Literata-Italic.designspace", "CauComfort-Italic.designspace", "Literata-Italic.ufo"),
    ):
        src_fam = args.src_root / fam
        dst_fam = args.dst_root / fam
        dst_fam.mkdir(parents=True, exist_ok=True)

        update_designspace(src_fam / src_ds_name, dst_fam / dst_ds_name, fam_name)

        ref_ufo = ufoLib2.Font.open(src_fam / default_ufo_name, lazy=True)
        lc_g, let_g, fig_g, mk_g = classify_glyphs(ref_ufo)
        print(
            f"[{fam}] Classified glyphs: lc={len(lc_g)}, letters={len(let_g)}, "
            f"figures={len(fig_g)}, marks={len(mk_g)}",
            flush=True,
        )

        for up in sorted(src_fam.glob("*.ufo")):
            jobs.append((up, dst_fam / up.name, fam, cfg, lc_g, let_g, fig_g, mk_g))

    with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers) as ex:
        summaries = list(ex.map(_worker_transform, jobs))

    print(f"\n{'Master':26s} | {'xH':>9s} | {'dY':>3s} | {'lcCnt':>5s} | {'lcMkUp':>6s} | {'MkSc':>4s} | {'space':>5s}")
    print("-" * 74)
    for r in summaries:
        print(
            f"{r['master']:26s} | {r['xh_old']:4d}->{r['xh_new']:<4d} | {r['delta_y']:+3d} | "
            f"{r['lc_cnt']:5d} | {r['lc_comp_up']:6d} | {r['marks_scaled']:4d} | {r['space']:5d}"
        )
    print(f"Transformed 16 Comfort masters in {time.perf_counter() - t0:.1f}s.", flush=True)

    # Re-run sibling vn_marks.py on Comfort UFOs so all 48 VN composites & 16 ccmp ligatures
    # re-place cleanly around the raised x-height & enlarged marks
    vn_cfg = Path(cfg.get("vn_marks_config", "sources/config/vn_marks.json"))
    vn_script = Path(__file__).resolve().parent / "vn_marks.py"
    cmd = [
        sys.executable,
        str(vn_script),
        "--ufo-root", str(args.dst_root),
        "--config", str(vn_cfg),
        "--no-backup",
        "--quiet-table",
    ]
    print(f"\nRe-running vn_marks.py on {args.dst_root}...", flush=True)
    rc = subprocess.call(cmd)
    if rc != 0:
        print(f"ERROR: vn_marks.py failed with exit code {rc}", file=sys.stderr)
        return rc
    print(f"Total make_comfort.py elapsed: {time.perf_counter() - t0:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
