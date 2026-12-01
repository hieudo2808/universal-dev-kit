# Hook, quyền và bằng chứng kiểm thử

| App | Cài đặt | Ngữ cảnh | Gác công cụ | Ghi nhận đồng ý | Stop |
|---|---|---|---|---|---|
| Claude app (Code) | `install-user` ghi `~/.claude/settings.json` | `SessionStart`, `UserPromptSubmit` | `Edit`, `Write`, `MultiEdit`, `NotebookEdit`, `Bash`, `PowerShell`; `PostToolUse` ghi audit lệnh shell | `UserPromptSubmit` đọc trường `prompt` | `block` khi chưa có verify hiện hành |
| Codex app | `install-user` ghi `~/.codex/hooks.json` và `[features] hooks = true` | `SessionStart`, `UserPromptSubmit` | `apply_patch`, `Edit`, `Write` và tên công cụ shell (`Bash`, `shell`, `exec_command`, `local_shell`, `unified_exec`, `shell_command`) | `UserPromptSubmit` | `block` |
| Antigravity IDE | `install-user` tạo plugin `~/.gemini/config/plugins/universal-dev-kit/` với `hooks.json`, `udk_hook.py`, `rules/AGENTS.md`, `skills/`. Lệnh hook là `python udk_hook.py …` trên Windows, `python3` nơi khác (Antigravity không có trường lệnh theo hệ điều hành) | `PreInvocation` ở `invocationNum == 0`, trả `ephemeralMessage` | Công cụ sửa file và `run_command` (`toolCall.args.CommandLine`). Thao tác không bị chặn hiện trả `ask`; chốt `allow` hay `ask` sau khi có payload thật | `lastUserInput` (tài liệu trên mạng ghi là trường chung của mọi payload) | `continue` |

Lời duyệt chỉ được tính khi cả tin nhắn gồm các từ duyệt trong bộ từ cố định
(xem [workflow](workflow.md#duyệt-trong-chat)) và đến từ chat sở hữu task. Tin
nhắn chuyển tiếp từ session khác thường có thẻ hay tiền tố nên không khớp.

## Những gì hook bảo đảm và không bảo đảm

- Repo có `.udk-off` hoặc bị tắt bằng `config --disable-repo`: mọi công cụ được phép.
- Workspace chưa có Git: sửa file trong workspace và lệnh shell ghi file bị chặn cho
  tới khi `start` tạo repo cục bộ. File ngoài workspace, home, gốc ổ đĩa và thư mục
  hệ thống không bị gác.
- Workspace chứa nhiều repo: hook xác định repo theo file được sửa, hoặc theo lệnh
  `cd`/`Set-Location` ở đầu lệnh shell, và cuối lượt kiểm tra `git status` của từng repo.
- Trước khi được duyệt, công cụ sửa file chỉ ghi được vào spec đang mở và
  `checks.json`. Lệnh shell có mẫu ghi file phổ biến bị từ chối. Bộ nhận diện
  dựa trên mẫu, nên có thể bỏ sót lệnh ghi file ít gặp hoặc bị che giấu.
- Lệnh hay đường dẫn chạm nội bộ UDK luôn bị từ chối và ghi `tamper` vào
  `.git/universal-dev-kit/audit.jsonl`. `complete` đòi người dùng xem lại.
- Approval, xác nhận manual và human review được ký bằng khoá người dùng.
  Một tiến trình chạy code tuỳ ý với quyền người dùng vẫn có thể đọc khoá đó:
  đây là phát hiện, không phải cách ly.
- MCP ghi file, Unity Editor và tiến trình ngoài không qua hook trước khi chạy.
  Hook `Stop` vẫn phát hiện file trong repo bị đổi khi chưa có task được duyệt,
  nhưng chỉ sau khi đã đổi.
- Mỗi task gắn với một chat; chat khác không sửa được file trong repo cho tới khi
  người dùng xác nhận `takeover`.

## Kiểm thử

~~~powershell
python -B -m unittest discover -s tests -v
python -B devkit.py source-check
~~~

`tests/test_autoflow.py` phủ duyệt qua chat, gắn task với chat, kiểm tra cuối lượt, chữ ký, Fast Track, gác shell,
audit, validator OpenSpec, archive, bootstrap, cài đặt cấp user và lệnh hook dưới cmd, PowerShell.
Kết quả E2E trên host thật nằm trong [acceptance](acceptance.md).
