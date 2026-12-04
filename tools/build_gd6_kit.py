#!/usr/bin/env python3
"""
Build the Cau GĐ6 blind reading test kit:
  1. Blinded 4-style static TTFs in book/gd6/kit/fonts/{eink,dark}/:
       - E-ink block: Test A, Test B, Test C (Cau, Cau Comfort, Literata original @ opsz 12 wght 400/700)
       - Dark block:  Test D, Test E (Cau, Cau Dark)
     Literata original goes through the exact same ereader_fix.py pipeline as Cau
     (RIBBI naming, legacy Format 0 kern <= 10,920 pairs, cpsp removed, hhea/sTypo 980/-280,
     USE_TYPO_METRICS, usWin = family extremes + 15, PANOSE, gasp).
     All 20 files are anonymized (name IDs 1, 2, 4, 6, 16, 17 set to Test X; version/uniqueID
     neutralized; designer/manufacturer/trademark/URLs stripped; only OFL copyright & license kept).
     Random letter assignment uses a fixed seed recorded ONLY in book/gd6/KEY_sealed.txt.
  2. Valid EPUB 3 (Kindle Send-to-Kindle compatible) test book: book/gd6/kit/cau_gd6_test.epub
     with NO embedded fonts and NO font-family CSS overrides:
       - Section 1: smallest comfortable size (150% down to 62%, labelled only by code letters)
       - Section 2: tone-mark discrimination (Versions A and B, 8 lines x 12 real VN syllables
         at 80% and 70%), with exact answer key written ONLY to book/gd6/kit/dap_an.md.

Usage:
  book/.venv/Scripts/python.exe book/cau/tools/build_gd6_kit.py
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import random
import re
import secrets
import shutil
import sys
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from fontTools.ttLib import TTFont
from lxml import etree

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import ereader_fix  # noqa: E402


# Neutral uniform timestamps & version for blinded test fonts
BLIND_VERSION_STR = "1.000"
BLIND_CREATED = 3636622597
BLIND_MODIFIED = 3879220000

STYLES_4: Tuple[Tuple[str, str], ...] = (
    ("Regular", "Regular"),
    ("Italic", "Italic"),
    ("Bold", "Bold"),
    ("Bold Italic", "BoldItalic"),
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def anonymize_ttf(
    src_path: Path,
    dst_path: Path,
    letter: str,
    subfamily: str,
    ps_suffix: str,
    copyright_override: Optional[str] = None,
) -> None:
    """
    Create an anonymized copy of a static TTF with neutral family name 'Test {letter}'.
    Sets name IDs 1, 2, 4, 6, 16, 17; neutralizes IDs 3, 5 and head/OS2 vendor metadata;
    strips designer/manufacturer/trademark/URLs; preserves OFL copyright (ID 0),
    OFL license (IDs 13, 14), and referenced OpenType FeatureParams names (>= 256).
    """
    tt = TTFont(str(src_path))
    name_tbl = tt["name"]

    if copyright_override is not None:
        copyright_str = copyright_override
    else:
        rec0 = name_tbl.getName(0, 3, 1, 0x409)
        copyright_str = rec0.toUnicode().strip() if rec0 else ereader_fix.LITERATA_COPYRIGHT_FALLBACK

    kept_high = ereader_fix.collect_kept_ot_name_records(tt)

    fam_name = f"Test {letter}"
    ps_prefix = f"Test{letter}"
    ps_name = f"{ps_prefix}-{ps_suffix}"
    full_name = f"{fam_name} {subfamily}"
    unique_id = f"{BLIND_VERSION_STR};NONE;{ps_name}"
    version_name = f"Version {BLIND_VERSION_STR}"

    name_tbl.names = []
    records: List[Tuple[int, str]] = [
        (0, copyright_str),
        (1, fam_name),
        (2, subfamily),
        (3, unique_id),
        (4, full_name),
        (5, version_name),
        (6, ps_name),
        (13, ereader_fix.OFL_LICENSE_TEXT),
        (14, ereader_fix.OFL_LICENSE_URL),
        (16, fam_name),
        (17, subfamily),
    ]
    for nid, txt in sorted(kept_high.items()):
        records.append((nid, txt))

    for nid, txt in records:
        name_tbl.setName(txt, nid, 3, 1, 0x409)

    tt["head"].fontRevision = float(BLIND_VERSION_STR)
    tt["head"].created = BLIND_CREATED
    tt["head"].modified = BLIND_MODIFIED
    tt["OS/2"].achVendID = "NONE"
    if "DSIG" in tt:
        del tt["DSIG"]

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tt.save(str(dst_path))

    # Leak sanity verification on saved font
    chk = TTFont(str(dst_path))
    leak_tokens = ("cau", "literata", "typetogether", "burian", "scaglione", "0.500", "3.103", "gftools")
    for rec in chk["name"].names:
        if rec.nameID in (0, 13, 14):
            continue
        low = rec.toUnicode().lower()
        for tok in leak_tokens:
            if tok in low:
                raise RuntimeError(f"Blinding leak in {dst_path.name} nameID {rec.nameID}: {rec.toUnicode()!r}")
    present = {r.nameID for r in chk["name"].names}
    for req_id in (0, 1, 2, 4, 6, 13, 14, 16, 17):
        if req_id not in present:
            raise RuntimeError(f"Missing required nameID {req_id} in {dst_path.name}")
    for forbidden_id in (7, 8, 9, 10, 11, 12, 21, 22, 25):
        if forbidden_id in present:
            raise RuntimeError(f"Forbidden nameID {forbidden_id} still present in {dst_path.name}")


def build_literata_static_temp(ref_dir: Path, tmp_dir: Path) -> Tuple[Path, str]:
    """
    Build static 4-style Literata original (opsz 12, wght 400/700) using ereader_fix.build_family
    with the exact same e-reader fixes and vertical-metric policy as Cau (ascent=980, descent=-280).
    Returns (folder_with_4_ttfs, original_literata_copyright).
    """
    lit_roman = ref_dir / "Literata-VF.ttf"
    lit_italic = ref_dir / "Literata-Italic-VF.ttf"

    orig_tt = TTFont(str(lit_roman))
    rec0 = orig_tt["name"].getName(0, 3, 1, 0x409)
    orig_copy = rec0.toUnicode().strip() if rec0 else ereader_fix.LITERATA_COPYRIGHT_FALLBACK

    lit_family = ereader_fix.FamilySpec(
        family_name="LiterataRef",
        ps_prefix="LiterataRef",
        ascent=980,
        descent=-280,
        styles=(
            ereader_fix.StyleSpec("Regular", "Regular", False, False, 12.0, 400.0, 400, 0.0),
            ereader_fix.StyleSpec("Italic", "Italic", True, False, 12.0, 400.0, 400, 0.0),
            ereader_fix.StyleSpec("Bold", "Bold", False, True, 12.0, 700.0, 700, 0.0),
            ereader_fix.StyleSpec("Bold Italic", "BoldItalic", True, True, 12.0, 700.0, 700, 0.0),
        ),
    )
    ereader_fix.build_family(lit_family, lit_roman, lit_italic, tmp_dir, version_str=BLIND_VERSION_STR)
    return tmp_dir / "LiterataRef", orig_copy


def build_blind_fonts(book_dir: Path, seed: int) -> Path:
    """Build all 20 blinded fonts and write book/gd6/KEY_sealed.txt without printing the mapping."""
    v05_dir = book_dir / "out" / "v0.5"
    ref_dir = book_dir / "ref" / "literata"
    gd6_dir = book_dir / "gd6"
    kit_fonts_dir = gd6_dir / "kit" / "fonts"

    if kit_fonts_dir.exists():
        shutil.rmtree(kit_fonts_dir)

    rng = random.Random(seed)

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp_dir = Path(tmp_str)
        lit_static_dir, lit_orig_copy = build_literata_static_temp(ref_dir, tmp_dir)

        eink_sources = [
            ("Cau", v05_dir / "Cau", "Cau", None),
            ("Cau Comfort", v05_dir / "CauComfort", "CauComfort", None),
            ("Literata original (opsz 12, wght 400/700)", lit_static_dir, "LiterataRef", lit_orig_copy),
        ]
        dark_sources = [
            ("Cau", v05_dir / "Cau", "Cau", None),
            ("Cau Dark", v05_dir / "CauDark", "CauDark", None),
        ]

        rng.shuffle(eink_sources)
        rng.shuffle(dark_sources)

        assignments: List[Tuple[str, str, str, Path, str, Optional[str]]] = []
        for letter, (label, sdir, sprefix, copy_ov) in zip(("A", "B", "C"), eink_sources):
            assignments.append(("eink", letter, label, sdir, sprefix, copy_ov))
        for letter, (label, sdir, sprefix, copy_ov) in zip(("D", "E"), dark_sources):
            assignments.append(("dark", letter, label, sdir, sprefix, copy_ov))

        hash_rows: List[Tuple[str, str, str, str, int]] = []
        for block, letter, label, sdir, sprefix, copy_ov in assignments:
            out_block_dir = kit_fonts_dir / block
            for subfam, ps_suf in STYLES_4:
                src_ttf = sdir / f"{sprefix}-{ps_suf}.ttf"
                if not src_ttf.exists():
                    raise FileNotFoundError(f"Missing source font: {src_ttf}")
                dst_ttf = out_block_dir / f"Test{letter}-{ps_suf}.ttf"
                anonymize_ttf(src_ttf, dst_ttf, letter, subfam, ps_suf, copyright_override=copy_ov)
                digest = sha256_file(dst_ttf)
                rel = dst_ttf.relative_to(gd6_dir).as_posix()
                hash_rows.append((block, f"Test {letter}", rel, digest, dst_ttf.stat().st_size))

    key_lines: List[str] = [
        "# =============================================================================",
        "# CAU GD6 — SEALED BLIND TEST KEY",
        "# DO NOT OPEN THIS FILE UNTIL ALL EVENING READING SESSIONS ARE FINISHED!",
        "# =============================================================================",
        "",
        f"SEED={seed}",
        f"GENERATED_UTC={datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "",
        "[MAPPING]",
        "# block,test_font,true_font",
    ]
    for block, letter, label, _sdir, _sprefix, _copy_ov in assignments:
        key_lines.append(f"{block},Test {letter},{label}")

    key_lines.extend(
        [
            "",
            "[SHA256]",
            "# sha256  size_bytes  relative_path",
        ]
    )
    for _block, _tf, rel, digest, sz in hash_rows:
        key_lines.append(f"{digest}  {sz:7d}  {rel}")
    key_lines.append("")

    key_path = gd6_dir / "KEY_sealed.txt"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text("\n".join(key_lines), encoding="utf-8")
    print(f"Built 20 blinded TTF files in {kit_fonts_dir} and wrote sealed key to {key_path}")
    return key_path


# ---------------------------------------------------------------------------
# Part C.4: Test EPUB 3 (Kindle Send-to-Kindle compatible) + dap_an.md
# ---------------------------------------------------------------------------

SIZE_PARAGRAPH_VI = (
    "Buổi tối cuối thu trời trở gió nhẹ, ngọn đèn bàn ánh vàng dịu soi rõ từng trang sách cũ "
    "trên mặt bàn gỗ. Người đọc khẽ lật sang chương mới, cảm nhận nhịp chữ đều đặn giữa khoảng "
    "lặng yên bình của căn phòng nhỏ trước giờ nghỉ ngơi."
)

SIZE_STEPS: Tuple[Tuple[str, int], ...] = (
    ("M", 150),
    ("N", 130),
    ("P", 115),
    ("Q", 100),
    ("R", 90),
    ("S", 80),
    ("T", 70),
    ("U", 62),
)

# 100% verified real modern Vietnamese syllables from the 4 required minimal sets
POOL_MA: Tuple[str, ...] = ("ma", "má", "mà", "mả", "mã", "mạ")
POOL_TAN: Tuple[str, ...] = ("tân", "tấn", "tần", "tẩn", "tẫn", "tận")
POOL_HOI_NGA_PAIRS: Tuple[Tuple[str, str], ...] = (
    ("nghỉ", "nghĩ"),
    ("sửa", "sữa"),
    ("mở", "mỡ"),
    ("cổ", "cỗ"),
    ("củ", "cũ"),
    ("bảo", "bão"),
    ("cải", "cãi"),
    ("dở", "dỡ"),
    ("giả", "giã"),
    ("lẻ", "lẽ"),
    ("mổ", "mỗ"),
    ("ngả", "ngã"),
    ("nở", "nỡ"),
    ("phủ", "phũ"),
    ("rẻ", "rẽ"),
    ("sẻ", "sẽ"),
    ("trả", "trã"),
    ("vẻ", "vẽ"),
    ("xả", "xã"),
    ("bể", "bễ"),
    ("đẻ", "đẽ"),
    ("kẻ", "kẽ"),
    ("lổ", "lỗ"),
    ("nổi", "nỗi"),
    ("rổ", "rỗ"),
    ("sổ", "sỗ"),
    ("tỉnh", "tĩnh"),
    ("trẻ", "trễ"),
    ("vải", "vãi"),
    ("bỏ", "bõ"),
    ("đổ", "đỗ"),
    ("lở", "lỡ"),
    ("ngủ", "ngũ"),
    ("vở", "vỡ"),
    ("rửa", "rữa"),
)
POOL_UO_OTHER: Tuple[str, ...] = (
    "người", "được", "nước", "thương", "trước", "phương", "cười", "mười",
    "tươi", "rượu", "chương", "vườn", "trường", "sương", "gương", "lương",
    "hương", "nhường", "đường", "phường", "xương", "mượn", "vượt", "lượt",
    "bước", "ước", "tước", "lưới", "dưới", "cưới", "tưới", "thường", "lười",
    "tượng", "lượng", "phượng", "thượng", "ngược",
)
POOL_UO_HOI: Tuple[str, ...] = ("hưởng", "tưởng", "thưởng", "bưởi", "chưởng", "xưởng")
POOL_UO_NGA: Tuple[str, ...] = ("dưỡng", "cưỡng", "ngưỡng", "lưỡi", "ưỡn", "lưỡng")


def tone_of_syllable(word: str) -> str:
    """Return tone name via Unicode NFD combining mark inspection."""
    nfd = unicodedata.normalize("NFD", word)
    if "\u0303" in nfd:
        return "nga"
    if "\u0309" in nfd:
        return "hoi"
    if "\u0301" in nfd:
        return "sac"
    if "\u0300" in nfd:
        return "huyen"
    if "\u0323" in nfd:
        return "nang"
    return "ngang"


def generate_tone_lines(rng: random.Random, n_lines: int = 8) -> List[List[str]]:
    """
    Generate `n_lines` lines of 12 real Vietnamese syllables combining:
      - ma set (má mà mả mã mạ ma)
      - tân set (tấn tần tẩn tẫn tận tân)
      - hỏi/ngã minimal pairs (nghỉ/nghĩ, sửa/sữa, mở/mỡ, ...)
      - ươ words (người, được, nước, hưởng, dưỡng, lưỡi, ...)
    Each line has varied ngã (2–5) and hỏi (2–5) counts so answers are unpredictable.
    """
    hoi_list = [h for h, _ in POOL_HOI_NGA_PAIRS]
    nga_list = [n for _, n in POOL_HOI_NGA_PAIRS]
    ma_non_hn = [w for w in POOL_MA if tone_of_syllable(w) not in ("hoi", "nga")]
    tan_non_hn = [w for w in POOL_TAN if tone_of_syllable(w) not in ("hoi", "nga")]

    lines: List[List[str]] = []
    for _ in range(n_lines):
        n_nga = rng.randint(2, 5)
        n_hoi = rng.randint(2, 5)
        while n_nga + n_hoi > 9:
            n_nga = rng.randint(2, 5)
            n_hoi = rng.randint(2, 5)
        n_other = 12 - n_nga - n_hoi

        chosen: List[str] = []
        # Include at least 1 word from ma set, 1 from tân set, and 2–3 ươ words per line
        uo_hoi_k = 1 if (n_hoi >= 2 and rng.random() < 0.65) else 0
        uo_nga_k = 1 if (n_nga >= 2 and rng.random() < 0.65) else 0
        ma_hn_k = 1 if rng.random() < 0.55 else 0
        tan_hn_k = 1 if rng.random() < 0.55 else 0

        # Pick ngã words
        nga_pool_local: List[str] = []
        if uo_nga_k:
            nga_pool_local.append(rng.choice(POOL_UO_NGA))
        if ma_hn_k and len(nga_pool_local) < n_nga and rng.random() < 0.5:
            nga_pool_local.append("mã")
        if tan_hn_k and len(nga_pool_local) < n_nga and rng.random() < 0.5:
            nga_pool_local.append("tẫn")
        rem_nga = n_nga - len(nga_pool_local)
        if rem_nga > 0:
            nga_pool_local.extend(rng.sample(nga_list, rem_nga))
        chosen.extend(nga_pool_local)

        # Pick hỏi words
        hoi_pool_local: List[str] = []
        if uo_hoi_k:
            hoi_pool_local.append(rng.choice(POOL_UO_HOI))
        if ma_hn_k and len(hoi_pool_local) < n_hoi and "mã" not in nga_pool_local:
            hoi_pool_local.append("mả")
        if tan_hn_k and len(hoi_pool_local) < n_hoi and "tẫn" not in nga_pool_local:
            hoi_pool_local.append("tẩn")
        rem_hoi = n_hoi - len(hoi_pool_local)
        if rem_hoi > 0:
            hoi_pool_local.extend(rng.sample(hoi_list, rem_hoi))
        chosen.extend(hoi_pool_local)

        # Pick other-tone words (mix of ươ, ma set, tân set)
        other_local: List[str] = []
        if n_other >= 1:
            other_local.append(rng.choice(ma_non_hn))
        if n_other >= 2:
            other_local.append(rng.choice(tan_non_hn))
        rem_other = n_other - len(other_local)
        if rem_other > 0:
            uo_k = min(rem_other, rng.randint(1, max(1, rem_other)))
            other_local.extend(rng.sample(POOL_UO_OTHER, uo_k))
            for _ in range(rem_other - uo_k):
                other_local.append(rng.choice(ma_non_hn + tan_non_hn))
        chosen.extend(other_local)

        assert len(chosen) == 12
        rng.shuffle(chosen)
        lines.append(chosen)
    return lines


def xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def make_xhtml(title: str, body_html: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="vi" lang="vi">\n'
        "<head>\n"
        '  <meta charset="utf-8" />\n'
        f"  <title>{xml_escape(title)}</title>\n"
        '  <link rel="stylesheet" type="text/css" href="style.css" />\n'
        "</head>\n"
        "<body>\n"
        f"{body_html}\n"
        "</body>\n"
        "</html>\n"
    )


def validate_epub(epub_path: Path) -> None:
    """Validate EPUB 3 structure, XML well-formedness, manifest/spine integrity, and no embedded fonts."""
    with zipfile.ZipFile(epub_path, "r") as zf:
        infos = zf.infolist()
        if not infos or infos[0].filename != "mimetype":
            raise RuntimeError("EPUB error: mimetype must be the first archive entry")
        if infos[0].compress_type != zipfile.ZIP_STORED:
            raise RuntimeError("EPUB error: mimetype must be stored uncompressed")
        if infos[0].extra:
            raise RuntimeError("EPUB error: mimetype must have no extra field")
        if zf.read("mimetype") != b"application/epub+zip":
            raise RuntimeError("EPUB error: invalid mimetype content")

        names = set(zf.namelist())
        if "META-INF/container.xml" not in names:
            raise RuntimeError("EPUB error: missing META-INF/container.xml")

        # Check no embedded fonts
        for n in names:
            if n.lower().endswith((".ttf", ".otf", ".woff", ".woff2")):
                raise RuntimeError(f"EPUB error: embedded font found ({n})")

        # Parse container.xml
        cont = etree.fromstring(zf.read("META-INF/container.xml"))
        ns_c = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
        rf = cont.xpath("//c:rootfile/@full-path", namespaces=ns_c)
        if not rf:
            raise RuntimeError("EPUB error: no rootfile in container.xml")
        opf_path = rf[0]
        opf_dir = str(Path(opf_path).parent).replace("\\", "/")
        if opf_dir == ".":
            opf_dir = ""

        # Parse OPF
        opf = etree.fromstring(zf.read(opf_path))
        ns_opf = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
        if opf.get("version") != "3.0":
            raise RuntimeError(f"EPUB error: OPF version is {opf.get('version')}, expected 3.0")

        manifest_items: Dict[str, Tuple[str, str]] = {}
        nav_href = None
        for item in opf.xpath("//opf:manifest/opf:item", namespaces=ns_opf):
            iid = item.get("id")
            href = item.get("href")
            props = item.get("properties") or ""
            full_href = f"{opf_dir}/{href}" if opf_dir else href
            if full_href not in names:
                raise RuntimeError(f"EPUB error: manifest item missing from archive: {full_href}")
            manifest_items[iid] = (full_href, item.get("media-type") or "")
            if "nav" in props.split():
                nav_href = full_href

        if not nav_href:
            raise RuntimeError("EPUB error: no item with properties='nav' in OPF manifest")

        spine_refs = opf.xpath("//opf:spine/opf:itemref/@idref", namespaces=ns_opf)
        if not spine_refs:
            raise RuntimeError("EPUB error: empty spine")
        for ref in spine_refs:
            if ref not in manifest_items:
                raise RuntimeError(f"EPUB error: spine idref {ref!r} missing from manifest")

        # Validate XML well-formedness of all XHTML/NCX files and check CSS for font-family
        for _iid, (full_href, mtype) in manifest_items.items():
            raw = zf.read(full_href)
            if mtype in ("application/xhtml+xml", "application/x-dtbncx+xml"):
                doc = etree.fromstring(raw)
                txt = raw.decode("utf-8")
                if "font-family" in txt.lower():
                    raise RuntimeError(f"EPUB error: font-family found in {full_href}")
                if full_href == nav_href:
                    ns_x = {"x": "http://www.w3.org/1999/xhtml", "epub": "http://www.idpf.org/2007/ops"}
                    navs = doc.xpath("//x:nav[@epub:type='toc']", namespaces=ns_x)
                    if not navs:
                        raise RuntimeError("EPUB error: nav.xhtml missing <nav epub:type='toc'>")
            elif mtype == "text/css":
                css_txt = raw.decode("utf-8")
                if "font-family" in css_txt.lower():
                    raise RuntimeError(f"EPUB error: font-family found in {full_href}")
                if "@font-face" in css_txt.lower():
                    raise RuntimeError(f"EPUB error: @font-face found in {full_href}")

        # Verify no answer key leaked into EPUB
        for _iid, (full_href, _mtype) in manifest_items.items():
            if full_href.endswith(".xhtml"):
                txt = zf.read(full_href).decode("utf-8")
                for pct in ("150%", "130%", "115%", "100%", "90%", "62%"):
                    if pct in txt:
                        raise RuntimeError(f"EPUB error: size percentage {pct} leaked into visible text {full_href}")


def build_test_epub(book_dir: Path, epub_seed: int = 20260601) -> Tuple[Path, Path]:
    """Build book/gd6/kit/cau_gd6_test.epub and book/gd6/kit/dap_an.md."""
    kit_dir = book_dir / "gd6" / "kit"
    kit_dir.mkdir(parents=True, exist_ok=True)
    epub_path = kit_dir / "cau_gd6_test.epub"
    key_md_path = kit_dir / "dap_an.md"

    rng = random.Random(epub_seed)
    VERS = "ABCDE"  # one fresh version per blind font's first test evening
    tone_sets = {v: (generate_tone_lines(rng, 8), generate_tone_lines(rng, 8)) for v in VERS}

    css_lines = [
        "/* Cau GD6 test EPUB — reader chosen typeface applies everywhere */",
        "body { line-height: 1.45; margin: 0.6em; }",
        "h1 { font-size: 130%; line-height: 1.25; margin: 0.6em 0 0.4em 0; }",
        "h2 { font-size: 112%; line-height: 1.25; margin: 1.0em 0 0.4em 0; }",
        "p { margin: 0.4em 0; }",
        ".note { font-size: 92%; margin: 0.5em 0 0.9em 0; }",
        ".lbl { font-size: 90%; font-weight: bold; margin: 1.1em 0 0.2em 0; }",
        ".sample { margin: 0 0 0.8em 0; line-height: 1.42; }",
        ".page-break { page-break-before: always; break-before: page; }",
        ".tone-80 { font-size: 80%; line-height: 1.65; }",
        ".tone-70 { font-size: 70%; line-height: 1.70; }",
        ".tone-line { margin: 0.5em 0; }",
        ".ln { font-weight: bold; }",
        ".reading { font-size: 100%; line-height: 1.45; text-align: left; margin: 0.8em 0; }",
        ".end { font-size: 90%; margin: 1em 0; }",
        ".q { margin: 1em 0 0.3em 0; }",
        ".opt { margin: 0.2em 0 0.2em 1.2em; }",
    ]
    for code, pct in SIZE_STEPS:
        css_lines.append(f".sz-{code.lower()} {{ font-size: {pct}%; }}")
    style_css = "\n".join(css_lines) + "\n"

    # Intro page
    intro_body = "\n".join(
        [
            "<h1>Bài kiểm tra đọc — Cau GĐ6</h1>",
            "<p>Tài liệu này <strong>không nhúng font</strong>. Khi mở trên Kindle, Boox hoặc điện thoại, "
            "hãy chọn đúng font ẩn (<code>Test A</code> … <code>Test E</code>) theo lịch đọc, giữ nguyên cỡ chữ "
            "và ánh sáng cố định của đợt thử nghiệm.</p>",
            "<h2>Cấu trúc bài kiểm tra</h2>",
            "<ol>",
            "  <li><strong>Phần 1 — Cỡ chữ nhỏ nhất còn đọc trôi chảy:</strong> cùng một đoạn văn lặp lại ở 8 mức "
            "cỡ chữ mang mã <em>Mẫu M</em> đến <em>Mẫu U</em>. Đọc ở khoảng cách quen thuộc (40–45 cm) và ghi lại "
            "<strong>mã mẫu nhỏ nhất</strong> mà mắt vẫn đọc trôi, không phải nheo mắt hay khựng dấu.</li>",
            "  <li><strong>Phần 2 — Phân biệt thanh điệu tiếng Việt:</strong> gồm 5 đề <strong>A–E</strong> "
            "(mỗi buổi làm đúng đề ghi trong lịch, để không bị nhớ đáp án). "
            "Mỗi đề có 8 dòng ở mức 80% và 8 dòng ở mức 70%. Nhiệm vụ cho từng dòng: đếm "
            "<strong>số từ mang dấu ngã (~)</strong> và <strong>số từ mang dấu hỏi (?)</strong>, ghi ra giấy rồi "
            "đối chiếu với file <code>dap_an.md</code> sau khi làm xong.</li>",
            "  <li><strong>Phần 3 — Đọc tính giờ:</strong> 10 bài đọc ngắn <em>R01–R10</em>, mỗi buổi tối một bài "
            "(bài số = số buổi). Bấm giờ, đọc một lần để hiểu, dừng giờ, rồi trả lời 2 câu hỏi ở trang sau mà "
            "không lật lại. Ghi số giây và số câu đúng vào phiếu.</li>",
            "</ol>",
        ]
    )

    # Section 1: smallest comfortable size
    sec1_parts = [
        "<h1>Phần 1: Cỡ chữ nhỏ nhất còn đọc trôi chảy</h1>",
        '<p class="note">Giữ khoảng cách đọc quen thuộc (40–45 cm) và cỡ chữ gốc cố định của máy. '
        "Đọc lần lượt từ Mẫu M xuống Mẫu U, ghi lại mã mẫu nhỏ nhất bạn vẫn đọc trôi chảy hoàn toàn.</p>",
    ]
    for code, _pct in SIZE_STEPS:
        sec1_parts.append(f'<p class="lbl">Mẫu {code}</p>')
        sec1_parts.append(f'<p class="sample sz-{code.lower()}">{xml_escape(SIZE_PARAGRAPH_VI)}</p>')
    sec1_body = "\n".join(sec1_parts)

    # Section 2 helper
    def build_sec2_body(ver_tag: str, lines_80: List[List[str]], lines_70: List[List[str]]) -> str:
        parts = [
            f"<h1>Phần 2 — Đề {ver_tag}: Phân biệt thanh điệu</h1>",
            '<p class="note">Với từng dòng dưới đây, hãy đọc ở tốc độ bình thường rồi ghi ra giấy: '
            "<strong>(1) số từ có dấu ngã (~)</strong> và <strong>(2) số từ có dấu hỏi (?)</strong>. "
            "Đáp án nằm riêng trong file <code>dap_an.md</code>.</p>",
            f"<h2>Đề {ver_tag} — Cỡ 80%</h2>",
            '<div class="tone-80">',
        ]
        for idx, words in enumerate(lines_80, start=1):
            parts.append(
                f'  <p class="tone-line"><span class="ln">{ver_tag}{idx:02d}.</span> '
                f'{xml_escape(" · ".join(words))}</p>'
            )
        parts.append("</div>")
        parts.append(f'<h2 class="page-break">Đề {ver_tag} — Cỡ 70%</h2>')
        parts.append(
            '<p class="note">Tiếp tục ghi (1) số từ có dấu ngã (~) và (2) số từ có dấu hỏi (?) cho từng dòng ở cỡ 70%.</p>'
        )
        parts.append('<div class="tone-70">')
        for idx, words in enumerate(lines_70, start=9):
            parts.append(
                f'  <p class="tone-line"><span class="ln">{ver_tag}{idx:02d}.</span> '
                f'{xml_escape(" · ".join(words))}</p>'
            )
        parts.append("</div>")
        return "\n".join(parts)

    sec2_bodies = {v: build_sec2_body(v, *tone_sets[v]) for v in VERS}

    # Section 3: timed reading (one passage per evening, questions on the next page)
    import json
    reading = json.loads((SCRIPT_DIR / "gd6_reading.json").read_text(encoding="utf-8"))["passages"]

    def build_sec3_body(p: dict) -> str:
        parts = [
            f"<h1>Phần 3 — Bài đọc {p['id']}</h1>",
            '<p class="note">Bấm giờ khi bắt đầu đọc dòng đầu tiên. Đọc <strong>một lần</strong> với tốc độ '
            "bình thường, đủ để hiểu. Dừng giờ khi đọc xong chữ cuối, ghi số giây. Sau đó lật sang trang câu hỏi "
            "và trả lời <strong>không lật lại</strong>.</p>",
            f'<p class="reading">{xml_escape(p["text"])}</p>',
            f'<p class="end">— Hết bài {p["id"]}. Dừng giờ. —</p>',
            f'<h2 class="page-break">Câu hỏi bài {p["id"]}</h2>',
        ]
        for qi, q in enumerate(p["q"], start=1):
            parts.append(f'<p class="q"><strong>{qi}.</strong> {xml_escape(q["q"])}</p>')
            for letter, opt in zip("ABC", q["opts"]):
                parts.append(f'<p class="opt">{letter}. {xml_escape(opt)}</p>')
        return chr(10).join(parts)

    # (id, href, nav title, xhtml title, body)
    extra_docs = [
        (f"sec2{v.lower()}", f"sec2{v.lower()}_tones.xhtml", f"Phần 2 — Đề {v}: Phân biệt thanh điệu", f"Phần 2 — Đề {v}", sec2_bodies[v])
        for v in VERS
    ] + [
        (f"sec3{p['id'].lower()}", f"sec3_{p['id'].lower()}.xhtml", f"Phần 3 — Bài đọc {p['id']}", f"Phần 3 — {p['id']}", build_sec3_body(p))
        for p in reading
    ]

    # Navigation document (EPUB 3)
    nav_body = "\n".join(
        [
            '<nav epub:type="toc" id="toc">',
            "  <h1>Mục lục</h1>",
            "  <ol>",
            '    <li><a href="intro.xhtml">Hướng dẫn làm bài</a></li>',
            '    <li><a href="sec1_size.xhtml">Phần 1: Cỡ chữ nhỏ nhất còn đọc trôi</a></li>',
            *[f'    <li><a href="{d[1]}">{d[2]}</a></li>' for d in extra_docs],
            "  </ol>",
            "</nav>",
        ]
    )

    book_uuid = "urn:uuid:c4a0d6e1-7b3f-4c2e-9a81-6d6000000001"
    modified_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    NL = "\n"
    ncx_sec2 = "".join(
        f'    <navPoint id="np{i+3}" playOrder="{i+3}">{NL}'
        f'      <navLabel><text>{d[2]}</text></navLabel>{NL}'
        f'      <content src="{d[1]}" />{NL}'
        f'    </navPoint>{NL}'
        for i, d in enumerate(extra_docs)
    )
    opf_items = NL.join(f'    <item id="{d[0]}" href="{d[1]}" media-type="application/xhtml+xml" />' for d in extra_docs)
    opf_spine = NL.join(f'    <itemref idref="{d[0]}" />' for d in extra_docs)
    toc_ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head>
    <meta name="dtb:uid" content="{book_uuid}" />
    <meta name="dtb:depth" content="1" />
    <meta name="dtb:totalPageCount" content="0" />
    <meta name="dtb:maxPageNumber" content="0" />
  </head>
  <docTitle><text>Bài kiểm tra đọc — Cau GĐ6</text></docTitle>
  <navMap>
    <navPoint id="np1" playOrder="1">
      <navLabel><text>Hướng dẫn làm bài</text></navLabel>
      <content src="intro.xhtml" />
    </navPoint>
    <navPoint id="np2" playOrder="2">
      <navLabel><text>Phần 1: Cỡ chữ nhỏ nhất còn đọc trôi</text></navLabel>
      <content src="sec1_size.xhtml" />
    </navPoint>
{ncx_sec2}  </navMap>
</ncx>
"""

    content_opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id" xml:lang="vi">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="pub-id">{book_uuid}</dc:identifier>
    <dc:title>Bài kiểm tra đọc — Cau GĐ6</dc:title>
    <dc:creator>Cau Project</dc:creator>
    <dc:language>vi</dc:language>
    <meta property="dcterms:modified">{modified_utc}</meta>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav" />
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml" />
    <item id="css" href="style.css" media-type="text/css" />
    <item id="intro" href="intro.xhtml" media-type="application/xhtml+xml" />
    <item id="sec1" href="sec1_size.xhtml" media-type="application/xhtml+xml" />
{opf_items}
  </manifest>
  <spine toc="ncx">
    <itemref idref="intro" />
    <itemref idref="sec1" />
{opf_spine}
  </spine>
</package>
"""

    container_xml = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml" />
  </rootfiles>
</container>
"""

    # Write EPUB ZIP (mimetype FIRST and UNCOMPRESSED)
    with zipfile.ZipFile(epub_path, "w") as zf:
        zi_mime = zipfile.ZipInfo("mimetype")
        zi_mime.compress_type = zipfile.ZIP_STORED
        zf.writestr(zi_mime, b"application/epub+zip")

        entries = [
            ("META-INF/container.xml", container_xml),
            ("OEBPS/content.opf", content_opf),
            ("OEBPS/toc.ncx", toc_ncx),
            ("OEBPS/style.css", style_css),
            ("OEBPS/nav.xhtml", make_xhtml("Mục lục", nav_body)),
            ("OEBPS/intro.xhtml", make_xhtml("Hướng dẫn làm bài", intro_body)),
            ("OEBPS/sec1_size.xhtml", make_xhtml("Phần 1: Cỡ chữ nhỏ nhất", sec1_body)),
        ] + [(f"OEBPS/{d[1]}", make_xhtml(d[3], d[4])) for d in extra_docs]
        for fname, content in entries:
            zf.writestr(fname, content.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)

    validate_epub(epub_path)

    # Write dap_an.md (NOT inside EPUB)
    ans: List[str] = [
        "# Đáp án bài kiểm tra đọc — Cau GĐ6 (`cau_gd6_test.epub`)",
        "",
        "> Chỉ mở file này **sau khi** đã làm xong lượt kiểm tra trên máy đọc sách.",
        "",
        "## Phần 1 — Bảng quy đổi mã cỡ chữ",
        "",
        "| Mã mẫu | CSS `font-size` |",
        "| :---: | :---: |",
    ]
    for code, pct in SIZE_STEPS:
        ans.append(f"| **Mẫu {code}** | `{pct}%` |")
    ans.append("")

    def append_tone_table(title: str, ver_tag: str, start_idx: int, rows: List[List[str]]) -> None:
        ans.append(f"### {title}")
        ans.append("")
        ans.append("| Dòng | Số dấu ngã (`~`) | Các từ dấu ngã | Số dấu hỏi (`?`) | Các từ dấu hỏi |")
        ans.append("| :---: | :---: | :--- | :---: | :--- |")
        tot_nga = 0
        tot_hoi = 0
        for offset, words in enumerate(rows):
            lid = f"{ver_tag}{start_idx + offset:02d}"
            ngas = [w for w in words if tone_of_syllable(w) == "nga"]
            hois = [w for w in words if tone_of_syllable(w) == "hoi"]
            tot_nga += len(ngas)
            tot_hoi += len(hois)
            ans.append(
                f"| **{lid}** | **{len(ngas)}** | {', '.join(ngas)} | **{len(hois)}** | {', '.join(hois)} |"
            )
        ans.append(f"| **Tổng** | **{tot_nga}** | — | **{tot_hoi}** | — |")
        ans.append("")

    ans.append("## Phần 2 — Đáp án phân biệt thanh điệu (ngã `~` và hỏi `?`)")
    ans.append("")
    for v in VERS:
        append_tone_table(f"Đề {v} — Cỡ 80% ({v}01–{v}08)", v, 1, tone_sets[v][0])
        append_tone_table(f"Đề {v} — Cỡ 70% ({v}09–{v}16)", v, 9, tone_sets[v][1])

    ans.append("## Phần 3 — Đáp án bài đọc tính giờ")
    ans.append("")
    ans.append("| Bài | Số tiếng (âm tiết) | Câu 1 | Câu 2 |")
    ans.append("| :---: | :---: | :---: | :---: |")
    for p in reading:
        ans.append(f"| **{p['id']}** | {len(p['text'].split())} | {p['q'][0]['a']} | {p['q'][1]['a']} |")
    ans.append("")
    ans.append("Tốc độ đọc = số tiếng ÷ số giây × 60 (tiếng/phút). `gd6_analyze.py` tự tính.")
    ans.append("")

    key_md_path.write_text("\n".join(ans), encoding="utf-8")
    print(f"Built & validated EPUB 3: {epub_path} ({epub_path.stat().st_size:,} B) + answer key: {key_md_path}")
    return epub_path, key_md_path


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    book_dir = SCRIPT_DIR.parent.parent  # book/cau/tools -> book
    parser = argparse.ArgumentParser(description="Build Cau GĐ6 blind reading fonts and test EPUB.")
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Random seed for blind font letter assignment (default: fresh random 32-bit seed, recorded ONLY in KEY_sealed.txt)",
    )
    parser.add_argument(
        "--epub-seed",
        type=int,
        default=20260601,
        help="Deterministic seed for Section 2 tone-test lines in cau_gd6_test.epub",
    )
    parser.add_argument(
        "--epub-only",
        action="store_true",
        help="Rebuild only the test EPUB and dap_an.md without regenerating blinded fonts / KEY_sealed.txt",
    )
    args = parser.parse_args(argv)

    if not args.epub_only:
        seed = args.seed if args.seed is not None else secrets.randbits(32)
        build_blind_fonts(book_dir, seed=seed)
    build_test_epub(book_dir, epub_seed=args.epub_seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
