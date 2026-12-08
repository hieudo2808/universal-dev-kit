# Kiến trúc UDK v2

## 1. Luồng mặc định (Edit-first)

- Không chặn edit trước khi sửa, không yêu cầu mở task hay duyệt chat cho công việc thường ngày.
- Đầu mỗi lượt tin nhắn của user, hook chụp mốc trạng thái worktree (`baseline`) lưu tại `.git/universal-dev-kit/turns/<session>.json`.
- Trong lượt:
  - `PreToolUse` chỉ chặn sửa file nhạy cảm (hook/config/opt-out/`.git`) và lệnh shell phá hủy (`git push --force`, `git reset --hard`, `git clean -f`, `rm -rf /`).
  - File tạo trong `probe_paths` (khai báo ở `.udk.json`) được tự đưa vào `.git/info/exclude` và tự xóa sạch khi kết thúc lượt.
  - `PostToolUse` / `PostToolBatch` cảnh báo một lần nếu lượt sửa vượt ngưỡng `guard` (`max_files`, `max_lines`).
- Khi kết thúc lượt (`Stop`):
  - Tự xóa các file probe vừa tạo trong lượt.
  - Nếu **không có file nào đổi trong lượt này** (hỏi đáp, đọc code) → trả `allow` ngay lập tức, không chạy check, không che response.
  - Nếu có file đổi → chạy các lệnh `on_stop` trong `.udk.json` (có cache theo hash, tối đa `max_retries` lần retry khi fail).

## 2. Cấu hình dự án (`.udk.json`)

Đặt một file `.udk.json` duy nhất ở root dự án (tạo nhanh bằng `python devkit.py init`):

- `on_stop`: lệnh nhanh (lint, typecheck, compile) tự chạy ở `Stop` khi có file đổi. Trường `match` (glob) là tùy chọn.
- `on_demand`: lệnh nặng (full test, build) chỉ chạy khi user yêu cầu hoặc gọi `python devkit.py check --full` / `--id NAME`.
- `probe_paths`: đường dẫn script chẩn đoán tạm trong repo, tự exclude khỏi git và tự xóa ở `Stop`.
- `guard`: `{"max_files": 5, "max_lines": 150}` (hoặc `false` để tắt).
- `max_retries`: số lần `Stop` hook chặn tối đa mỗi lượt khi check fail (mặc định `2`).

## 3. OpenSpec opt-in & thư viện `vendor/`

- Các nguồn `vendor/` (`superpowers`, `matt-pocock`, `ponytail`, `openspec`, `bmad-game-dev`, `skillrouter`) được gọi theo nhu cầu qua `route`, `search`, `read-skill`.
- OpenSpec tách hoàn toàn khỏi hook chặn edit, dùng chủ động cho module mới hoặc tính năng lớn qua:
  - `python devkit.py spec new <id>`
  - `python devkit.py spec validate <id>`
  - `python devkit.py spec archive <id> [--delete]`
  - `python devkit.py spec list`

## 4. Tự dọn rác (Auto-GC)

- Không tạo thư mục tạm trong cây dự án.
- Output kiểm tra ghi đè một file duy nhất `.git/universal-dev-kit/last-check.json` (cắt tối đa 32KB).
- Auto-GC tự xóa turn/session hết hạn và cắt `diagnostics.jsonl` tối đa 200 dòng.
- Dọn ngay lập tức bằng `python devkit.py clean`.
