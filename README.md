# Universal Dev Kit

Một repo Git cho **Codex, Claude Code và Google Antigravity IDE**. Ba app dùng cùng
đặc tả, trạng thái task và bằng chứng kiểm chứng khi mở cùng project và worktree.
Kit dùng Python chuẩn và Git. Chín bản nguồn đầy đủ nằm trực tiếp trong
[vendor/](vendor/), ghim theo commit và SHA-256 của từng cây source. Clone xong
có thể đọc và tìm kiếm ngay trên đĩa hoặc duyệt file trên GitHub.

## Bắt đầu trên Windows

Chạy từ thư mục kit đã clone. Cần Git, Python 3.10+ và app bạn muốn dùng.
Thay đường dẫn ví dụ bằng đường dẫn Git repo của bạn.

~~~powershell
python devkit.py doctor
python devkit.py init 'E:\path\to\project'
~~~

`init` mặc định tạo cấu hình cấp project cho cả ba app. Chọn một tập con bằng
`--hosts codex,claude` hoặc dùng `--no-hooks`. Mở project trong app, tin cậy project
và duyệt hook theo cơ chế của app khi cần. Khi cập nhật kit, chạy lại `init`.
Kit giữ nội dung cấu hình hiện có. Lệnh `uninstall` gỡ các mục kit quản lý và giữ
lại đặc tả cùng cấu hình kiểm chứng của project.

## Thực hiện một task

Chạy từ thư mục gốc project, bằng script kit đã đặt trong project.

~~~powershell
python .universal-dev-kit/devkit.py start inventory-filter
python .universal-dev-kit/devkit.py status
~~~

1. Yêu cầu agent làm rõ quyết định quan trọng bằng `grilling` và điền
   `openspec/changes/inventory-filter/`. Kit tạo proposal, design, tasks và spec
   delta từ mẫu OpenSpec. Với spec hiện có, dùng `start ID --spec PATH`.
2. Duyệt thiết kế trong terminal của bạn. Xem spec hiện tại rồi gõ đúng ID task
   ở lời nhắc. Trạng thái duyệt gắn với nội dung spec.

   ~~~powershell
   python .universal-dev-kit/devkit.py approve inventory-filter
   ~~~

3. Agent triển khai theo task list. Đổi app bằng cách mở cùng worktree và yêu
   cầu đọc `status` và spec. Khi đổi thiết kế hoặc yêu cầu, quay lại bước duyệt.
4. Chạy kiểm chứng sau thay đổi cuối cùng, rồi bàn giao.

   ~~~powershell
   python .universal-dev-kit/devkit.py verify
   python .universal-dev-kit/devkit.py complete
   python .universal-dev-kit/devkit.py status --require-done
   ~~~

Đặt lệnh thật của project trong `.universal-dev-kit/checks.json` trước khi mở task.
Kit chạy từng lệnh từ thư mục gốc Git. Ví dụ cho repo đã có script tương ứng
và một tiêu chí cần xem thủ công:

~~~json
{
  "commands": [["pnpm", "run", "build"], ["pnpm", "run", "test"]],
  "manual": ["HUD 1080p và 4K"]
}
~~~

Với ví dụ trên, sau khi có bằng chứng kiểm tra HUD, người dùng chạy
`complete --accept "HUD 1080p và 4K"` trong terminal. Với nhiều mục thủ công,
dùng `--accept` một lần cho mỗi mục. Với Unity, dùng lệnh kiểm tra chạy nền đã
được repo cho phép và áp dụng Save Gate, yêu cầu ảnh hoặc playtest của repo.

Kết quả `DONE` mất hiệu lực khi đổi commit, sửa file được theo dõi, thêm file
chưa được Git bỏ qua hoặc đổi cấu hình kiểm tra. Chạy lại `verify` trên phiên
bản muốn bàn giao. Trạng thái cục bộ độc lập cho mỗi worktree.

Nếu huỷ task, chạy `cancel ID` trong terminal. Kit giữ mã nguồn và đặc tả.
Mỗi lệnh kiểm chứng có thời hạn mặc định 900 giây. Đặt `timeout_seconds` trong
`checks.json` nếu project cần thời hạn khác.

## Nguồn và workflow có sẵn

~~~powershell
python devkit.py sources
python devkit.py route clarify
python devkit.py route unity
python devkit.py skills matt-pocock
python devkit.py skill matt-pocock grilling
python devkit.py assets gsd --kind workflow
~~~

Kit tự tạo cấu trúc đặc tả theo OpenSpec và điều phối qua một skill chung.
Lệnh `route` nối nguồn của Superpowers, Matt Pocock, Ponytail, Spec Kit,
GSD, BMad và SkillRouter vào từng bước. Duyệt toàn bộ workflow, script, hook,
CLI và tài liệu upstream trực tiếp dưới [vendor/](vendor/), hoặc dùng `assets`
để liệt kê theo loại. Ví dụ, nội dung skill `grilling` nằm ở
[vendor/matt-pocock/skills/productivity/grilling/SKILL.md](vendor/matt-pocock/skills/productivity/grilling/SKILL.md).

CLI và dịch vụ tùy chọn của upstream có thể cần runtime hoặc dependency riêng
khi bạn chạy chúng. `route discover` chỉ dẫn tới tài liệu SkillRouter.
Xem [phiên bản](sources.lock.json) và [giấy phép từng nguồn](THIRD_PARTY_NOTICES.md).

## Phạm vi kiểm chứng

- Hook trước khi ghi chặn các công cụ sửa file có cấu trúc của mỗi app khi
  chưa duyệt. Shell, MCP có quyền ghi hoặc tiến trình khác có thể nằm ngoài
  đường gọi đó. Quyền ghi và sandbox do app quản lý.
- Hook kết thúc đưa thông báo kiểm chứng trở lại chat. Dùng
  `status --require-done` để quyết định có đủ bằng chứng bàn giao hay chưa.
  Trên CI, cấu hình các lệnh build/test thành required checks để chặn merge.
  Trạng thái worktree trên máy không tự truyền sang CI.
- Duyệt trong terminal và dấu vết xác minh là kiểm soát quy trình cục bộ.
  Tiến trình có toàn quyền với repo và Git có thể sửa trạng thái hoặc lệnh.
  Muốn cưỡng chế chặt hơn, giữ repo chỉ đọc lúc duyệt và giới hạn quyền đổi
  cấu hình kiểm chứng ở CI.
- Bộ test kiểm tra định dạng hook và chạy payload giả lập. Cần kiểm tra thêm
  việc nhận sự kiện và trust trong từng app thật trước khi dùng làm quy tắc
  bắt buộc cho team.

## Kiểm tra repo kit

~~~powershell
python -B -m unittest discover -s tests
python devkit.py source-check
~~~
