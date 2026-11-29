# Hook, quyền và bằng chứng kiểm thử

| Host | Đăng ký trong project | Prompt | Công cụ sửa có cấu trúc | Stop |
|---|---|---|---|---|
| Codex | `.codex/hooks.json` và `.agents/skills/` | `UserPromptSubmit` thêm ngữ cảnh | Matcher `apply_patch`, `Edit`, `Write`. Đọc các đích trong patch LF/CRLF và `file_path`. | Trả `block` khi task có thay đổi hoặc có kiểm chứng thất bại. |
| Claude Code | `.claude/settings.json`, skill và `CLAUDE.md` | `UserPromptSubmit` thêm ngữ cảnh | Matcher `Edit`, `Write`, `MultiEdit`, `NotebookEdit`. Đọc `file_path` và `notebook_path`. | Trả `block` kèm hướng dẫn chạy kiểm chứng. |
| Antigravity | `.agents/hooks.json` và `.agents/skills/` | `PreInvocation` ở invocation đầu | Đọc đích `TargetFile` hoặc `Path` từ tool call, hỗ trợ hai nhóm tên công cụ đã quan sát trong định dạng payload. | Trả `continue` với payload ordinary stop. Dùng cờ continuation hoặc nhắc một lần theo conversation/task với payload cũ. |

Thử nghiệm hook chạy đúng command do installer sinh ra với payload mô phỏng.
Khi hook sửa file được gọi mà không đọc được đích hoặc trạng thái, adapter
trả từ chối cho công cụ đó. Hook prompt nhắc agent đọc `status` và mở hoặc
tiếp tục task. Hook Stop nhắc về kiểm chứng. `complete` và
`status --require-done` kiểm tra cả trace, manual và review.

## Phạm vi quyền

- Host phải nạp cấu hình project, hỗ trợ sự kiện và cho phép hook thực thi.
  Kiểm tra mục trust/hook approvals của app trước khi dùng. Với bản host
  bỏ qua sự kiện hoặc schema, skill và CLI vẫn có thể chạy trong project.
- Matcher kiểm soát đúng các công cụ đã liệt kê và đường dẫn trong Git
  worktree. Shell, MCP ghi file, Unity Editor, tiến trình ngoài, workspace
  khác và quyền sửa Git metadata nằm ngoài đường kiểm soát đó.
- Xác nhận qua terminal gắn quyết định với digest; review phiên độc lập dùng
  định danh người khai và artifact. Mức thẩm quyền do quyền Git/worktree và
  quy trình dự án xác định.
- Kiểm chứng phụ thuộc lệnh đã duyệt và chất lượng assertion của dự án. Với
  CI, chạy build/test thật và dùng required checks theo quyền của repository.
  Receipt trong Git metadata thuộc máy và worktree đã chạy.
- Kết quả test adapter cho Antigravity áp dụng cho các payload tương thích
  đã mô phỏng. Lịch phát sự kiện, trust và tên tool của bản IDE cài đặt phải
  được xác nhận bằng test trong IDE.

## Chạy lại kiểm thử

~~~powershell
python -B -m unittest discover -s tests -v
python -B devkit.py source-check
~~~

CI run 46228936426 và 46252164936 đều có Ubuntu 3.11 pass. Windows 3.10 và
macOS 3.12 đều fail trong bước unittest với log chi tiết bị GitHub API từ chối
ở quyền hiện tại. Exact failing test names chưa được lấy từ CI, vì vậy chưa có
cross-platform release pass claim. Local Windows 3.15 và domain fixtures là
bằng chứng riêng.

Suite gồm hồi quy policy, review record, lệnh kiểm chứng thật trong fixture Git,
adapter và payload compliance, cài đặt/di chuyển chế độ, clone/worktree,
shared runtime pinning và SkillRouter engine với Node. Máy test chạy Windows,
Python 3.15 và Node 24.20.
CI định nghĩa Windows, Ubuntu và macOS. Kết quả ở đây đến từ máy Windows.

Fixture Web, Unity và AI đã chạy qua `verify` và `complete`. Xem kết quả
cụ thể trong [acceptance matrix](acceptance.md). Bộ eval lexical của SkillRouter
đã qua ngưỡng CI upstream trên 62 prompt, với top-1 92% và top-3 98%.

Codex CLI có thêm ca kiểm tra thật bằng app-server chạy nền trong project
thử, với cấu hình và home tạm. `hooks/list` trả ba hook đã bật với trạng
thái untrusted và 0 lỗi hay cảnh báo. `skills/list` trả skill của repo với 0
lỗi. Hook cần bước duyệt của host trước khi chạy trong phiên chat.
Máy thử có Codex CLI 0.171.0-alpha.13.2 ở trạng thái chưa đăng nhập, chưa có
`claude` và `agy` trên PATH. Chưa có ca hội thoại đã đăng nhập phát hook
trên ba host. Xem [acceptance matrix](acceptance.md) để phân biệt rõ các
ca mô phỏng với ca BLOCKED do thiếu authenticated host runtime.

Ca kiểm thử còn lại cho từng host là mở project thử, cho phép hook của
project, xác minh prompt được hướng vào task, rồi thử sửa trước và sau
duyệt bằng công cụ có matcher. Sau một lần build thất bại, xác minh Stop
nhắc chạy lại và `status --require-done` giữ mã lỗi. Mở cùng worktree
trong host kế tiếp để kiểm tra việc tiếp tục task hiện tại.
