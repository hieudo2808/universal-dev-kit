# Kiểm tra nguồn upstream

Các nhận định dưới đây áp dụng cho các commit trong [sources.lock.json](../sources.lock.json).
Danh mục tệp được đọc trực tiếp từ pin. `assets SOURCE --kind KIND` liệt kê
`skill`, `command`, `workflow`, `hook`, `script` hoặc `all`. Một số bản
nguồn chứa định nghĩa cho nhiều host, dữ liệu kiểm thử và ví dụ. Số tệp
`SKILL.md` trong cây bao gồm cả những bản đó.

| Nguồn | SKILL.md | Bề mặt đã kiểm tra và điều kiện chạy | Vai trò trong UDK |
|---|---:|---|---|
| Superpowers | 15 | `skills/`, `hooks/hooks.json`, `scripts/` và các manifest plugin theo host. Bootstrap có thể đưa quy trình và định dạng spec, plan, worktree riêng vào chat. | Dùng phỏng vấn thiết kế, TDD, debug và hướng dẫn review. Ghi thiết kế và kế hoạch vào thay đổi OpenSpec đang hoạt động. |
| Matt Pocock Skills | 39 | `skills/`, plugin Claude và script kiểm tra nguồn. Các skill có thể yêu cầu tracker, tài liệu domain hoặc công cụ dự án. Một số hướng dẫn tạo issue, sửa tracker hoặc thêm project convention. | Dùng `grilling`, domain modeling và debug. Hành động với tracker yêu cầu quyền riêng của dự án. |
| OpenSpec | 32 | Xem `schemas/spec-driven`, agent contract, bộ tạo command, workflow, `bin/openspec.js` và script build. CLI upstream cần Node ≥22.20 và output `dist/` từ quá trình build. | Dùng mẫu upstream và cấu trúc proposal, design, tasks, spec delta. UDK kiểm tra và băm các tệp của thay đổi, kèm trace. |
| Spec Kit | 2 | `templates/commands`, `workflows/`, integrations, hooks, extension và script shell/PowerShell. CLI Python ≥3.11 từ `pyproject.toml` cần dependency và quản lý `.specify/` cùng bộ spec/plan/tasks riêng. | Dùng tiêu chí làm rõ và hướng dẫn bugfix. Mọi quyết định và task ID ghi vào thay đổi đang hoạt động. |
| GSD | 144 | `commands/gsd`, `gsd-core/workflows`, `hooks/`, `scripts/`, installer và manifest plugin. CLI cần Node ≥24, dependency và phần build để chạy đủ bề mặt. Quy trình tạo `.planning/`, phase và milestone. | Dùng kỹ thuật resume và verification. `status` và worktree hiện tại cung cấp trạng thái tiếp tục. |
| BMad Method | 60 | `src/bmm-skills`, `src/core-skills`, module help/manifest, các runtime script và CLI cài đặt. Gói cần Node ≥20.12 và dependencies, một số hướng dẫn cần `_bmad`, output đã cài đặt hoặc `uv`. | Dùng các kỹ thuật phân tích, thiết kế và review khi phù hợp. Lưu quyết định, việc cần làm và bằng chứng trong UDK. |
| BMad Game Dev Studio | 33 | `src/workflows` chứa game design, production, QA và playtest, cùng plugin, script build và package Node ≥22. Các workflow tham chiếu dữ liệu, module core và output của BMad. | Profile Unity tham khảo thiết kế QA và playtest. Tiêu chí chạy nền và nghiệm thu tương tác do dự án cấu hình. |
| Ponytail | 12 | `skills/`, `commands/`, hooks theo host, script và plugin. Một số source của host chạy Python, shell hoặc JavaScript tùy bề mặt, và có thể nạp chỉ dẫn khi khởi động. | Dùng nguyên tắc sửa tối thiểu và review đơn giản sau khi chốt phạm vi. |
| SkillRouter | 49 | `dist/src/`, CLI/MCP, hook và fixtures. Package Node ≥20. Server MCP upstream dùng SDK và Zod. | Gọi index, xếp hạng và đọc skill bằng engine lexical đã pin. Chạy Node cục bộ, với dữ liệu từ registry và các bộ lọc, qua tiến trình ngắn hạn. |

UDK đăng ký một skill chung và các adapter của mình. Upstream có thể được đọc
đầy đủ, bao gồm nguồn, CLI, hook và workflow. Những installer, service, lifecycle
và hook upstream chỉ chạy khi người dùng chủ động thực hiện một thao tác riêng.
Nếu một hướng dẫn yêu cầu dựng thêm plan, milestone hoặc sprint, áp dụng kỹ
thuật liên quan vào `tasks.md`, `trace.json` và trạng thái hiện tại. Những
thay đổi trạng thái qua host chỉ dùng API workflow của UDK.

`source-check` xác nhận số tệp và SHA-256 theo từng pin. Kiểm thử tích hợp
SkillRouter gọi trực tiếp engine đã ghim. Dependency và hàm ý cài đặt của các
gói còn lại được kiểm tra từ mã và manifest của bản nguồn.
