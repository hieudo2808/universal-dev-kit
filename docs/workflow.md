# Hợp đồng workflow

## Đặc tả và kế hoạch

`start ID` ở nguyên nhánh hiện tại và không đụng thay đổi chưa commit. Nó đề xuất
`.universal-dev-kit/checks.json` khi chưa có lệnh kiểm chứng, ghi nhận điểm bắt đầu, tạo
bản nháp và chép lệnh kiểm chứng sang `checks.json` riêng trong thư mục spec của task.
Duyệt, `baseline` và `verify` đọc bản riêng này, nên task khác sửa check của nó không ảnh
hưởng task này. Task mở trước khi có bản riêng vẫn dùng file chung. `--no-branch` và
`--carry-changes` cũ vẫn được nhận nhưng không làm gì.

**Fast Track** (mặc định, rủi ro `low` hoặc `normal`): `fast-track/ID/change.md` có
`## Scope`, ít nhất một `### Requirement:` kèm `#### Scenario:` (WHEN/THEN) và `## Plan`
là checklist có ID (`- [ ] 1.1 ...`).

**OpenSpec đầy đủ** (rủi ro cao, nhiều capability, hoặc người dùng muốn xem thiết kế):
`openspec/changes/ID/` gồm `proposal.md` (Why, What Changes, Impact), `design.md`
(Context, Goals / Non-Goals, Decisions, Risks / Trade-offs), `specs/<capability>/spec.md`
và `tasks.md`. Mỗi yêu cầu nằm dưới `## ADDED Requirements`, `## MODIFIED Requirements`
hoặc `## REMOVED Requirements`, có tiêu đề `### Requirement:`, nội dung có SHALL hoặc MUST
và ít nhất một `#### Scenario:` có **WHEN** và **THEN**. Đổi tên dùng
`## RENAMED Requirements` với cặp `- FROM:` / `- TO:`. Bỏ một yêu cầu thì ghi lý do và
cách chuyển đổi. Refactor, research hoặc review giữ nguyên hành vi sản phẩm có thể đặt
`schema: spec-driven` và `skip_specs: true` trong `.openspec.yaml` và đặt yêu cầu trong
`design.md`.

`validate --json` liệt kê lỗi cấu trúc, placeholder như TODO, mục thiếu, ID trùng, cùng
plan và các yêu cầu đọc được. Người duyệt đánh giá thiết kế và tiêu chí nghiệm thu.

## Kiểu task, rủi ro và kiểm chứng

| `--kind` | Ý nghĩa |
|---|---|
| `feature` | Mô tả hành vi và nghiệm thu, triển khai plan rồi chạy kiểm chứng. |
| `bugfix` | Tuỳ chọn: check `repro` tái hiện lỗi. Khi có, `baseline` ghi mã thoát 1 ở trạng thái ban đầu và `verify` đòi mã 0 sau sửa. |
| `refactor` | Tuỳ chọn: check `regression` giữ hành vi. Khi có, `baseline` ghi mã 0 trước khi sửa. |
| `research`, `review` | Giữ nguyên sản phẩm. Báo cáo đặt ở `git rev-parse --git-path universal-dev-kit/evidence`. |

Khai báo lệnh thật trong `checks.json` của task: mảng argv, chạy từ gốc worktree,
`timeout_seconds` mặc định 900. Mọi lệnh đã khai báo phải chạy thành công trong `verify`.
`required` liệt kê ID bắt buộc phải có. `manual` liệt kê mục nghiệm thu thủ công.
`review: true` thêm mục thủ công `independent review`; rủi ro `high` thêm cả
`independent review` và `high-risk acceptance`.

~~~json
{
  "commands": [
    {"id": "build", "argv": ["pnpm", "run", "build"]},
    {"id": "test", "argv": ["pnpm", "run", "test"]}
  ],
  "required": ["test"],
  "manual": ["Keyboard navigation"]
}
~~~

`--profile` (unity, web, ai) và `--component` chỉ để gợi ý. `start` in các check nên có,
ví dụ Unity gameplay gợi ý `compile`, `edit-mode`, `play-mode`; không check nào bắt buộc
trừ khi `required` ghi tên nó.

## Duyệt trong chat

`request-approval ID` kiểm tra bản nháp, lưu digest của spec, plan, kind, risk, profile và
`checks.json` của task, rồi in gói duyệt kèm mã ngắn. Lệnh trả mã 3 nghĩa là đang chờ
người dùng. Hook `UserPromptSubmit` đọc tin nhắn người dùng gõ:

- Cả tin nhắn chỉ gồm từ duyệt (`duyệt`, `đồng ý`, `ok`, `chấp nhận`, `xác nhận`,
  `tiến hành`, `làm theo đề xuất`, `approve`, `yes`, `lgtm`, `accept`, `confirm`), vài từ
  đệm và có thể kèm mã ngắn: approval được ghi với nguồn `chat`, ký bằng khoá ở
  `~/.universal-dev-kit/secret`. Không có dấu hỏi, tối đa 80 ký tự; mã kèm theo phải đúng.
- Lời duyệt kèm mã áp cho đúng yêu cầu có mã đó. Không kèm mã thì áp cho yêu cầu đang chờ
  của task mà chat đó đang làm; chat chưa làm task nào thì chỉ được tính khi repo có đúng một
  yêu cầu đang chờ. Lời duyệt không áp được vào đâu thì hook báo cho agent kèm danh sách
  task và mã đang chờ, để agent nhờ người dùng gõ lại kèm mã.
- Tin nhắn khác, kể cả câu hỏi hay "mình sẽ duyệt sau": yêu cầu vẫn chờ.
- Gói thay đổi sau khi trình bày: approval không được ghi.
- Ghi chú do app chèn vào tin nhắn (khối `<system-reminder>`) bị bỏ trước khi so khớp.

Câu trả lời qua công cụ chọn đáp án của host không đi qua hook prompt nên không được tính.
Check thủ công và huỷ task đã duyệt dùng cùng cơ chế: lệnh trả mã 3, người dùng trả lời,
agent chạy lại đúng lệnh đó. Trong terminal tương tác, `approve ID` và các xác nhận hỏi
trực tiếp và ghi nguồn `terminal`. `self-approve ID --reason TEXT` chỉ dùng cho task Fast
Track rủi ro `low`; người dùng vẫn có thể duyệt lại qua `request-approval`.

## Nhiều task cùng lúc

Một repo có thể mở nhiều task, mỗi task lưu ở `.git/universal-dev-kit/tasks/<task>.json`.
Khi có hơn một task, lệnh cần `--task ID`; thiếu thì `status` liệt kê các task.

- **Task của một chat.** Hook nhớ, cho từng chat, các task chat đó gọi tên trong lệnh devkit
  (lệnh không ghi ID thì là task duy nhất đang mở), và lấy task gọi tên gần nhất còn mở và
  chưa xong. Đóng hay archive task cũ sau khi đã mở task mới không làm chat mất task mới. Chat chưa gọi tên task
  nào thì chưa có task; app không gửi ID chat thì dùng task duy nhất đang mở. Muốn tiếp tục
  một task ở chat mới, chạy bất kỳ lệnh nào với `--task ID`. Task được nhớ ở repo nơi nó đang
  mở, kể cả khi lệnh chạy qua `cd`, `--project` hay từ thư mục gộp nhiều repo, và repo đó
  được theo dõi cả khi app báo chat đang ở thư mục khác (ví dụ thread Codex bị gắn vào một
  worktree). Vì vậy lời duyệt trong chat luôn tới được task của chat.
- **Danh tính là thông tin.** `status`, lời nhắc của hook và thông báo giữ lại ghi task
  nào, app nào và chat nào làm gần nhất, để dễ xử lý xung đột. Không quy tắc nào cho phép
  hay chặn dựa trên đó.
- **Không chặn nhau.** Chat khác vẫn mở task riêng, sửa file và duyệt task của nó. `start`
  không bao giờ đổi nhánh. Người dùng hỏi việc khác thì mở task mới; task đang mở vẫn để đó.
- **File của task.** Khi task đã giữ file (chat của nó sửa bằng công cụ sửa file, hoặc file
  đổi trong lượt của chat đó khi task đã duyệt), file của task là các file nó giữ và đã đổi
  từ lúc bắt đầu. Task chưa giữ file nào thì tính mọi file đổi từ lúc bắt đầu, trừ file
  workflow, file không đổi và file chỉ task khác giữ. `verify`, độ mới của receipt và kiểm
  tra commit chỉ xét các file này, nên file chat khác tạo qua Unity hay shell không làm task
  này mất `VERIFIED`. File mà cả hai task cùng sửa là file của cả hai. Task giữ file tới khi
  `archive` hay `cancel`.
- **Giữ lại một lần.** Sửa file trong task đã duyệt thì task giữ file đó tới khi kết thúc.
  Lần đầu chat khác sửa file mà task khác vừa chạm trong 30 phút, hook giữ lại một lần, nói
  task nào và chat nào, và bảo agent hỏi người dùng. Sửa lại trong 10 phút thì được.
- **Verify hỏng ở file của task khác.** Thông báo lỗi liệt kê các file đó; agent hỏi người
  dùng thay vì tự sửa hay hoàn tác.
- **Cùng thư mục là cùng nhánh.** Commit lên nhánh đang checkout. Mỗi task cần nhánh riêng
  thì mỗi chat dùng một worktree riêng. Khi commit, chỉ `git add` file của task mình.
- **Workspace gộp nhiều repo.** Lời duyệt tới mọi repo chat đã chạm trong workspace.

## Kiểm tra sau mỗi bước

Mỗi tin nhắn của người dùng lưu mốc của lượt: HEAD và danh sách file đang thay đổi của
từng repo trong workspace, vào `.git/universal-dev-kit/turns/`. Thư mục chưa có Git được
chụp bằng cách quét file. Sau mỗi lượt gọi công cụ, hook so lại với mốc. File đổi (kể cả
qua commit) mà task của chat không cho phép được báo ngay một lần. Khi agent dừng, nếu vẫn
còn thay đổi như vậy, lần dừng đó bị chặn một lần. File workflow (`openspec/`,
`fast-track/`, `.universal-dev-kit/checks.json`) và file do task đã duyệt của chat khác đang
giữ không bị báo. Lệnh shell không bị xét theo nội dung chữ trước khi chạy; mọi thay đổi
chúng gây ra được thấy ở bước sau.

State bị sửa tay mất chữ ký và quay về Clarify. Chữ ký không ngăn được một tiến trình chạy
code tuỳ ý với quyền người dùng.

## Verify, hoàn tất, archive

`verify` ở CLI từ chối khi file của task còn thay đổi chưa commit, vì thứ được bàn giao là
code đã commit. File chưa commit khác chỉ được liệt kê để agent xem có phải của task không. `--allow-dirty` chỉ dùng khi người dùng yêu cầu. Task research và review
không bị áp dụng. `verify` lưu commit, fingerprint, lệnh đã chạy và đường dẫn log; một
commit mới làm receipt cũ hết hiệu lực. `verify --json` ghi kết quả trên stdout và log trên
stderr.

`complete --task ID [--accept NAME ...]` cần receipt còn hiệu lực, plan đã tick hết và mọi
mục thủ công được người dùng xác nhận. `status --require-done` trả 0 khi task DONE.

Sau DONE, `archive` áp dụng delta theo thứ tự RENAMED, REMOVED, MODIFIED, ADDED vào
`openspec/specs/<capability>/spec.md`, chuyển change vào
`openspec/changes/archive/YYYY-MM-DD-ID/`, ghi `history.jsonl` và đóng task. Lỗi như
MODIFIED một yêu cầu không tồn tại sẽ dừng trước khi ghi file nào. `cancel ID` đóng task
và giữ nội dung project.

## Task cũ

Task mở trước các thay đổi này vẫn chạy: trường không còn dùng (`session`, `host`,
`evidence`, `trace.json`) bị bỏ qua, phê duyệt còn nguyên. Chủ task cũ hiện như chat làm
gần nhất.
