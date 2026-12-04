# Cau

**Phông chữ đọc sách dài cho máy đọc e-ink và điện thoại, đầy đủ tiếng Việt.**
*A long-form reading typeface for e-ink readers and phones, with full Vietnamese.*

> Trạng thái: **beta 0.3** — đang phát triển. Chữ nghiêng (độ nghiêng mới) sẽ có ở bản sau.

![Dấu tiếng Việt](proof/marks_closeup.png)

## Tiếng Việt

Cau dựa trên [Literata](https://github.com/googlefonts/literata) 3.103, chỉnh cho việc đọc lâu trên màn hình e-ink 300 ppi và điện thoại: nét chắc hơn, dòng gọn hơn, dấu tiếng Việt đặt kiểu Việt (dấu sắc/huyền/hỏi nằm bên phải dấu mũ), ư/ơ không còn dính vào chữ bên cạnh.

Hai họ chữ, mỗi họ 4 kiểu (Regular, Italic, Bold, Bold Italic):

| Họ | Dùng khi |
|---|---|
| **Cau** | Đọc thông thường |
| **Cau Comfort** | Mắt bắt đầu lão hoá (45+), đọc cỡ nhỏ hoặc ánh sáng yếu: chữ thường cao hơn, thưa hơn, dấu to hơn |

### Cài đặt
Tải các file trong `fonts/ttf/Cau/` hoặc `fonts/ttf/CauComfort/`.

- **Kindle:** cắm USB, chép file vào thư mục `fonts` ở gốc máy, rút ra, chọn trong **Aa → Font**. Chỉ áp dụng cho sách KFX/AZW3.
- **Kobo:** chép vào thư mục `fonts` ở gốc máy.
- **Boox (NeoReader):** chép vào thư mục `fonts` ở gốc bộ nhớ, chọn trong cài đặt font.
- **KOReader:** chép vào thư mục `fonts` của KOReader (hoặc thư mục font hệ thống của máy).
- **Android (Moon+ Reader, ReadEra):** chép file vào máy, chọn font từ thư mục đó trong cài đặt của app.
- **Máy tính:** mở file .ttf và chọn *Install*.

Bản variable (`fonts/variable/`) dùng cho KOReader, ứng dụng Android và nhúng vào EPUB.

## English

*Cau* (cây cau, the areca palm) is tall, slender and upright, a familiar sight in Vietnamese villages.

Cau is based on Literata 3.103 and tuned for long reading on 300 ppi e-ink and phone screens: sturdier strokes, tighter line spacing, Vietnamese-style tone marks beside the circumflex, and horn letters (ư ơ) that no longer collide with their neighbours. **Cau Comfort** adds a taller x-height, looser spacing and larger marks for readers with early presbyopia.

Install: copy the TTFs from `fonts/ttf/` into the `fonts` folder of your Kindle, Kobo or Boox, or pick them in KOReader / Moon+ Reader / ReadEra.

## Changes from Literata

- Vietnamese tone marks set beside the circumflex; flatter marks in stacked letters; NFD support.
- Horn letters and confusable pairs (rn, cl, vv) spaced apart.
- Static e-reader builds with correct 4-style naming, e-reader vertical metrics, legacy `kern` table.
- Cau Comfort: own derived source with taller x-height and larger marks.

See [FONTLOG.txt](FONTLOG.txt) for details, and [docs/](docs/) for the research and plan.

![300 ppi e-ink simulation](proof/compare_300ppi.png)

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
