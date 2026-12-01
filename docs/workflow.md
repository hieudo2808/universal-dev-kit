# Hợp đồng workflow

## Đặc tả và kế hoạch

`start ID` ở nguyên nhánh hiện tại và không đụng thay đổi chưa commit. Nó đề xuất
`.universal-dev-kit/checks.json` khi chưa có lệnh kiểm chứng, ghi nhận điểm bắt đầu,
tạo bản nháp trong `openspec/changes/ID/` và chép lệnh kiểm chứng sang `checks.json`
riêng của task trong thư mục đó. Duyệt, `baseline` và `verify` đọc bản riêng này, nên
task khác sửa check của nó không ảnh hưởng task này. Task mở trước thay đổi này vẫn dùng
file chung. `--no-branch` và `--carry-changes` cũ vẫn được nhận nhưng không làm gì. Điền các mục `Why`, `What Changes`, `Impact` trong
`proposal.md` và `Context`, `Goals / Non-Goals`, `Decisions`,
`Risks / Trade-offs` trong `design.md`. Với mỗi yêu cầu dưới
`specs/<capability>/spec.md`, đặt nó trong `## ADDED Requirements`,
`## MODIFIED Requirements` hoặc `## REMOVED Requirements`, đặt tiêu đề
`### Requirement:`, viết nội dung có SHALL hoặc MUST và ít nhất một
`#### Scenario:` có **WHEN** và **THEN**. Đổi tên dùng
`## RENAMED Requirements` với cặp dòng `- FROM:` / `- TO:`. Nếu bỏ một yêu
cầu, ghi lý do và cách chuyển đổi. `tasks.md` dùng danh sách có ID cố định,
ví dụ `- [ ] 1.1 Add the filter`.

Với refactor, research hoặc review giữ nguyên yêu cầu sản phẩm, có thể đặt
`schema: spec-driven` và `skip_specs: true` ở cấp gốc của `.openspec.yaml`.
Đặt các yêu cầu nghiệm thu cùng scenario ngay trong `design.md`, trỏ
`trace.spec` về `design.md` và để `specs/` không có file delta.

Trong `trace.json`, dùng đường dẫn tương đối với thư mục thay đổi và sao
chép nguyên dòng tiêu đề. Mỗi yêu cầu và task trong kế hoạch phải có liên kết.
`checks` dùng ID lệnh đã cấu hình. `manual` dùng tên mục nghiệm thu thủ công.
`review` yêu cầu review độc lập cho yêu cầu tương ứng.

~~~json
{
  "requirements": [
    {
      "id": "R1",
      "spec": "specs/inventory/spec.md",
      "heading": "### Requirement: Filter inventory items",
      "tasks": ["1.1"],
      "checks": ["test"],
      "manual": [],
      "review": false
    }
  ],
  "decisions": [
    {"id": "D1", "status": "resolved", "resolution": "Keep the selected filter during the session."}
  ]
}
~~~

Ghi câu hỏi chưa chốt với `status: "open"`. `validate --json` liệt kê lỗi,
task và các liên kết đã đọc được. Validation kiểm tra cấu trúc, placeholder
như TODO, các mục thiếu, ID trùng, quyết định chưa giải quyết và liên kết sai.
Người duyệt đánh giá thiết kế và tính đúng đắn của tiêu chí so với yêu cầu
người dùng.

## Kiểu task, rủi ro và profile

| `--kind` | Nghĩa vụ |
|---|---|
| `feature` | Mô tả hành vi và nghiệm thu, triển khai plan rồi chạy kiểm chứng. |
| `bugfix` | Tuỳ chọn: check `repro` tái hiện lỗi. Khi có, `baseline` ghi mã thoát 1 ở trạng thái ban đầu và `verify` đòi mã 0 sau sửa. |
| `refactor` | Tuỳ chọn: check `regression` giữ hành vi. Khi có, `baseline` ghi mã 0 trước khi sửa. |
| `research` | Giữ nguyên product so với lúc bắt đầu. Ghi báo cáo và liên kết vào yêu cầu của task. |
| `review` | Có thể review diff sẵn có lúc mở task. Giữ nguyên product trong khi review và ghi báo cáo độc lập. |

Rủi ro `low` và `normal` dùng các cổng nền giống nhau khi không bật Fast Track. `high` yêu cầu
`high-risk acceptance` qua terminal. Task sửa code rủi ro cao cần review
độc lập tổng thể. Yêu cầu rủi ro cao đã bật `review: true` cần xác nhận
từ người dùng cho review của yêu cầu đó.

Khai báo lệnh thật trong `checks.json` của task. Tất cả lệnh đã
khai báo phải chạy thành công trong `verify`. Dùng mảng argv, Git worktree
làm thư mục làm việc, và `timeout_seconds` mặc định 900. Lệnh chạy nền mà
dự án đã cấp phép phù hợp cho Unity hoặc CI. Đặt output sinh ra vào thư
mục đã được Git bỏ qua hoặc bên ngoài project.

| `--profile` | ID kiểm chứng tối thiểu |
|---|---|
| `default` | Ít nhất một lệnh dự án |
| `unity` | `compile`, `edit-mode`. Gameplay thêm `play-mode`, UI thêm `play-mode` và `visual`, production-build thêm `build`. Scene, prefab và network lần lượt thêm `scene-validation`, `prefab-validation` và `integration`. Task sửa sản phẩm chưa khai component hoặc rủi ro cao cần cả `play-mode` và `build`. |
| `web` | `build`, `test`, `smoke`. UI thêm `browser`, API hoặc task sửa sản phẩm rủi ro cao thêm `integration`, security thêm `security`. |
| `ai` | `eval`. Feature, tool và MCP cần `integration`. Inference thêm `inference` và `integration`, model thêm `quality`, production-build thêm `build` và `integration`. Task sửa sản phẩm rủi ro cao cần `quality` và `integration`. |

Ví dụ Web. Mỗi script pnpm cần tồn tại trong project.

~~~json
{
  "commands": [
    {"id": "build", "argv": ["pnpm", "run", "build"]},
    {"id": "test", "argv": ["pnpm", "run", "test"]},
    {"id": "smoke", "argv": ["pnpm", "run", "test:smoke"]}
  ],
  "required": ["build", "test", "smoke"],
  "manual": ["Keyboard navigation"],
  "review": true,
  "capabilities": {"web": ["web-perf", "path:playwright"]}
}
~~~

`required` phát hiện ID bắt buộc bị thiếu. `review: true` yêu cầu review
tổng thể. Các argv array từ bản cũ vẫn có ID `check-1`, `check-2`, …
`capabilities` chọn ID từ `discover`, hoặc tên duy nhất của capability đã
cài. `discover --profile web` và `search --profile web QUERY` trả các mục ưu
tiên và cảnh báo cho cấu hình chưa tìm thấy. Chọn `--skill-root PATH` nhiều
lần để thêm thư mục skill. Khám phá cấu hình Codex TOML dùng Python ≥3.11
hoặc `tomli` đã có sẵn.

Thêm component vào task bằng cách lặp `--component gameplay`,
`--component production-build`, `--component tool` hoặc component phù hợp
với profile. `select QUERY --host HOST` xếp hạng skill, MCP, plugin và CLI
theo bằng chứng cục bộ. Kết quả gồm ứng viên đầu tiên, fallback đủ điều kiện,
và mục thiếu dependency hoặc bị trùng. Dùng ID đầy đủ khi có xung đột.
`runtime_verified: false` yêu cầu kiểm tra tool và quyền trong host trước khi
dùng. Registry đọc cấu hình và kiểm tra executable, còn health của endpoint,
phiên bản Unity và danh sách tool thực tế cần bằng chứng từ host.

Fast Track là mặc định cho đa số thay đổi: `start ID --fast-track --risk low|normal`.
Điền scope, scenario và checklist trong `change.md`, rồi liên kết check thật trong
`trace.json`. Approval, `verify`, evidence và quy tắc DONE vẫn áp dụng; tự duyệt chỉ cho
rủi ro `low`. OpenSpec đầy đủ dành cho rủi ro `high`, nhiều capability, hoặc khi người
dùng muốn xem thiết kế.

## Duyệt trong chat

`request-approval ID` kiểm tra bản nháp, lưu digest của spec, plan, kind,
risk, profile và `checks.json`, rồi in gói duyệt kèm mã ngắn. Lệnh trả mã 3
nghĩa là đang chờ người dùng. Hook `UserPromptSubmit` đọc từng tin nhắn người
dùng gõ trong chat sở hữu task:

- Cả tin nhắn chỉ gồm từ duyệt (`duyệt`, `đồng ý`, `ok`, `chấp nhận`, `xác nhận`,
  `tiến hành`, `làm theo đề xuất`, `approve`, `yes`, `lgtm`, `accept`, `confirm`),
  vài từ đệm (`nhé`, `đi`, `luôn`, `mình`…) và có thể kèm mã ngắn: approval được ghi
  với nguồn `chat`, ký bằng khoá ở `~/.universal-dev-kit/secret` (đổi bằng `UDK_HOME`).
  Không có dấu hỏi, tối đa 80 ký tự; mã kèm theo phải đúng.
- Tin nhắn khác, kể cả câu hỏi hay "mình sẽ duyệt sau": yêu cầu vẫn chờ. Agent coi
  đó là góp ý, trả lời hoặc sửa rồi xin lại.
- Tin nhắn từ chat khác: bỏ qua.
- Gói thay đổi sau khi trình bày: approval không được ghi.

So khớp nguyên tin nhắn với một bộ từ cố định thay vì tìm từ khoá trong câu, nên
không cần đoán phủ định hay ngữ cảnh. Gọi `workflow.approve(source="chat")`
mà không có yêu cầu đang chờ và grant do hook ký sẽ bị từ chối. Vì grant được
tạo trong cùng mã nguồn, đây là rào cản thêm, không phải cách ly: shell gate và
audit vẫn là lớp phát hiện chính. Câu trả lời qua công cụ chọn đáp án
của host không đi qua hook prompt nên không được tính. Manual check, human
review, huỷ task đã duyệt và việc xem lại các lần chạm nội bộ UDK dùng cùng
cơ chế: lệnh trả mã 3, người dùng trả lời, agent chạy lại đúng lệnh đó.
Trong terminal tương tác, `approve ID` và các xác nhận vẫn hỏi trực tiếp và
ghi nguồn `terminal`.

## Nhiều task, mỗi chat một task

Một repo có thể mở nhiều task cùng lúc, mỗi task lưu ở
`.git/universal-dev-kit/tasks/<task>.json` (file `state.json` cũ tự chuyển sang).
Khi có hơn một task, lệnh cần `--task ID`; thiếu thì `status` liệt kê các task.

- **Chủ task.** Hook đọc ID phiên của host (`session_id` ở Claude và Codex,
  `conversationId` ở Antigravity). Chat chạy `start ID` là chủ task. Task chưa có chủ
  được nhận bởi chat đầu tiên chạy lệnh đổi task (`request-approval`, `verify`,
  `evidence`, `complete`…); lệnh đọc (`status`, `validate`, `note`) không nhận.
  `takeover ID` chuyển task sang chat đang chạy lệnh và để lại ghi chú cho chat cũ.
- **Không chặn nhau.** Chat khác vẫn sửa file, mở task riêng và duyệt task của nó.
  Lời duyệt chỉ áp cho yêu cầu đang chờ của chính chat đó. `start` không bao giờ đổi
  nhánh. Người dùng hỏi việc khác thì mở task mới; task đang mở vẫn để đó.
- **File của task.** File đổi từ lúc task bắt đầu, trừ file workflow, file không đổi
  so với lúc bắt đầu, và file task khác đang giữ. `verify`, độ mới của receipt,
  `evidence` và kiểm tra commit trước `verify` chỉ xét các file này, nên chat khác sửa
  file của nó không làm task này mất `VERIFIED`.
- **Giữ file và hỏi nhau.** Sửa file trong task đã duyệt thì task giữ file đó tới khi
  task kết thúc. Lần đầu chat khác sửa file mà task khác vừa chạm trong 30 phút, hook
  giữ lại một lần và nói task nào, lúc nào. Agent chờ, nhắn chat kia bằng
  `devkit.py note --task ID "..." --from TASK-CỦA-MÌNH`, hoặc hỏi người dùng. Sửa lại
  trong 10 phút thì được, và cả hai task nhận ghi chú xung đột. Ghi chú hiện một lần
  trong ngữ cảnh prompt hoặc bước kế tiếp của chat nhận.
- **Cùng thư mục là cùng nhánh.** Các chat dùng chung một thư mục làm việc thì commit
  lên nhánh đang checkout. Mỗi task cần nhánh riêng thì mỗi chat dùng một worktree riêng
  (với Unity thì tốn vì phải import lại `Library`). Khi commit, chỉ `git add` file của
  task mình.
- **Verify hỏng ở file của task khác.** Thông báo lỗi liệt kê file task khác đang giữ.
  Agent không tự sửa hay hoàn tác các file đó mà hỏi chat kia (`note`) hoặc người dùng.
- **File chung.** File mà cả hai task cùng sửa là file của cả hai: `verify` của mỗi task
  đều đòi file đó đã commit.
- **ID task.** Lệnh nào nhận ID cũng nhận `--task ID`, ví dụ `request-approval --task ID`.
- **Workspace gộp nhiều repo.** Lời duyệt tới mọi repo chat đã chạm trong workspace.
- **Task không đổi sản phẩm.** Khi task không có file nào của riêng nó (ví dụ test tạm
  đã hoàn tác), `evidence` nhận file sẵn có, kể cả file bị Git bỏ qua và
  `@evidence/`, kèm dấu vân tay.

## Kiểm tra sau mỗi bước

Mỗi tin nhắn của người dùng lưu mốc của lượt: HEAD và danh sách file đang thay đổi
(kích thước, thời điểm sửa) của từng repo trong workspace, vào
`.git/universal-dev-kit/turns/`. Thư mục chưa có Git được chụp bằng cách quét file.
Sau mỗi lượt gọi công cụ, hook so lại với mốc. File đổi (kể cả qua commit) mà pha
hiện tại không cho phép được báo ngay cho agent một lần, kèm danh sách. Khi agent
dừng, nếu vẫn còn thay đổi như vậy, lần dừng đó bị chặn một lần.

Các file quy trình (`openspec/`, `fast-track/`, `.universal-dev-kit/checks.json`)
không bị báo. Cách này không cần biết công cụ hay lệnh nào gây ra thay đổi, nên
UDK không còn đoán cú pháp lệnh shell; trước khi chạy, lệnh shell chỉ bị chặn khi
import module của UDK, chạm vào state, khoá, audit log hay gọi thẳng `devkit.py hook`.
Lệnh chỉ nhắc tới đường dẫn file mã của kit (ví dụ `grep … udk/hooks.py`) không bị chặn.

Hai quy tắc giữ cho mỗi chat chỉ nghe về việc của mình:

- Repo có task đang thuộc chat khác bị bỏ qua trong kiểm tra của chat này. Chat sở
  hữu tự kiểm tra trong các lượt của nó, nên không thay đổi nào bị bỏ sót.
- Một file đã được task được duyệt bao phủ ở một bước thì vẫn tính là đã duyệt tới
  hết lượt, kể cả khi task được `archive` hay huỷ trong lượt đó. File bị sửa tiếp
  sau đó thì được báo lại.

Ghi chú do app thêm vào tin nhắn (khối `<system-reminder>`, ví dụ "một session vừa
xong một lượt") được bỏ đi trước khi so khớp lời duyệt; chữ nằm trong ghi chú không
bao giờ được tính là lời của người dùng.

State bị sửa tay mất chữ ký và quay về Clarify. Chữ ký không ngăn được một
tiến trình chạy code tuỳ ý với quyền người dùng; kiểm tra sau mỗi bước và
audit log phát hiện và ghi lại các thay đổi.

## Fast Track tự duyệt

`self-approve ID --reason TEXT` chỉ dùng được với task `--fast-track --risk low`
loại feature, bugfix hoặc refactor. Khi `verify`, UDK đếm số dòng sản phẩm
thay đổi so với lúc bắt đầu (bỏ qua spec và `checks.json`). Vượt
`fast_track.max_lines` (mặc định 30), có file nhị phân, hoặc đụng đường dẫn
nhạy cảm (migration, auth/security/secret, `.env`, `.github/workflows/`,
lockfile, OpenAPI/Swagger, `.proto`, `.graphql`, `.sql`) thì `verify` từ chối
và agent phải `request-approval`. Lời duyệt của người dùng lúc đó thay cho
lần tự duyệt, nên `verify` không còn áp giới hạn Fast Track. Thêm mẫu riêng bằng
`"fast_track": {"max_lines": 30, "sensitive": ["regex"]}` trong `checks.json`.

## Commit trước verify

`verify` ở CLI từ chối khi worktree còn thay đổi chưa commit (kể cả file mới),
vì thứ được bàn giao là branch đã commit. `--allow-dirty` bỏ qua kiểm tra này
và chỉ dùng khi người dùng yêu cầu. Task research và review không bị áp dụng.

## Archive

Sau DONE, `archive` áp dụng delta theo thứ tự RENAMED, REMOVED, MODIFIED,
ADDED vào `openspec/specs/<capability>/spec.md` (tạo file với `## Purpose` và
`## Requirements` nếu chưa có), chuyển change vào
`openspec/changes/archive/YYYY-MM-DD-ID/`, ghi `history.jsonl` và đóng task.
Lỗi như MODIFIED một yêu cầu không tồn tại sẽ dừng trước khi ghi file nào.

## Duyệt và bàn giao

Duyệt gắn với spec, kind, risk, profile và cấu hình kiểm chứng. Chỉ tick
checkbox khi hoàn thành công việc tương ứng. Nội dung kế hoạch cần được duyệt
lại khi đổi. Sau lần sửa cuối, `verify` lưu trạng thái commit, fingerprint,
lệnh đã chạy và đường dẫn log. `verify --json` ghi kết quả hoặc lỗi dạng
JSON trên stdout và log lệnh trên stderr. Một commit mới cũng làm receipt cũ hết hiệu lực, nên hãy
commit trước lần kiểm chứng dùng để bàn giao.

~~~powershell
python devkit.py evidence R1 --implementation src/filter.ts --check test
python devkit.py evidence '@task' --review '@evidence/review.json' --reviewer 'review-session-42' --review-source session
python devkit.py complete --accept 'Keyboard navigation'
~~~

`evidence` có thể được gọi nhiều lần trên một receipt. Task sửa phần mềm
liên kết file triển khai đã thay đổi và kết quả kiểm chứng đã duyệt. Task
research/review có thể liên kết báo cáo `@evidence/report.md` bằng
`--implementation`. Dùng `git rev-parse --git-path universal-dev-kit/evidence`
để tìm thư mục báo cáo riêng của worktree. Việc ghi report ở đó sau
`verify` giữ nguyên snapshot sản phẩm.

Review phải là JSON có cấu trúc và khớp receipt hiện tại. Dùng mẫu sau.

~~~json
{
  "verdict": "PASS",
  "findings": [
    {"id": "F1", "summary": "No blocking issue", "severity": "info", "status": "resolved"}
  ],
  "reviewer_identity": "review-session-42",
  "reviewer_provenance": {"source": "session", "status": "declared"},
  "source_revision": "<verification.snapshot>",
  "spec_digest": "<verification spec digest>"
}
~~~

`FAIL` hoặc finding `high`, `critical`, `blocking` chưa `resolved` chặn
DONE. Lấy `verification.snapshot` và `verification.spec` từ `status --json`.
Record luôn khai `declared`. UDK ghi `human-confirmed` khi agent chạy
`evidence ... --review-source human` và người dùng xác nhận trong chat (hoặc
terminal) cho đúng receipt.
Task rủi ro cao yêu cầu xác nhận đó. Xác nhận cục bộ dựa trên người vận hành
terminal. Chưa có adapter xác thực danh tính qua host. Khi review được yêu cầu ở cả mức task và requirement,
ghi cho `@task` và các ID tương ứng. Lặp `--accept` cho mọi mục thủ công
của cùng receipt. Thay đổi receipt hoặc bằng chứng trong lúc xác nhận
yêu cầu xem lại.

## Nâng cấp task cũ

Chạy lại `init` cho project. Kiểm tra `status` và `validate`, hoàn thiện
trace và policy, rồi duyệt lại và chạy lại kiểm chứng trước khi bàn giao.
Tài liệu đơn ở `--spec PATH` vẫn dùng được cho các task tương thích. Dùng
thư mục OpenSpec cho task cần kế hoạch và trace đầy đủ. `cancel ID` xoá
trạng thái task trong terminal và giữ nội dung project.
