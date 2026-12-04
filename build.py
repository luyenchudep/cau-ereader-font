#!/usr/bin/env python3
"""
End-to-end build pipeline for Cau and Cau Comfort fonts.

Steps (all paths relative to repository root):
  1. tools/slant.py         (idempotent parametric italic slant across 8 italic masters)
  2. tools/spacing_fix.py   (idempotent horn spacing, confusable kerns, flattened stack marks)
  3. tools/vn_marks.py      (idempotent Vietnamese double-diacritic placement + NFD ccmp)
  4. tools/make_comfort.py  (derive Comfort UFOs into build/sources_comfort/)
  5. fontmake               (compile 4 Variable Fonts into build/variable/)
  6. tools/ereader_fix.py   (instantiate & optimize 8 static e-reader TTFs into build/ttf/)
  7. tools/check_book.py    (validate all 8 static TTFs)
  8. tools/proof_book.py    (optional, with --proof, renders PNG proofs into build/proof/)

Usage:
  python build.py
  python build.py --proof
"""

from __future__ import annotations

import argparse
import concurrent.futures
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parent


def run_step(label: str, cmd: Sequence[str]) -> None:
    print(f"\n=== {label} ===", flush=True)
    t0 = time.perf_counter()
    res = subprocess.run(cmd, cwd=str(REPO_ROOT))
    if res.returncode != 0:
        raise SystemExit(f"Step failed ({res.returncode}): {' '.join(cmd)}")
    print(f"Completed {label} in {time.perf_counter() - t0:.1f}s.", flush=True)


def build_variable_font(ds_rel: Path, out_rel: Path) -> Tuple[str, float]:
    out_abs = REPO_ROOT / out_rel
    out_abs.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    cmd = [
        sys.executable,
        "-m",
        "fontmake",
        "-m",
        str(ds_rel),
        "-o",
        "variable",
        "--output-path",
        str(out_rel),
    ]
    res = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True)
    dt = time.perf_counter() - t0
    if res.returncode != 0:
        sys.stderr.write(res.stdout)
        sys.stderr.write(res.stderr)
        raise RuntimeError(f"fontmake failed for {ds_rel} -> {out_rel} (exit {res.returncode})")
    return f"{out_rel} ({dt:.1f}s)", dt


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build Cau and Cau Comfort variable & static e-reader fonts.")
    parser.add_argument("--version", default="0.400", help="Static font version string (default: 0.400)")
    parser.add_argument("--slant", type=float, default=None, help="Override italic target slant angle (degrees)")
    parser.add_argument("--proof", action="store_true", help="Also render PNG proofs into build/proof/")
    parser.add_argument("--skip-check", action="store_true", help="Skip check_book.py validation")
    parser.add_argument("--jobs", type=int, default=2, help="Parallel fontmake VF builds (default: 2)")
    args = parser.parse_args(argv)

    t_all = time.perf_counter()
    py = sys.executable
    total_steps = 8 if args.proof else 7

    # 1. Parametric italic slant (idempotent on already-slanted sources)
    slant_cmd = [
        py,
        "tools/slant.py",
        "--config", "sources/config/slant.json",
        "--ufo-root", "sources/ufo/italic",
    ]
    if args.slant is not None:
        slant_cmd.extend(["--angle", str(args.slant)])
    run_step(f"[1/{total_steps}] slant.py", slant_cmd)

    # 2. Horn spacing, confusable kerns, and flattened stack marks (idempotent)
    run_step(
        f"[2/{total_steps}] spacing_fix.py",
        [
            py,
            "tools/spacing_fix.py",
            "--config", "sources/config/spacing_fix.json",
            "--ufo-root", "sources/ufo",
        ],
    )

    # 3. Vietnamese double-diacritic placement (idempotent; runs after stack marks are updated)
    run_step(
        f"[3/{total_steps}] vn_marks.py",
        [
            py,
            "tools/vn_marks.py",
            "--config", "sources/config/vn_marks.json",
            "--ufo-root", "sources/ufo",
            "--no-backup",
            "--quiet-table",
        ],
    )

    # 4. Derive Cau Comfort UFO sources into gitignored build/sources_comfort/
    run_step(
        f"[4/{total_steps}] make_comfort.py",
        [
            py,
            "tools/make_comfort.py",
            "--config", "sources/config/comfort.json",
            "--src-root", "sources/ufo",
            "--dst-root", "build/sources_comfort",
        ],
    )

    # 5. Compile all 4 Variable Fonts with fontmake into build/variable/
    print(f"\n=== [5/{total_steps}] fontmake (4 Variable Fonts) ===", flush=True)
    t_vf = time.perf_counter()
    vf_jobs: List[Tuple[Path, Path]] = [
        (Path("sources/ufo/roman/Literata.designspace"), Path("build/variable/Cau-VF.ttf")),
        (Path("sources/ufo/italic/Literata-Italic.designspace"), Path("build/variable/Cau-Italic-VF.ttf")),
        (Path("build/sources_comfort/roman/CauComfort.designspace"), Path("build/variable/CauComfort-VF.ttf")),
        (Path("build/sources_comfort/italic/CauComfort-Italic.designspace"), Path("build/variable/CauComfort-Italic-VF.ttf")),
    ]
    workers = max(1, min(args.jobs, len(vf_jobs)))
    if workers == 1:
        for ds_rel, out_rel in vf_jobs:
            msg, _ = build_variable_font(ds_rel, out_rel)
            print(f"  Built {msg}", flush=True)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(build_variable_font, ds_rel, out_rel) for ds_rel, out_rel in vf_jobs]
            for fut in futs:
                msg, _ = fut.result()
                print(f"  Built {msg}", flush=True)
    print(f"Completed [5/{total_steps}] fontmake in {time.perf_counter() - t_vf:.1f}s.", flush=True)

    # 6. Build 8 static e-reader TTFs into build/ttf/
    run_step(
        f"[6/{total_steps}] ereader_fix.py",
        [
            py,
            "tools/ereader_fix.py",
            "--roman", "build/variable/Cau-VF.ttf",
            "--italic", "build/variable/Cau-Italic-VF.ttf",
            "--comfort-roman", "build/variable/CauComfort-VF.ttf",
            "--comfort-italic", "build/variable/CauComfort-Italic-VF.ttf",
            "--out", "build/ttf",
            "--version", args.version,
        ],
    )

    # 7. Validate static TTFs
    if not args.skip_check:
        run_step(
            f"[7/{total_steps}] check_book.py",
            [py, "tools/check_book.py", "build/ttf"],
        )

    # 8. Optional PNG proofs
    if args.proof:
        run_step(
            f"[8/{total_steps}] proof_book.py",
            [
                py,
                "tools/proof_book.py",
                "--fonts-dir", "build/ttf",
                "--out-dir", "build/proof",
            ],
        )

    print(f"\nAll build steps finished in {time.perf_counter() - t_all:.1f}s.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
