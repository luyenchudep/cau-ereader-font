# Kế hoạch: font đọc sách dài (fork Literata, phong cách Bookerly, tối ưu cho mắt 45+)

Cơ sở: [research.md](research.md) (§1–10) và [gaps.md](gaps.md). Số liệu Literata then chốt đã được Claude đo lại bằng fontTools/HarfBuzz.
Phân vai: **Claude** viết đặc tả, duyệt và quyết định. **Gemini 4 Neon** viết script, build và in mẫu. Mỗi giai đoạn có một file `book/brief_*.md` riêng, Gemini trả lời tối đa 20 dòng.

## 1. Sản phẩm
Một nguồn UFO duy nhất, ba đầu ra:

| Bản | Dành cho | Thông số gốc | Định dạng |
|---|---|---|---|
| **Book** | Người đọc chung, Kindle/Kobo | opsz 9,5 · wght 430 (Bold 700) · dòng 1,26 em | 4 file TTF tĩnh: Regular / Italic / Bold / BoldItalic |
| **Comfort 45+** | Mắt bắt đầu lão hoá | opsz 8 · wght ~470 · x-height 520–530 · tương phản ≤1,5:1 · chữ rộng hơn 3–5% · dòng 1,31 em | 4 file TTF tĩnh |
| **Variable** | KOReader, Android, EPUB nhúng font | trục opsz + wght (+ GRAD ở giai đoạn 5) | 2 file VF (Roman + Italic) |

Tên họ font: **Cau**. Họ font tĩnh: `Cau` (bản Book) và `Cau Comfort`. Tên file: `Cau-Regular.ttf`, `CauComfort-Regular.ttf`… Giấy phép SIL OFL 1.1, giữ nguyên dòng bản quyền của Literata.

## 2. Các giai đoạn

### GĐ 0 – Môi trường và nguồn (S, ~½ ngày)
- Tạo venv Python 3.12 ở `book/.venv`, cài `fontmake glyphsLib ufoLib2 gftools fontbakery ttfautohint-py`.
- Clone `googlefonts/literata` tag `3.103` vào `book/src/literata`, chạy `glyphs2ufo` sang UFO + `.designspace` (`book/src/ufo`).
- Build lại bản gốc chưa sửa và so với `ref/Literata-VF.ttf` để chắc pipeline build đúng.

### GĐ 1 – Bản dùng thử nhanh từ Literata gốc (S, ~1 ngày) ← có font cài lên máy ngay
Script `book/tools/ereader_fix.py`, chạy trên file đã build:
- Tách bản tĩnh bằng `varLib.instancer` theo thông số Book và Comfort ở §1. Đặt tên đúng chuẩn 4 kiểu Kindle/Kobo (name ID 1/2/4/6/16/17, xoá 21/22).
- Metrics: `hhea`/`sTypo` = 980/−280 (Book) và 1010/−300 (Comfort), bật `USE_TYPO_METRICS`. `usWin` = yMax thật + 15 (tạm khoảng 1205 vì dấu chồng của Literata còn cao, sẽ hạ ở GĐ 2).
- Xuất bảng `kern` Format 0 (≤10.920 cặp, ưu tiên Latin và tiếng Việt), xoá `cpsp`, điền PANOSE, đặt `gasp`.
- Mục đích: bạn cài thử lên Kindle/Kobo/điện thoại để có cảm nhận đầu tiên, so với Bookerly.

### GĐ 2 – Dấu tiếng Việt (S–M, 2–3 ngày) — khoảng trống #1, #2
Sửa trực tiếp trên UFO, mọi master cùng lúc, chỉ dịch component nên không phá nội suy:
- â/ê/ô + sắc/huyền/hỏi (cả chữ hoa và thường) → đặt bên vai phải dấu mũ (kiểu Việt). ẫ/ễ/ỗ và ă + thanh giữ xếp chồng nhưng gọn hơn. Mục tiêu: chữ hoa yMax ≤ 1090 ở Bold. Sau đó hạ `usWin` về 1110–1130.
- Phóng to dấu cho dễ nhìn: ngã cao ≥145, nét hỏi ≥58 và lòng hỏi ≥95, nặng cách chân chữ ≥75. Bản Comfort to hơn thêm 8–12%, giá trị cuối cùng sẽ chốt sau khi test.
- Thêm `mkmk` và `locl VIT`.
- **Dùng lại từ `vn/`:** quy tắc đặt dấu của `place_stacked_marks`, cấu trúc `offsets.json` (đổi khoá sang tên master), danh sách 134 chữ và câu mẫu, bước kiểm tra dấu vượt `usWinAscent`.

### GĐ 3 – Khoảng cách và chữ dễ nhầm (S–M, 2 ngày) — khoảng trống #4, #6
- Bỏ kern âm làm dính chữ: ươ, ưc, ơc, cl, rn, vv. Thêm khoảng trống bên phải cho ư/ơ (+15–20). Khe hở tối thiểu: ≥40–50 sau ư/ơ, ≥75 cho rn/cl ở chữ đứng.
- Bản Comfort: kéo cao x-height lên 520–530 (biến đổi trục Y từng đoạn, giữ nguyên số điểm), nới lề chữ +6–8, khoảng trắng 245–265, mở rộng miệng chữ c/e.
- Làm rõ 1 / I / l. Có thể thêm `ss03` (bộ chữ thay thế "dễ nhìn").

### GĐ 4 – Chữ nghiêng kiểu Bookerly (M, 2–3 ngày) — khoảng trống #8
- Nghiêng thêm cả 8 master Italic từ 2,2° lên **7–8,5°**, cập nhật `italicAngle`, kiểm tra điểm cực và lề chữ, sửa các cặp cl/rn/ươ của chữ nghiêng.

### GĐ 5 – Trục GRAD làm đậm không xô chữ (M–L, tuỳ chọn) — khoảng trống #5, #7
- Thêm trục GRAD từ −50 đến +100 vào VF: làm đậm hoặc nhạt mà độ rộng chữ không đổi nên trang không bị dàn lại. Dùng cho chế độ tối trên OLED (giá trị âm) và đèn mờ (giá trị dương). Chỉ làm khi GĐ 1–4 đã ổn.

### GĐ 6 – Kiểm thử (song song từ GĐ 1, tổng ~1–2 tuần thời gian đọc)
- **Tự động** (`book/tools/check_book.py`, mở rộng từ `vn/check.py`): đủ 134 chữ, dấu không vượt `usWin`, có `kern` cũ và ≤10.920 cặp, không còn `cpsp`, PANOSE khác 0, tên 4 kiểu đúng chuẩn, shaping NFD đúng (uharfbuzz), khe hở các cặp dễ nhầm, `fontbakery check-universal`.
- **In mẫu** (`book/tools/proof_book.py`, viết lại từ `vn/proof.py`, **phải sửa lỗi tô ngược chiều đường viền TrueType**): đoạn văn tiếng Việt và tiếng Anh ở 9–12pt, giả lập 16 mức xám ở 167, 212 và 300 ppi. So bốn font cạnh nhau: Bookerly (chụp màn hình Kindle của bạn), Literata gốc, Book, Comfort.
- **Test đọc với bạn** (khoảng trống #10): (a) đọc giảm dần cỡ chữ 12→8pt ở khoảng cách 40 và 50 cm để tìm cỡ chữ tối thiểu còn đọc trôi; (b) bài trắc nghiệm phân biệt thanh điệu (má/mà/mả/mã/mạ, tấn/tần/tẩn/tẫn); (c) 4–6 buổi tối, mỗi buổi đọc 60–90 phút, luân phiên font mà không biết đang đọc font nào, rồi chấm điểm mỏi mắt.
- Các giá trị chỉ là giả thuyết (độ phóng dấu +8–12%, độ nghiêng 7° hay 8,5°, có nên hinting hay không) sẽ được chốt bằng kết quả test.

## 3. Tận dụng pipeline có sẵn
| File trong `vn/` | Cách dùng |
|---|---|
| `offsets.json` + `load_offsets/get_cfg` | Dùng nguyên, đổi khoá sang tên master |
| `VN_LETTERS`, bộ câu mẫu, bảng 134 chữ | Dùng nguyên |
| Bước kiểm tra BoundsPen vượt `usWin` | Dùng nguyên |
| `place_stacked_marks` | Dùng quy tắc, viết lại để dịch component trong UFO |
| `update_names`, xoá DSIG | Chỉnh lại cho chuẩn 4 kiểu và Kobo |
| `check.py` | Mở rộng thêm `.ttf` và các kiểm tra ở GĐ 6 |
| `proof.py` | Sửa lỗi chiều đường viền TrueType, thêm chế độ giả lập e-ink |
| Hàm vẽ dấu móc, dấu hỏi, Đ, ₫; code CFF | Không cần (Literata đã có đủ) |

## 4. Thứ tự và khối lượng
GĐ 0 → GĐ 1 (bạn cài thử) → GĐ 2 → GĐ 3 → GĐ 4 → test vòng 1 → chỉnh → GĐ 5 (tuỳ chọn) → test vòng 2 → phát hành 1.0.
Phần việc của máy: khoảng 2–3 tuần làm theo từng brief. Phần quyết định nằm ở các buổi test đọc của bạn.

## 4b. Thiết bị test (đã chốt)
| Máy | Màn hình | Đọc bằng | Hệ quả cho Cau |
|---|---|---|---|
| Kindle 11th gen (2022) | e-ink 6", 300 ppi | Kindle gốc, font cài vào thư mục `fonts` | Cần bộ 4 file TTF tĩnh. Có thanh "Boldness" (làm đậm giả lập) |
| Boox Nova Air | e-ink Carta 7,8", 300 ppi, Android | NeoReader, có thể KOReader/Moon+ | Dùng được cả font tĩnh lẫn Variable |
| Galaxy S23 Ultra / S24 Ultra | AMOLED 6,8", ~500 ppi (QHD+) | App Android (Moon+, ReadEra, KOReader) | Màn nét nên chữ mảnh vẫn rõ. Hay đọc ban đêm ở chế độ tối → trục GRAD âm có ích |

Vì không có máy 167 ppi: in mẫu ở **300 ppi (16 mức xám)** và **~500 ppi chế độ tối**. Hinting không còn là ưu tiên. Độ nghiêng chữ nghiêng 8,5° vẫn hiển thị sạch ở 300 ppi.

## 5. Bạn cần quyết định
1. **Tên họ font** (ví dụ: "Đọc", "Trang", "Lam Book"…). Không được chứa "Literata" hay "Bookerly".
2. **Bạn có những thiết bị nào để test?** Kindle/Kobo (đời nào, bao nhiêu ppi), điện thoại, app đọc sách đang dùng.
3. **Có làm trục GRAD (GĐ 5) trong bản 1.0 không**, hay để sang bản sau.
4. **Độ nghiêng chữ nghiêng:** 7° (dịu, hiển thị sạch ở 167 ppi) hay 8,5° (gần Bookerly hơn). Có thể để test rồi chọn.
