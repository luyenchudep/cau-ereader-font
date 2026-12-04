# Hành động cụ thể cho Cau từ §11 (Tâm lý đọc & sự êm mắt)

> Cơ sở: [research.md](research.md) §11. Mục tiêu của **Cau** là tối đa hoá **độ trôi chảy cảm giác (processing fluency)** để kiểu chữ "biến mất" khi đọc truyện buổi tối 60–90 phút ở mắt 45+, không tạo ma sát thị giác, đồng thời trung thực về những yếu tố nằm ngoài font (ánh sáng, màn hình, cỡ chữ, lề, chớp mắt).

---

## Danh sách hành động ưu tiên

1. **Ưu tiên tuyệt đối sự quen thuộc và trôi chảy, không chỉnh hình chữ quá lạ mắt**
   - **Giai đoạn:** `GĐ3 tweak` · **Độ mạnh chứng cứ:** `Mạnh` (Reber et al. 2004; Xie et al. 2018; Beier & Larson 2013) · **Công sức:** `S`
   - Giữ bộ khung book-serif quen thuộc của Literata (chỉ mở rộng miệng `c/e`, nới `ươ/ưc/cl/rn`, phân biệt tinh tế `1/I/l`). Không áp dụng kiểu chữ "khó đọc có chủ đích" (giả thuyết disfluency đã bị bác bỏ) và không biến dạng nét theo kiểu font khiếm thị kỳ lạ làm giảm độ quen thuộc.

2. **Giữ nét cong mềm mại, tránh góc nhọn gắt và nhịp nét sọc cơ học**
   - **Giai đoạn:** `GĐ3 tweak` · **Độ mạnh chứng cứ:** `Trung bình` (Bar & Neta 2006; Medved et al. 2023; Wilkins et al. 2007; Jainta et al. 2010) · **Công sức:** `S`
   - Dùng gốc `opsz 8.0–9.5` để nét tròn (`o, e, a, c, d`) đầy đặn hơn và độ tương phản dịu xuống `1.38–1.60:1`. Tránh làm khoảng cách chữ đều tăm tắp kiểu "hàng rào" (mono-like), vì tính tuần hoàn nét dọc cao gây hiệu ứng chói sọc (*pattern glare*) và tăng lệch hội tụ hai mắt.

3. **Tối ưu mật độ dấu tiếng Việt gọn theo chiều dọc để giảm nhiễu thị giác**
   - **Giai đoạn:** `GĐ3 tweak` *(tiếp nối GĐ2)* · **Độ mạnh chứng cứ:** `Chuyển giao / Trung bình` (Hermena et al. 2015; Roberts 2009; Perea et al. 2022; Duñabeitia et al. 2023 — *chưa có nghiên cứu trực tiếp trên tiếng Việt*) · **Công sức:** `S`
   - Bảo đảm dấu chồng `â/ê/ô + sắc/huyền/hỏi` đặt gọn bên vai phải, giữ khe trắng rõ giữa dấu và giữa các dòng (`hhea/sTypo` `1.26`–`1.31 em`), kiểm tra riêng cặp `ươ/ưc/ơc` và `hỏi/ngã` để không tạo đốm đen cục bộ hoặc mơ hồ thanh điệu gây đọc ngược (regression).

4. **Thêm trục `GRAD` âm (`-30` đến `-45`) cho chế độ tối AMOLED và `GRAD` dương (`+40` đến `+80`) cho đèn dịu**
   - **Giai đoạn:** `GĐ5` · **Độ mạnh chứng cứ:** `Trung bình` (Piepenbrock et al. 2013/2014; Sethi & Ziat 2023; Fan et al. 2024 — *hiệu quả cụ thể của `GRAD` âm là giả thuyết cần test GĐ6*) · **Công sức:** `M–L`
   - Làm mảnh nét hướng vào trong (không xô dòng) để triệt tiêu hiện tượng nhoè sáng (*halation*) của chữ sáng trên nền tối ở màn OLED S23/S24 Ultra khi đồng tử giãn vào buổi tối.

5. **Tích hợp thước đo tự động "độ đều sắc trang" (page-texture evenness) vào pipeline in mẫu 300 ppi**
   - **Giai đoạn:** `GĐ6 test` · **Độ mạnh chứng cứ:** `Yếu` (độ đều xám vĩ mô) / `Trung bình–Mạnh` (chỉ số sọc Wilkins & khoảng cách chữ) · **Công sức:** `S`
   - Bổ sung bước đo định lượng từ ảnh raster 300 ppi (16 mức xám) theo đề xuất ở **Mục A** bên dưới để so sánh khách quan **Cau Book / Cau Comfort** với **Literata gốc** và **Bookerly / Charis SIL** trước khi vào vòng test đọc người thật.

6. **Chạy thử nghiệm đọc mù buổi tối (60–90 phút) có đảo thứ tự và khớp chiều cao x-height vật lý**
   - **Giai đoạn:** `GĐ6 test` · **Độ mạnh chứng cứ:** `Mạnh` (thiết kế thực nghiệm) · **Công sức:** `M`
   - Dùng đúng bộ 7 câu hỏi rút gọn và quy trình đảo gương ở **Mục C** (tách riêng khối test e-ink và khối test S23/S24 Ultra dark mode; gắn tên ẩn `Test A/B/C/D`; đo thước mm để khớp x-height thực tế giữa các font).

7. **Đưa hướng dẫn cài đặt thiết bị & ánh sáng buổi tối vào README (vì đây là phần font KHÔNG kiểm soát được)**
   - **Giai đoạn:** `README guide` · **Độ mạnh chứng cứ:** `Mạnh` (Chang et al. 2015; Brown et al. 2022; Dyson 2004; Parker et al. 2019; Chu et al. 2014) · **Công sức:** `S`
   - Cung cấp bảng thông số cụ thể theo 3 thiết bị ở **Mục B** (cỡ chữ, lề, cpl, giãn dòng, màu chữ/nền dark mode, đèn vàng buổi tối, lưu ý PWM trên S23/S24 Ultra và nhắc chớp mắt đủ / nghỉ mắt 20-20-20).

8. **Kiểm tra độ mượt chữ nghiêng và tốc độ tìm nhấn mạnh khi đọc truyện dài**
   - **Giai đoạn:** `GĐ6 test` · **Độ mạnh chứng cứ:** `Yếu` (Dyson & Beier 2016; giả thuyết độ nghiêng `7°` vs `8.5°`) · **Công sức:** `S`
   - Đánh giá xem độ nghiêng mới của Cau Italic có giúp tách biệt lời thoại nội tâm/nhấn mạnh mà không gây răng cưa khó chịu hay ngắt mạch đắm chìm (câu Q5–Q6 trong phiếu GĐ6).

---

## Mục A — Đề xuất thước đo "độ đều sắc trang" (Page-Texture Evenness Metric) từ raster 300 ppi

**Đầu vào chuẩn hoá:**
- Kết xuất (FreeType, grayscale AA, lượng tử hoá về **16 mức xám** ở **300 ppi**) cùng 2 đoạn văn mẫu dài ~15 dòng: (1) tiếng Việt mật độ dấu tự nhiên (tiểu thuyết), (2) tiếng Anh.
- Khớp **x-height thực tế bằng nhau** giữa mọi font so sánh (ví dụ `x-height = 24 px ≈ 2.03 mm` ở 300 ppi), cùng độ rộng khung chữ `~80 mm` (`~945 px`, ~50–55 ký tự/dòng), cùng dẫn dòng `1.40×` kích thước tương đương; chạy cả 2 chế độ **căn trái** và **căn đều 2 biên**.
- Đổi giá trị pixel xám $g \in [0, 255]$ thành mật độ mực $I(x,y) = 1 - g/255 \in [0, 1]$.

**4 chỉ số cần tính tự động:**
1. **Biến thiên sắc xám theo từng từ ($\text{CV}_{\text{word}}$):**
   - Với mỗi từ $w$ có $\ge 3$ ký tự, tính mật độ mực trung bình $D_{\text{word}}(w)$ trong khung chiều rộng hộp mực của từ và chiều cao cố định theo băng thân chữ `[baseline, baseline + x_height]` (tính thêm băng đầy đủ `[descender, cap + mark]` để đo độ vón cục do dấu tiếng Việt).
   - Tính $\text{CV}_{\text{word}} = \sigma(D_{\text{word}}) / \mu(D_{\text{word}})$ và tỷ lệ cực trị $P_{95}/P_{5}$ (bắt các từ bị vón đen do dính `ươ/ưc/người` so với từ bị nhạt nét).
2. **Biến thiên sắc xám theo từng dòng ($\text{CV}_{\text{line}}$):**
   - Với mỗi dòng đầy $i$ (bỏ dòng cuối đoạn), tính mật độ mực trung bình $D_{\text{line}}(i)$ trong dải `[baseline - 0.25 em, baseline + 0.95 em]`.
   - Tính $\text{CV}_{\text{line}} = \sigma(D_{\text{line}}) / \mu(D_{\text{line}})$ — phản ánh độ ổn định "màu trang" giữa dòng nhiều dấu chồng và dòng ít dấu.
3. **Độ xâm lấn khe trắng giữa hai dòng ($\text{Gutter Intrusion}$):**
   - Tính tỷ lệ mực rơi vào dải khe trắng giữa hai dòng liên tiếp (dải giữa `yMax` chữ thường không dấu của dòng dưới và `yMin` đường chân chữ dòng trên). Đo trực tiếp lợi ích của việc hạ chiều cao dấu chồng tiếng Việt.
4. **Chỉ số sọc ngang Wilkins ($r_1$ — kiểm soát phản tác dụng):**
   - Chiếu ngang mật độ mực theo cột $p(x)$ trong băng x-height của từng từ dài ($\ge 5$ ký tự), tính đỉnh cực đại thứ nhất của hàm tự tương quan chuẩn hoá $r_1$ (trong khoảng dịch `0.25–0.75 em`, theo Wilkins et al. 2007). Nếu $r_1$ quá cao, chữ bị nhịp "hàng rào" gây mỏi mắt.

**Ngưỡng so sánh đề xuất (Cau vs. Literata gốc vs. Bookerly / Charis SIL):**
*(Lưu ý: các ngưỡng dưới đây là mốc kỹ thuật khởi đầu — cần hiệu chỉnh lại theo kết quả đánh giá chủ quan ở GĐ6.)*

| Chỉ số (đo trên đoạn tiếng Việt 300 ppi) | Mục tiêu cho **Cau Book & Comfort** | Tiêu chí đạt so với **Literata gốc** | Cờ cảnh báo (cần chỉnh lại) |
| :--- | :---: | :--- | :--- |
| $\text{CV}_{\text{word}}$ (băng thân chữ / đầy đủ) | `< 0.14` / `< 0.18` | Giảm **$\ge 5\text{–}10\%$** (nhờ sửa `ươ/ưc/cl/rn` & dấu vai phải) | Cao hơn Literata gốc |
| Tỷ lệ cực trị theo từ $P_{95}/P_{5}$ | `≤ 1.45` | Thấp hơn Literata gốc, tiệm cận Bookerly/Charis SIL | `> 1.60` (có cụm chữ vón cục hoặc quá mảnh) |
| $\text{CV}_{\text{line}}$ (đều giữa các dòng) | `< 0.08–0.10` | Thấp hơn hoặc bằng Literata gốc | `> 0.12` (dòng đậm/nhạt chênh rõ) |
| Xâm lấn khe trắng giữa dòng | Tối thiểu | Giảm **$\ge 15\text{–}25\%$** so với Literata gốc | Tương đương hoặc cao hơn Literata gốc |
| Chỉ số sọc Wilkins $r_1$ | `≤` Literata gốc | Không tăng so với Literata gốc (giữ nhịp humanist tự nhiên) | Tăng `> +0.05` so với Literata gốc |

---

## Mục B — Cài đặt đọc sách khuyến nghị cho README (mắt 45+, đọc tối 60–90 phút)

| Thiết bị | Bản Cau khuyên dùng | Cỡ chữ & chiều cao x-height mục tiêu | Lề & căn lề | Số ký tự / dòng (cpl) | Giãn dòng (leading) | Ánh sáng buổi tối & lưu ý phần cứng |
| :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| **Kindle 11th gen (2022)** *(e-ink 6", 300 ppi, ~91×122 mm)* | **Cau Book** (hoặc **Cau Comfort** nếu đọc không kính / mỏi mắt) | Cỡ **5–6** (~10–11,5 pt; x-height ~1,9–2,2 mm ở 40–45 cm). **Boldness: 0–1** (không đẩy lên 3–5 kẻo bít dấu hỏi/ngã). | Lề **Vừa (Medium)** hoặc **Hẹp** (~7–9 mm mỗi bên). Ưu tiên **căn trái** (hoặc căn đều có gạch nối). | **42–50 cpl** *(giới hạn vật lý màn 6" ở cỡ mắt 45+)* | Mức **Vừa (Medium)** (~1,35–1,45× thực tế). | **Quan trọng:** Kindle 11th chỉ có **4 LED trắng lạnh, KHÔNG có đèn vàng**. Buổi tối nên bật **đèn bàn ấm ≤2700K** chiếu gián tiếp và giữ đèn nền Kindle ở mức rất thấp (**4–7/24**); không bật Dark Mode khi phòng có đèn. |
| **Boox Nova Air** *(e-ink 7,8", 300 ppi, ~117×157 mm)* | **Cau Comfort** (tĩnh) hoặc **Cau VF** trong KOReader (`opsz 8–9`, `wght 430–470`) | **10,5–11,5 pt** (x-height ~2,0–2,2 mm). | Lề **rộng 12–16 mm mỗi bên** *(bắt buộc — màn 7,8" để lề hẹp sẽ vượt 70 cpl gây trượt dòng khi xuống dòng)*. Căn trái hoặc căn đều có gạch nối. | **50–58 cpl** *(vùng tối ưu nhất cho tốc độ & quét dòng)* | **1,35–1,45×** (NeoReader / KOReader). | Màn hình dùng đèn 2 tông (CTM) **DC dimming không nhấp nháy**. Buổi tối: kéo **LED lạnh về 0–10%**, chỉ bật **LED ấm ở mức tối thiểu đủ đọc (15–25%)**, kết hợp đèn ngủ ấm dịu. |
| **Galaxy S23 / S24 Ultra (Dark Mode)** *(AMOLED 6,8", ~500 ppi, ngang ~73 mm)* | **Cau Comfort** (+ **`GRAD -30..-45`** trên app hỗ trợ VF khi GĐ5 hoàn thành) | Tương đương vật lý **10,5–11,5 pt** (x-height ~2,0–2,2 mm; cỡ ~19–22 trong Moon+/ReadEra). | Lề **6–8 mm mỗi bên**. **Nên căn trái (ragged-right)** vì dòng hẹp nếu căn đều sẽ tạo "sông trắng" rất rối mắt. | **35–42 cpl** | **1,40–1,50×** (chữ sáng trên nền tối cần khe dòng rộng hơn một chút). | **Tránh `#FFFFFF` trên `#000000`** (gây quầng sáng halation ở mắt 45+): đặt chữ **xám ấm `#C8C2B8`–`#D4CEC4`** trên nền **than sẫm `#121212`–`#181818`** (hoặc `#000000` kèm chữ `#B8B2A8`). Bật **Eye Comfort Shield**, để **1 đèn ngủ ấm mờ phía sau** (tránh đọc trong bóng tối hoàn toàn). *Lưu ý:* S23 Ultra (PWM ~240 Hz) và S24 Ultra (~480 Hz) dễ gây mỏi ở độ sáng cực thấp — nếu thấy nhức đầu nhanh, chuyển sang e-ink buổi tối. |

---

## Mục C — Phiếu chấm điểm GĐ6 (tiếng Việt) & quy trình test mù

### 1. Thông tin đầu buổi (ghi trước khi mở sách — 15 giây)
- Ngày / giờ bắt đầu – kết thúc (mục tiêu 60–90 phút): `____` · Thiết bị & tên font ẩn (`Test A / B / C / D`): `____`
- Đeo kính đọc sách? (`Có / Không`) · **Mức mỏi mắt nền trước khi đọc (1–7):** `___` *(1 = hoàn toàn tỉnh táo, 7 = đã rất mỏi)*

### 2. Phiếu 7 câu sau buổi đọc (chấm ngay khi gấp máy — ~60 giây, thang 1–7)

| Câu | Nội dung chấm điểm | Thang 1 → 7 | Hướng tốt |
| :-: | :--- | :--- | :---: |
| **Q1** | Cuối buổi đọc, bạn cảm thấy **mỏi mắt, nhức mắt hoặc hơi mờ chữ** ở mức nào? *(CVS-Q / mỏi điều tiết)* | 1 = không hề ··· 7 = rất nặng | Thấp hơn |
| **Q2** | Bạn có cảm thấy **khô mắt, cay rát hoặc phải chớp/dụi mắt** nhiều không? *(CVS-Q / bề mặt nhãn cầu)* | 1 = không hề ··· 7 = rất nhiều | Thấp hơn |
| **Q3** | Mắt bạn phải **gắng sức** đến mức nào để nhận diện chữ và **dấu tiếng Việt**? *(NASA-RTLX Effort)* | 1 = hoàn toàn nhẹ nhàng ··· 7 = rất gắng sức | Thấp hơn |
| **Q4** | Tổng thể, cảm giác khi đọc trang chữ này nghiêng về phía nào? *(Affect Grid / SAM)* | 1 = căng thẳng / khó chịu ··· 7 = dịu êm / thư thái | Cao hơn |
| **Q5** | Kiểu chữ **"biến mất" tự nhiên**, không làm tôi chú ý hay xao nhãng khỏi câu chuyện. *(TS–SF)* | 1 = hoàn toàn không đồng ý ··· 7 = hoàn toàn đồng ý | Cao hơn |
| **Q6** | Tôi hoàn toàn **đắm mình vào diễn biến câu chuyện** trong suốt buổi đọc. *(TS–SF)* | 1 = không hề ··· 7 = hoàn toàn | Cao hơn |
| **Q7** | Lúc này, tôi **vẫn muốn đọc tiếp thêm 30 phút nữa** bằng đúng kiểu chữ này. *(Ý định tiếp tục)* | 1 = chắc chắn không ··· 7 = chắc chắn muốn | Cao hơn |

- **Ghi chú nhanh (1 dòng):** Có điểm nào làm khựng mắt không (ví dụ nhầm `hỏi`/`ngã`, dính `ươ`, lóa sáng, trượt dòng)? `________________________`

### 3. Quy trình kiểm soát sai lệch cho N = 1–5 người đọc
1. **Ẩn danh font (blind):** Đổi tên nội bộ thành `Test A / B / C / D` (ví dụ: Cau Book, Cau Comfort, Literata gốc, Bookerly/Charis SIL); lưu bảng giải mã ra file riêng, chỉ mở sau khi kết thúc trọn đợt test.
2. **Đảo thứ tự đối xứng (counterbalancing):** Mỗi font đọc **ít nhất 2 buổi tối** theo thứ tự gương (`A-B-C-C-B-A` cho 3 font, hoặc `A-B-C-D-D-C-B-A` cho 4 font; nếu có ≥3 người đọc thì chia theo hình vuông Latinh) để triệt tiêu mệt mỏi tích luỹ và diễn biến cao trào của truyện.
3. **Khớp chiều cao x-height vật lý:** Trước đợt test, đo trực tiếp trên màn hình bằng thước mm (hoặc ảnh chuẩn) để mọi font có **cùng x-height thực tế** (`2,0 ± 0,1 mm`) và cùng giãn dòng thực tế (`~1,40×`), tuyệt đối không chỉ đặt cùng một nấc cỡ chữ danh nghĩa.
4. **Cố định bối cảnh:** Cùng khung giờ tối (ví dụ 21:00–22:30), cùng một cuốn tiểu thuyết (hoặc văn phong tương đương), cùng cặp kính, cùng vị trí đèn phòng và mức đèn nền/độ sáng. **Test e-ink và S23/S24 Ultra dark mode thành hai đợt riêng biệt.**
5. **Quy tắc chốt kết quả:** Trừ ảnh hưởng của điểm mỏi nền đầu buổi khi xem Q1–Q2; một font chỉ được coi là thắng rõ rệt khi vượt trội nhất quán ở **cả 2 buổi lặp lại** (chênh `≥ 1,0` điểm trung vị) và phù hợp với kết quả bài test nhận diện cặp dấu tiếng Việt tối thiểu (`mả/mã`, `tấn/tần`).
