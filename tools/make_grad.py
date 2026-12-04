#!/usr/bin/env python3
"""
Generate GRAD (-50 .. 0 .. +100) variable font designspaces and sparse GRAD UFO masters
for Cau (roman & italic) and Cau Comfort (roman & italic), writing exclusively under build/.

Method per designspace:
  1. Load the 8 existing (opsz, wght) masters and build a fontTools VariationModel
     matching the designspace axes and avar mapping.
  2. For each existing master at (opsz o, wght w), generate two sparse GRAD masters:
       - GRAD -50 : outlines interpolated at (o, w - 50 * k)
       - GRAD +100: outlines interpolated at (o, w + 100 * k)
     At the wght 200 and 900 endpoints, coordinates are clamped (or damped/extrapolated
     per grad.json) to keep hairlines at 72pt ExtraLight and counters at Black intact.
  3. In each GRAD master:
       - Advance width of every glyph is forced equal to the original master's width.
       - Contours and anchors are shifted horizontally by -0.5 * (w_interp - w_orig)
         so glyph ink stays centered inside the unchanged advance width.
       - Component offsets are recentered via exact affine preservation
         (base components stay at (0, 0); double-mark Vietnamese components keep their
         weight-appropriate >= 25u ink separation).
       - Kerning is omitted on sparse GRAD masters so ufo2ft builds GPOS kern solely
         from the GRAD=0 masters (guaranteeing 0 kern deltas on GRAD).
       - Empty whitespace glyphs (no contours/components/anchors) are omitted from
         sparse GRAD masters.
  4. Write the 3-axis designspace (opsz, wght, GRAD) referencing the original GRAD=0
     UFOs by relative path and the generated sparse GRAD UFOs in build/sources_grad/.

Usage:
  python tools/make_grad.py
  python tools/make_grad.py --config sources/config/grad.json --out-root build/sources_grad
"""

from __future__ import annotations

import argparse
import concurrent.futures
import copy
import json
import os
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import ufoLib2
from fontTools.designspaceLib import DesignSpaceDocument
from fontTools.pens.boundsPen import BoundsPen
from fontTools.varLib.models import VariationModel, normalizeLocation

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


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
    o_min, o_def, o_max = ds_triples[opsz_name]
    w_min, w_def, w_max = ds_triples[wght_name]

    if not allow_extrapolation:
        t_norm = normalizeLocation({opsz_name: o_ds, wght_name: w_ds}, ds_triples)
        return [
            float(model.interpolateFromMasters(t_norm, [1.0 if j == i else 0.0 for j in range(n_masters)]))
            for i in range(n_masters)
        ]

    # Piecewise-linear extrapolation beyond [w_min, w_max] using the boundary segment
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


def _generate_one_designspace(
    src_ds_path: Path,
    dst_dir: Path,
    dst_ds_name: str,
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

    stacked_vn_glyphs = {
        "Acircumflextilde", "Ecircumflextilde", "Ocircumflextilde",
        "Abreveacute", "Abrevegrave", "Abrevehookabove", "Abrevetilde",
        "acircumflextilde", "ecircumflextilde", "ocircumflextilde",
        "abreveacute", "abrevegrave", "abrevehookabove", "abrevetilde",
        "acircumflextilde.sc", "ecircumflextilde.sc", "ocircumflextilde.sc",
        "abreveacute.sc", "abrevegrave.sc", "abrevehookabove.sc", "abrevetilde.sc",
    }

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

    # Identify sparse glyph set: all glyphs that have contours, components, or anchors
    # (whitespace/empty glyphs like space/nbspace have zero variation on GRAD and are omitted)
    default_ufo = masters[0]
    sparse_glyphs: List[str] = []
    omitted_empty = 0
    for gn in default_ufo.keys():
        g = default_ufo[gn]
        if g.contours or g.components or g.anchors:
            sparse_glyphs.append(gn)
        else:
            omitted_empty += 1

    dst_dir.mkdir(parents=True, exist_ok=True)
    generated_sources: List[Tuple[str, str, str, str, Dict[str, float]]] = []
    clamped_notes: List[str] = []
    base_json_map: Dict[str, str] = {}

    for mi, (src_desc, orig_ufo, loc) in enumerate(zip(ds.sources, masters, master_locs)):
        o_ds = float(loc[ax_opsz.name])
        w_ds = float(loc[ax_wght.name])
        w_user = float(ax_wght.map_backward(w_ds))
        base_stem = Path(src_desc.filename).stem
        base_style = src_desc.styleName or base_stem
        base_fam = src_desc.familyName or orig_ufo.info.familyName or "Cau"

        # Serialize GRAD=0 base master as .ufo.json in build/sources_grad/ for fast fontmake loading
        base_json_name = f"{base_stem}.ufo.json"
        with open(dst_dir / base_json_name, "wb") as jf:
            orig_ufo.json_dump(jf)
        base_json_map[src_desc.filename] = base_json_name

        for gv, g_tag in ((grad_min, f"GRAD{int(grad_min)}"), (grad_max, f"GRAD+{int(grad_max)}")):
            allow_extrap = False
            if weight_space == "user":
                raw_u = w_user + gv * k
                if raw_u < ax_wght.minimum:
                    if end_behavior == "clamp" or extrap_damping <= 0.0:
                        tgt_u = ax_wght.minimum
                        tgt_ds = ax_wght.map_forward(tgt_u)
                        clamped_notes.append(f"{base_stem}@{g_tag}:w{w_user:g}->clamp({tgt_u:g})")
                    else:
                        tgt_ds = w_ds_min + (raw_u - ax_wght.minimum) * extrap_damping
                        allow_extrap = True
                        clamped_notes.append(f"{base_stem}@{g_tag}:w{w_user:g}->extrap_ds({tgt_ds:.1f})")
                elif raw_u > ax_wght.maximum:
                    if end_behavior == "clamp" or extrap_damping <= 0.0:
                        tgt_u = ax_wght.maximum
                        tgt_ds = ax_wght.map_forward(tgt_u)
                        clamped_notes.append(f"{base_stem}@{g_tag}:w{w_user:g}->clamp({tgt_u:g})")
                    else:
                        tgt_ds = w_ds_max + (raw_u - ax_wght.maximum) * extrap_damping
                        allow_extrap = True
                        clamped_notes.append(f"{base_stem}@{g_tag}:w{w_user:g}->extrap_ds({tgt_ds:.1f})")
                else:
                    tgt_ds = float(ax_wght.map_forward(raw_u))
            else:
                raw_ds = w_ds + gv * k
                if raw_ds < w_ds_min:
                    if end_behavior == "clamp" or extrap_damping <= 0.0:
                        tgt_ds = w_ds_min
                        clamped_notes.append(f"{base_stem}@{g_tag}:ds{w_ds:g}->clamp({tgt_ds:g})")
                    else:
                        tgt_ds = w_ds_min + (raw_ds - w_ds_min) * extrap_damping
                        allow_extrap = True
                elif raw_ds > w_ds_max:
                    if end_behavior == "clamp" or extrap_damping <= 0.0:
                        tgt_ds = w_ds_max
                        clamped_notes.append(f"{base_stem}@{g_tag}:ds{w_ds:g}->clamp({tgt_ds:g})")
                    else:
                        tgt_ds = w_ds_max + (raw_ds - w_ds_max) * extrap_damping
                        allow_extrap = True
                else:
                    tgt_ds = raw_ds

            weights = _compute_weights(
                model,
                ds_triples,
                ax_opsz.name,
                ax_wght.name,
                o_ds,
                tgt_ds,
                n_masters,
                allow_extrapolation=allow_extrap,
            )
            nz_terms = [(masters[j], wt) for j, wt in enumerate(weights) if abs(wt) > 1e-12]
            is_identity = len(nz_terms) == 1 and nz_terms[0][0] is orig_ufo and abs(nz_terms[0][1] - 1.0) < 1e-9

            # Compute width differences (w_interp - w_orig) across all glyphs first
            # so composite recentering knows each referenced base glyph's shift.
            dw_map: Dict[str, float] = {}
            if not is_identity:
                for gn in sparse_glyphs:
                    w_interp = sum(wt * m[gn].width for m, wt in nz_terms)
                    dw_map[gn] = w_interp - orig_ufo[gn].width

            # Create sparse GRAD UFO: copy info, lib (including public.openTypeCategories),
            # groups, and features from orig_ufo so MVAR & GDEF match identically across
            # all 24 masters; leave kerning empty so ufo2ft builds GPOS kern solely from
            # GRAD=0 masters (guaranteeing 0 kern deltas on GRAD).
            grad_ufo = ufoLib2.Font()
            grad_ufo.info = copy.deepcopy(orig_ufo.info)
            grad_ufo.info.styleName = f"{base_style} {g_tag}"
            grad_ufo.lib = copy.deepcopy(orig_ufo.lib)
            grad_ufo.groups = copy.deepcopy(orig_ufo.groups)
            grad_ufo.features.text = orig_ufo.features.text

            for gn in sparse_glyphs:
                orig_g = orig_ufo[gn]
                new_g = copy.deepcopy(orig_g)
                new_g.width = orig_g.width  # Enforce identical advance width

                if not is_identity:
                    shift_x = -0.5 * dw_map[gn]

                    # 1. Interpolate contours and center horizontally by -dW/2
                    for ci, contour in enumerate(new_g.contours):
                        for pi, pt in enumerate(contour):
                            ix = sum(wt * m[gn].contours[ci][pi].x for m, wt in nz_terms)
                            iy = sum(wt * m[gn].contours[ci][pi].y for m, wt in nz_terms)
                            pt.x = int(round(ix + shift_x))
                            pt.y = int(round(iy))

                    # 2. Interpolate anchors and shift horizontally like contours
                    if new_g.anchors:
                        # Map anchor name -> list of anchors in each contributing master
                        for ai, anc in enumerate(new_g.anchors):
                            aname = anc.name
                            # Match by index if compatible, else by name
                            can_interp = True
                            ax_sum = 0.0
                            ay_sum = 0.0
                            for m, wt in nz_terms:
                                mg_ancs = m[gn].anchors
                                if ai < len(mg_ancs) and mg_ancs[ai].name == aname:
                                    ma = mg_ancs[ai]
                                else:
                                    ma = next((a for a in mg_ancs if a.name == aname), None)
                                if ma is None:
                                    can_interp = False
                                    break
                                ax_sum += wt * ma.x
                                ay_sum += wt * ma.y
                            if can_interp:
                                anc.x = int(round(ax_sum + shift_x))
                                anc.y = int(round(ay_sum))
                            else:
                                anc.x = int(round(anc.x + shift_x))

                    # 3. Component offsets: keep base at (0, 0); recenter interpolated component offsets
                    # so Vietnamese double-mark components preserve >= 25u ink separation at GRAD +100
                    # while keeping all composite glyph ink centered in the unchanged advance width.
                    if recenter_components and new_g.components:
                        for ci, comp in enumerate(new_g.components):
                            bgn = comp.baseGlyph
                            if not all(ci < len(m[gn].components) and m[gn].components[ci].baseGlyph == bgn for m, _ in nz_terms):
                                continue
                            comp_t0 = comp.transformation
                            xx = sum(wt * m[gn].components[ci].transformation.xx for m, wt in nz_terms)
                            xy = sum(wt * m[gn].components[ci].transformation.xy for m, wt in nz_terms)
                            yx = sum(wt * m[gn].components[ci].transformation.yx for m, wt in nz_terms)
                            yy = sum(wt * m[gn].components[ci].transformation.yy for m, wt in nz_terms)
                            dx_i = sum(wt * m[gn].components[ci].transformation.dx for m, wt in nz_terms)
                            dy_i = sum(wt * m[gn].components[ci].transformation.dy for m, wt in nz_terms)
                            shift_b = -0.5 * dw_map.get(bgn, 0.0)
                            new_dx = int(round(dx_i + shift_x - xx * shift_b))
                            new_dy = int(round(dy_i - yx * shift_b))
                            comp.transformation = type(comp_t0)(
                                round(xx, 6),
                                round(xy, 6),
                                round(yx, 6),
                                round(yy, 6),
                                new_dx,
                                new_dy,
                            )
                        # On GRAD > 0 (bolder marks), add a tiny upward pad to the upper tone mark
                        # in stacked Vietnamese double-mark composites to preserve >= 25u ink gap
                        # against integer delta quantization across intermediate optical sizes.
                        if gv > 0 and stacked_plus_dy_pad > 0 and gn in stacked_vn_glyphs and len(new_g.components) >= 3:
                            for tc in new_g.components[1:]:
                                if tc.baseGlyph.startswith(("acute", "grave", "hook", "tilde")):
                                    tt = tc.transformation
                                    tc.transformation = type(tt)(
                                        tt.xx, tt.xy, tt.yx, tt.yy, tt.dx, int(round(tt.dy + stacked_plus_dy_pad))
                                    )

                grad_ufo[gn] = new_g

            ufo_filename = f"{base_stem}-{g_tag}.ufo.json"
            with open(dst_dir / ufo_filename, "wb") as jf:
                grad_ufo.json_dump(jf)

            new_loc = dict(loc)
            new_loc[grad_name] = gv
            generated_sources.append(
                (
                    ufo_filename,
                    f"{base_fam} {base_style} {g_tag}",
                    base_fam,
                    f"{base_style} {g_tag}",
                    new_loc,
                )
            )

    # Build output 3-axis designspace XML preserving rules, instances, and axis maps
    tree = ET.parse(src_ds_path)
    root = tree.getroot()

    # 1. Add GRAD axis element
    axes_el = root.find("./axes")
    assert axes_el is not None
    # Remove any pre-existing GRAD axis if re-running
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

    # 2. Point GRAD=0 source filenames to the serialized .ufo.json files in dst_dir
    #    and add GRAD=0 dimension to each existing source
    sources_el = root.find("./sources")
    assert sources_el is not None
    for src_el in sources_el.findall("source"):
        orig_fn = src_el.attrib["filename"]
        src_el.attrib["filename"] = base_json_map[orig_fn]
        loc_el = src_el.find("location")
        if loc_el is not None:
            ET.SubElement(loc_el, "dimension", {"name": grad_name, "xvalue": f"{grad_def:g}"})

    # 3. Append the 16 sparse GRAD sources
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

    # 4. Add GRAD=0 dimension to every <instance>
    for inst_el in root.findall("./instances/instance"):
        loc_el = inst_el.find("location")
        if loc_el is not None:
            ET.SubElement(loc_el, "dimension", {"name": grad_name, "xvalue": f"{grad_def:g}"})

    ET.indent(tree, space="  ")
    dst_ds_path = dst_dir / dst_ds_name
    tree.write(dst_ds_path, encoding="UTF-8", xml_declaration=True)

    return {
        "ds": str(dst_ds_path),
        "n_base": n_masters,
        "n_grad": len(generated_sources),
        "sparse_glyphs": len(sparse_glyphs),
        "omitted_empty": omitted_empty,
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
    parser.add_argument("--workers", type=int, default=2)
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
            cfg,
        ),
        (
            args.cau_root / "italic" / "Literata-Italic.designspace",
            args.out_root / "cau" / "italic",
            "Cau-Italic.designspace",
            cfg,
        ),
        (
            args.comfort_root / "roman" / "CauComfort.designspace",
            args.out_root / "comfort" / "roman",
            "CauComfort.designspace",
            cfg,
        ),
        (
            args.comfort_root / "italic" / "CauComfort-Italic.designspace",
            args.out_root / "comfort" / "italic",
            "CauComfort-Italic.designspace",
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
        f"(k={cfg['k']}, space={cfg.get('weight_space', 'user')}, ends={cfg.get('end_behavior', 'clamp')}, "
        f"recenter_components={cfg.get('recenter_components', True)}):"
    )
    for r in results:
        print(
            f"  {r['ds']} | {r['n_base']} base + {r['n_grad']} sparse GRAD masters "
            f"({r['sparse_glyphs']} glyphs, {r['omitted_empty']} empty omitted) in {r['elapsed']:.1f}s"
        )
        if r["clamped"]:
            print(f"    Endpoint handling: {', '.join(r['clamped'])}")
    print(f"Total make_grad.py elapsed: {time.perf_counter() - t0:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
