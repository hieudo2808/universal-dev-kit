# Hook, quyền và bằng chứng kiểm thử

| Host | Cài đặt | Ngữ cảnh | Gác công cụ | Ghi nhận đồng ý | Stop |
|---|---|---|---|---|---|
| Claude Code | Plugin (`.claude-plugin/`, `hooks/hooks.json`, `skills/`) hoặc `install-user --hosts claude` | `SessionStart`, `UserPromptSubmit` | `Edit`, `Write`, `MultiEdit`, `NotebookEdit`, `Bash`, `PowerShell`; `PostToolUse` ghi audit lệnh shell | `UserPromptSubmit` đọc trường `prompt` | `block` khi chưa có verify hiện hành |
| Codex | `install-user --hosts codex`: `~/.codex/hooks.json`, `[features] hooks = true`, `~/.codex/AGENTS.md`, `~/.codex/skills/` | `SessionStart`, `UserPromptSubmit` | `apply_patch`, `Edit`, `Write` và các tên công cụ shell (`Bash`, `shell`, `exec_command`, `local_shell`, `unified_exec`, `shell_command`) | `UserPromptSubmit` | `block` |
| Antigravity | Adapter cấp project cũ (`init`) | `PreInvocation` | Như trước, không gác shell | `PreInvocation` | `continue` |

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
