# Cau

**Phông chữ đọc sách dài cho máy đọc e-ink và điện thoại, đầy đủ tiếng Việt.**
*A long-form reading typeface for e-ink readers and phones, with full Vietnamese.*

> Trạng thái: **beta 0.5.2** — đang phát triển.

![Dấu tiếng Việt](proof/marks_closeup.png)

## Tiếng Việt

Cau dựa trên [Literata](https://github.com/googlefonts/literata) 3.103, chỉnh cho việc đọc lâu trên màn hình e-ink 300 ppi và điện thoại: nét chắc hơn, dòng gọn hơn, dấu tiếng Việt đặt kiểu Việt (dấu sắc/huyền/hỏi nằm bên phải dấu mũ), ư/ơ không còn dính vào chữ bên cạnh.

Phạm vi ký tự: **chữ Latin (tiếng Anh, Tây Âu/Trung Âu) và tiếng Việt**. Từ bản 0.5.2, bộ ký tự Hy Lạp và Kirin đã được gỡ bỏ để giảm dung lượng file (cần đọc tiếng Hy Lạp/Kirin có thể dùng [Literata](https://github.com/googlefonts/literata)).

Ba họ chữ, mỗi họ 4 kiểu (Regular, Italic, Bold, Bold Italic):

| Họ | Dùng khi |
|---|---|
| **Cau** | Đọc thông thường |
| **Cau Comfort** | Mắt bắt đầu lão hoá (45+), đọc cỡ nhỏ hoặc ánh sáng yếu: chữ thường cao hơn, thưa hơn, dấu to hơn |
| **Cau Dark** | Đọc chữ sáng trên nền tối (điện thoại OLED, chế độ tối): nét mảnh hơn một chút để chữ không bị loè, độ rộng chữ y hệt Cau |

### Cài đặt
Tải các file trong `fonts/ttf/Cau/`, `fonts/ttf/CauComfort/` hoặc `fonts/ttf/CauDark/`.

- **Kindle:** cắm USB, chép file vào thư mục `fonts` ở gốc máy, rút ra, chọn trong **Aa → Font**. Chỉ áp dụng cho sách KFX/AZW3.
- **Kobo:** chép vào thư mục `fonts` ở gốc máy.
- **Boox (NeoReader):** chép vào thư mục `fonts` ở gốc bộ nhớ, chọn trong cài đặt font.
- **KOReader:** chép vào thư mục `fonts` của KOReader (hoặc thư mục font hệ thống của máy).
- **Android (Moon+ Reader, ReadEra):** chép file vào máy, chọn font từ thư mục đó trong cài đặt của app.
- **Máy tính:** mở file .ttf và chọn *Install*.

Bản variable (`fonts/variable/`) dùng cho KOReader, ứng dụng Android và nhúng vào EPUB. Ngoài trục `opsz` và `wght`, bản variable có trục **GRAD** (−50 … +100): đổi độ đậm nét mà **không đổi độ rộng chữ**, nên trang không bị dàn lại.
- GRAD **−40**: chữ sáng trên nền tối (giống Cau Dark).
- GRAD **+50 … +100**: e-ink thấy chữ nhạt, hoặc đèn mờ.

### Cài đặt đọc khuyên dùng (mắt 45+, đọc buổi tối)

| Máy | Font | Cỡ chữ | Lề | Giãn dòng | Ánh sáng |
|---|---|---|---|---|---|
| **Kindle 11th** (6", 300 ppi) | Cau hoặc Cau Comfort | 5–6, Boldness 0–1 | Vừa | Vừa | Không có đèn vàng: đèn máy thấp (4–7/24), thêm đèn bàn ấm chiếu gián tiếp |
| **Boox Nova Air** (7,8", 300 ppi) | Cau Comfort; hoặc bản variable trong KOReader | 10,5–11,5 pt | Rộng, 12–16 mm mỗi bên (50–58 ký tự/dòng) | 1,35–1,45 | Đèn lạnh 0–10%, đèn ấm vừa đủ đọc |
| **Galaxy S23/S24 Ultra** (chế độ tối) | Cau Dark (hoặc Cau Comfort) | ~19–22 trong Moon+/ReadEra | 6–8 mm, căn trái | 1,40–1,50 | Tránh chữ trắng trên nền đen tuyền: chữ xám ấm (#D4CEC4–#E0DCD2) trên nền than (#121212–#1E1E1E); bật Eye Comfort Shield |

Chi tiết và cơ sở: [docs/r11_actions.md](docs/r11_actions.md).

## English

*Cau* (cây cau, the areca palm) is tall, slender and upright, a familiar sight in Vietnamese villages.

Cau is based on Literata 3.103 and tuned for long reading on 300 ppi e-ink and phone screens: sturdier strokes, tighter line spacing, Vietnamese-style tone marks beside the circumflex, and horn letters (ư ơ) that no longer collide with their neighbours. **Cau Comfort** adds a taller x-height, looser spacing and larger marks for readers with early presbyopia. **Cau Dark** is a slightly lighter grade for light text on dark OLED screens, with exactly the same widths as Cau. The variable fonts add a **GRAD** axis (−50 … +100) that changes stroke weight without reflowing text.

Character coverage: **Latin (English, Western/Central European) and Vietnamese**. Greek and Cyrillic were removed in 0.5.2 to make the files smaller; readers who need them can use [Literata](https://github.com/googlefonts/literata).

Install: copy the TTFs from `fonts/ttf/` into the `fonts` folder of your Kindle, Kobo or Boox, or pick them in KOReader / Moon+ Reader / ReadEra.

## Changes from Literata

- Vietnamese tone marks set beside the circumflex; flatter marks in stacked letters; NFD support.
- Horn letters and confusable pairs (rn, cl, vv) spaced apart.
- Static e-reader builds with correct 4-style naming, e-reader vertical metrics, legacy `kern` table.
- Cau Comfort: own derived source with taller x-height and larger marks.
- Italic slant 8.5° (Literata ~2°).
- GRAD axis in the variable fonts; Cau Dark statics at GRAD −40.
- Latin + Vietnamese subsetting and leaner reading-calibrated GRAD masters (smaller static and variable files).

See [FONTLOG.txt](FONTLOG.txt) for details, and [docs/](docs/) for the research and plan.

![300 ppi e-ink simulation](proof/compare_300ppi.png)

![GRAD: weight changes, line length stays the same](proof/grad_ramp.png)

## Build

```
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # macOS/Linux: .venv/bin/pip
python build.py
```

Output goes to `build/`.

## License

SIL Open Font License 1.1 — see [OFL.txt](OFL.txt).
Based on Literata by TypeTogether (© 2017 The Literata Project Authors). © 2026 The Cau Project Authors.
