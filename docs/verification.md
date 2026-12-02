# Hook, quyền và bằng chứng kiểm thử

| App | Cài đặt | Ngữ cảnh | Chặn trước | Kiểm tra sau mỗi bước | Ghi nhận đồng ý | Stop |
|---|---|---|---|---|---|---|
| Claude app (Code) | `install-user` ghi `~/.claude/settings.json` | `SessionStart`, `UserPromptSubmit` | `Edit`, `Write`, `MultiEdit`, `NotebookEdit`; lệnh shell không bị xét trước | `PostToolBatch` trả `additionalContext` | `UserPromptSubmit` đọc `prompt` | `block` |
| Codex app | `install-user` ghi `~/.codex/hooks.json` và `[features] hooks = true` | `SessionStart`, `UserPromptSubmit` | `apply_patch`, `Edit`, `Write`; lệnh shell không bị xét trước | `PostToolUse` (mọi công cụ) trả `additionalContext`; Codex không có hook theo lượt nào báo được cho model | `UserPromptSubmit` | `block` |
| Antigravity IDE | `install-user` tạo plugin `~/.gemini/config/plugins/universal-dev-kit/` với `hooks.json`, `udk_hook.py`, `rules/AGENTS.md`, `skills/`. Lệnh hook là `python udk_hook.py …` trên Windows, `python3` nơi khác | `PreInvocation` ở `invocationNum == 0`, trả `ephemeralMessage` | Công cụ sửa file; `run_command` không bị xét trước. Thao tác không bị chặn trả `ask` | `PreInvocation` ở `invocationNum > 0` trả `ephemeralMessage` | `lastUserInput` | `continue` |

Lời duyệt chỉ được tính khi cả tin nhắn gồm các từ duyệt trong bộ từ cố định
(xem [workflow](workflow.md#duyệt-trong-chat)) và áp cho yêu cầu của task mà chat đó
đang làm. Tin nhắn chuyển tiếp từ session khác thường có thẻ hay tiền tố nên không khớp.

## Những gì hook bảo đảm và không bảo đảm

- Repo có `.udk-off` hoặc bị tắt bằng `config --disable-repo`: mọi công cụ được phép.
- Workspace chưa có Git: công cụ sửa file bị chặn trong workspace cho tới khi
  `start` tạo repo cục bộ; thay đổi qua shell được phát hiện bằng cách quét file
  sau mỗi bước. File ngoài workspace, home, gốc ổ đĩa và thư mục hệ thống không bị gác.
- Workspace chứa nhiều repo: công cụ sửa file được xét theo repo chứa file; sau mỗi
  bước và khi dừng, mọi repo con đều được kiểm tra.
- Repo nằm ngoài workspace mà agent động tới (sửa file bằng công cụ sửa, hoặc chạy lệnh
  shell có thư mục làm việc trong repo: `workdir` của Codex, `Cwd` của Antigravity) được
  kiểm tra từ lúc đó tới hết lượt. Mốc của repo được lấy ngay trước lần động tới đầu tiên.
  Công cụ shell của Claude không báo thư mục làm việc, nên với Claude chỉ công cụ sửa
  file thêm repo vào danh sách.
- Thư mục tạm của Codex cho chat không mở project (`~/Documents/Codex/...`) không bao
  giờ được `git init`; chỉ dẫn bảo agent làm việc trong thư mục dự án. `status` chạy
  ngoài repo Git trả IDLE kèm lời giải thích thay vì lỗi Git.
- Trước khi được duyệt, công cụ sửa file chỉ ghi được vào spec đang mở và
  `checks.json`. Lệnh shell không bị đoán trước; mọi thay đổi chúng gây ra (kể cả
  commit) được báo cho agent ngay ở bước sau. Thay đổi rồi hoàn tác trong cùng một
  bước, file trong `.gitignore` và file ngoài workspace thì không thấy.
- Công cụ sửa file không được sửa state của UDK, khoá hay cấu hình hook. Lệnh shell
  không bị xét theo chữ; thay đổi chúng gây ra được thấy ở bước sau.
- Approval và xác nhận check thủ công được ký bằng khoá người dùng.
  Một tiến trình chạy code tuỳ ý với quyền người dùng vẫn có thể đọc khoá đó:
  đây là phát hiện, không phải cách ly.
- MCP ghi file, Unity Editor và tiến trình ngoài không qua hook trước khi chạy.
  Kiểm tra sau mỗi bước vẫn thấy file trong repo bị đổi, nhưng chỉ sau khi đã đổi.
- Nhiều task mở song song. Hook không khoá: chat khác chỉ bị giữ lại một lần khi sửa
  file task khác vừa chạm, kèm tên task và chat đó, rồi agent hỏi người dùng. Hai chat
  cùng sửa một file vẫn có thể ghi đè nhau như hai người trên GitHub; UDK chỉ báo, không
  ngăn. Sửa qua lệnh shell không bị giữ lại.
- Hook không tự biết nó có còn được gọi hay không. Rule của mỗi app dặn agent báo người
  dùng khi thiếu dòng "Universal Dev Kit is active"; `devkit.py doctor` chạy thử lệnh hook
  đã cài; dữ liệu thiếu trường cần thiết được ghi vào `diagnostics.jsonl` và báo một lần.
  `doctor` chỉ chứng minh lệnh chạy được, không chứng minh app còn gọi tới nó.

## Kiểm thử

~~~powershell
python -B -m unittest discover -s tests -v
python -B devkit.py doctor
~~~

`tests/test_autoflow.py` phủ duyệt qua chat, task của từng chat, kiểm tra sau mỗi bước (kể cả các lệnh
`run_command` thật lấy từ transcript Antigravity trong `tests/fixtures/`), chữ ký, Fast Track,
validator OpenSpec, archive, bootstrap, cài đặt cấp user và lệnh hook dưới cmd, PowerShell.
Kết quả E2E trên host thật nằm trong [acceptance](acceptance.md).
