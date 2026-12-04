#!/usr/bin/env python3
"""
Build static 4-style RIBBI e-reader TTF fonts from variable fonts (Cau & Cau Comfort).

Applies e-reader fixes:
  1. Static instancing via fontTools.varLib.instancer (strips fvar/gvar/STAT/avar/MVAR/HVAR/VVAR)
  2. Clean 4-style RIBBI name table (IDs 0-6, 8-9, 13-14; removes 7, 11-12, 16-17, 21-22, 25,
     and unreferenced high nameIDs)
  3. Consistent OS/2.fsSelection (with USE_TYPO_METRICS), OS/2.usWeightClass, head.macStyle
  4. Family-consistent vertical metrics (hhea == sTypo, lineGap == 0, usWin = family extremes + 15)
  5. Legacy Format 0 `kern` table (<= 10,920 pairs, Latin + Vietnamese cmap ranges) for Kobo KePub
  6. Strips GPOS `cpsp` feature and dead lookups only used by it
  7. Populates valid Latin Text serif PANOSE bytes
  8. Sets gasp={65535: 15}, preserves prep stub, deletes DSIG if present

Usage:
  python tools/ereader_fix.py
  python tools/ereader_fix.py --roman build/variable/Cau-VF.ttf --italic build/variable/Cau-Italic-VF.ttf --comfort-roman build/variable/CauComfort-VF.ttf --comfort-italic build/variable/CauComfort-Italic-VF.ttf --out build/ttf
"""

from __future__ import annotations

import argparse
import io
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from fontTools.otlLib.builder import buildStatTable
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables import ttProgram
from fontTools.ttLib.tables._f_v_a_r import NamedInstance
from fontTools.ttLib.tables._k_e_r_n import KernTable_format_0
from fontTools.varLib.instancer import instantiateVariableFont


# Unicode ranges for legacy Format 0 `kern` filtering (inclusive endpoints)
LEGACY_KERN_RANGES: Tuple[Tuple[int, int], ...] = (
    (0x0020, 0x007E),  # Basic Latin
    (0x00A0, 0x017F),  # Latin-1 Supplement + Latin Extended-A
    (0x01A0, 0x01B0),  # Latin Extended-B Vietnamese horn letters (Ơ, ơ, Ư, ư)
    (0x0300, 0x0323),  # Combining Diacritical Marks
    (0x1EA0, 0x1EF9),  # Latin Extended Additional (Vietnamese precomposed)
    (0x2010, 0x2026),  # General Punctuation (hyphens, dashes, quotes, ellipsis)
    (0x20AB, 0x20AB),  # Vietnamese Dong sign
)

MAX_LEGACY_KERN_PAIRS = 10920

OFL_LICENSE_TEXT = (
    "This Font Software is licensed under the SIL Open Font License, Version 1.1. "
    "This license is available with a FAQ at: https://scripts.sil.org/OFL"
)
OFL_LICENSE_URL = "https://scripts.sil.org/OFL"
LITERATA_COPYRIGHT_FALLBACK = (
    "Copyright 2017 The Literata Project Authors (https://github.com/googlefonts/literata)"
)
CAU_COPYRIGHT_APPEND = "Copyright 2026 The Cau Project Authors"

# PANOSE 1.0 for Latin Text (2), Cove serif (2), Weight (5=Book / 8=Bold),
# Proportion (3=Modern), Contrast (5=Medium Low), StrokeVariation (5=Gradual/Vertical),
# ArmStyle (5=Straight Arms/Single Serif), LetterForm (2=Normal/Contact / 9=Oblique/Contact),
# Midline (2=Standard/Trimmed), XHeight (4=Constant/Large)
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


@dataclass(frozen=True)
class StyleSpec:
    subfamily: str       # "Regular", "Italic", "Bold", "Bold Italic"
    ps_suffix: str       # "Regular", "Italic", "Bold", "BoldItalic"
    is_italic: bool
    is_bold: bool
    opsz: float
    wght: float
    us_weight_class: int
    grad: float = 0.0


@dataclass(frozen=True)
class FamilySpec:
    family_name: str     # Name ID 1, e.g. "Cau", "Cau Comfort", or "Cau Dark"
    ps_prefix: str       # PostScript prefix & folder/file stem, e.g. "Cau", "CauComfort", "CauDark"
    ascent: int          # hhea.ascent == OS/2.sTypoAscender
    descent: int         # hhea.descent == OS/2.sTypoDescender (negative)
    styles: Tuple[StyleSpec, ...]


DEFAULT_FAMILIES: Tuple[FamilySpec, ...] = (
    FamilySpec(
        family_name="Cau",
        ps_prefix="Cau",
        ascent=980,
        descent=-280,
        styles=(
            StyleSpec("Regular", "Regular", False, False, 9.5, 430.0, 400, 0.0),
            StyleSpec("Italic", "Italic", True, False, 9.5, 430.0, 400, 0.0),
            StyleSpec("Bold", "Bold", False, True, 9.5, 700.0, 700, 0.0),
            StyleSpec("Bold Italic", "BoldItalic", True, True, 9.5, 700.0, 700, 0.0),
        ),
    ),
    FamilySpec(
        family_name="Cau Comfort",
        ps_prefix="CauComfort",
        ascent=1010,
        descent=-300,
        styles=(
            StyleSpec("Regular", "Regular", False, False, 8.0, 470.0, 400, 0.0),
            StyleSpec("Italic", "Italic", True, False, 8.0, 470.0, 400, 0.0),
            StyleSpec("Bold", "Bold", False, True, 8.0, 730.0, 700, 0.0),
            StyleSpec("Bold Italic", "BoldItalic", True, True, 8.0, 730.0, 700, 0.0),
        ),
    ),
    FamilySpec(
        family_name="Cau Dark",
        ps_prefix="CauDark",
        ascent=980,
        descent=-280,
        styles=(
            StyleSpec("Regular", "Regular", False, False, 9.5, 430.0, 400, -40.0),
            StyleSpec("Italic", "Italic", True, False, 9.5, 430.0, 400, -40.0),
            StyleSpec("Bold", "Bold", False, True, 9.5, 700.0, 700, -40.0),
            StyleSpec("Bold Italic", "BoldItalic", True, True, 9.5, 700.0, 700, -40.0),
        ),
    ),
)


def make_panose(is_bold: bool, is_italic: bool) -> Tuple[int, ...]:
    return (
        2,                      # bFamilyType: Latin Text
        2,                      # bSerifStyle: Cove
        8 if is_bold else 5,    # bWeight: 5=Book (Regular/Italic), 8=Bold
        3,                      # bProportion: Modern
        5,                      # bContrast: Medium Low
        5,                      # bStrokeVariation: Gradual/Vertical
        5,                      # bArmStyle: Straight Arms/Single Serif
        9 if is_italic else 2,  # bLetterForm: 2=Normal/Contact, 9=Oblique/Contact
        2,                      # bMidline: Standard/Trimmed
        4,                      # bXHeight: Constant/Large
    )


def get_referenced_ot_name_ids(tt: TTFont) -> Set[int]:
    """Collect nameIDs (>=256) referenced by GSUB/GPOS FeatureParams (e.g., ss01-ss20 UI names)."""
    refs: Set[int] = set()
    for tag in ("GSUB", "GPOS"):
        if tag not in tt:
            continue
        flist = getattr(tt[tag].table, "FeatureList", None)
        if not flist:
            continue
        for fr in flist.FeatureRecord:
            fp = getattr(fr.Feature, "FeatureParams", None)
            if fp is None:
                continue
            for attr in (
                "UINameID",
                "NameID",
                "FeatUILabelNameID",
                "FeatUITooltipTextNameID",
                "SampleTextNameID",
                "FirstParamUILabelNameID",
            ):
                val = getattr(fp, attr, None)
                if isinstance(val, int) and val >= 256:
                    refs.add(val)
    return refs


def instantiate_static(src_path: Path, opsz: float, wght: float, grad: float = 0.0) -> TTFont:
    """Create a static TTFont instance and strip all variable-font tables."""
    tt = TTFont(str(src_path))
    if "fvar" in tt:
        axes = {a.axisTag for a in tt["fvar"].axes}
        coords: Dict[str, float] = {}
        if "opsz" in axes:
            coords["opsz"] = opsz
        if "wght" in axes:
            coords["wght"] = wght
        if "GRAD" in axes:
            coords["GRAD"] = grad
        elif grad != 0.0:
            raise ValueError(f"Requested GRAD={grad} but {src_path} has no GRAD axis")
        instantiateVariableFont(tt, coords, inplace=True)

    for var_tag in ("fvar", "gvar", "STAT", "avar", "MVAR", "HVAR", "VVAR"):
        if var_tag in tt:
            del tt[var_tag]

    buf = io.BytesIO()
    tt.save(buf)
    buf.seek(0)
    return TTFont(buf)


def measure_font_y_extents(tt: TTFont) -> Tuple[int, int]:
    """Return (max_yMax, max_abs_yMin) over ALL glyphs using both glyf bboxes and BoundsPen."""
    max_y = 0
    min_y = 0
    glyph_order = tt.getGlyphOrder()

    if "glyf" in tt:
        glyf = tt["glyf"]
        for gn in glyph_order:
            g = glyf[gn]
            g.recalcBounds(glyf)
            if g.numberOfContours != 0:
                if g.yMax > max_y:
                    max_y = int(g.yMax)
                if g.yMin < min_y:
                    min_y = int(g.yMin)

    gset = tt.getGlyphSet()
    for gn in glyph_order:
        bp = BoundsPen(gset)
        gset[gn].draw(bp)
        if bp.bounds is not None:
            _, y_min, _, y_max = bp.bounds
            max_y = max(max_y, int(math.ceil(y_max)))
            min_y = min(min_y, int(math.floor(y_min)))

    return max_y, abs(min_y)


def build_copyright_string(name_tbl) -> str:
    """Preserve Literata copyright line and append Cau Project Authors credit."""
    orig_id0 = name_tbl.getName(0, 3, 1, 0x409)
    base_copy = orig_id0.toUnicode().strip() if orig_id0 else LITERATA_COPYRIGHT_FALLBACK
    if CAU_COPYRIGHT_APPEND in base_copy:
        return base_copy
    sep = " " if base_copy.endswith(".") else ". "
    return f"{base_copy}{sep}{CAU_COPYRIGHT_APPEND}"


def collect_kept_ot_name_records(tt: TTFont) -> Dict[int, str]:
    """Read name strings for nameIDs (>=256) referenced by GSUB/GPOS FeatureParams."""
    name_tbl = tt["name"]
    keep_high_ids = get_referenced_ot_name_ids(tt)
    kept: Dict[int, str] = {}
    for nid in sorted(keep_high_ids):
        rec = name_tbl.getName(nid, 3, 1, 0x409)
        if rec is None:
            for r in name_tbl.names:
                if r.nameID == nid:
                    rec = r
                    break
        if rec is not None:
            kept[nid] = rec.toUnicode()
    return kept


def update_names(tt: TTFont, family: FamilySpec, style: StyleSpec, version_str: str) -> None:
    """Rebuild name table for clean 4-style RIBBI e-reader compatibility."""
    name_tbl = tt["name"]
    copyright_str = build_copyright_string(name_tbl)
    kept_high_records = collect_kept_ot_name_records(tt)

    ps_name = f"{family.ps_prefix}-{style.ps_suffix}"
    full_name = f"{family.family_name} {style.subfamily}"
    unique_id = f"{version_str};NONE;{ps_name}"
    version_name = f"Version {version_str}"

    name_tbl.names = []

    records: List[Tuple[int, str]] = [
        (0, copyright_str),
        (1, family.family_name),
        (2, style.subfamily),
        (3, unique_id),
        (4, full_name),
        (5, version_name),
        (6, ps_name),
        (8, "Cau Project"),
        (9, "TypeTogether (Literata), Cau Project"),
        (13, OFL_LICENSE_TEXT),
        (14, OFL_LICENSE_URL),
    ]
    for nid, text in sorted(kept_high_records.items()):
        records.append((nid, text))

    for nid, text in records:
        name_tbl.setName(text, nid, 3, 1, 0x409)

    tt["head"].fontRevision = float(version_str)
    tt["OS/2"].achVendID = "NONE"


VF_WEIGHT_STOPS: Tuple[Tuple[float, str], ...] = (
    (200.0, "ExtraLight"),
    (300.0, "Light"),
    (400.0, "Regular"),
    (500.0, "Medium"),
    (600.0, "SemiBold"),
    (700.0, "Bold"),
    (800.0, "ExtraBold"),
    (900.0, "Black"),
)

AXIS_DISPLAY_NAMES: Dict[str, str] = {
    "opsz": "Optical Size",
    "wght": "Weight",
    "GRAD": "Grade",
}


def fix_variable_font(
    vf_path: Path,
    family_name: str,
    is_italic: bool,
    version_str: str = "0.502",
    include_dark_stat: Optional[bool] = None,
) -> Dict[str, object]:
    """
    Finalize a variable font's name table, version, fvar named instances, and STAT table.
    Reuses the same copyright, license, credit, and naming conventions as static builds.

    The STAT "Dark" (GRAD -40) label is left out of Cau Comfort by default:
    "Cau Comfort 72pt ExtraLight Dark" is 32 chars, over the 31-char limit,
    and there is no static "Cau Comfort Dark" family it would name. GRAD -40
    itself still works in Comfort; only the label is omitted.
    """
    if include_dark_stat is None:
        include_dark_stat = "Comfort" not in family_name
    tt = TTFont(str(vf_path))
    name_tbl = tt["name"]
    copyright_str = build_copyright_string(name_tbl)
    kept_high_records = collect_kept_ot_name_records(tt)

    ps_prefix = family_name.replace(" ", "")
    subfamily = "Italic" if is_italic else "Regular"
    ps_name = f"{ps_prefix}-{subfamily}"
    full_name = f"{family_name} {subfamily}"
    unique_id = f"{version_str};NONE;{ps_name}"
    version_name = f"Version {version_str}"
    var_ps_prefix = f"{ps_prefix}Italic" if is_italic else ps_prefix

    name_tbl.names = []
    base_records: List[Tuple[int, str]] = [
        (0, copyright_str),
        (1, family_name),
        (2, subfamily),
        (3, unique_id),
        (4, full_name),
        (5, version_name),
        (6, ps_name),
        (8, "Cau Project"),
        (9, "TypeTogether (Literata), Cau Project"),
        (13, OFL_LICENSE_TEXT),
        (14, OFL_LICENSE_URL),
        (25, var_ps_prefix),
    ]
    for nid, text in sorted(kept_high_records.items()):
        base_records.append((nid, text))
    for nid, text in base_records:
        name_tbl.setName(text, nid, 3, 1, 0x409)

    tt["head"].fontRevision = float(version_str)
    tt["OS/2"].achVendID = "NONE"
    if "DSIG" in tt:
        del tt["DSIG"]

    fvar = tt["fvar"]
    axis_tags = [a.axisTag for a in fvar.axes]
    axis_defaults = {a.axisTag: float(a.defaultValue) for a in fvar.axes}

    # Assign clean axis display names in fvar
    for ax in fvar.axes:
        label = AXIS_DISPLAY_NAMES.get(ax.axisTag, ax.axisTag)
        ax.axisNameID = name_tbl.addName(label, platforms=((3, 1, 0x409),))

    # Build canonical 8 weight named instances at default opsz and default GRAD (0)
    new_instances: List[NamedInstance] = []
    for w_val, w_label in VF_WEIGHT_STOPS:
        if is_italic:
            sub_lbl = "Italic" if w_label == "Regular" else f"{w_label} Italic"
        else:
            sub_lbl = w_label
        inst = NamedInstance()
        inst.subfamilyNameID = name_tbl.addName(sub_lbl, platforms=((3, 1, 0x409),))
        inst.postscriptNameID = 0xFFFF
        coords: Dict[str, float] = {}
        for tag in axis_tags:
            if tag == "wght":
                coords[tag] = float(w_val)
            else:
                coords[tag] = axis_defaults[tag]
        inst.coordinates = coords
        new_instances.append(inst)
    fvar.instances = new_instances

    # Build full STAT table covering opsz, wght, GRAD (if present), and ital
    stat_axes: List[Dict[str, object]] = []
    if "opsz" in axis_tags:
        stat_axes.append(
            {
                "tag": "opsz",
                "name": "Optical Size",
                "values": [
                    {"name": "7pt", "value": 7},
                    {"name": "12pt", "value": 12},
                    {"name": "36pt", "value": 36},
                    {"name": "72pt", "value": 72},
                ],
            }
        )
    if "wght" in axis_tags:
        wght_values = []
        for w_val, w_label in VF_WEIGHT_STOPS:
            entry: Dict[str, object] = {"name": w_label, "value": int(w_val)}
            if w_val == 400.0:
                entry["linkedValue"] = 700
                entry["flags"] = 0x2  # ELIDABLE_AXIS_VALUE_NAME
            wght_values.append(entry)
        stat_axes.append({"tag": "wght", "name": "Weight", "values": wght_values})
    if "GRAD" in axis_tags:
        grad_values: List[Dict[str, object]] = []
        if include_dark_stat:
            grad_values.append({"name": "Dark", "value": -40, "flags": 0})
        grad_values.append({"name": "Normal", "value": 0, "flags": 0x2})  # ELIDABLE
        stat_axes.append({"tag": "GRAD", "name": "Grade", "values": grad_values})

    if is_italic:
        stat_axes.append(
            {
                "tag": "ital",
                "name": "Italic",
                "values": [{"name": "Italic", "value": 1, "flags": 0}],
            }
        )
    else:
        stat_axes.append(
            {
                "tag": "ital",
                "name": "Italic",
                "values": [{"name": "Roman", "value": 0, "linkedValue": 1, "flags": 0x2}],
            }
        )

    buildStatTable(tt, stat_axes, elidedFallbackName=2)
    # Keep Windows Unicode BMP name records only (consistent with static e-reader builds)
    name_tbl.names = [r for r in name_tbl.names if r.platformID == 3]

    update_gasp_and_hygiene(tt)

    tt.save(str(vf_path))
    return {
        "path": vf_path,
        "family": family_name,
        "subfamily": subfamily,
        "ps_name": ps_name,
        "axes": [(a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in fvar.axes],
        "instances": len(fvar.instances),
        "size": vf_path.stat().st_size,
    }


def update_style_flags(tt: TTFont, style: StyleSpec) -> None:
    """Set OS/2.usWeightClass, OS/2.fsSelection (with USE_TYPO_METRICS), and head.macStyle."""
    os2 = tt["OS/2"]
    os2.usWeightClass = style.us_weight_class

    fs = 1 << 7  # Bit 7: USE_TYPO_METRICS
    mac = 0
    if style.is_italic:
        fs |= 1 << 0   # ITALIC
        mac |= 1 << 1  # Italic
    if style.is_bold:
        fs |= 1 << 5   # BOLD
        mac |= 1 << 0  # Bold
    if not style.is_italic and not style.is_bold:
        fs |= 1 << 6   # REGULAR

    os2.fsSelection = fs
    tt["head"].macStyle = mac


def update_vertical_metrics(
    tt: TTFont,
    ascent: int,
    descent: int,
    win_ascent: int,
    win_descent: int,
) -> None:
    """Set hhea, OS/2 sTypo, and OS/2 usWin vertical metrics."""
    hhea = tt["hhea"]
    hhea.ascent = ascent
    hhea.descent = descent
    hhea.lineGap = 0

    os2 = tt["OS/2"]
    os2.sTypoAscender = ascent
    os2.sTypoDescender = descent
    os2.sTypoLineGap = 0
    os2.usWinAscent = win_ascent
    os2.usWinDescent = win_descent


def update_panose(tt: TTFont, panose_bytes: Sequence[int]) -> None:
    """Write the 10-byte PANOSE classification into OS/2."""
    panose = tt["OS/2"].panose
    for field, val in zip(PANOSE_FIELDS, panose_bytes):
        setattr(panose, field, int(val))


def collect_allowed_kern_glyphs(tt: TTFont) -> Set[str]:
    """Return glyph names reachable from LEGACY_KERN_RANGES in the font's Unicode cmap."""
    cmap = tt.getBestCmap() or {}
    allowed: Set[str] = set()
    for lo, hi in LEGACY_KERN_RANGES:
        for cp in range(lo, hi + 1):
            gname = cmap.get(cp)
            if gname:
                allowed.add(gname)
    return allowed


def _value_x_advance(val_rec) -> int:
    if val_rec is None:
        return 0
    xa = getattr(val_rec, "XAdvance", 0)
    return int(xa) if xa else 0


def build_legacy_kern(tt: TTFont, max_pairs: int = MAX_LEGACY_KERN_PAIRS) -> Tuple[int, int]:
    """
    Build a legacy Format 0 `kern` table from GPOS `kern` (PairPos format 1 and 2, expanded),
    filtered to LEGACY_KERN_RANGES and capped to max_pairs by largest |value|.
    Leaves GPOS `kern` untouched.
    """
    if "GPOS" not in tt:
        return 0, 0

    gpos = tt["GPOS"].table
    if not gpos.FeatureList or not gpos.LookupList:
        return 0, 0

    allowed = collect_allowed_kern_glyphs(tt)

    kern_lookup_indices: List[int] = []
    seen_lk: Set[int] = set()
    for fr in gpos.FeatureList.FeatureRecord:
        if fr.FeatureTag == "kern":
            for lidx in fr.Feature.LookupListIndex:
                if lidx not in seen_lk:
                    seen_lk.add(lidx)
                    kern_lookup_indices.append(lidx)
    kern_lookup_indices.sort()

    accum: Dict[Tuple[str, str], int] = {}

    for lidx in kern_lookup_indices:
        lookup = gpos.LookupList.Lookup[lidx]
        lookup_pairs: Dict[Tuple[str, str], int] = {}

        for raw_st in lookup.SubTable:
            st = raw_st.ExtSubTable if lookup.LookupType == 9 else raw_st
            if getattr(st, "LookupType", None) not in (None, 2) and type(st).__name__ != "PairPos":
                continue
            if type(st).__name__ != "PairPos":
                continue

            cov_glyphs = st.Coverage.glyphs if st.Coverage else []

            if st.Format == 1:
                for g1, pair_set in zip(cov_glyphs, st.PairSet):
                    if g1 not in allowed:
                        continue
                    for pvr in pair_set.PairValueRecord:
                        g2 = pvr.SecondGlyph
                        if g2 not in allowed:
                            continue
                        pair = (g1, g2)
                        if pair not in lookup_pairs:
                            val = _value_x_advance(getattr(pvr, "Value1", None))
                            lookup_pairs[pair] = val

            elif st.Format == 2:
                cd1 = st.ClassDef1.classDefs if st.ClassDef1 else {}
                cd2 = st.ClassDef2.classDefs if st.ClassDef2 else {}
                cov_allowed = [g1 for g1 in cov_glyphs if g1 in allowed]
                if not cov_allowed:
                    continue

                c2_to_glyphs: Dict[int, List[str]] = {}
                for g2 in allowed:
                    c2 = cd2.get(g2, 0)
                    c2_to_glyphs.setdefault(c2, []).append(g2)

                c1_records = st.Class1Record
                for g1 in cov_allowed:
                    c1 = cd1.get(g1, 0)
                    if c1 >= len(c1_records):
                        continue
                    c2_records = c1_records[c1].Class2Record
                    for c2, g2_list in c2_to_glyphs.items():
                        if c2 >= len(c2_records):
                            continue
                        val = _value_x_advance(getattr(c2_records[c2], "Value1", None))
                        if val == 0:
                            continue
                        for g2 in g2_list:
                            pair = (g1, g2)
                            if pair not in lookup_pairs:
                                lookup_pairs[pair] = val

        for pair, val in lookup_pairs.items():
            if val != 0:
                accum[pair] = accum.get(pair, 0) + val

    nonzero = {pair: int(val) for pair, val in accum.items() if val != 0}
    total_nonzero = len(nonzero)

    if total_nonzero > max_pairs:
        top_items = sorted(nonzero.items(), key=lambda kv: (-abs(kv[1]), kv[0][0], kv[0][1]))[:max_pairs]
        kept = dict(top_items)
    else:
        kept = nonzero

    kern_table = newTable("kern")
    kern_table.version = 0
    subtable = KernTable_format_0(apple=False)
    subtable.version = 0
    subtable.coverage = 1
    subtable.kernTable = kept
    kern_table.kernTables = [subtable]
    tt["kern"] = kern_table

    return total_nonzero, len(kept)


def _collect_nested_pos_lookups(lookup) -> Set[int]:
    nested: Set[int] = set()
    for raw_st in lookup.SubTable:
        st = raw_st.ExtSubTable if lookup.LookupType == 9 else raw_st
        for attr in ("PosLookupRecord",):
            recs = getattr(st, attr, None)
            if recs:
                for r in recs:
                    nested.add(r.LookupListIndex)
        for set_attr in ("PosRuleSet", "PosClassSet", "ChainPosRuleSet", "ChainPosClassSet"):
            sets = getattr(st, set_attr, None) or []
            for s in sets:
                if s is None:
                    continue
                for rule_attr in ("PosRule", "PosClassRule", "ChainPosRule", "ChainPosClassRule"):
                    rules = getattr(s, rule_attr, None) or []
                    for rule in rules:
                        for r in getattr(rule, "PosLookupRecord", None) or []:
                            nested.add(r.LookupListIndex)
    return nested


def _remap_nested_pos_lookups(lookup, remap: Dict[int, int]) -> None:
    for raw_st in lookup.SubTable:
        st = raw_st.ExtSubTable if lookup.LookupType == 9 else raw_st
        recs = getattr(st, "PosLookupRecord", None)
        if recs:
            for r in recs:
                r.LookupListIndex = remap[r.LookupListIndex]
        for set_attr in ("PosRuleSet", "PosClassSet", "ChainPosRuleSet", "ChainPosClassSet"):
            sets = getattr(st, set_attr, None) or []
            for s in sets:
                if s is None:
                    continue
                for rule_attr in ("PosRule", "PosClassRule", "ChainPosRule", "ChainPosClassRule"):
                    rules = getattr(s, rule_attr, None) or []
                    for rule in rules:
                        for r in getattr(rule, "PosLookupRecord", None) or []:
                            r.LookupListIndex = remap[r.LookupListIndex]


def remove_gpos_feature(tt: TTFont, feature_tag: str = "cpsp") -> Tuple[int, int]:
    """
    Remove all GPOS FeatureRecords with `feature_tag` and any lookups used solely by them.
    Remaps all FeatureList, ScriptList/LangSys, FeatureVariations, and LookupList indices.
    """
    if "GPOS" not in tt:
        return 0, 0

    gpos = tt["GPOS"].table
    if not gpos.FeatureList or not gpos.LookupList:
        return 0, 0

    old_features = gpos.FeatureList.FeatureRecord
    remove_feat_idxs: Set[int] = {
        i for i, fr in enumerate(old_features) if fr.FeatureTag == feature_tag
    }
    if not remove_feat_idxs:
        return 0, 0

    target_lookups: Set[int] = set()
    kept_lookups: Set[int] = set()
    for i, fr in enumerate(old_features):
        if i in remove_feat_idxs:
            target_lookups.update(fr.Feature.LookupListIndex)
        else:
            kept_lookups.update(fr.Feature.LookupListIndex)

    fvars = getattr(gpos, "FeatureVariations", None)
    if fvars and getattr(fvars, "FeatureVariationRecord", None):
        for fvr in fvars.FeatureVariationRecord:
            fts = getattr(fvr, "FeatureTableSubstitution", None)
            if not fts:
                continue
            for rec in fts.SubstitutionRecord:
                if rec.FeatureIndex not in remove_feat_idxs:
                    kept_lookups.update(rec.Feature.LookupListIndex)

    queue = list(kept_lookups)
    while queue:
        idx = queue.pop()
        for child in _collect_nested_pos_lookups(gpos.LookupList.Lookup[idx]):
            if child not in kept_lookups:
                kept_lookups.add(child)
                queue.append(child)

    dead_lookups = target_lookups - kept_lookups

    feat_remap: Dict[int, int] = {}
    new_features = []
    for old_i, fr in enumerate(old_features):
        if old_i not in remove_feat_idxs:
            feat_remap[old_i] = len(new_features)
            new_features.append(fr)
    gpos.FeatureList.FeatureRecord = new_features
    gpos.FeatureList.FeatureCount = len(new_features)

    if gpos.ScriptList:
        for sr in gpos.ScriptList.ScriptRecord:
            lang_systems = []
            if sr.Script.DefaultLangSys is not None:
                lang_systems.append(sr.Script.DefaultLangSys)
            for lsr in sr.Script.LangSysRecord:
                lang_systems.append(lsr.LangSys)
            for ls in lang_systems:
                ls.FeatureIndex = [feat_remap[idx] for idx in ls.FeatureIndex if idx in feat_remap]
                ls.FeatureCount = len(ls.FeatureIndex)
                if ls.ReqFeatureIndex != 0xFFFF:
                    ls.ReqFeatureIndex = feat_remap.get(ls.ReqFeatureIndex, 0xFFFF)

    if fvars and getattr(fvars, "FeatureVariationRecord", None):
        for fvr in fvars.FeatureVariationRecord:
            fts = getattr(fvr, "FeatureTableSubstitution", None)
            if not fts:
                continue
            fts.SubstitutionRecord = [
                rec for rec in fts.SubstitutionRecord if rec.FeatureIndex in feat_remap
            ]
            for rec in fts.SubstitutionRecord:
                rec.FeatureIndex = feat_remap[rec.FeatureIndex]
            fts.SubstitutionCount = len(fts.SubstitutionRecord)

    if dead_lookups:
        lookup_remap: Dict[int, int] = {}
        new_lookups = []
        for old_i, lk in enumerate(gpos.LookupList.Lookup):
            if old_i not in dead_lookups:
                lookup_remap[old_i] = len(new_lookups)
                new_lookups.append(lk)
        gpos.LookupList.Lookup = new_lookups
        gpos.LookupList.LookupCount = len(new_lookups)

        for fr in gpos.FeatureList.FeatureRecord:
            fr.Feature.LookupListIndex = [lookup_remap[i] for i in fr.Feature.LookupListIndex]
            fr.Feature.LookupCount = len(fr.Feature.LookupListIndex)

        for lk in gpos.LookupList.Lookup:
            _remap_nested_pos_lookups(lk, lookup_remap)

        if fvars and getattr(fvars, "FeatureVariationRecord", None):
            for fvr in fvars.FeatureVariationRecord:
                fts = getattr(fvr, "FeatureTableSubstitution", None)
                if not fts:
                    continue
                for rec in fts.SubstitutionRecord:
                    rec.Feature.LookupListIndex = [
                        lookup_remap[i] for i in rec.Feature.LookupListIndex
                    ]
                    rec.Feature.LookupCount = len(rec.Feature.LookupListIndex)

    return len(remove_feat_idxs), len(dead_lookups)


# Smart-dropout `prep` stub (fontbakery `smart_dropout`), OFF on purpose.
# Any `prep` table makes FreeType treat the font as hinted, so with default load
# flags it stops auto-hinting and renders about 3% lighter at e-reader sizes
# (measured 0.5 vs 0.501: 41.7 px and 62.5 px). Light and no hinting are unaffected.
# The e-reader look of Cau is tuned and tested without it; dropout control
# matters only for non-antialiased rendering at very small ppem.
ADD_DROPOUT_PREP = False


def update_gasp_and_hygiene(tt: TTFont) -> None:
    """Set gasp={0xFFFF: 0x000F}, remove DSIG; optionally add the smart-dropout prep stub."""
    if not ADD_DROPOUT_PREP:
        if "prep" in tt:
            del tt["prep"]
        gasp = newTable("gasp")
        gasp.version = 1
        gasp.gaspRange = {0xFFFF: 0x000F}
        tt["gasp"] = gasp
        if "DSIG" in tt:
            del tt["DSIG"]
        return
    prep = newTable("prep")
    program = ttProgram.Program()
    program.fromAssembly(
        [
            "PUSHW[]\t/* 1 value pushed */",
            "511",
            "SCANCTRL[]\t/* ScanConversionControl */",
            "PUSHB[]\t/* 1 value pushed */",
            "4",
            "SCANTYPE[]\t/* ScanType */",
        ]
    )
    prep.program = program
    tt["prep"] = prep

    if "maxp" in tt:
        tt["maxp"].maxStackElements = max(int(getattr(tt["maxp"], "maxStackElements", 0)), 1)

    gasp = newTable("gasp")
    gasp.version = 1
    gasp.gaspRange = {0xFFFF: 0x000F}
    tt["gasp"] = gasp

    if "DSIG" in tt:
        del tt["DSIG"]


def build_family(
    family: FamilySpec,
    roman_vf: Path,
    italic_vf: Path,
    out_dir: Path,
    version_str: str = "0.502",
) -> List[Dict[str, object]]:
    """Build all 4 static RIBBI TTF files for one family."""
    instances: List[Tuple[StyleSpec, TTFont]] = []
    fam_max_y = 0
    fam_max_abs_ymin = 0

    for style in family.styles:
        src = italic_vf if style.is_italic else roman_vf
        tt = instantiate_static(src, opsz=style.opsz, wght=style.wght, grad=style.grad)
        y_max, abs_y_min = measure_font_y_extents(tt)
        fam_max_y = max(fam_max_y, y_max)
        fam_max_abs_ymin = max(fam_max_abs_ymin, abs_y_min)
        instances.append((style, tt))

    win_ascent = fam_max_y + 15
    win_descent = fam_max_abs_ymin + 15

    fam_out_dir = out_dir / family.ps_prefix
    fam_out_dir.mkdir(parents=True, exist_ok=True)
    results: List[Dict[str, object]] = []

    for style, tt in instances:
        update_names(tt, family, style, version_str=version_str)
        update_style_flags(tt, style)
        update_vertical_metrics(
            tt,
            ascent=family.ascent,
            descent=family.descent,
            win_ascent=win_ascent,
            win_descent=win_descent,
        )
        panose_bytes = make_panose(is_bold=style.is_bold, is_italic=style.is_italic)
        update_panose(tt, panose_bytes)
        total_kern, kept_kern = build_legacy_kern(tt, max_pairs=MAX_LEGACY_KERN_PAIRS)
        rm_feats, rm_lookups = remove_gpos_feature(tt, "cpsp")
        update_gasp_and_hygiene(tt)

        out_path = fam_out_dir / f"{family.ps_prefix}-{style.ps_suffix}.ttf"
        tt.save(str(out_path))

        results.append(
            {
                "path": out_path,
                "family": family.family_name,
                "style": style.subfamily,
                "opsz": style.opsz,
                "wght": style.wght,
                "grad": style.grad,
                "usWeightClass": style.us_weight_class,
                "ascent": family.ascent,
                "descent": family.descent,
                "usWinAscent": win_ascent,
                "usWinDescent": win_descent,
                "italicAngle": float(tt["post"].italicAngle),
                "caret": (
                    int(tt["hhea"].caretSlopeRise),
                    int(tt["hhea"].caretSlopeRun),
                    int(tt["hhea"].caretOffset),
                ),
                "kern_total": total_kern,
                "kern_kept": kept_kern,
                "cpsp_removed": (rm_feats, rm_lookups),
                "panose": panose_bytes,
                "has_prep": "prep" in tt,
            }
        )
    return results


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build static 4-style e-reader TTF fonts (Cau & Cau Comfort) from Cau VFs."
    )
    parser.add_argument(
        "--roman",
        type=Path,
        default=Path("build/variable/Cau-VF.ttf"),
        help="Input Cau Roman variable TTF",
    )
    parser.add_argument(
        "--italic",
        type=Path,
        default=Path("build/variable/Cau-Italic-VF.ttf"),
        help="Input Cau Italic variable TTF",
    )
    parser.add_argument(
        "--comfort-roman",
        type=Path,
        default=None,
        help="Input Cau Comfort Roman variable TTF (defaults to build/variable/CauComfort-VF.ttf or --roman)",
    )
    parser.add_argument(
        "--comfort-italic",
        type=Path,
        default=None,
        help="Input Cau Comfort Italic variable TTF (defaults to build/variable/CauComfort-Italic-VF.ttf or --italic)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("build/ttf"),
        help="Output base directory",
    )
    parser.add_argument(
        "--version",
        default="0.502",
        help="Font version string (default: 0.502)",
    )
    parser.add_argument(
        "--fix-vf",
        action="store_true",
        help="Finalize VF metadata (name IDs, version, fvar instances, STAT) in place instead of building statics",
    )
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    default_cr = Path("build/variable/CauComfort-VF.ttf")
    default_ci = Path("build/variable/CauComfort-Italic-VF.ttf")
    comfort_roman = args.comfort_roman or (
        default_cr if (args.roman == Path("build/variable/Cau-VF.ttf") and default_cr.exists()) else args.roman
    )
    comfort_italic = args.comfort_italic or (
        default_ci if (args.italic == Path("build/variable/Cau-Italic-VF.ttf") and default_ci.exists()) else args.italic
    )

    if args.fix_vf:
        vf_targets = [
            (args.roman, "Cau", False),
            (args.italic, "Cau", True),
            (comfort_roman, "Cau Comfort", False),
            (comfort_italic, "Cau Comfort", True),
        ]
        print(f"Finalizing Variable Fonts (Version {args.version}):")
        for vp, fam_name, is_it in vf_targets:
            if not vp.exists():
                continue
            info = fix_variable_font(vp, fam_name, is_it, version_str=args.version)
            ax_str = ", ".join(f"{t}[{mn:g}..{df:g}..{mx:g}]" for t, mn, df, mx in info["axes"])
            print(
                f"  {info['path']} | family={info['family']!r} ps={info['ps_name']} | "
                f"axes={ax_str} | instances={info['instances']} | {info['size']:,} B"
            )
        return 0

    all_results: List[Dict[str, object]] = []
    for fam in DEFAULT_FAMILIES:
        if fam.family_name == "Cau Comfort":
            r_vf, i_vf = comfort_roman, comfort_italic
        else:
            r_vf, i_vf = args.roman, args.italic
        res = build_family(fam, r_vf, i_vf, args.out, version_str=args.version)
        all_results.extend(res)

    print(f"Built Cau static e-reader fonts (Version {args.version}):")
    for r in all_results:
        cr, cu, co = r["caret"]
        print(
            f"  {r['path']} | opsz={r['opsz']} wght={int(r['wght'])} grad={r['grad']:+g} (usW={r['usWeightClass']}) | "
            f"ital={r['italicAngle']:.1f} caret={cr}/{cu}/{co} | "
            f"typo={r['ascent']}/{r['descent']} win={r['usWinAscent']}/{r['usWinDescent']} | "
            f"kern={r['kern_kept']}/{r['kern_total']} | cpsp_rm={r['cpsp_removed']} | "
            f"PANOSE={list(r['panose'])} | prep={r['has_prep']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
