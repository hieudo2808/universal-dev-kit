# Hợp đồng workflow

## Đặc tả và kế hoạch

`start ID` ghi nhận điểm bắt đầu và tạo bản nháp trong
`openspec/changes/ID/`. Điền các mục `Why`, `What Changes`, `Impact` trong
`proposal.md` và `Context`, `Goals / Non-Goals`, `Decisions`,
`Risks / Trade-offs` trong `design.md`. Với mỗi yêu cầu dưới
`specs/<capability>/spec.md`, mô tả hành vi, đặt tiêu đề `### Requirement:`
và viết ít nhất một `#### Scenario:` có **WHEN** và **THEN**. Nếu bỏ một yêu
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
| `bugfix` | Cấu hình `repro`. Chạy `baseline` trên trạng thái ban đầu và nhận mã thoát 1 trước khi duyệt. Sau sửa, cùng lệnh phải trả mã 0 trong `verify`. |
| `refactor` | Cấu hình `regression`. Chạy `baseline` trước duyệt và `verify` sau sửa để ghi nhận hành vi cần giữ. |
| `research` | Giữ nguyên product so với lúc bắt đầu. Ghi báo cáo và liên kết vào yêu cầu của task. |
| `review` | Có thể review diff sẵn có lúc mở task. Giữ nguyên product trong khi review và ghi báo cáo độc lập. |

Rủi ro `low` và `normal` dùng các cổng nền giống nhau khi không bật Fast Track. `high` yêu cầu
`high-risk acceptance` qua terminal. Task sửa code rủi ro cao cần review
độc lập tổng thể. Yêu cầu rủi ro cao đã bật `review: true` cần xác nhận
từ người dùng cho review của yêu cầu đó.

Khai báo lệnh thật trong `.universal-dev-kit/checks.json`. Tất cả lệnh đã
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

Fast Track dùng `start ID --fast-track --risk low`. Điền scope, scenario và
checklist trong `change.md`, rồi liên kết check thật trong `trace.json`.
Approval, `verify`, evidence và quy tắc DONE vẫn áp dụng.

## Duyệt và bàn giao

Duyệt gắn với spec, kind, risk, profile và cấu hình kiểm chứng. Chỉ tick
checkbox khi hoàn thành công việc tương ứng. Nội dung kế hoạch cần được duyệt
lại khi đổi. Sau lần sửa cuối, `verify` lưu trạng thái commit, fingerprint,
lệnh đã chạy và đường dẫn log. `verify --json` ghi kết quả hoặc lỗi dạng
JSON trên stdout và log lệnh trên stderr. Một commit mới cũng làm receipt cũ hết hiệu lực, nên hãy
commit trước lần kiểm chứng dùng để bàn giao.

~~~powershell
python .universal-dev-kit/devkit.py evidence R1 --implementation src/filter.ts --check test
python .universal-dev-kit/devkit.py evidence '@task' --review '@evidence/review.json' --reviewer 'review-session-42' --review-source session
python .universal-dev-kit/devkit.py complete --accept 'Keyboard navigation'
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
Record luôn khai `declared`. UDK ghi `human-confirmed` sau khi người dùng
dùng `--review-source human` và xác nhận trong terminal cho đúng receipt.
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
