#!/usr/bin/env python3
"""
Generate GRAD (-50 .. 0 .. +100) variable font designspaces and sparse GRAD UFO masters
for Cau (roman & italic) and Cau Comfort (roman & italic), writing exclusively under build/.

Modes (configured via sources/config/grad.json `"mode"`):
  - `"reading_lean"` (default from v0.5.2):
      Instead of 16 full GRAD masters across all 8 (opsz, wght) masters, generates 4 GRAD
      masters at the default opsz (12pt, wght 400 and 900, GRAD -50 and +100) whose grade
      deltas are calibrated at each family's reading optical size:
        * Cau (roman & italic):         opsz = 9.5pt (opsz_norm = -0.50)
        * Cau Comfort (roman & italic): opsz = 8.0pt (opsz_norm = -0.80)
      At wght=900:
        * GRAD +100 is clamped to 0 (identity), matching v0.5.1 and preventing counter
          collapse at Black across all optical sizes.
        * Simple glyphs whose Bold (wght 700/730) outline would differ by <=
          `sparse_wght_tolerance` from the wght=400 GRAD delta are omitted from the
          wght=900 GRAD masters (all composites and transformed-component bases are
          retained so --flatten-components and DecomposeTransformedComponentsFilter stay
          exact).
      Result: 4 GRAD masters per VF instead of 16 (12 total masters vs 24), cutting pre-subset
      VF size from ~2.0 MB to ~1.1–1.2 MB (~0.72–0.76 MB after Latin+VN subsetting), while
      matching v0.5.1 outlines within <= 2u at all 4 reading coordinates and Cau Dark,
      preserving 0 HVAR/phantom/kern GRAD deltas everywhere, and keeping extreme corners
      (opsz 72 x wght 200/900) completely unbroken.
  - `"full"` (legacy v0.5.0/v0.5.1):
      Generates 16 sparse GRAD masters (GRAD -50 and +100 at every one of the 8 base masters).

Usage:
  python tools/make_grad.py
  python tools/make_grad.py --config sources/config/grad.json --out-root build/sources_grad
"""

from __future__ import annotations

import argparse
import concurrent.futures
import copy
import json
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

import ufoLib2
from fontTools.designspaceLib import DesignSpaceDocument
from fontTools.pens.boundsPen import BoundsPen
from fontTools.varLib.models import VariationModel, normalizeLocation

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


STACKED_VN_GLYPHS: Set[str] = {
    "Acircumflextilde", "Ecircumflextilde", "Ocircumflextilde",
    "Abreveacute", "Abrevegrave", "Abrevehookabove", "Abrevetilde",
    "acircumflextilde", "ecircumflextilde", "ocircumflextilde",
    "abreveacute", "abrevegrave", "abrevehookabove", "abrevetilde",
    "acircumflextilde.sc", "ecircumflextilde.sc", "ocircumflextilde.sc",
    "abreveacute.sc", "abrevegrave.sc", "abrevehookabove.sc", "abrevetilde.sc",
}


def _compute_weights(
    model: VariationModel,
    ds_triples: Dict[str, Tuple[float, float, float]],
    opsz_name: str,
    wght_name: str,
    o_ds: float,
    w_ds: float,
    n_masters: int,
    allow_extrapolation: bool = False,
) -> List[float]:
    """Compute linear master weights for target designspace coordinate (o_ds, w_ds)."""
    w_min, w_def, w_max = ds_triples[wght_name]

    if not allow_extrapolation:
        t_norm = normalizeLocation({opsz_name: o_ds, wght_name: w_ds}, ds_triples)
        return [
            float(model.interpolateFromMasters(t_norm, [1.0 if j == i else 0.0 for j in range(n_masters)]))
            for i in range(n_masters)
        ]

    if w_ds < w_min:
        t = (w_min - w_ds) / (w_def - w_min)
        w0 = _compute_weights(model, ds_triples, opsz_name, wght_name, o_ds, w_min, n_masters, False)
        w1 = _compute_weights(model, ds_triples, opsz_name, wght_name, o_ds, w_def, n_masters, False)
        return [(1.0 + t) * a - t * b for a, b in zip(w0, w1)]
    if w_ds > w_max:
        t = (w_ds - w_max) / (w_max - w_def)
        w0 = _compute_weights(model, ds_triples, opsz_name, wght_name, o_ds, w_max, n_masters, False)
        w1 = _compute_weights(model, ds_triples, opsz_name, wght_name, o_ds, w_def, n_masters, False)
        return [(1.0 + t) * a - t * b for a, b in zip(w0, w1)]

    return _compute_weights(model, ds_triples, opsz_name, wght_name, o_ds, w_ds, n_masters, False)


def _fix_uni02bb_metrics(masters: Sequence[ufoLib2.Font], ref_glyph: str = "quoteleft") -> int:
    """
    Give U+02BB (commaturnedmod / uni02BB, spacing modifier letter ʻokina) the advance
    width and centered sidebearings of `quoteleft` in every master, only if it is a
    spacing glyph (U+02BB) with its own contour and zero advance width.
    Applied in-memory during build so sources/ufo/ outlines remain untouched.
    """
    target_gn = "commaturnedmod"
    if not all(target_gn in m and ref_glyph in m for m in masters):
        return 0
    for m in masters:
        g = m[target_gn]
        if g.unicode != 0x02BB or not g.contours or g.components:
            return 0

    fixed = 0
    for m in masters:
        g = m[target_gn]
        ql = m[ref_glyph]
        if g.width != 0:
            continue
        bp_g = BoundsPen(m)
        g.draw(bp_g)
        bp_q = BoundsPen(m)
        ql.draw(bp_q)
        if bp_g.bounds is None or bp_q.bounds is None:
            continue
        gx0, _, gx1, _ = bp_g.bounds
        qx0, _, qx1, _ = bp_q.bounds
        dx = int(round(0.5 * (qx0 + qx1) - 0.5 * (gx0 + gx1)))
        for contour in g.contours:
            for pt in contour:
                pt.x = int(round(pt.x + dx))
        for anc in g.anchors:
            anc.x = int(round(anc.x + dx))
        g.width = int(round(ql.width))
        fixed += 1
    return fixed


def _resolve_target_weight(
    ax_wght,
    w_ds: float,
    gv: float,
    k: float,
    weight_space: str,
    end_behavior: str,
    extrap_damping: float,
    w_ds_min: float,
    w_ds_max: float,
) -> Tuple[float, bool, Optional[str]]:
    """Return (tgt_ds, allow_extrap, note_or_None)."""
    w_user = float(ax_wght.map_backward(w_ds))
    allow_extrap = False
    note = None
    if weight_space == "user":
        raw_u = w_user + gv * k
        if raw_u < ax_wght.minimum:
            if end_behavior == "clamp" or extrap_damping <= 0.0:
                tgt_u = ax_wght.minimum
                tgt_ds = float(ax_wght.map_forward(tgt_u))
                note = f"w{w_user:g}->clamp({tgt_u:g})"
            else:
                tgt_ds = w_ds_min + (raw_u - ax_wght.minimum) * extrap_damping
                allow_extrap = True
                note = f"w{w_user:g}->extrap_ds({tgt_ds:.1f})"
        elif raw_u > ax_wght.maximum:
            if end_behavior == "clamp" or extrap_damping <= 0.0:
                tgt_u = ax_wght.maximum
                tgt_ds = float(ax_wght.map_forward(tgt_u))
                note = f"w{w_user:g}->clamp({tgt_u:g})"
            else:
                tgt_ds = w_ds_max + (raw_u - ax_wght.maximum) * extrap_damping
                allow_extrap = True
                note = f"w{w_user:g}->extrap_ds({tgt_ds:.1f})"
        else:
            tgt_ds = float(ax_wght.map_forward(raw_u))
    else:
        raw_ds = w_ds + gv * k
        if raw_ds < w_ds_min:
            if end_behavior == "clamp" or extrap_damping <= 0.0:
                tgt_ds = w_ds_min
                note = f"ds{w_ds:g}->clamp({tgt_ds:g})"
            else:
                tgt_ds = w_ds_min + (raw_ds - w_ds_min) * extrap_damping
                allow_extrap = True
        elif raw_ds > w_ds_max:
            if end_behavior == "clamp" or extrap_damping <= 0.0:
                tgt_ds = w_ds_max
                note = f"ds{w_ds:g}->clamp({tgt_ds:g})"
            else:
                tgt_ds = w_ds_max + (raw_ds - w_ds_max) * extrap_damping
                allow_extrap = True
        else:
            tgt_ds = raw_ds
    return tgt_ds, allow_extrap, note


def _compute_delta_terms(
    model: VariationModel,
    ds_triples: Dict[str, Tuple[float, float, float]],
    opsz_name: str,
    wght_name: str,
    masters: Sequence[ufoLib2.Font],
    o_eval_ds: float,
    w_eval_ds: float,
    tgt_ds: float,
    allow_extrap: bool,
    sparse_glyphs: Sequence[str],
) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]], Dict[str, float], bool]:
    """
    Compute (base_idx_wt, tgt_idx_wt, dw_map, is_identity) for a GRAD delta evaluated at
    base=(o_eval_ds, w_eval_ds) -> target=(o_eval_ds, tgt_ds).
    """
    n_masters = len(masters)
    if abs(tgt_ds - w_eval_ds) < 1e-9:
        return [], [], {}, True

    base_w = _compute_weights(model, ds_triples, opsz_name, wght_name, o_eval_ds, w_eval_ds, n_masters, False)
    tgt_w = _compute_weights(model, ds_triples, opsz_name, wght_name, o_eval_ds, tgt_ds, n_masters, allow_extrap)
    base_nz = [(j, wt) for j, wt in enumerate(base_w) if abs(wt) > 1e-12]
    tgt_nz = [(j, wt) for j, wt in enumerate(tgt_w) if abs(wt) > 1e-12]

    dw_map: Dict[str, float] = {}
    for gn in sparse_glyphs:
        wb = 0.0
        for j, wt in base_nz:
            wb += wt * masters[j][gn].width
        wtgt = 0.0
        for j, wt in tgt_nz:
            wtgt += wt * masters[j][gn].width
        dw_map[gn] = wtgt - wb
    return base_nz, tgt_nz, dw_map, False


def _eval_glyph_grad_delta_fast(
    glyph_by_master: Sequence,
    orig_g,
    gn: str,
    base_nz: Sequence[Tuple[int, float]],
    tgt_nz: Sequence[Tuple[int, float]],
    dw_map: Dict[str, float],
    is_identity: bool,
    gv: float,
    recenter_components: bool,
    stacked_plus_dy_pad: int,
):
    """
    Fast float delta computation for glyph `gn` using pre-fetched `glyph_by_master`.
    Returns (contour_deltas, anchor_deltas, component_deltas).
    """
    if is_identity:
        c_d = [[(0.0, 0.0)] * len(c) for c in orig_g.contours]
        a_d = [(0.0, 0.0)] * len(orig_g.anchors)
        k_d = [(0.0, 0.0, 0.0, 0.0, 0.0, 0.0)] * len(orig_g.components)
        return c_d, a_d, k_d

    shift_x = -0.5 * dw_map[gn]

    net_map: Dict[int, float] = {}
    for j, wt in tgt_nz:
        net_map[j] = net_map.get(j, 0.0) + wt
    for j, wt in base_nz:
        net_map[j] = net_map.get(j, 0.0) - wt
    net_terms = [(glyph_by_master[j], wt) for j, wt in net_map.items() if abs(wt) > 1e-12]

    # 1. Contours
    c_d: List[List[Tuple[float, float]]] = []
    for ci in range(len(orig_g.contours)):
        n_pts = len(orig_g.contours[ci])
        c_terms = [(mg.contours[ci], wt) for mg, wt in net_terms]
        cd_i: List[Tuple[float, float]] = []
        for pi in range(n_pts):
            dx = shift_x
            dy = 0.0
            for c_obj, wt in c_terms:
                pt = c_obj[pi]
                dx += wt * pt.x
                dy += wt * pt.y
            cd_i.append((dx, dy))
        c_d.append(cd_i)

    # 2. Anchors
    a_d: List[Tuple[float, float]] = []
    if orig_g.anchors:
        for ai, anc in enumerate(orig_g.anchors):
            aname = anc.name
            can_interp = True
            dx = shift_x
            dy = 0.0
            for mg, wt in net_terms:
                mg_ancs = mg.anchors
                if ai < len(mg_ancs) and mg_ancs[ai].name == aname:
                    ma = mg_ancs[ai]
                else:
                    ma = next((a for a in mg_ancs if a.name == aname), None)
                if ma is None:
                    can_interp = False
                    break
                dx += wt * ma.x
                dy += wt * ma.y
            a_d.append((dx, dy) if can_interp else (shift_x, 0.0))

    # 3. Components
    k_d: List[Tuple[float, float, float, float, float, float]] = []
    if recenter_components and orig_g.components:
        tgt_gs = [(glyph_by_master[j], wt) for j, wt in tgt_nz]
        for ci, comp in enumerate(orig_g.components):
            bgn = comp.baseGlyph
            if not all(ci < len(mg.components) and mg.components[ci].baseGlyph == bgn for mg, _ in net_terms):
                k_d.append((0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
                continue
            dxx = dxy = dyx = dyy = ddx = ddy = 0.0
            for mg, wt in net_terms:
                t = mg.components[ci].transformation
                dxx += wt * t.xx
                dxy += wt * t.xy
                dyx += wt * t.yx
                dyy += wt * t.yy
                ddx += wt * t.dx
                ddy += wt * t.dy
            t_xx = 0.0
            t_yx = 0.0
            for mg, wt in tgt_gs:
                t = mg.components[ci].transformation
                t_xx += wt * t.xx
                t_yx += wt * t.yx
            shift_b = -0.5 * dw_map.get(bgn, 0.0)
            ddx += shift_x - t_xx * shift_b
            ddy += -t_yx * shift_b
            if (
                gv > 0
                and stacked_plus_dy_pad > 0
                and gn in STACKED_VN_GLYPHS
                and len(orig_g.components) >= 3
                and ci >= 1
                and bgn.startswith(("acute", "grave", "hook", "tilde"))
            ):
                ddy += float(stacked_plus_dy_pad)
            k_d.append((dxx, dxy, dyx, dyy, ddx, ddy))
    else:
        k_d = [(0.0, 0.0, 0.0, 0.0, 0.0, 0.0)] * len(orig_g.components)

    return c_d, a_d, k_d


def _quantize_delta(orig_g, delta_tuple):
    """Quantize float deltas the same way v0.5.1 quantized each master: int(round(orig + d)) - orig."""
    c_d, a_d, k_d = delta_tuple
    c_q = [
        [
            (
                float(int(round(pt.x + dx)) - pt.x),
                float(int(round(pt.y + dy)) - pt.y),
            )
            for pt, (dx, dy) in zip(contour, cd_i)
        ]
        for contour, cd_i in zip(orig_g.contours, c_d)
    ]
    a_q = [
        (
            float(int(round(anc.x + dx)) - anc.x),
            float(int(round(anc.y + dy)) - anc.y),
        )
        for anc, (dx, dy) in zip(orig_g.anchors, a_d)
    ]
    k_q = []
    for comp, (dxx, dxy, dyx, dyy, ddx, ddy) in zip(orig_g.components, k_d):
        tt = comp.transformation
        k_q.append(
            (
                round(tt.xx + dxx, 6) - tt.xx,
                round(tt.xy + dxy, 6) - tt.xy,
                round(tt.yx + dyx, 6) - tt.yx,
                round(tt.yy + dyy, 6) - tt.yy,
                float(int(round(tt.dx + ddx)) - tt.dx),
                float(int(round(tt.dy + ddy)) - tt.dy),
            )
        )
    return c_q, a_q, k_q


def _blend_deltas(d1, d2, alpha: float):
    """Return (1 - alpha) * d1 + alpha * d2."""
    w1 = 1.0 - alpha
    w2 = alpha
    c1, a1, k1 = d1
    c2, a2, k2 = d2
    c_out = [
        [(w1 * p1[0] + w2 * p2[0], w1 * p1[1] + w2 * p2[1]) for p1, p2 in zip(ci1, ci2)]
        for ci1, ci2 in zip(c1, c2)
    ]
    a_out = [(w1 * p1[0] + w2 * p2[0], w1 * p1[1] + w2 * p2[1]) for p1, p2 in zip(a1, a2)]
    k_out = [
        tuple(w1 * v1 + w2 * v2 for v1, v2 in zip(ki1, ki2))
        for ki1, ki2 in zip(k1, k2)
    ]
    return c_out, a_out, k_out


def _apply_glyph_delta(orig_g, delta_tuple):
    """Apply float deltas to a deep copy of `orig_g`, preserving exact advance width."""
    c_d, a_d, k_d = delta_tuple
    new_g = copy.deepcopy(orig_g)
    new_g.width = orig_g.width

    for ci, contour in enumerate(new_g.contours):
        cd_i = c_d[ci]
        for pi, pt in enumerate(contour):
            dx, dy = cd_i[pi]
            pt.x = int(round(pt.x + dx))
            pt.y = int(round(pt.y + dy))

    for ai, anc in enumerate(new_g.anchors):
        dx, dy = a_d[ai]
        anc.x = int(round(anc.x + dx))
        anc.y = int(round(anc.y + dy))

    for ci, comp in enumerate(new_g.components):
        dxx, dxy, dyx, dyy, ddx, ddy = k_d[ci]
        tt = comp.transformation
        comp.transformation = type(tt)(
            round(tt.xx + dxx, 6),
            round(tt.xy + dxy, 6),
            round(tt.yx + dyx, 6),
            round(tt.yy + dyy, 6),
            int(round(tt.dx + ddx)),
            int(round(tt.dy + ddy)),
        )

    return new_g


def _max_delta_diff(d1, d2) -> float:
    """Max coordinate difference across contour points and component offsets between two delta tuples."""
    c1, _a1, k1 = d1
    c2, _a2, k2 = d2
    best = 0.0
    for ci1, ci2 in zip(c1, c2):
        for p1, p2 in zip(ci1, ci2):
            dx = abs(p1[0] - p2[0])
            dy = abs(p1[1] - p2[1])
            if dx > best:
                best = dx
            if dy > best:
                best = dy
    for ki1, ki2 in zip(k1, k2):
        dx = abs(ki1[4] - ki2[4])
        dy = abs(ki1[5] - ki2[5])
        if dx > best:
            best = dx
        if dy > best:
            best = dy
    return best


def _collect_transformed_component_bases(ufo: ufoLib2.Font, valid_pool: Set[str]) -> Set[str]:
    """
    Collect all base glyphs (transitively) referenced by any transformed component
    ((xx, xy, yx, yy) != (1, 0, 0, 1)) so DecomposeTransformedComponentsFilter always
    has those bases present in sparse masters.
    """
    needed: Set[str] = set()
    for gn in valid_pool:
        for comp in ufo[gn].components:
            t = comp.transformation
            if (
                abs(t.xx - 1.0) > 1e-5
                or abs(t.xy) > 1e-5
                or abs(t.yx) > 1e-5
                or abs(t.yy - 1.0) > 1e-5
            ):
                bgn = comp.baseGlyph
                if bgn in valid_pool:
                    needed.add(bgn)
    # Transitive closure of any nested references inside those bases
    queue = list(needed)
    while queue:
        gn = queue.pop()
        for comp in ufo[gn].components:
            bgn = comp.baseGlyph
            if bgn in valid_pool and bgn not in needed:
                needed.add(bgn)
                queue.append(bgn)
    return needed


def _make_empty_grad_ufo(orig_ufo: ufoLib2.Font, style_name: str) -> ufoLib2.Font:
    """Create a sparse GRAD UFO with matching info/lib/groups/features and empty kerning."""
    grad_ufo = ufoLib2.Font()
    grad_ufo.info = copy.deepcopy(orig_ufo.info)
    grad_ufo.info.styleName = style_name
    grad_ufo.lib = copy.deepcopy(orig_ufo.lib)
    grad_ufo.groups = copy.deepcopy(orig_ufo.groups)
    grad_ufo.features.text = orig_ufo.features.text
    return grad_ufo


def _generate_one_designspace(
    src_ds_path: Path,
    dst_dir: Path,
    dst_ds_name: str,
    family_key: str,
    cfg: dict,
) -> Dict[str, object]:
    t_start = time.perf_counter()
    ds = DesignSpaceDocument.fromfile(src_ds_path)
    ax_opsz = next(a for a in ds.axes if a.tag == "opsz")
    ax_wght = next(a for a in ds.axes if a.tag == "wght")

    grad_cfg = cfg["axis"]
    grad_min = float(grad_cfg["minimum"])
    grad_def = float(grad_cfg["default"])
    grad_max = float(grad_cfg["maximum"])
    grad_tag = str(grad_cfg["tag"])
    grad_name = str(grad_cfg["name"])

    k = float(cfg.get("k", 1.0))
    weight_space = str(cfg.get("weight_space", "user"))
    end_behavior = str(cfg.get("end_behavior", "clamp"))
    extrap_damping = float(cfg.get("extrap_damping", 0.0))
    recenter_components = bool(cfg.get("recenter_components", True))
    stacked_plus_dy_pad = int(cfg.get("stacked_grad_plus_dy_pad", 2))
    mode = str(cfg.get("mode", "reading_lean"))

    ds_triples = {
        ax_opsz.name: (
            ax_opsz.map_forward(ax_opsz.minimum),
            ax_opsz.map_forward(ax_opsz.default),
            ax_opsz.map_forward(ax_opsz.maximum),
        ),
        ax_wght.name: (
            ax_wght.map_forward(ax_wght.minimum),
            ax_wght.map_forward(ax_wght.default),
            ax_wght.map_forward(ax_wght.maximum),
        ),
    }
    w_ds_min, _w_ds_def, w_ds_max = ds_triples[ax_wght.name]

    master_paths = [src_ds_path.parent / s.filename for s in ds.sources]
    masters = [ufoLib2.Font.open(p, lazy=False, validate=False) for p in master_paths]
    ref_02bb = cfg.get("fix_uni02bb_from")
    if ref_02bb:
        _fix_uni02bb_metrics(masters, str(ref_02bb))
    master_locs = [dict(s.location) for s in ds.sources]
    norm_locs = [normalizeLocation(loc, ds_triples) for loc in master_locs]
    model = VariationModel(norm_locs, axisOrder=[ax_opsz.name, ax_wght.name])
    n_masters = len(masters)

    default_ufo = masters[0]
    sparse_glyphs: List[str] = []
    omitted_empty = 0
    for gn in default_ufo.keys():
        g = default_ufo[gn]
        if g.contours or g.components or g.anchors:
            sparse_glyphs.append(gn)
        else:
            omitted_empty += 1
    sparse_pool = set(sparse_glyphs)
    glyph_cache = {gn: [m[gn] for m in masters] for gn in sparse_glyphs}

    dst_dir.mkdir(parents=True, exist_ok=True)
    generated_sources: List[Tuple[str, str, str, str, Dict[str, float]]] = []
    clamped_notes: List[str] = []
    master_glyph_counts: List[str] = []
    base_json_map: Dict[str, str] = {}

    for src_desc, orig_ufo in zip(ds.sources, masters):
        base_stem = Path(src_desc.filename).stem
        base_json_name = f"{base_stem}.ufo.json"
        with open(dst_dir / base_json_name, "wb") as jf:
            orig_ufo.json_dump(jf)
        base_json_map[src_desc.filename] = base_json_name

    if mode == "full":
        for mi, (src_desc, orig_ufo, loc) in enumerate(zip(ds.sources, masters, master_locs)):
            o_ds = float(loc[ax_opsz.name])
            w_ds = float(loc[ax_wght.name])
            base_stem = Path(src_desc.filename).stem
            base_style = src_desc.styleName or base_stem
            base_fam = src_desc.familyName or orig_ufo.info.familyName or "Cau"

            for gv, g_tag in ((grad_min, f"GRAD{int(grad_min)}"), (grad_max, f"GRAD+{int(grad_max)}")):
                tgt_ds, allow_extrap, note = _resolve_target_weight(
                    ax_wght, w_ds, gv, k, weight_space, end_behavior, extrap_damping, w_ds_min, w_ds_max
                )
                if note:
                    clamped_notes.append(f"{base_stem}@{g_tag}:{note}")
                t_args = _compute_delta_terms(
                    model, ds_triples, ax_opsz.name, ax_wght.name, masters,
                    o_ds, w_ds, tgt_ds, allow_extrap, sparse_glyphs
                )
                grad_ufo = _make_empty_grad_ufo(orig_ufo, f"{base_style} {g_tag}")
                for gn in sparse_glyphs:
                    dt = _eval_glyph_grad_delta_fast(
                        glyph_cache[gn], glyph_cache[gn][mi], gn, *t_args, gv, recenter_components, stacked_plus_dy_pad
                    )
                    grad_ufo[gn] = _apply_glyph_delta(glyph_cache[gn][mi], dt)
                ufo_filename = f"{base_stem}-{g_tag}.ufo.json"
                with open(dst_dir / ufo_filename, "wb") as jf:
                    grad_ufo.json_dump(jf)
                new_loc = dict(loc)
                new_loc[grad_name] = gv
                generated_sources.append((
                    ufo_filename, f"{base_fam} {base_style} {g_tag}", base_fam, f"{base_style} {g_tag}", new_loc
                ))
                master_glyph_counts.append(f"{base_stem}-{g_tag}:{len(grad_ufo)}")
    else:
        cal_cfg = cfg.get("calibration_opsz_norm", -0.5)
        if isinstance(cal_cfg, dict):
            o_cal_norm = float(cal_cfg.get(family_key, -0.5))
        else:
            o_cal_norm = float(cal_cfg)
        alpha_o7 = -o_cal_norm  # weight of opsz=7pt (0..1); (1 - alpha_o7) is weight of opsz=12pt
        sparse_wght_tol = float(cfg.get("sparse_wght_tolerance", 1.2))
        max_w_bold = 0.59 if family_key == "comfort" else 0.50

        def find_master(o_target: float, w_target: float) -> int:
            for idx, nloc in enumerate(norm_locs):
                if abs(nloc[ax_opsz.name] - o_target) < 1e-6 and abs(nloc[ax_wght.name] - w_target) < 1e-6:
                    return idx
            raise RuntimeError(f"Could not find base master at normalized ({o_target}, {w_target})")

        i_reg = find_master(0.0, 0.0)    # 12pt Regular/Italic
        i_m1 = find_master(-1.0, 0.0)    # 7pt Regular/Italic
        i_m4 = find_master(0.0, 1.0)     # 12pt Black
        i_m7 = find_master(-1.0, 1.0)    # 7pt Black

        w_reg_ds = float(master_locs[i_reg][ax_wght.name])
        w_m4_ds = float(master_locs[i_m4][ax_wght.name])
        o_reg_ds = float(master_locs[i_reg][ax_opsz.name])
        o_m1_ds = float(master_locs[i_m1][ax_opsz.name])

        t_m50_400, ex_m50_400, note = _resolve_target_weight(
            ax_wght, w_reg_ds, grad_min, k, weight_space, end_behavior, extrap_damping, w_ds_min, w_ds_max
        )
        if note:
            clamped_notes.append(f"Reg@GRAD{int(grad_min)}:{note}")
        t_p100_400, ex_p100_400, note = _resolve_target_weight(
            ax_wght, w_reg_ds, grad_max, k, weight_space, end_behavior, extrap_damping, w_ds_min, w_ds_max
        )
        if note:
            clamped_notes.append(f"Reg@GRAD+{int(grad_max)}:{note}")
        t_m50_900, ex_m50_900, note = _resolve_target_weight(
            ax_wght, w_m4_ds, grad_min, k, weight_space, end_behavior, extrap_damping, w_ds_min, w_ds_max
        )
        if note:
            clamped_notes.append(f"M4@GRAD{int(grad_min)}:{note}")
        t_p100_900, ex_p100_900, note = _resolve_target_weight(
            ax_wght, w_m4_ds, grad_max, k, weight_space, end_behavior, extrap_damping, w_ds_min, w_ds_max
        )
        if note:
            clamped_notes.append(f"M4@GRAD+{int(grad_max)}:{note}")

        terms = {
            ("o12", 400, -1): _compute_delta_terms(
                model, ds_triples, ax_opsz.name, ax_wght.name, masters,
                o_reg_ds, w_reg_ds, t_m50_400, ex_m50_400, sparse_glyphs
            ),
            ("o12", 400, +1): _compute_delta_terms(
                model, ds_triples, ax_opsz.name, ax_wght.name, masters,
                o_reg_ds, w_reg_ds, t_p100_400, ex_p100_400, sparse_glyphs
            ),
            ("o12", 900, -1): _compute_delta_terms(
                model, ds_triples, ax_opsz.name, ax_wght.name, masters,
                o_reg_ds, w_m4_ds, t_m50_900, ex_m50_900, sparse_glyphs
            ),
            ("o12", 900, +1): _compute_delta_terms(
                model, ds_triples, ax_opsz.name, ax_wght.name, masters,
                o_reg_ds, w_m4_ds, t_p100_900, ex_p100_900, sparse_glyphs
            ),
            ("o7", 400, -1): _compute_delta_terms(
                model, ds_triples, ax_opsz.name, ax_wght.name, masters,
                o_m1_ds, w_reg_ds, t_m50_400, ex_m50_400, sparse_glyphs
            ),
            ("o7", 400, +1): _compute_delta_terms(
                model, ds_triples, ax_opsz.name, ax_wght.name, masters,
                o_m1_ds, w_reg_ds, t_p100_400, ex_p100_400, sparse_glyphs
            ),
            ("o7", 900, -1): _compute_delta_terms(
                model, ds_triples, ax_opsz.name, ax_wght.name, masters,
                o_m1_ds, w_m4_ds, t_m50_900, ex_m50_900, sparse_glyphs
            ),
            ("o7", 900, +1): _compute_delta_terms(
                model, ds_triples, ax_opsz.name, ax_wght.name, masters,
                o_m1_ds, w_m4_ds, t_p100_900, ex_p100_900, sparse_glyphs
            ),
        }

        t12_4m = terms[("o12", 400, -1)]
        t12_4p = terms[("o12", 400, +1)]
        t12_9m = terms[("o12", 900, -1)]
        t12_9p = terms[("o12", 900, +1)]
        t7_4m = terms[("o7", 400, -1)]
        t7_4p = terms[("o7", 400, +1)]
        t7_9m = terms[("o7", 900, -1)]
        t7_9p = terms[("o7", 900, +1)]

        deltas_cal_400_m50 = {}
        deltas_cal_400_p100 = {}
        deltas_cal_900_m50 = {}
        deltas_cal_900_p100 = {}

        transformed_bases = _collect_transformed_component_bases(default_ufo, sparse_pool)
        need_m4_m50: Set[str] = set(transformed_bases)
        need_m4_p100: Set[str] = set(transformed_bases)

        for gn in sparse_glyphs:
            gm = glyph_cache[gn]
            d_12_4m = _quantize_delta(gm[i_reg], _eval_glyph_grad_delta_fast(gm, gm[i_reg], gn, *t12_4m, grad_min, recenter_components, stacked_plus_dy_pad))
            d_7_4m = _quantize_delta(gm[i_m1], _eval_glyph_grad_delta_fast(gm, gm[i_m1], gn, *t7_4m, grad_min, recenter_components, stacked_plus_dy_pad))
            d_12_4p = _quantize_delta(gm[i_reg], _eval_glyph_grad_delta_fast(gm, gm[i_reg], gn, *t12_4p, grad_max, recenter_components, stacked_plus_dy_pad))
            d_7_4p = _quantize_delta(gm[i_m1], _eval_glyph_grad_delta_fast(gm, gm[i_m1], gn, *t7_4p, grad_max, recenter_components, stacked_plus_dy_pad))
            d_12_9m = _quantize_delta(gm[i_m4], _eval_glyph_grad_delta_fast(gm, gm[i_m4], gn, *t12_9m, grad_min, recenter_components, stacked_plus_dy_pad))
            d_7_9m = _quantize_delta(gm[i_m7], _eval_glyph_grad_delta_fast(gm, gm[i_m7], gn, *t7_9m, grad_min, recenter_components, stacked_plus_dy_pad))
            d_12_9p = _quantize_delta(gm[i_m4], _eval_glyph_grad_delta_fast(gm, gm[i_m4], gn, *t12_9p, grad_max, recenter_components, stacked_plus_dy_pad))
            d_7_9p = _quantize_delta(gm[i_m7], _eval_glyph_grad_delta_fast(gm, gm[i_m7], gn, *t7_9p, grad_max, recenter_components, stacked_plus_dy_pad))

            d_c4m = _blend_deltas(d_12_4m, d_7_4m, alpha_o7)
            d_c4p = _blend_deltas(d_12_4p, d_7_4p, alpha_o7)
            d_c9m = _blend_deltas(d_12_9m, d_7_9m, alpha_o7)
            d_c9p = _blend_deltas(d_12_9p, d_7_9p, alpha_o7)

            deltas_cal_400_m50[gn] = d_c4m
            deltas_cal_400_p100[gn] = d_c4p
            deltas_cal_900_m50[gn] = d_c9m
            deltas_cal_900_p100[gn] = d_c9p

            if sparse_wght_tol <= 0.0 or default_ufo[gn].components:
                need_m4_m50.add(gn)
                need_m4_p100.add(gn)
            else:
                if max_w_bold * _max_delta_diff(d_c9m, d_c4m) > sparse_wght_tol:
                    need_m4_m50.add(gn)
                if max_w_bold * _max_delta_diff(d_c9p, d_c4p) > sparse_wght_tol:
                    need_m4_p100.add(gn)

        def write_sparse_master(master_idx: int, gv: float, g_tag: str, glyph_list: Sequence[str], delta_map) -> None:
            if not glyph_list:
                return
            src_desc = ds.sources[master_idx]
            orig_ufo = masters[master_idx]
            loc = master_locs[master_idx]
            base_stem = Path(src_desc.filename).stem
            base_style = src_desc.styleName or base_stem
            base_fam = src_desc.familyName or orig_ufo.info.familyName or "Cau"

            grad_ufo = _make_empty_grad_ufo(orig_ufo, f"{base_style} {g_tag}")
            for gn in glyph_list:
                grad_ufo[gn] = _apply_glyph_delta(glyph_cache[gn][master_idx], delta_map[gn])

            ufo_filename = f"{base_stem}-{g_tag}.ufo.json"
            with open(dst_dir / ufo_filename, "wb") as jf:
                grad_ufo.json_dump(jf)
            new_loc = dict(loc)
            new_loc[grad_name] = gv
            generated_sources.append((
                ufo_filename, f"{base_fam} {base_style} {g_tag}", base_fam, f"{base_style} {g_tag}", new_loc
            ))
            master_glyph_counts.append(f"{base_stem}-{g_tag}:{len(grad_ufo)}")

        tag_m50 = f"GRAD{int(grad_min)}"
        tag_p100 = f"GRAD+{int(grad_max)}"

        # Exactly 4 GRAD masters at default opsz (wght 400 and 900 x GRAD -50 and +100)
        write_sparse_master(i_reg, grad_min, tag_m50, sparse_glyphs, deltas_cal_400_m50)
        write_sparse_master(i_reg, grad_max, tag_p100, sparse_glyphs, deltas_cal_400_p100)
        write_sparse_master(i_m4, grad_min, tag_m50, [gn for gn in sparse_glyphs if gn in need_m4_m50], deltas_cal_900_m50)
        write_sparse_master(i_m4, grad_max, tag_p100, [gn for gn in sparse_glyphs if gn in need_m4_p100], deltas_cal_900_p100)

    # Build output 3-axis designspace XML preserving rules, instances, and axis maps
    tree = ET.parse(src_ds_path)
    root = tree.getroot()

    axes_el = root.find("./axes")
    assert axes_el is not None
    for existing in list(axes_el.findall("axis")):
        if existing.attrib.get("tag") == grad_tag:
            axes_el.remove(existing)
    ET.SubElement(
        axes_el,
        "axis",
        {
            "tag": grad_tag,
            "name": grad_name,
            "minimum": f"{grad_min:g}",
            "maximum": f"{grad_max:g}",
            "default": f"{grad_def:g}",
        },
    )

    sources_el = root.find("./sources")
    assert sources_el is not None
    for src_el in sources_el.findall("source"):
        orig_fn = src_el.attrib["filename"]
        src_el.attrib["filename"] = base_json_map[orig_fn]
        loc_el = src_el.find("location")
        if loc_el is not None:
            ET.SubElement(loc_el, "dimension", {"name": grad_name, "xvalue": f"{grad_def:g}"})

    for fname, sname, famname, styname, sloc in generated_sources:
        se = ET.SubElement(
            sources_el,
            "source",
            {
                "filename": fname,
                "name": sname,
                "familyname": famname,
                "stylename": styname,
            },
        )
        loc_el = ET.SubElement(se, "location")
        for dim_name, dim_val in sloc.items():
            ET.SubElement(loc_el, "dimension", {"name": dim_name, "xvalue": f"{dim_val:g}"})

    for inst_el in root.findall("./instances/instance"):
        loc_el = inst_el.find("location")
        if loc_el is not None:
            ET.SubElement(loc_el, "dimension", {"name": grad_name, "xvalue": f"{grad_def:g}"})

    ET.indent(tree, space="  ")
    dst_ds_path = dst_dir / dst_ds_name
    tree.write(dst_ds_path, encoding="UTF-8", xml_declaration=True)

    return {
        "ds": str(dst_ds_path),
        "mode": mode,
        "n_base": n_masters,
        "n_grad": len(generated_sources),
        "sparse_glyphs": len(sparse_glyphs),
        "omitted_empty": omitted_empty,
        "master_glyph_counts": master_glyph_counts,
        "clamped": clamped_notes,
        "elapsed": time.perf_counter() - t_start,
    }


def _worker_ds(args_tuple):
    return _generate_one_designspace(*args_tuple)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate 3-axis (opsz, wght, GRAD) designspaces and sparse GRAD UFOs in build/."
    )
    parser.add_argument("--config", type=Path, default=Path("sources/config/grad.json"))
    parser.add_argument("--cau-root", type=Path, default=Path("sources/ufo"))
    parser.add_argument("--comfort-root", type=Path, default=Path("build/sources_comfort"))
    parser.add_argument("--out-root", type=Path, default=Path("build/sources_grad"))
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    cfg = json.loads(args.config.read_text(encoding="utf-8"))

    if args.out_root.exists():
        shutil.rmtree(args.out_root)
    args.out_root.mkdir(parents=True, exist_ok=True)

    jobs = [
        (
            args.cau_root / "roman" / "Literata.designspace",
            args.out_root / "cau" / "roman",
            "Cau.designspace",
            "cau",
            cfg,
        ),
        (
            args.cau_root / "italic" / "Literata-Italic.designspace",
            args.out_root / "cau" / "italic",
            "Cau-Italic.designspace",
            "cau",
            cfg,
        ),
        (
            args.comfort_root / "roman" / "CauComfort.designspace",
            args.out_root / "comfort" / "roman",
            "CauComfort.designspace",
            "comfort",
            cfg,
        ),
        (
            args.comfort_root / "italic" / "CauComfort-Italic.designspace",
            args.out_root / "comfort" / "italic",
            "CauComfort-Italic.designspace",
            "comfort",
            cfg,
        ),
    ]

    workers = max(1, min(args.workers, len(jobs)))
    if workers == 1:
        results = [_generate_one_designspace(*j) for j in jobs]
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(_worker_ds, jobs))

    ax = cfg["axis"]
    print(
        f"Generated GRAD [{ax['minimum']}..{ax['default']}..+{ax['maximum']}] "
        f"(mode={cfg.get('mode', 'reading_lean')}, k={cfg['k']}, space={cfg.get('weight_space', 'user')}, "
        f"ends={cfg.get('end_behavior', 'clamp')}, cal_opsz_norm={cfg.get('calibration_opsz_norm')}):"
    )
    for r in results:
        print(
            f"  {r['ds']} | {r['n_base']} base + {r['n_grad']} sparse GRAD masters "
            f"({r['sparse_glyphs']} glyphs, {r['omitted_empty']} empty omitted) in {r['elapsed']:.1f}s"
        )
        print(f"    Masters: {', '.join(r['master_glyph_counts'])}")
        if r["clamped"]:
            print(f"    Endpoint handling: {', '.join(r['clamped'])}")
    print(f"Total make_grad.py elapsed: {time.perf_counter() - t0:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
