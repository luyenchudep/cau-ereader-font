#!/usr/bin/env python3
"""
Subset built Cau / Cau Comfort / Cau Dark TTFs (variable and static) to Latin + Vietnamese
using fontTools.subset with explicit options recorded in sources/config/subset.json.

Behavior:
  - Keeps codepoints in `unicode_ranges` plus all glyphs reachable through GSUB closure
    (small caps, figures, ligatures, .case, .stack, etc.) and .notdef with outline.
  - Preserves all OpenType layout features (*), GDEF, name table, post format 2 glyph names,
    and (for VFs) all fvar, STAT, avar, MVAR, HVAR, VVAR, gvar data.
  - Recalculates OS/2.ulUnicodeRange and ulCodePageRange (removing Greek/Cyrillic entries)
    and strips Greek/Cyrillic script entries from `meta` dlng/slng if present.
  - For static fonts (no fvar), rebuilds the legacy Format 0 `kern` table for the kept
    glyphs (<= 10,920 pairs) via ereader_fix.build_legacy_kern.

Usage:
  python tools/subset_font.py --config sources/config/subset.json build/variable
  python tools/subset_font.py --config sources/config/subset.json build/ttf
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTFont

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# Allow importing build_legacy_kern from sibling tools/ereader_fix.py
_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))
from ereader_fix import MAX_LEGACY_KERN_PAIRS, build_legacy_kern  # noqa: E402


def parse_unicode_ranges(range_specs: Sequence[str]) -> Set[int]:
    """Parse ['U+0000-024F', 'U+0259', ...] into a set of integer codepoints."""
    cps: Set[int] = set()
    for spec in range_specs:
        s = spec.strip().upper()
        if s.startswith("U+"):
            s = s[2:]
        if "-" in s:
            lo_s, hi_s = s.split("-", 1)
            lo = int(lo_s.replace("U+", ""), 16)
            hi = int(hi_s.replace("U+", ""), 16)
            cps.update(range(lo, hi + 1))
        else:
            cps.add(int(s, 16))
    return cps


def build_subset_options(cfg: dict) -> Options:
    """Create fontTools.subset.Options explicitly from subset.json `fonttools_options`."""
    raw = dict(cfg["fonttools_options"])
    opts = Options()
    for key, val in raw.items():
        if not hasattr(opts, key):
            raise ValueError(f"Unknown fontTools.subset.Options field in subset.json: {key!r}")
        setattr(opts, key, val)
    return opts


def _prune_meta_table(tt: TTFont, drop_scripts: Sequence[str]) -> bool:
    """If a `meta` table exists, prune any dropped script tags from dlng/slng."""
    if "meta" not in tt or not drop_scripts:
        return False
    drop_lower = {s.lower() for s in drop_scripts}
    changed = False
    meta = tt["meta"]
    for key in ("dlng", "slng"):
        if key not in meta.data:
            continue
        raw_val = meta.data[key]
        if isinstance(raw_val, bytes):
            text = raw_val.decode("utf-8", errors="ignore")
        else:
            text = str(raw_val)
        tags = [t.strip() for t in text.split(",") if t.strip()]
        kept = [t for t in tags if t.lower() not in drop_lower and not any(t.lower().endswith(f"-{d}") for d in drop_lower)]
        if kept != tags:
            meta.data[key] = ", ".join(kept)
            changed = True
    return changed


def subset_one_font(font_path: Path, cfg: dict) -> Dict[str, object]:
    """Subset a single TTF in place and return summary stats."""
    t0 = time.perf_counter()
    size_before = font_path.stat().st_size
    tt = TTFont(str(font_path))
    is_vf = "fvar" in tt
    glyphs_before = int(tt["maxp"].numGlyphs)
    cmap_before = len(tt.getBestCmap() or {})
    had_meta = "meta" in tt

    # Snapshot VF tables to verify preservation
    orig_fvar_axes = [(a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in tt["fvar"].axes] if is_vf else None
    orig_fvar_inst = len(tt["fvar"].instances) if is_vf else 0
    orig_has_stat = "STAT" in tt
    orig_has_avar = "avar" in tt

    keep_cps = parse_unicode_ranges(cfg["unicode_ranges"])
    opts = build_subset_options(cfg)

    subsetter = Subsetter(options=opts)
    subsetter.populate(unicodes=keep_cps)
    subsetter.subset(tt)

    # Explicitly recalc OS/2 Unicode & CodePage ranges so Greek/Cyrillic bits are removed
    if cfg.get("recalc_os2_ranges", True) and "OS/2" in tt:
        tt["OS/2"].recalcUnicodeRanges(tt)
        tt["OS/2"].recalcCodePageRanges(tt)

    # Check/prune meta table dlng/slng if present
    meta_pruned = _prune_meta_table(tt, cfg.get("prune_meta_scripts", []))

    # Enforce post format 2 and .notdef outline sanity
    if tt["post"].formatType != 2.0:
        raise RuntimeError(f"{font_path}: expected post format 2.0, got {tt['post'].formatType}")
    if ".notdef" not in tt.getGlyphOrder():
        raise RuntimeError(f"{font_path}: .notdef missing after subset")
    if "glyf" in tt and tt["glyf"][".notdef"].numberOfContours == 0:
        raise RuntimeError(f"{font_path}: .notdef has no outline after subset")

    if is_vf:
        new_axes = [(a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in tt["fvar"].axes]
        if new_axes != orig_fvar_axes or len(tt["fvar"].instances) != orig_fvar_inst:
            raise RuntimeError(f"{font_path}: fvar changed during subsetting")
        if orig_has_stat and "STAT" not in tt:
            raise RuntimeError(f"{font_path}: STAT dropped during subsetting")
        if orig_has_avar and "avar" not in tt:
            raise RuntimeError(f"{font_path}: avar dropped during subsetting")

    # For static fonts, rebuild legacy Format 0 `kern` table for kept glyphs (<= 10,920 pairs)
    kern_total = 0
    kern_kept = 0
    if not is_vf:
        max_pairs = int(cfg.get("static_legacy_kern_max_pairs", MAX_LEGACY_KERN_PAIRS))
        kern_total, kern_kept = build_legacy_kern(tt, max_pairs=max_pairs)

    tt.save(str(font_path))
    size_after = font_path.stat().st_size
    glyphs_after = int(tt["maxp"].numGlyphs)
    cmap_after = len(tt.getBestCmap() or {})

    return {
        "path": font_path,
        "is_vf": is_vf,
        "glyphs_before": glyphs_before,
        "glyphs_after": glyphs_after,
        "cmap_before": cmap_before,
        "cmap_after": cmap_after,
        "size_before": size_before,
        "size_after": size_after,
        "kern_total": kern_total,
        "kern_kept": kern_kept,
        "had_meta": had_meta,
        "meta_pruned": meta_pruned,
        "elapsed": time.perf_counter() - t0,
    }


def _worker(args_tuple):
    return subset_one_font(*args_tuple)


def collect_ttfs(targets: Sequence[Path]) -> List[Path]:
    fonts: List[Path] = []
    seen: Set[Path] = set()
    for t in targets:
        if t.is_file() and t.suffix.lower() in (".ttf", ".otf"):
            rp = t.resolve()
            if rp not in seen:
                seen.add(rp)
                fonts.append(t)
        elif t.is_dir():
            for p in sorted(t.rglob("*")):
                if p.is_file() and p.suffix.lower() in (".ttf", ".otf"):
                    rp = p.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        fonts.append(p)
    return fonts


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Subset Cau TTF fonts (VF or static) to Latin + Vietnamese per sources/config/subset.json."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("sources/config/subset.json"),
        help="Path to subset.json config",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Parallel worker processes (default: 4)",
    )
    parser.add_argument(
        "targets",
        nargs="+",
        type=Path,
        help="Font file(s) or directories to subset in place",
    )
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    fonts = collect_ttfs(args.targets)
    if not fonts:
        print(f"No .ttf/.otf fonts found in {', '.join(str(t) for t in args.targets)}", file=sys.stderr)
        return 2

    workers = max(1, min(args.workers, len(fonts)))
    if workers == 1:
        results = [subset_one_font(fp, cfg) for fp in fonts]
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(_worker, [(fp, cfg) for fp in fonts]))

    print(f"Subsetted {len(results)} font(s) using {args.config}:")
    for r in results:
        tag = "VF" if r["is_vf"] else "ST"
        k_str = f" | kern={r['kern_kept']}/{r['kern_total']}" if not r["is_vf"] else ""
        print(
            f"  [{tag}] {r['path']} | glyphs {r['glyphs_before']} -> {r['glyphs_after']} "
            f"| cmap {r['cmap_before']} -> {r['cmap_after']} "
            f"| {r['size_before']:,} -> {r['size_after']:,} B{k_str} ({r['elapsed']:.1f}s)"
        )
    print(f"Total subset_font.py elapsed: {time.perf_counter() - t0:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
