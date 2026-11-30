# Universal Dev Kit

Một quy trình phát triển dùng chung cho ba app desktop: **Claude app (tab Code),
Codex app và Antigravity IDE**. Cài một lần ở cấp user, sau đó mọi repo Git đều tự
dùng quy trình mà không cần nhắc: agent tự phân loại yêu cầu, viết spec, xin duyệt
trong chat, triển khai, kiểm chứng, lưu bằng chứng và archive.

## Cài đặt

Cần Python 3.10+ và Git. Node 20+ cho launcher của plugin và cho `search`.

Clone repo về một chỗ cố định (hook trỏ vào bản clone này), rồi chạy:

~~~powershell
python devkit.py install-user
~~~

Mặc định cài cho cả ba app; chọn riêng bằng `--hosts claude,codex,antigravity`.
Gỡ bằng `install-user --remove`. Mọi mục được đánh dấu và gỡ sạch, các mục của
bạn giữ nguyên.

| App | Hook | Chỉ dẫn |
|---|---|---|
| Claude app (Code) | `~/.claude/settings.json` | `~/.claude/rules/universal-dev-kit.md` |
| Codex app | `~/.codex/hooks.json`, `[features] hooks = true` trong `~/.codex/config.toml` | khối trong `~/.codex/AGENTS.md` và `~/.agents/AGENTS.md` |
| Antigravity IDE | plugin `~/.gemini/config/plugins/universal-dev-kit/` (gồm `hooks.json`, `rules/AGENTS.md`, `skills/`) | `rules/AGENTS.md` của plugin |

Claude và Codex dùng skill chung ở `~/.agents/skills/universal-dev-kit`; Antigravity
không đọc thư mục đó nên plugin mang theo skill riêng. Lệnh hook bắt đầu bằng
`python` không nháy và không có dấu nháy nào trên Windows, vì `cmd /c` và
PowerShell không chạy được lệnh có token đầu bị bọc nháy. Sau khi cài, khởi
động lại từng app và trust hook khi app hỏi (Codex và Antigravity hỏi riêng cho
hook mới). Tắt UDK cho chính repo của kit nếu bạn sửa nó:
`python devkit.py config --disable-repo .`

**Cách khác cho Claude và Codex: plugin.** Repo có sẵn `.claude-plugin/` (Claude)
và `.codex-plugin/` cùng `.agents/plugins/marketplace.json` (Codex). Hai plugin
dùng chung launcher `hooks/udk-hook.js` qua `node -e`, nên chạy được dưới cmd,
PowerShell và shell POSIX. Thêm marketplace từ repo GitHub trong app rồi cài
`universal-dev-kit`. Đừng bật cả plugin lẫn `install-user` cho cùng một app.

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
   dừng). `start` dò lệnh kiểm chứng từ project (Node, pytest, cargo, go, dotnet;
   Unity được nhắc cấu hình) và ghi vào `checks.json`. Với Node, trình chạy lấy từ
   `config --node-runner`, rồi trường `packageManager`, rồi lockfile; không có gì thì
   dùng `pnpm`. Đặt `python devkit.py config --node-runner pnpm` để luôn dùng pnpm.
3. **Spec.** OpenSpec: proposal, design, delta spec (`## ADDED/MODIFIED/REMOVED
   Requirements`, SHALL/MUST, scenario WHEN/THEN), `tasks.md`, `trace.json`.
   `validate` kiểm tra cấu trúc theo luật OpenSpec.
4. **Duyệt trong chat.** `request-approval` lưu digest của gói spec + plan + checks
   và in mã ngắn. Hook `UserPromptSubmit` (do host chạy, không phải agent) chỉ ghi
   nhận khi **cả tin nhắn** chỉ gồm từ duyệt: "duyệt", "đồng ý", "ok duyệt nhé",
   "approve", "lgtm", "làm theo đề xuất"…, có thể kèm mã. "Mình sẽ duyệt sau",
   "duyệt phần nào?", "không duyệt" hay câu có dấu hỏi đều không tính, và yêu cầu
   vẫn chờ. Gói thay đổi sau khi trình bày thì approval không được ghi.
   Lời duyệt được ký bằng khoá riêng ở `~/.universal-dev-kit/secret`.
5. **Mỗi task thuộc một cuộc chat.** Lệnh `devkit.py` đầu tiên sau `start` gắn task
   với ID phiên của chat đó. Chat khác trong cùng worktree chỉ đọc được; lời duyệt
   từ chat khác không được tính. Muốn chuyển task sang chat mới (ví dụ sau `/clear`)
   thì chạy `takeover ID` và xác nhận trong chat mới.
6. **Triển khai, commit, `verify`, `evidence`, `complete`.** Manual check và human
   review cũng xác nhận qua chat. `status --require-done` phải trả 0 trước khi báo DONE.
7. **`archive`.** Gộp delta vào `openspec/specs/<capability>/spec.md` và chuyển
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
- Cuối mỗi lượt, hook `Stop` so `git status` với lúc bạn gửi tin nhắn. File đổi
  trong lượt mà không có task được duyệt (lọt qua công cụ hook không gác được) sẽ
  chặn agent dừng cho tới khi nó hoàn tác, mở task hoặc báo rằng bạn tự sửa.
- Trên Antigravity, thao tác UDK không chặn hiện trả `ask`. Tài liệu đi kèm bản
  1.107 ghi `allow` là tự cho phép, còn tài liệu trên mạng ghi `allow` là nhường
  cho chính sách mặc định. Sẽ chốt sau khi ghi payload thật trên máy.
- **UDK là rào chắn quy trình, không phải sandbox.** Nó chống agent hấp tấp, quên
  quy trình hoặc hiểu nhầm câu nói của bạn. Một tiến trình cố tình chạy code tuỳ ý
  với quyền của bạn vẫn đọc được khoá và lách được mẫu chặn shell. Muốn chặn
  tuyệt đối cần sandbox hoặc quyền của host.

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
