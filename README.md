# Universal Dev Kit

Bộ công cụ dùng chung cho ba app desktop: **Claude app (tab Code), Codex app và Antigravity IDE**.
Cài một lần ở cấp user — mọi dự án đều được tự động kiểm tra chất lượng theo cấu hình riêng (`.udk.json`), có chốt bảo vệ nhẹ, tự dọn rác triệt để, và tận dụng thư viện hướng dẫn chuẩn (`vendor/`) + OpenSpec opt-in cho module mới / việc lớn.

## Triết lý hoạt động

- **Đi thẳng mặc định:** Không chặn edit trước khi sửa, không bắt viết spec hay duyệt rườm rà cho việc nhỏ.
- **Hook `Stop` chỉ chạy khi lượt chat có sửa file:** Hỏi đáp thuần túy (0 file đổi) luôn trả về ngay lập tức, không bao giờ hiện bong bóng hook hay che câu trả lời.
- **Cấu hình một file `.udk.json` ngay tại root dự án:** Tách rõ lệnh nhanh (`on_stop`) và lệnh nặng (`on_demand`), hỗ trợ `probe_paths` tự dọn và `guard` chống sửa lan vượt phạm vi.
- **Tận dụng `vendor/` & OpenSpec đúng chỗ:** Giữ nguyên cả 6 nguồn (`superpowers`, `matt-pocock`, `ponytail`, `openspec`, `bmad-game-dev`, `skillrouter`) cho các bài toán cần đào sâu hoặc xây dựng module mới.
- **Tự dọn triệt để:** Không xả file tạm ra cây dự án, giới hạn dung lượng log, auto-GC theo TTL cho `.git/universal-dev-kit/` và `~/.universal-dev-kit/`.

## Cài đặt

Cần Python 3.10+ và Git. Node 20+ chỉ cần cho lệnh `search`.

~~~powershell
python devkit.py install-user
python devkit.py doctor
~~~

Lệnh `install-user` tự đăng ký hook và cài **7 skill lõi từ `vendor/`** ở cấp user (`~/.agents/skills/` cho Codex & Antigravity, `~/.claude/skills/` cho Claude — không đụng vào thư mục dự án): `grilling`, `brainstorming`, `writing-plans`, `systematic-debugging`, `verification-before-completion`, `ponytail`, `ponytail-review`. Chọn app cụ thể bằng `--hosts claude,codex,antigravity`. Gỡ sạch bằng `python devkit.py install-user --remove`.
Tắt UDK cho một repo cụ thể: tạo file `.udk-off` ở gốc repo hoặc chạy `python devkit.py config --disable-repo PATH`.

## Cấu hình dự án (`.udk.json`)

Chạy một lần trong dự án để tự dò stack và sinh file mẫu tại root:

~~~powershell
python devkit.py init
~~~

Ví dụ `.udk.json`:

~~~json
{
  "probe_paths": [".udk-probe/**"],
  "guard": { "max_files": 5, "max_lines": 150 },
  "on_stop": [
    { "id": "typecheck", "cmd": ["pnpm", "run", "typecheck"], "timeout": 30 },
    { "id": "lint", "cmd": ["pnpm", "run", "lint"], "timeout": 30 }
  ],
  "on_demand": [
    { "id": "test", "cmd": ["pnpm", "test"], "timeout": 300 },
    { "id": "build", "cmd": ["pnpm", "build"], "timeout": 600 }
  ]
}
~~~

- **`on_stop`**: tự chạy ở hook `Stop` khi lượt đó có sửa file (có thể thêm `"match": ["**/*.ts"]` tùy chọn). Cache theo hash file đổi, tối đa 2 lần retry khi lỗi.
- **`on_demand`**: test đầy đủ, build nặng — hook không bao giờ tự chạy; gọi tay khi cần qua `python devkit.py check --full` hoặc `python devkit.py check --id test`.
- **`probe_paths`**: vùng tạo script chẩn đoán riêng của dự án (tự ghi vào `.git/info/exclude` và tự xóa sạch khi kết thúc turn).
- **`guard`**: cảnh báo 1 lần nếu một lượt sửa vượt ngưỡng file/dòng mà chưa xác nhận phạm vi (đặt `"guard": false` để tắt).

## Lệnh CLI chính

| Lệnh | Mục đích |
|---|---|
| `python devkit.py init [--force]` | Tạo `.udk.json` ở root dự án từ auto-detect |
| `python devkit.py check [--full \| --id NAME]` | Chạy lệnh kiểm tra `on_stop` hoặc cả `on_demand` |
| `python devkit.py clean [--repo-only]` | Dọn toàn bộ state tạm, cache và dữ liệu cũ |
| `python devkit.py spec new\|validate\|archive\|list` | OpenSpec opt-in cho module mới / tính năng lớn |
| `python devkit.py route <stage>` | Xem guide theo giai đoạn (`clarify`, `design`, `plan`, `implement`, `debug`, `review`, `resume`, `unity`) |
| `python devkit.py search "<query>"` | Tìm skill trong `vendor/` và skill cục bộ |
| `python devkit.py read-skill <id>` | Đọc nội dung skill |
| `python devkit.py doctor` | Kiểm tra runtime, SHA-256 `vendor/`, và self-test hook cả 3 app |

## Phát triển & kiểm thử

~~~powershell
python -B -m unittest discover -s tests
python devkit.py doctor
~~~
