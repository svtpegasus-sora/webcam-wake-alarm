# Báo thức bằng webcam

[English](README.md)

Mỗi sáng tới giờ hẹn, script nhìn qua webcam của PC. Còn thấy bạn trên giường hoặc trong phòng thì nó đọc câu nhắc (ví dụ "Mau dậy đi, 7 giờ rồi!") ra loa PC và gửi thông báo kèm file giọng nói về điện thoại. Khi không thấy bạn trong khung hình liên tục 3 phút, nó coi là bạn đã ra khỏi phòng và tự tắt.

## Cách hoạt động

- **Phát hiện người:** YOLO11n (model nhỏ ~5 MB, chạy CPU vài chục ms một ảnh). Người nằm trên giường hay bị model bỏ sót, nên nếu ảnh thẳng không thấy ai, script thử thêm ảnh xoay 90° hai chiều.
- **Trạng thái:** `in_bed` (thấy bạn trong vùng giường), `in_room` (thấy bạn nhưng ngoài vùng giường), `absent` (không thấy ai), `dark` (ảnh quá tối hoặc không mở được camera, vẫn báo cho chắc).
- **Lịch:** tới `alarm_time` luôn reo một lần, vì có thể bạn đang trùm chăn. Sau đó cứ `repeat_every_minutes` phút reo lại nếu còn thấy bạn. Vắng mặt `left_room_after_minutes` phút thì dừng. Quá `give_up_after_minutes` phút cũng dừng.
- **Riêng tư:** ảnh chỉ xử lý trong RAM trên PC, không lưu và không gửi đi đâu. Thứ duy nhất ra khỏi máy là câu nhắc dạng chữ (gửi tới dịch vụ đọc giọng của Microsoft qua edge-tts) và file giọng nói (gửi tới ntfy hoặc Telegram).

Vì sao chọn như vậy:
- YOLO thay vì MediaPipe: MediaPipe nhận diện tư thế chủ yếu cho người đứng/ngồi thẳng, còn YOLO nhận "người" ở mọi tư thế tốt hơn và dùng chỉ 3 dòng code.
- ntfy thay vì chỉ Telegram: ntfy không cần tài khoản, chỉ một lệnh HTTP, và có mức ưu tiên "khẩn cấp" kêu to như báo thức. Telegram vẫn có sẵn nếu bạn thích.
- Phát ra loa PC: điện thoại không tự đọc được file âm thanh khi nhận thông báo (bạn phải bấm vào để nghe), nên loa PC trong phòng mới là thứ đánh thức bạn hiệu quả nhất.

## 1. Cài đặt

Cần Python 3.11 trở lên (script dùng `tomllib`). Nên tạo môi trường riêng, tách khỏi ComfyUI:

```powershell
cd C:\duong\dan\webcam-alarm
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy config.example.toml config.toml
```

Muốn chỉnh bằng cửa sổ thay vì sửa file thì mở `MoCaiDat.bat`. `config.toml` chứa topic và token riêng của bạn nên đã nằm trong `.gitignore`, đừng đưa lên mạng.

`ultralytics` kéo theo PyTorch bản CPU (vài trăm MB). Lần chạy đầu sẽ tự tải `yolo11n.pt` vào thư mục này.

## 2. Thiết lập điện thoại

### Cách A: ntfy (khuyên dùng)

1. Cài app **ntfy** trên điện thoại (Google Play / App Store).
2. Nghĩ một tên topic khó đoán, ví dụ một chuỗi ngẫu nhiên như `bao-thuc-x7k2m9qp`. Ai biết tên này đều đọc được thông báo của bạn trên ntfy.sh, nên đừng dùng tên dễ đoán.
3. Trong app, bấm **+** và đăng ký topic đó.
4. Trên Android: vào cài đặt của app ntfy, bật tuỳ chọn cho thông báo ưu tiên cao nhất kêu liên tục (nếu app có), và cho phép ntfy vượt qua chế độ Không làm phiền.
5. Sửa `config.toml`:
   ```toml
   [ntfy]
   enabled = true
   topic = "bao-thuc-x7k2m9qp"
   ```

### Cách B: Telegram bot

1. Nhắn cho **@BotFather** trên Telegram, gõ `/newbot`, đặt tên, nhận được `bot_token`.
2. Nhắn một câu bất kỳ cho bot vừa tạo.
3. Mở trình duyệt vào `https://api.telegram.org/bot<TOKEN>/getUpdates` (thay `<TOKEN>`), tìm `"chat":{"id": 123456789` và lấy số đó làm `chat_id`.
4. Sửa `config.toml`:
   ```toml
   [telegram]
   enabled = true
   bot_token = "123456:ABC..."
   chat_id = "123456789"
   ```

Có thể bật cả hai cùng lúc.

## 3. Chạy thử

```powershell
python alarm.py --list-audio   # liệt kê tên các loa/tai nghe, dùng cho output_device
python alarm.py --test-voice   # reo một lần: đọc ra loa PC + gửi về điện thoại, không dùng camera
python alarm.py --preview      # cửa sổ camera, khung xanh lá là người, góc trái là trạng thái. Bấm q để thoát
python alarm.py --calibrate    # kéo khung quanh giường, Enter, rồi dán dòng bed_region vào config.toml
python alarm.py --now          # chạy cả quy trình ngay, không chờ tới giờ hẹn
```

Nên làm một lần trước khi dùng thật: nằm lên giường, trùm chăn như lúc ngủ, chạy `--preview` và xem có hiện khung xanh không. Nếu không:
- Đặt camera sao cho thấy được đầu và vai của bạn khi nằm.
- Giảm `min_confidence` xuống 0.25.

Không đặt `bed_region` thì script chỉ xét bạn còn trong phòng hay không. Có `bed_region` thì nó phân biệt được "chưa dậy" (dùng `messages`) và "dậy rồi nhưng chưa ra khỏi phòng" (dùng `up_messages`).

## 4. Hẹn giờ chạy mỗi sáng (Task Scheduler)

Cách nhanh, chạy trong PowerShell (sửa đường dẫn cho đúng):

```powershell
schtasks /Create /TN "WebcamAlarm" /SC DAILY /ST 06:59 /TR "\"C:\duong\dan\webcam-alarm\.venv\Scripts\pythonw.exe\" \"C:\duong\dan\webcam-alarm\alarm.py\""
```

`pythonw.exe` chạy ẩn, không hiện cửa sổ đen. Script mở lúc 06:59 rồi tự chờ tới `alarm_time` (07:00) vì model cần vài giây để nạp.

Sau đó mở **Task Scheduler**, tìm task **WebcamAlarm**, bấm **Properties** để chỉnh thêm:
- **General:** để "Run only when user is logged on" (cần đăng nhập thì mới dùng được webcam và loa).
- **Triggers:** muốn chỉ chạy thứ 2 tới thứ 6 thì sửa trigger thành **Weekly** và tick các ngày.
- **Conditions:** nếu PC hay ở chế độ Sleep, tick "Wake the computer to run this task". Bỏ tick "Start the task only if the computer is on AC power".
- **Settings:** tick "Stop the task if it runs longer than" 2 giờ.

Xem lại sáng nay đã xảy ra gì trong file `alarm.log` cạnh script.

## 5. Tuỳ chỉnh thêm

- **Giọng nói riêng:** điền `custom_voice_file` bằng đường dẫn tới file mp3/wav (ví dụ bạn tự làm bằng F5-TTS trong ComfyUI). Khi đó script dùng đúng file này cho mọi lần reo.
- **Giọng VieNeu (chạy bằng CPU, không cần mạng sau lần tải model đầu):** cài `pip install vieneu`, rồi điền `tts_voice` bằng tên một giọng có sẵn, ví dụ `"Minh Triết"` (nam, miền Nam), hoặc đường dẫn file mẫu `.wav` dài 3-8 giây để đọc bằng giọng clone. Chỉ clone giọng của bạn hoặc của người đã đồng ý. Nếu `vieneu` nằm ở môi trường Python khác thì điền đường dẫn `python.exe` của nó vào `vieneu_python`. VieNeu lỗi thì script tự chuyển sang edge-tts, rồi tới file giọng gần nhất.
- **Giọng edge-tts (cần mạng):** `vi-VN-HoaiMyNeural` (nữ) hoặc `vi-VN-NamMinhNeural` (nam). File giọng được lưu trong `voice_cache/` nên mỗi câu chỉ tạo một lần.
- **Phòng tối:** khi ảnh tối hơn `dark_threshold`, script coi như bạn vẫn ở đó và tiếp tục reo. Nếu phòng bạn lúc 7 giờ vẫn rất tối, nó sẽ không nhận ra lúc bạn đi ra và reo tới `give_up_after_minutes`. Cách xử lý: bật đèn ngủ hoặc mở rèm, hoặc đặt `dark_threshold = 0` để ảnh tối được tính là "không có ai".
- **Chọn loa phát:** mặc định giọng phát ra thiết bị âm thanh mặc định của Windows, nên nếu tai nghe đang là mặc định thì bạn sẽ không nghe thấy gì. Để luôn phát qua loa màn hình, chạy `python alarm.py --list-audio`, tìm dòng có tên màn hình của bạn, rồi ghi một phần tên đó vào `config.toml` dưới `[voice]`, ví dụ `output_device = "LG HDR"`. Không phân biệt hoa thường. Nếu không tìm thấy thiết bị đó, script dùng thiết bị mặc định và ghi lại vào `alarm.log`.
- **Loa màn hình và chế độ Sleep:** nhiều màn hình tắt luôn loa khi đang ở chế độ chờ. Buổi sáng PC tự thức dậy nhưng màn hình có thể vẫn tối và không phát tiếng. Nên thử một lần: cho PC Sleep, chờ màn hình tắt hẳn, đánh thức PC rồi chạy ngay `python alarm.py --test-voice` khi màn hình chưa sáng lại. Nếu không nghe thấy gì, vào cài đặt Windows chỉnh cho màn hình không tắt quá sớm, hoặc tắt tuỳ chọn tiết kiệm điện trong menu của màn hình.
- **Âm lượng:** script phát theo âm lượng hiện tại của thiết bị đó trong Windows, nhớ đừng để ở chế độ tắt tiếng.

## 6. Cho chương trình khác gọi bạn dậy

`python alarm.py --wake` nhìn webcam ngay và kêu nếu thấy bạn, tối đa 10 phút. Nó in `STATE=` (`in_bed`, `in_room`, `dark`, `absent`, `no_camera`), rồi `RESULT=up` hoặc `RESULT=asleep` nếu đã phải kêu tiếp. Đang dùng chuột hoặc bàn phím thì được tính là đã dậy. Câu đọc nằm ở `wake_message`. Ai gọi được lệnh này sẽ biết bạn có ở phòng hay không, nên chỉ nối với bot mà bạn tin tưởng.

## Giới hạn

- Điện thoại chỉ nhận thông báo kêu to và file giọng nói đính kèm, bạn phải bấm vào mới nghe được giọng. Giọng nói phát tự động là ở loa PC.
- ntfy/Telegram và giọng edge-tts cần Internet. Mất mạng thì thông báo điện thoại không gửi được, còn loa PC vẫn đọc nếu dùng giọng VieNeu. Lỗi được ghi vào `alarm.log`.
- PC phải bật hoặc ở chế độ Sleep (không phải Shut down) vào giờ hẹn.
