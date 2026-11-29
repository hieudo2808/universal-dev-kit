# Universal Dev Kit

Một quy trình phát triển dùng chung cho **Claude Code và Codex** (Antigravity giữ
adapter cũ, chưa kiểm trên host thật). Cài một lần ở cấp user, sau đó mọi repo Git
đều tự dùng quy trình mà không cần nhắc: agent tự phân loại yêu cầu, viết spec,
xin duyệt trong chat, triển khai, kiểm chứng, lưu bằng chứng và archive.

## Cài đặt

Cần Python 3.10+, Git, Node 20+ (cho `search`).

**Claude Code (plugin):**

~~~text
/plugin marketplace add hieudo2808/universal-dev-kit
/plugin install universal-dev-kit@universal-dev-kit
~~~

Hoặc dùng bản clone cục bộ khi phát triển: `claude --plugin-dir D:\path\to\universal-dev-kit`.

**Codex (cấp user):**

~~~powershell
python devkit.py install-user --hosts codex
~~~

Lệnh này ghi `~/.codex/hooks.json`, bật `[features] hooks = true` trong
`~/.codex/config.toml`, thêm khối chỉ dẫn vào `~/.codex/AGENTS.md` và skill vào
`~/.codex/skills/`. Gỡ bằng `--remove`. Máy không dùng plugin Claude có thể chạy
`install-user --hosts claude` (đừng bật cả hai).

**Cấu hình một lần:**

~~~powershell
python devkit.py config --owner <github-owner-của-bạn>
~~~

Repo có remote thuộc owner này (hoặc không có remote) sẽ commit `openspec/` và
`.universal-dev-kit/checks.json`. Repo của người khác giữ các file đó cục bộ qua
`.git/info/exclude`. Tắt cho một repo: tạo file `.udk-off` ở gốc repo hoặc chạy
`config --disable-repo PATH`.

Project đã cài theo kiểu cũ (`init`) chạy `python devkit.py migrate PROJECT` để gỡ
adapter cấp project, giữ nguyên spec, trạng thái và `checks.json`.

## Agent tự làm gì

| Bậc | Khi nào | Luồng |
|---|---|---|
| Trả lời | Hỏi đáp, giải thích, đọc code | Trả lời luôn, không tạo task |
| Fast Track | ≤ ~30 dòng, không đổi API/schema, không migration, không đụng auth/bảo mật/CI/lockfile | `start --fast-track --risk low`, điền `change.md`, `self-approve --reason`, verify. Vượt phạm vi thì `verify` từ chối và agent phải xin duyệt |
| Đầy đủ | Còn lại | Spec OpenSpec, `request-approval`, **dừng chờ bạn trả lời trong chat** |

1. **Khởi động.** Hook `SessionStart` và `UserPromptSubmit` đưa chỉ dẫn, đường dẫn
   CLI và pha hiện tại vào ngữ cảnh mỗi session.
2. **Bắt đầu task.** `start` tạo branch `udk/<task>`. Nếu worktree đang có thay
   đổi chưa commit, agent hỏi bạn (stash, mang theo bằng `--carry-changes`, hay
   dừng). `start` dò lệnh kiểm chứng từ project (npm/pnpm/yarn, pytest, cargo, go,
   dotnet; Unity được nhắc cấu hình) và ghi vào `checks.json`.
3. **Spec.** OpenSpec: proposal, design, delta spec (`## ADDED/MODIFIED/REMOVED
   Requirements`, SHALL/MUST, scenario WHEN/THEN), `tasks.md`, `trace.json`.
   `validate` kiểm tra cấu trúc theo luật OpenSpec.
4. **Duyệt trong chat.** `request-approval` lưu digest của gói spec + plan + checks
   và in mã ngắn. Tin nhắn **kế tiếp** của bạn có "duyệt", "đồng ý", "approve",
   "yes"… thì hook `UserPromptSubmit` (do host chạy, không phải agent) ghi nhận và
   ký bằng khoá riêng của bạn ở `~/.universal-dev-kit/secret`. "ok" đứng một mình
   không tính. Câu trả lời khác sẽ rút yêu cầu. Gói thay đổi sau khi trình bày thì
   approval không được ghi.
5. **Triển khai, commit, `verify`, `evidence`, `complete`.** Manual check và human
   review cũng xác nhận qua chat. `status --require-done` phải trả 0 trước khi báo DONE.
6. **`archive`.** Gộp delta vào `openspec/specs/<capability>/spec.md` và chuyển
   change vào `openspec/changes/archive/YYYY-MM-DD-<id>/`. Merge, push, PR luôn hỏi bạn.

## Mức bảo vệ thực tế

- Edit/Write và lệnh shell (Bash/PowerShell) đều qua hook `PreToolUse`. Trước khi
  được duyệt, các mẫu ghi file phổ biến qua shell (`>`, `tee`, `sed -i`,
  `Set-Content`, `rm`, `git checkout --`, `npm install`, `python -c open(...)`…)
  bị chặn; lệnh đọc, test, build và CLI của UDK vẫn chạy.
- Lệnh chạm vào nội bộ UDK (state, khoá, audit log, `devkit.py hook`, `import udk`)
  luôn bị chặn và ghi vào `.git/universal-dev-kit/audit.jsonl`. Có ghi nhận như vậy
  trong task thì `complete` đòi bạn xác nhận trong chat.
- State bị sửa tay sẽ mất chữ ký và quay về pha chờ duyệt.
- Đây là **chặn lối thông thường cộng phát hiện**, không phải sandbox: một tiến
  trình chạy code tuỳ ý với quyền của bạn vẫn có thể đọc khoá và giả mạo. Muốn
  chặn tuyệt đối cần sandbox hoặc quyền của host.

## Tìm skill

~~~powershell
python devkit.py route implement
python devkit.py search "grilling requirement decisions" --stage clarify
python devkit.py read-skill matt-pocock:skills/productivity/grilling/SKILL.md
~~~

Mọi guide trong `route` đều tìm được bằng `search`. Nguồn bundled: superpowers,
matt-pocock skills, ponytail, OpenSpec (schemas, docs), BMad Game Dev (QA và
playtest cho Unity), SkillRouter (engine tìm kiếm). Xem
[pin và SHA-256](sources.lock.json), [giấy phép](THIRD_PARTY_NOTICES.md),
[hợp đồng workflow](docs/workflow.md), [ma trận kiểm chứng](docs/verification.md).

## Phát triển

~~~powershell
python -B -m unittest discover -s tests
python devkit.py source-check
~~~
