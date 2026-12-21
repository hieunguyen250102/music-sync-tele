# Music Sync – Telegram → thư viện nhạc

Quét nhạc trong các group Telegram (mỗi topic/kênh = 1 DJ/producer), gộp các topic khác tên
nhưng cùng nghệ sĩ giữa nhiều group, đối chiếu với thư viện offline và chỉ tải bài còn thiếu.

## Chạy

```bash
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Mở http://127.0.0.1:8777 (tự mở trình duyệt). Server chỉ nghe ở máy bạn.

## Giao diện

| Trang | Dùng để |
|---|---|
| **Tổng quan** | Danh sách các bước cần làm khi dùng lần đầu, ô thống kê (bấm để lọc), các nghệ sĩ có nhiều bài mới, nút **Quét Telegram…** (chọn phạm vi, quét + đối chiếu) và **Quét như lần trước** |
| **Bài mới** | Lọc theo Mới / Cần xem lại / Đã có, theo nghệ sĩ, tìm kiếm, chỉ hiện file lossless. Tải hoặc bỏ qua từng bài hay nhiều bài đã chọn (hoặc *Chọn cả N bài đang lọc*). Khi lọc 1 nghệ sĩ có nút ☁ để chỉ quét nghệ sĩ đó |
| **Nguồn & nghệ sĩ** | Chọn group cần theo dõi. **Gộp nghệ sĩ**: bấm *Tự gợi ý gộp* để app tự nhận ra `ARTBAT` / `🎧 ARTBAT (UA)` / `Artbat Music` là cùng một người |
| **TikTok** (nghệ sĩ Future) | Quét kênh TikTok của producer, lấy link tải trong mô tả video và báo bài nào trong máy còn thiếu |
| **Cài đặt** | API và đăng nhập Telegram, chọn thư mục nhạc bằng hộp duyệt thư mục, độ nhạy so khớp, số luồng tải và quét |

Bảng tiến trình nổi ở góc phải dưới, có nút *Dừng* và *Nhật ký*. Nút ở góc trên bên phải đổi giữa giao diện sáng, tối và theo hệ thống.

## Quét theo phạm vi: chọn DJ/producer và khoảng thời gian

Bấm **Quét Telegram…** để mở hộp thoại chọn phạm vi. Danh sách topic lấy từ cache nên mở ngay; nút ⟳ để lấy lại từ Telegram.

- Chọn **theo nghệ sĩ** (gộp mọi topic của họ ở nhiều group) hoặc **theo từng channel/topic**; có ô tìm kiếm,
  *Chọn mục chưa quét* và trạng thái quét của từng mục.
- **Lấy bài đăng trong** 7/30/90/365 ngày hoặc toàn bộ lịch sử. Lần sau chọn khoảng dài hơn thì chỉ quét bổ sung
  phần còn thiếu; phần mới kể từ lần quét trước luôn lấy đủ.
- Phạm vi được nhớ lại: nút **Quét như lần trước** ở trang Tổng quan. Ở trang *Bài mới*, khi lọc 1 nghệ sĩ có nút ☁
  để chỉ quét nghệ sĩ đó. Khi đang quét có thể bấm *Dừng*.
- Dòng lệnh: `music_sync.py scan` quét theo phạm vi lần trước; `scan -a ARTBAT -a Argy` chỉ quét các nghệ sĩ này;
  `--days 30` giới hạn thời gian; `--all` quét tất cả, bỏ qua phạm vi đã lưu.

## Theo dõi kênh TikTok (Future)

Trang **TikTok**, bấm *Quét video mới*. App đọc mô tả các video công khai bằng `yt-dlp` (không cần đăng nhập TikTok),
lấy link tải, tìm trang đích của link rút gọn rồi so tên bài với thư viện. Lần đầu đọc cả kênh (~3 phút), các lần sau
dừng khi gặp lại phần đã biết.

- **Thiếu / Cần nghe lại / Đã có**: cùng quy ước với trang *Bài mới*. *Cần nghe lại* gồm cả bài trùng tên nhưng khác người
  làm chung (có / không có Nkim Sdie…) và bài có tên gần giống. Menu ⋮ để tự đánh dấu đã có / chưa có.
- Cột **Trên Telegram**: nếu lần quét Telegram đã thấy bài đó thì nghe và tải thẳng từ đây.
- **Tải** (từng bài) / **Tải hết bài thiếu**: với hypeddit, app chạy Chrome ẩn, tự bấm theo các bước của trang rồi lưu file thẳng
  vào thư mục của nghệ sĩ trong thư viện (vd `~/Music/Music/Future`), khoảng 20 giây một bài. Không ghi đè file có sẵn, không giải
  captcha. Máy phải cài Google Chrome.
- **Mở & hứng**: với pumpyoursound (cần đăng nhập), bạn tải trong trình duyệt của mình; app canh thư mục Downloads 15 phút, thấy
  đúng bài đó thì tự chuyển về thư mục của nghệ sĩ.
- Đổi kênh: sửa `tiktok: {channel, artist}` trong `config.yaml`; thêm `folder` nếu muốn lưu vào thư mục khác. Nếu TikTok đổi giao diện làm quét lỗi:
  `.venv/bin/pip install -U yt-dlp`.

## Nghe thử trước khi tải

Bấm nút ▶ ở mỗi dòng để nghe ngay, không cần chờ tải cả bài. Nhạc phát thẳng từ Telegram và tua được.
Các đoạn đã nghe được giữ lại (tối đa ~200 MB) nên tua lại không phải tải lại.

- **So sánh A/B** (bài *Cần xem lại*): chuyển giữa *Bản Telegram* và *Bản trong máy*, vẫn giữ nguyên vị trí đang nghe.
- **Tải** / **Bỏ qua** ngay trên thanh phát; app tự chuyển sang bài kế tiếp. Bài cần tải được xếp vào hàng chờ, tải dần ở chế độ nền.
- Phím tắt: `Space` phát/dừng · `←` `→` tua 15s · `1`–`9` nhảy tới 10–90% · `N`/`P` bài tiếp/trước ·
  `D` tải · `X` bỏ qua · `C` đổi bản Telegram/trong máy · `Esc` đóng.
- Trình duyệt phát được MP3, FLAC, WAV, M4A, OGG/Opus. Riêng AIFF/WMA/ALAC thường không phát được, app sẽ báo trước.

## Cách so khớp tên bài

Mỗi tên được tách thành **nghệ sĩ**, **tên bài chính**, **phần trong ngoặc** (remixer…) và **phiên bản** (extended/radio/vip…):

- Chuẩn hoá: bỏ dấu, hoa/thường, đuôi file, số thứ tự, `[320kbps]`, `[Label]`, link, `@kênh`, `(Original Mix)`, `feat.`.
- Viết tắt: `rmx` = `remix`, `ext` = `extended mix`, `boot` = `bootleg`… → `you - veedee remix.mp3` = `you (veedee) rmx.wav`.
- Tên file không có nghệ sĩ → dùng tên nghệ sĩ của kênh.
- **Cần xem lại**: khác phiên bản, khác remixer, khác nghệ sĩ nhưng trùng tên bài, tên bài quá ngắn, lệch thời lượng.
- **Mới**: tên bài chính khác hẳn (kể cả khi cùng nghệ sĩ và cùng "Extended Mix").
- Cùng bài ở nhiều group → 1 dòng (×N), chọn bản lossless/lớn nhất.

## Dọn thư viện (đổi tên chuẩn + lọc file trùng)

Trang **Dọn thư viện**, bấm *Phân tích thư viện*:

- **Đổi tên chuẩn**: mọi file được đề xuất tên theo quy ước `Tên Bài (Producer Remix) [Phiên bản].mp3`.
  Ca sĩ gốc chỉ ghi vào tag, file vẫn nằm ở thư mục cũ. Sửa thẳng ô *Tên bài / Producer / Bản*, tên mới tự cập nhật;
  hoặc gõ thẳng vào ô *Tên mới*. Bỏ thứ rác (tone/BPM, `Full`, tên người up, `(1)`…), khôi phục dấu tiếng Việt
  bằng tên bài có dấu ở file khác. Thư mục con (`TH`, `Future`, `Win`…) được dùng làm gợi ý producer.
- **Từ điển producer**: tự gom các cách viết (`TH` = `T.H` = `Thai Hoang` = `Thái Hoàng`). Sửa / gộp rồi Lưu.
- **AI (tuỳ chọn)**: thêm key Google AI Studio miễn phí ở Cài đặt (nhiều key được xoay vòng khi hết quota;
  có thể trỏ tới file `.env` của dự án khác có `GEMINI_API_KEY` / `GEMINI_API_KEYS`), bấm *Nhờ AI*:
  Gemini tách các tên khó và thêm dấu. Chỉ gửi tên file; kết quả được lưu lại, không gọi lại.

### Bài Telegram: mới hay đã có?

Mỗi tên (trên Telegram và trong máy) được tách thành **tên bài + producer + bản**:
cùng tên bài, cùng producer → *Đã có* (khác bản V2/Fix/Final → *Cần xem lại*); cùng tên bài nhưng **khác producer**
→ *Mới* (ghi chú “trong máy có bản …”). File đã đổi tên / bản trùng đã chuyển đi vẫn được nhận ra theo tên cũ.
Nút **AI đọc tên** (trang Bài mới) nhờ Gemini đọc các tên lộn xộn trong danh sách đang lọc; quét Telegram xong app
tự làm việc này cho các bài vừa quét. Công tắc *Chỉ bài vừa quét* chỉ hiện bài lần đầu thấy ở lần quét gần nhất.
- **File trùng**: so bằng **vân tay âm thanh** (không dựa vào tên). Nhóm theo: giống từng byte · cùng bản thu
  (khác bitrate) · âm thanh trùng nhưng ghi khác producer (re-up) · gần giống (fix/cắt/kéo dài) · cùng tên & producer
  nhưng âm thanh khác (V1/V2). Cùng bài nhưng khác producer **không** bị coi là trùng. Nghe từng bản bằng nút A/B
  (phím `C` chuyển bản, giữ nguyên vị trí). Bản bỏ tick *Giữ* được **chuyển** (không xoá) sang `~/Music_trung_lap`.
- **Hoàn tác** mọi lần đổi tên / chuyển file ở *Lịch sử / hoàn tác*.
- **Mixxx**: nếu file có trong thư viện Mixxx, app cập nhật đường dẫn trong `~/.mixxx/mixxxdb.sqlite`
  (sao lưu trước) để giữ cue/playlist. Cần tắt Mixxx khi đổi tên.

Vân tay được cache trong `fingerprints.sqlite`; lần đầu ~6 phút cho 2.500 file, các lần sau chỉ tính file mới.

## Hiệu năng

- So khớp dùng chỉ mục từ khoá: ~0,2 ms/bài (5.000 bài với thư viện 20.000 file < 2 giây).
- Thư viện offline được cache (sqlite + bộ nhớ); chỉ đọc lại tag của file mới/đổi, đọc nhiều luồng.
- Quét Telegram: chỉ hỏi Telegram các tin có file (bộ lọc Nhạc + Tệp phía server) thay vì đọc từng tin chat;
  topic nào không có tin mới (so với lần trước) thì bỏ qua luôn, không tốn request; mở các group song song.
- Tải: nhiều bài song song, mỗi bài tải 4 đoạn 512 KB cùng lúc (Telethon mặc định tải tuần tự 128 KB/lần),
  mã hoá bằng `cryptg` (C) thay vì Python thuần.
- Bảng *Bài mới* phân trang phía server: bấm phát/tải chỉ gửi lại trang đang xem thay vì toàn bộ danh sách.

## Dòng lệnh (tuỳ chọn, sau khi đã đăng nhập bằng GUI)

```bash
.venv/bin/python music_sync.py scan
.venv/bin/python music_sync.py diff
.venv/bin/python music_sync.py download
```

`music_sync.session` là phiên đăng nhập Telegram (tương đương quyền vào tài khoản), **không chia sẻ**.
