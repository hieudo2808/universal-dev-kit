# Universal Dev Kit

Một quy trình phát triển dùng chung cho ba app desktop: **Claude app (tab Code),
Codex app và Antigravity IDE**. Cài một lần ở cấp user, sau đó mọi dự án đều tự
dùng quy trình mà không cần nhắc: agent tự phân loại yêu cầu, viết spec, xin duyệt
trong chat, triển khai, kiểm chứng, hoàn tất và archive.

## Cài đặt

Cần Python 3.10+ và Git. Node 20+ chỉ cần cho `search`.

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

**Cấu hình một lần:**

~~~powershell
python devkit.py config --owner <github-owner-của-bạn>
~~~

Repo có remote thuộc owner này (hoặc không có remote) sẽ commit `openspec/` và
`.universal-dev-kit/checks.json`. Repo của người khác giữ các file đó cục bộ qua
`.git/info/exclude`. Tắt cho một repo: tạo file `.udk-off` ở gốc repo hoặc chạy
`config --disable-repo PATH`.

## Agent tự làm gì

| Bậc | Khi nào | Luồng |
|---|---|---|
| Trả lời | Hỏi đáp, giải thích, đọc code | Trả lời luôn, không tạo task |
| Fast Track (mặc định) | Đa số thay đổi rõ ý, rủi ro low hoặc normal | `start --fast-track --risk low|normal`, điền `change.md`, `request-approval`, chờ bạn duyệt, verify. Thay đổi nhỏ rủi ro low có thể tự duyệt |
| Đầy đủ | Rủi ro cao, nhiều capability, hoặc bạn muốn xem thiết kế | Spec OpenSpec, `request-approval`, **dừng chờ bạn trả lời trong chat** |

1. **Khởi động.** Hook `SessionStart` và `UserPromptSubmit` đưa chỉ dẫn, đường dẫn
   CLI và pha hiện tại vào ngữ cảnh mỗi session.
2. **Bắt đầu task.** Thư mục chưa có Git thì `start` tự `git init` một repo chỉ
   nằm trên máy (không remote, không push), commit một bản chụp các file hiện có, bỏ
   qua thư mục sinh ra như `node_modules`, `dist`, `.venv` qua `.git/info/exclude`.
   `start` từ chối với thư mục home, gốc ổ đĩa, thư mục hệ thống, thư mục chứa nhiều
   repo, hoặc thư mục quá lớn (trên 5000 file hay 200 MB) và hỏi bạn. Workspace chứa
   nhiều repo (ví dụ `D:\Code`) thì mỗi lần sửa được xét theo repo chứa file đó.
   `start` ở nguyên nhánh hiện tại, không đụng thay đổi chưa commit. Nó dò lệnh kiểm chứng từ project (Node, pytest, cargo, go, dotnet;
   Unity được nhắc cấu hình), ghi vào `.universal-dev-kit/checks.json`, rồi chép sang
   `checks.json` riêng của task trong thư mục spec. Với Node, trình chạy lấy từ
   `config --node-runner`, rồi trường `packageManager`, rồi lockfile; không có gì thì
   dùng `pnpm`. Đặt `python devkit.py config --node-runner pnpm` để luôn dùng pnpm.
3. **Spec.** OpenSpec: proposal, design, delta spec (`## ADDED/MODIFIED/REMOVED
   Requirements`, SHALL/MUST, scenario WHEN/THEN), `tasks.md`; Fast Track chỉ cần
   `change.md`. `validate` kiểm tra cấu trúc theo luật OpenSpec.
4. **Duyệt trong chat.** `request-approval` lưu digest của gói spec + plan + checks
   và in mã ngắn. Hook `UserPromptSubmit` (do host chạy, không phải agent) chỉ ghi
   nhận khi **cả tin nhắn** chỉ gồm từ duyệt: "duyệt", "đồng ý", "ok duyệt nhé",
   "approve", "lgtm", "làm theo đề xuất"…, có thể kèm mã. "Mình sẽ duyệt sau",
   "duyệt phần nào?", "không duyệt" hay câu có dấu hỏi đều không tính, và yêu cầu
   vẫn chờ. Gói thay đổi sau khi trình bày thì approval không được ghi.
   Lời duyệt được ký bằng khoá riêng ở `~/.universal-dev-kit/secret`.
5. **Nhiều task song song.** Mỗi chat làm task nó gọi tên gần nhất; `status` và hook
   cho biết task nào đang được app và chat nào làm. Không chat nào bị chặn, mỗi task chỉ
   kiểm tra file của chính nó. Khi hai task đụng cùng file, lần sửa đầu bị giữ lại một
   lần để agent hỏi bạn. Tiếp tục task ở chat mới: chạy lệnh bất kỳ với `--task ID`.
6. **Triển khai, commit, `verify`, `complete`.** Check thủ công (kể cả review độc lập
   và nghiệm thu rủi ro cao) xác nhận qua chat. `status --require-done` phải trả 0 trước
   khi báo DONE.
7. **`archive`.** Gộp delta vào `openspec/specs/<capability>/spec.md` và chuyển
   change vào `openspec/changes/archive/YYYY-MM-DD-<id>/`. Merge, push, PR luôn hỏi bạn.

## Mức bảo vệ thực tế

UDK có hai lớp:

- **Chặn trước, chỉ ở chỗ chắc chắn.** Công cụ sửa file (Edit, Write, `apply_patch`,
  `write_to_file`…) báo rõ đường dẫn, nên bị chặn trước theo repo chứa file khi chưa
  có task được duyệt. Lệnh shell không bị đoán xem sẽ ghi gì.
- **Phát hiện sau mỗi bước.** Sau mỗi lượt gọi công cụ (Claude `PostToolBatch`,
  Codex `PostToolUse`, Antigravity `PreInvocation` từ lần gọi model thứ hai), hook so
  `git status` (kể cả HEAD, để thấy commit) của mọi repo trong workspace với lúc bạn
  gửi tin nhắn. File đổi mà không có task được duyệt được báo ngay cho agent kèm danh
  sách, dù thay đổi đến từ lệnh shell, `git -C`, đường dẫn tuyệt đối, script, MCP
  hay công cụ mới. Thư mục chưa có Git được so bằng cách quét file. Khi agent dừng,
  hook `Stop` chặn một lần nếu vẫn còn thay đổi chưa được giải thích.

Ngoài ra:

- Công cụ sửa file không được sửa state của UDK, khoá hay cấu hình hook của app. Lệnh
  shell không bị xét theo nội dung chữ.
- State bị sửa tay sẽ mất chữ ký và quay về pha chờ duyệt.
- Trên Antigravity, thao tác UDK không chặn hiện trả `ask`. Tài liệu đi kèm bản
  1.107 ghi `allow` là tự cho phép, còn tài liệu trên mạng ghi `allow` là nhường
  cho chính sách mặc định. Sẽ chốt sau khi ghi payload thật trên máy.
- **UDK là rào chắn quy trình, không phải sandbox.** Nó chống agent hấp tấp, quên
  quy trình hoặc hiểu nhầm câu nói của bạn. Một tiến trình cố tình chạy code tuỳ ý
  với quyền của bạn vẫn đọc được khoá. Lớp phát hiện chỉ thấy thay đổi sau khi
  nó xảy ra, không thấy file nằm trong `.gitignore` hay ngoài workspace. Muốn chặn
  tuyệt đối cần sandbox hoặc quyền của host.

## Khi app cập nhật hoặc cài đặt hỏng

App có thể cập nhật và làm hook ngừng chạy hoặc đổi dữ liệu. UDK có ba cách để bạn biết:

- **Agent tự báo.** Rule cài cho mỗi app dặn agent: nếu sau tin nhắn của bạn không thấy
  "Universal Dev Kit is active" thì báo bạn là hook UDK không chạy. Rule do app nạp riêng,
  không qua hook, nên vẫn có tác dụng khi hook chết.
- **Cảnh báo dữ liệu lạ.** Hook kiểm tra các trường nó cần (`session_id`, `tool_input`,
  `toolCall`…). Thiếu trường nào thì ghi vào `~/.universal-dev-kit/diagnostics.jsonl`
  (chỉ tên trường, không có nội dung) và agent được nhắc báo bạn một lần.
- **Tự kiểm tra:** `python devkit.py doctor` chạy đúng lệnh hook đã cài của từng app với
  dữ liệu mẫu trong một repo tạm, báo app nào ổn, app nào hỏng và lý do, và thoát mã khác 0
  nếu có app hỏng. Nó cũng in phiên bản Antigravity.

Gặp lỗi thì chạy lại `install-user` cho app đó rồi khởi động lại app. Cần tắt ngay thì
dùng `install-user --remove`, file `.udk-off`, hoặc `config --disable-repo`.

## Tìm skill

~~~powershell
python devkit.py route implement
python devkit.py search "grilling requirement decisions" --stage clarify
python devkit.py read-skill matt-pocock:skills/productivity/grilling/SKILL.md
~~~

Mọi guide trong `route` đều tìm được bằng `search`. Sau các guide, `route` liệt kê
thêm skill vai trò đã cài cho bước đó (ví dụ `level-design` ở `design`,
`game-qa-tester` ở `review`), ưu tiên bản trong dự án hơn bản ở thư mục user. Nguồn bundled: superpowers,
matt-pocock skills, ponytail, OpenSpec (schemas, docs), BMad Game Dev (QA và
playtest cho Unity), SkillRouter (engine tìm kiếm). Xem
[pin và SHA-256](sources.lock.json), [giấy phép](THIRD_PARTY_NOTICES.md),
[hợp đồng workflow](docs/workflow.md), [ma trận kiểm chứng](docs/verification.md).

## Phát triển

~~~powershell
python -B -m unittest discover -s tests
python devkit.py doctor
~~~
