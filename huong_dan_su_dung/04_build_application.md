# Build bộ ứng dụng Windows

Mã giao diện, gồm phần vẽ vùng lấy tọa độ, và mã worker OCR được đóng trong `translatevideo.exe`. `setup.exe` cài PySide6, RapidOCR và OpenCV (qua RapidOCR) vào `environment` trên máy nhận. OCR V25 cần profile CUDA với ONNX Runtime GPU. Lần đầu dùng OCR có thể cần tải model.

## Build cả hai file exe

Chạy tại gốc repository với môi trường Python đã có của dự án.

```powershell
.\environment\app\.venv\Scripts\python.exe -m pip install pyinstaller
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_application.ps1 -Target all
```

Hai file `translatevideo.exe` và `setup.exe` được tạo trong `build_application\release`.

## Tạo hoặc cập nhật translatevideo.exe

Sau khi sửa tính năng thuần code, chạy tại gốc repository:

```powershell
Set-Location 'G:\workspace\multiple_voice\translatevideo'
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_application.ps1 -Target app
```

File mới: `build_application\release\translatevideo.exe`. Nếu dependency không đổi, người nhận chỉ cần thay file exe rồi mở lại ứng dụng. Worker được lấy từ mã trong exe, không có file worker rời trong gói phát hành.
Icon MCM Studio được lấy từ `video_translator/assets/translanguage_icon.ico` khi build exe; cửa sổ ứng dụng dùng `translanguage_icon.png` đóng kèm trong exe. Sau khi thay icon, cần build lại `translatevideo.exe` để biểu tượng file được cập nhật.
Mỗi lần mở ứng dụng tạo một mã taskbar Windows riêng, vì vậy các cửa sổ từ những lần chạy khác nhau không bị gom chung; tất cả vẫn hiển thị cùng logo MCM Studio.

## Tạo hoặc cập nhật setup.exe

Sau khi thay đổi `pyproject.toml` hoặc quy tắc cài đặt trong `scripts\translatevideo_setup.py`:

```powershell
Set-Location 'G:\workspace\multiple_voice\translatevideo'
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_application.ps1 -Target setup
```

File mới: `build_application\release\setup.exe`. Máy nhận cần chạy setup mới để có dependency mới. Setup yêu cầu Windows x64, Python 3.13 x64 với `py` launcher và Internet. Setup tạo `environment` cạnh hai exe, phát hiện NVIDIA và thử profile CUDA 12.6; nếu CUDA không đạt thì tạo lại môi trường CPU. Chạy `setup.exe --cpu` để chọn CPU ngay từ đầu.

Setup không ghi đè `environment` đã tồn tại. Muốn cài lại, đóng app rồi đổi tên hoặc chuyển môi trường cũ trước. File `environment\profile.txt` chỉ được tạo khi cài thành công.

## Bố cục gửi cho người khác

```text
release/
  extension/
  huong_dan_su_dung/
  models/
  reference/
  tool/ffmpeg/bin/ffmpeg.exe
  tool/ffmpeg/bin/ffprobe.exe
  api_keys.env.example
  setup.exe
  translatevideo.exe
```

Chạy `-Target all` trước khi nén `release`. Mỗi lượt build chép lại tài liệu, extension, reference, FFmpeg và file mẫu API key từ repository. Các tệp chỉ có trong `release` được giữ lại. `models` để trống nếu chưa có model cần phân phối. Khi tạo file nén, chỉ chọn các mục trong bố cục trên.

Ứng dụng sử dụng `reference` và `models` ở cạnh exe. Chrome extension cần được nạp thủ công. Runtime riêng của Piper/Melo chưa được setup này cài; hai provider đó cần cách cài bổ sung trước khi sử dụng. Bản cài hiện là online, GPU CUDA tự động dùng nhánh 12.6 đã kiểm chứng; máy không tương thích sẽ dùng CPU.
