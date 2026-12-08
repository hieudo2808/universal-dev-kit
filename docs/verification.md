# Hook theo từng app

| App | Cài đặt | Ngữ cảnh đầu lượt | Chặn trước (`PreToolUse`) | Sau bước (`step`) | Khi dừng (`Stop`) |
|---|---|---|---|---|---|
| Claude app (Code) | `~/.claude/settings.json`, `~/.claude/rules/universal-dev-kit.md` | `SessionStart`, `UserPromptSubmit` | File nhạy cảm & lệnh shell phá hủy | `PostToolBatch` (blast-radius guard) | Dọn probe + chạy `on_stop` nếu lượt có sửa file (`block`) |
| Codex app | `~/.codex/hooks.json`, `~/.codex/config.toml`, `AGENTS.md` | `SessionStart`, `UserPromptSubmit` | File nhạy cảm & lệnh shell phá hủy | `PostToolUse` (blast-radius guard) | Dọn probe + chạy `on_stop` nếu lượt có sửa file (`block`) |
| Antigravity IDE | `~/.gemini/config/plugins/universal-dev-kit/` | `PreInvocation` (`invocationNum == 0`) | File nhạy cảm & lệnh shell phá hủy | `PreInvocation` (`invocationNum > 0`) | Dọn probe + chạy `on_stop` nếu lượt có sửa file (`continue`) |

## Tự kiểm tra (`python devkit.py doctor`)

`doctor` chạy trực tiếp lệnh hook đã cài của từng app trong một repo tạm với 4 phép thử:
1. Prompt đầu lượt trả về ngữ cảnh UDK.
2. Sửa file nhạy cảm (`.claude/settings.json`) bị `deny`.
3. Sửa file dự án thông thường (`app.txt`) được cho qua.
4. `Stop` khi không sửa file trả `allow` (không bao giờ chặn câu hỏi đọc/giải thích).
