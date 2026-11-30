# Hook, quyền và bằng chứng kiểm thử

| App | Cài đặt | Ngữ cảnh | Gác công cụ | Ghi nhận đồng ý | Stop |
|---|---|---|---|---|---|
| Claude app (Code) | `install-user` ghi `~/.claude/settings.json`; hoặc plugin `.claude-plugin/` với `hooks/hooks.json` | `SessionStart`, `UserPromptSubmit` | `Edit`, `Write`, `MultiEdit`, `NotebookEdit`, `Bash`, `PowerShell`; `PostToolUse` ghi audit lệnh shell | `UserPromptSubmit` đọc trường `prompt` | `block` khi chưa có verify hiện hành |
| Codex app | `install-user` ghi `~/.codex/hooks.json` và `[features] hooks = true`; hoặc plugin `.codex-plugin/` với `hooks/codex-hooks.json` | `SessionStart`, `UserPromptSubmit` | `apply_patch`, `Edit`, `Write` và tên công cụ shell (`Bash`, `shell`, `exec_command`, `local_shell`, `unified_exec`, `shell_command`) | `UserPromptSubmit` | `block` |
| Antigravity IDE | `install-user` tạo plugin `~/.gemini/config/plugins/universal-dev-kit/` với `hooks.json`, `udk_hook.py`, `rules/`, `skills/` | `PreInvocation` ở `invocationNum == 0`, trả `ephemeralMessage` | Công cụ sửa file và `run_command` (`toolCall.args.CommandLine`). Thao tác không bị chặn trả `ask`, không trả `allow` | Tài liệu `PreInvocation` không có trường nội dung tin nhắn. UDK đọc `lastUserInput`/`userInput`/`prompt` nếu có; nếu không, yêu cầu được giữ nguyên và dự phòng là `approve` ở terminal tích hợp | `continue` |

Lời duyệt chỉ được tính khi tin nhắn dài tối đa 200 ký tự và không mang dấu hiệu
được chèn bởi session khác, tác vụ tự động hay hệ thống (thẻ `<...>`,
`[system ...]`, "message from", "teammate", "subagent", …). Đây là heuristic:
một tin nhắn chuyển tiếp không có các dấu hiệu đó vẫn có thể lọt.

## Những gì hook bảo đảm và không bảo đảm

- Ngoài repo Git, hoặc repo có `.udk-off`, mọi công cụ được phép.
- Trước khi được duyệt, công cụ sửa file chỉ ghi được vào spec đang mở và
  `checks.json`. Lệnh shell có mẫu ghi file phổ biến bị từ chối. Bộ nhận diện
  dựa trên mẫu, nên có thể bỏ sót lệnh ghi file ít gặp hoặc bị che giấu.
- Lệnh hay đường dẫn chạm nội bộ UDK luôn bị từ chối và ghi `tamper` vào
  `.git/universal-dev-kit/audit.jsonl`. `complete` đòi người dùng xem lại.
- Approval, xác nhận manual và human review được ký bằng khoá người dùng.
  Một tiến trình chạy code tuỳ ý với quyền người dùng vẫn có thể đọc khoá đó:
  đây là phát hiện, không phải cách ly.
- MCP ghi file, Unity Editor và tiến trình ngoài nằm ngoài hook; dùng quyền
  của host cho các công cụ đó.

## Kiểm thử

~~~powershell
python -B -m unittest discover -s tests -v
python -B devkit.py source-check
~~~

`tests/test_autoflow.py` phủ duyệt qua chat, chữ ký, Fast Track, gác shell,
audit, validator OpenSpec, archive, bootstrap, cài đặt cấp user và file plugin.
Kết quả E2E trên host thật nằm trong [acceptance](acceptance.md).
