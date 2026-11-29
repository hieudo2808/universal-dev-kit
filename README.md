# Universal Dev Kit

Một quy trình phát triển dùng chung cho **Codex, Claude Code và Google Antigravity**.
Mở cùng Git worktree trong app bạn đang dùng để tiếp tục cùng đặc tả, kế hoạch,
quyết định duyệt và bằng chứng kiểm chứng.

## Cài vào project

Cần Python 3.10+, Git, và Node 20+ nếu dùng SkillRouter. Từ thư mục kit đã clone:

~~~powershell
python devkit.py doctor
python devkit.py init 'E:\path\to\project'
~~~

| Chế độ | Runtime |
|---|---|
| `shared` (mặc định cho project mới) | Mỗi project chạy từ bản xuất theo commit Git của kit trung tâm. Các project pin cùng commit chia sẻ bản xuất. Chạy lại `init` từ checkout trung tâm để chọn commit hiện tại. |
| `standalone` | Project giữ bản sao runtime và nguồn đã pin, dùng được khi tách khỏi checkout kit trung tâm. Chạy lại `init --mode standalone` để cập nhật. |

Cả hai chế độ dùng lệnh `python .universal-dev-kit/devkit.py` từ project. Mặc định
cài adapter cho ba host. Dùng `--hosts codex,claude` để chọn host hoặc
`--no-hooks` để dùng skill và chỉ dẫn trong repo. Khi mở app, thực hiện trust
và phê duyệt hook theo cơ chế riêng của host. Với project mới clone, chạy
`init` trên máy đó để tạo runtime cục bộ. Khi một linked worktree có cấu hình
hook, hook có thể tìm runner của checkout gốc qua Git common directory. Để
chạy CLI trực tiếp trong linked worktree chưa cài runner, dùng đường dẫn tuyệt
đối đến `devkit.py` của kit hoặc runner gốc, thêm `--project .` với lệnh task.

`init` ghép các mục của kit vào cấu hình project hiện có và giữ chế độ đã cài
khi không truyền `--mode`. Bản shared lấy nội dung đã commit. Bản nguồn không có
Git dùng fingerprint và yêu cầu chạy lại `init` khi runtime đổi. `uninstall PROJECT`
gỡ mục được kit quản lý và báo mục đã được người
dùng sửa cần giữ. Kit giữ cấu hình kiểm chứng, spec và trạng thái task hiện có.

## Từ prompt đến bàn giao

1. Nhập yêu cầu trong chat gốc. Skill chung hướng agent đọc `status` và mở
   hoặc tiếp tục task. Hook nhận prompt cung cấp cùng hướng dẫn khi host
   phát sự kiện và cho phép hook chạy.
2. Agent đọc repo và hỏi những quyết định ảnh hưởng đến hành vi, kiến trúc
   hoặc nghiệm thu. Dùng `start ID` để tạo thay đổi OpenSpec với proposal,
   design, spec delta, `tasks.md` và `trace.json`. `validate` kiểm tra độ
   đầy đủ, quyết định mở, tiêu chí kiểu scenario và liên kết task/check.
3. Người dùng đọc spec, plan và policy kiểm chứng rồi chạy `approve ID`
   trong terminal. Thay đổi tài liệu đã duyệt hay nghĩa vụ kiểm chứng yêu
   cầu duyệt lại. Có thể tick task trong kế hoạch khi thực hiện xong.
4. Agent theo plan, chạy `verify`, xem kết quả và ghi `evidence`. Sửa lỗi,
   cập nhật trạng thái task và chạy lại kiểm chứng sau khi có thay đổi.
5. Ghi independent review và xác nhận thủ công nếu policy yêu cầu.
   `complete` chặn những nghĩa vụ còn thiếu. `status --require-done`
   trả mã lỗi nếu bàn giao chưa hợp lệ.

~~~powershell
python .universal-dev-kit/devkit.py start inventory-filter --kind feature --risk normal --profile web
python .universal-dev-kit/devkit.py validate
python .universal-dev-kit/devkit.py approve inventory-filter
python .universal-dev-kit/devkit.py verify --json
python .universal-dev-kit/devkit.py evidence R1 --implementation src/filter.ts --check test
python .universal-dev-kit/devkit.py complete
python .universal-dev-kit/devkit.py status --require-done
~~~

Thay đổi nhỏ có thể dùng Fast Track với `start ID --fast-track --risk low`.
Fast Track vẫn yêu cầu approval, verification, evidence và completion gate.

Trong ví dụ, hãy cấu hình Web trước, điền spec/trace và hoàn thành các task
trước khi gọi `verify`. Dùng `start ID --spec PATH` để chọn đặc tả hiện có.
Task mới dùng OpenSpec với plan và trace, hoặc dùng Fast Track cho thay đổi ít
rủi ro. Task đã lưu từ phiên bản cũ có thể tiếp tục dùng spec một file trong
phạm vi policy tương thích.
[Hợp đồng spec, policy và bằng chứng](docs/workflow.md) mô tả định dạng đầy đủ,
kiểu task, profile, review và chuyển trạng thái từ bản cũ.

## Tìm skill và công cụ

~~~powershell
python .universal-dev-kit/devkit.py discover
python .universal-dev-kit/devkit.py search "grilling requirement decisions" --stage clarify
python .universal-dev-kit/devkit.py select "browser test" --host codex
python .universal-dev-kit/devkit.py search "playtest acceptance criteria" --profile unity
python .universal-dev-kit/devkit.py route unity
python devkit.py assets gsd --kind workflow
python devkit.py skill matt-pocock grilling
~~~

`discover` liệt kê nguồn bundled, skill cài ở project hoặc user, plugin nhận
diện được, khai báo MCP và executable đã tìm thấy. `search` gọi engine lexical
của SkillRouter đã pin, rồi trả ID dùng với `read-skill ID`. `select` chọn
skill, MCP, plugin hoặc CLI theo task, host và availability evidence, kèm
fallback. Trạng thái khám
phá cho biết bằng chứng cục bộ sẵn có. Việc một MCP xuất hiện trong config
chỉ xác nhận khai báo của nó. Registry không tự khởi chạy MCP hoặc plugin.
Các cụm tiếng Việt thông dụng được bổ sung từ khóa tiếng Anh trước khi xếp
hạng lexical. Với truy vấn chưa có kết quả phù hợp, dùng tên skill hoặc
`route STAGE`.

Xem [audit chín nguồn upstream](docs/upstream-audit.md),
[pin và SHA-256](sources.lock.json), [giấy phép](THIRD_PARTY_NOTICES.md).

## Quyền của host và kiểm chứng

Hook kiểm soát các công cụ sửa file có cấu trúc được adapter liệt kê. Quyền
ghi qua shell, MCP, Unity Editor và công cụ khác do host và project quản lý.
Approval và receipt là kiểm soát quy trình cục bộ. Tiến trình có quyền ghi vào
Git metadata hoặc cấu hình hook có thể sửa các dữ liệu đó. Xem
[ma trận adapter và bằng chứng test](docs/verification.md).

~~~powershell
python -B -m unittest discover -s tests
python devkit.py source-check
~~~
