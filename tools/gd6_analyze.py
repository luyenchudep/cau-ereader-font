#!/usr/bin/env python3
"""
Analyze completed Cau GĐ6 blind reading sessions against the sealed key.

Reads:
  - Filled score sheet CSV (book/gd6/kit/phieu_GD6.csv)
  - Sealed key file (book/gd6/KEY_sealed.txt)

Prints per block (e-ink, dark) and per unblinded font:
  - Median and mean of Q1–Q7 (and baseline fatigue)
  - Q1–Q2 adjusted for baseline fatigue via simple difference (Q1 - baseline, Q2 - baseline)
  - Repeat-to-repeat consistency across the two mirror-ordered evenings
  - Pairwise decision rule from r11_actions.md section C rule 5:
      a clear win requires >= 1.0 median point advantage AND consistent direction
      in BOTH repeated evenings (first half and second half of mirror order).

Usage:
  book/.venv/Scripts/python.exe book/cau/tools/gd6_analyze.py
  book/.venv/Scripts/python.exe book/cau/tools/gd6_analyze.py --csv path/to/phieu.csv --key path/to/KEY_sealed.txt
"""

from __future__ import annotations

import argparse
import csv
import itertools
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# (metric_key, label, lower_is_better)
Q_SPECS: Tuple[Tuple[str, str, bool], ...] = (
    ("Q1", "Q1 (eye strain/blur)", True),
    ("Q2", "Q2 (dryness/blink)", True),
    ("Q3", "Q3 (decoding effort)", True),
    ("Q4", "Q4 (calm vs tense)", False),
    ("Q5", "Q5 (font disappears)", False),
    ("Q6", "Q6 (story immersion)", False),
    ("Q7", "Q7 (read +30 min)", False),
)

DECISION_METRICS: Tuple[Tuple[str, str, bool], ...] = (
    ("Q1_adj", "Q1-base (strain adj)", True),
    ("Q2_adj", "Q2-base (dryness adj)", True),
    ("Q3", "Q3 (decoding effort)", True),
    ("Q4", "Q4 (calm vs tense)", False),
    ("Q5", "Q5 (font disappears)", False),
    ("Q6", "Q6 (story immersion)", False),
    ("Q7", "Q7 (read +30 min)", False),
)


def _load_reading_lengths() -> Dict[str, int]:
    import json
    p = Path(__file__).resolve().parent / "gd6_reading.json"
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    return {d["id"].upper(): len(d["text"].split()) for d in data["passages"]}


READING_LEN: Dict[str, int] = _load_reading_lengths()


def analyze_reading(block_name: str, block_rows: List[SessionRow]) -> None:
    """Timed reading speed per font (Wallace et al. 2022 style: individual font-speed differences)."""
    by_font: Dict[str, List[SessionRow]] = defaultdict(list)
    for r in block_rows:
        if "WPM" in r.scores:
            by_font[r.true_font].append(r)
    if not by_font:
        print(chr(10) + "3b) Timed reading: no data yet.")
        return
    print(chr(10) + "3b) Timed reading speed (syllables/min; higher = faster). Comprehension = correct answers out of 2:")
    meds = {}
    for fn in sorted(by_font):
        rs = sorted(by_font[fn], key=lambda r: r.evening)
        w = [r.scores["WPM"] for r in rs]
        c = [r.scores.get("read_correct") for r in rs if r.scores.get("read_correct") is not None]
        meds[fn] = statistics.median(w)
        reps = ", ".join(f"E{r.evening}:{r.scores['WPM']:.0f}" for r in rs)
        comp = f"{sum(c):.0f}/{2 * len(c)}" if c else "n/a"
        print(f"  {fn:36s} | median {meds[fn]:6.1f} | {reps} | comprehension {comp}")
    if len(meds) >= 2:
        best = max(meds, key=meds.get)
        worst = min(meds, key=meds.get)
        diff = (meds[best] / meds[worst] - 1.0) * 100.0
        print(f"  Fastest: {best} (+{diff:.1f}% vs slowest {worst}).")
        print("  Rule of thumb: with 2 readings per font, treat differences < 10% as noise;")
        print("  a speed gain counts only if comprehension is not lower.")


@dataclass
class SessionRow:
    evening: int
    date: str
    device: str
    test_font: str
    block: str
    true_font: str
    baseline: float
    scores: Dict[str, float]
    note: str


def normalize_test_font(raw: str) -> str:
    s = raw.strip()
    if len(s) == 1 and s.isalpha():
        return f"Test {s.upper()}"
    if s.lower().startswith("test") and len(s) >= 5:
        rest = s[4:].strip().upper()
        return f"Test {rest}"
    return s


def load_key(key_path: Path) -> Dict[str, Tuple[str, str]]:
    """
    Parse [MAPPING] section of KEY_sealed.txt -> { 'Test A': ('eink', 'Cau'), ... }.
    """
    mapping: Dict[str, Tuple[str, str]] = {}
    in_mapping = False
    for raw_line in key_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_mapping = line == "[MAPPING]"
            continue
        if in_mapping:
            parts = [p.strip() for p in line.split(",", 2)]
            if len(parts) == 3:
                block, test_font, true_font = parts
                mapping[normalize_test_font(test_font)] = (block.lower(), true_font)
    if not mapping:
        raise ValueError(f"No [MAPPING] entries found in {key_path}")
    return mapping


def parse_float(val: str) -> Optional[float]:
    s = val.strip().replace(",", ".")
    if not s:
        return None
    return float(s)


def load_sessions(csv_path: Path, key_map: Dict[str, Tuple[str, str]]) -> Tuple[List[SessionRow], int]:
    rows: List[SessionRow] = []
    skipped = 0
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for rec in reader:
            tf = normalize_test_font(rec.get("test_font", ""))
            if not tf:
                continue
            base = parse_float(rec.get("baseline_fatigue", ""))
            q_vals: Dict[str, float] = {}
            missing_q = False
            for qk, _, _ in Q_SPECS:
                v = parse_float(rec.get(qk, ""))
                if v is None:
                    missing_q = True
                    break
                q_vals[qk] = v
            if base is None or missing_q:
                skipped += 1
                continue
            if tf not in key_map:
                raise KeyError(f"Test font {tf!r} in CSV not found in key file")
            block, true_font = key_map[tf]
            q_vals["Q1_adj"] = q_vals["Q1"] - base
            q_vals["Q2_adj"] = q_vals["Q2"] - base
            # Composite comfort index (higher = better across all 7 items; uses adjusted Q1-Q2)
            oriented = [
                -q_vals["Q1_adj"],
                -q_vals["Q2_adj"],
                8.0 - q_vals["Q3"],
                q_vals["Q4"],
                q_vals["Q5"],
                q_vals["Q6"],
                q_vals["Q7"],
            ]
            q_vals["composite"] = statistics.mean(oriented)
            ev = int(rec.get("evening", "0").strip() or "0")
            # Timed reading (Part 3): words per minute = syllables / seconds * 60
            secs = parse_float(rec.get("read_seconds", "") or "")
            rid = (rec.get("read_id", "") or "").strip().upper()
            if secs and secs > 0 and rid in READING_LEN:
                q_vals["WPM"] = READING_LEN[rid] / secs * 60.0
                corr = parse_float(rec.get("read_correct", "") or "")
                if corr is not None:
                    q_vals["read_correct"] = corr
            rows.append(
                SessionRow(
                    evening=ev,
                    date=rec.get("date", "").strip(),
                    device=rec.get("device", "").strip(),
                    test_font=tf,
                    block=block,
                    true_font=true_font,
                    baseline=base,
                    scores=q_vals,
                    note=rec.get("note", "").strip(),
                )
            )
    rows.sort(key=lambda r: r.evening)
    return rows, skipped


def advantage(a: float, b: float, lower_is_better: bool) -> float:
    """Positive if `a` beats `b`."""
    return (b - a) if lower_is_better else (a - b)


def analyze_block(block_name: str, block_rows: List[SessionRow]) -> None:
    by_font: Dict[str, List[SessionRow]] = defaultdict(list)
    for r in block_rows:
        by_font[r.true_font].append(r)
    for flist in by_font.values():
        flist.sort(key=lambda r: r.evening)

    fonts = sorted(by_font.keys())
    print("=" * 88)
    print(f"BLOCK: {block_name.upper()}  ({len(block_rows)} completed evenings across {len(fonts)} fonts)")
    print("=" * 88)

    # 1. Per-font median & mean table (Q1–Q7, baseline, adjusted Q1–Q2)
    print("\n1) Per-font summary (median / mean across repeated evenings):")
    hdr = f"{'Font':36s} | {'Code':6s} | {'N':2s} | {'Base':9s} | " + " | ".join(
        f"{qk:9s}" for qk, _, _ in Q_SPECS
    )
    print("  " + hdr)
    print("  " + "-" * len(hdr))
    for fn in fonts:
        rs = by_font[fn]
        code = rs[0].test_font
        b_med = statistics.median(r.baseline for r in rs)
        b_avg = statistics.mean(r.baseline for r in rs)
        cells = []
        for qk, _, _ in Q_SPECS:
            vs = [r.scores[qk] for r in rs]
            cells.append(f"{statistics.median(vs):4.1f}/{statistics.mean(vs):4.2f}")
        print(f"  {fn:36s} | {code:6s} | {len(rs):2d} | {b_med:4.1f}/{b_avg:4.2f} | " + " | ".join(cells))

    # 2. Baseline-adjusted Q1–Q2 (simple difference: Q - baseline_fatigue)
    print("\n2) Q1–Q2 adjusted for baseline fatigue (simple difference = Q - baseline; lower is better):")
    print(f"  {'Font':36s} | {'Q1_adj med/mean':16s} | {'Q2_adj med/mean':16s} | {'Raw repeats (Q1_adj; Q2_adj)'}")
    print("  " + "-" * 96)
    for fn in fonts:
        rs = by_font[fn]
        q1a = [r.scores["Q1_adj"] for r in rs]
        q2a = [r.scores["Q2_adj"] for r in rs]
        rep_str = ", ".join(f"E{r.evening}:({r.scores['Q1_adj']:+.1f},{r.scores['Q2_adj']:+.1f})" for r in rs)
        print(
            f"  {fn:36s} | {statistics.median(q1a):+6.2f} / {statistics.mean(q1a):+6.2f}  | "
            f"{statistics.median(q2a):+6.2f} / {statistics.mean(q2a):+6.2f}  | {rep_str}"
        )

    # 3. Repeat-to-repeat consistency across the two evenings
    print("\n3) Consistency across repeated evenings (|repeat2 - repeat1| per metric; lower = more stable):")
    print(
        f"  {'Font':36s} | {'Eves':9s} | "
        + " | ".join(f"{k:>6s}" for k in ("Q1a", "Q2a", "Q3", "Q4", "Q5", "Q6", "Q7"))
        + " | Mean|Δ|"
    )
    print("  " + "-" * 112)
    for fn in fonts:
        rs = by_font[fn]
        eves = ",".join(f"E{r.evening}" for r in rs)
        if len(rs) < 2:
            print(f"  {fn:36s} | {eves:9s} | (need >= 2 repeats)")
            continue
        r1, r2 = rs[0], rs[-1]
        diffs = [abs(r2.scores[mk] - r1.scores[mk]) for mk, _, _ in DECISION_METRICS]
        d_cells = " | ".join(f"{d:6.1f}" for d in diffs)
        print(f"  {fn:36s} | {eves:9s} | {d_cells} | {statistics.mean(diffs):6.2f}")

    # 4. Decision rule (r11_actions.md section C rule 5)
    print("\n4) Decision rule (r11 §C rule 5: WIN = >= 1.0 median advantage, consistent in BOTH repeats):")
    for fa, fb in itertools.combinations(fonts, 2):
        ra = by_font[fa]
        rb = by_font[fb]
        print(f"\n  Pair: {fa}  vs  {fb}")
        if len(ra) < 2 or len(rb) < 2:
            print("    [INCOMPLETE] Need at least 2 repeated evenings per font to apply rule 5.")
            continue

        wins_a: List[str] = []
        wins_b: List[str] = []
        for mk, label, low_better in DECISION_METRICS:
            med_a = statistics.median(r.scores[mk] for r in ra)
            med_b = statistics.median(r.scores[mk] for r in rb)
            m_adv = advantage(med_a, med_b, low_better)  # >0 favors A, <0 favors B
            rep1_adv = advantage(ra[0].scores[mk], rb[0].scores[mk], low_better)
            rep2_adv = advantage(ra[-1].scores[mk], rb[-1].scores[mk], low_better)

            if m_adv >= 1.0 and rep1_adv > 0 and rep2_adv > 0:
                verdict = f"WIN -> {fa}"
                wins_a.append(mk)
            elif m_adv <= -1.0 and rep1_adv < 0 and rep2_adv < 0:
                verdict = f"WIN -> {fb}"
                wins_b.append(mk)
            else:
                reason = []
                if abs(m_adv) < 1.0:
                    reason.append("|Δmed|<1.0")
                if not ((rep1_adv > 0 and rep2_adv > 0) or (rep1_adv < 0 and rep2_adv < 0)):
                    reason.append("inconsistent repeats")
                verdict = f"tie/unclear ({', '.join(reason)})"

            print(
                f"    {label:22s}: med {med_a:+5.2f} vs {med_b:+5.2f} "
                f"(Δmed={m_adv:+5.2f}, rep1={rep1_adv:+4.1f}, rep2={rep2_adv:+4.1f}) => {verdict}"
            )

        if wins_a and not wins_b:
            pair_summary = f"CLEAR WINNER: {fa} (won {len(wins_a)}/7: {', '.join(wins_a)})"
        elif wins_b and not wins_a:
            pair_summary = f"CLEAR WINNER: {fb} (won {len(wins_b)}/7: {', '.join(wins_b)})"
        elif wins_a and wins_b:
            pair_summary = f"SPLIT: {fa} won ({', '.join(wins_a)}); {fb} won ({', '.join(wins_b)})"
        else:
            pair_summary = "NO CLEAR WINNER (no metric met >=1.0 median + consistent repeats)"
        print(f"    --> Pair verdict: {pair_summary}")

    # Notes log
    notes = [(r.evening, r.true_font, r.note) for r in block_rows if r.note]
    if notes:
        print("\n5) Session notes:")
        for ev, tf, note in notes:
            print(f"  - Evening {ev} ({tf}): {note}")
    print()


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    book_dir = Path(__file__).resolve().parent.parent.parent  # book/cau/tools -> book
    parser = argparse.ArgumentParser(description="Analyze Cau GĐ6 blind reading score sheet.")
    parser.add_argument("--csv", type=Path, default=book_dir / "gd6" / "kit" / "phieu_GD6.csv")
    parser.add_argument("--key", type=Path, default=book_dir / "gd6" / "KEY_sealed.txt")
    args = parser.parse_args(argv)

    key_map = load_key(args.key)
    rows, skipped = load_sessions(args.csv, key_map)
    if skipped:
        print(f"Note: skipped {skipped} incomplete/unfilled CSV row(s).\n")
    if not rows:
        print("No completed sessions found in CSV yet.")
        return 0

    by_block: Dict[str, List[SessionRow]] = defaultdict(list)
    for r in rows:
        by_block[r.block].append(r)

    for block_name in ("eink", "dark"):
        if block_name in by_block:
            analyze_block(block_name, by_block[block_name])
            analyze_reading(block_name, by_block[block_name])
    for block_name in sorted(by_block.keys()):
        if block_name not in ("eink", "dark"):
            analyze_block(block_name, by_block[block_name])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
