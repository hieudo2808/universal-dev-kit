# Nguồn upstream

Các nguồn dưới đây được pin theo [sources.lock.json](../sources.lock.json) và
kiểm bằng `source-check` (số file và SHA-256). Mỗi nguồn chỉ được dùng như tài
liệu hướng dẫn: UDK không chạy installer, hook hay CLI của upstream.

| Nguồn | Dùng để làm gì trong UDK | Skill được `route` và `search` |
|---|---|---|
| Superpowers | Brainstorm thiết kế, viết plan, thực thi plan, TDD, debug, review, kiểm trước khi hoàn tất | brainstorming, writing-plans, executing-plans, test-driven-development, systematic-debugging, requesting-code-review, receiving-code-review, verification-before-completion |
| Matt Pocock Skills | Phỏng vấn làm rõ quyết định, domain modeling, thiết kế codebase, chẩn đoán lỗi, TDD, review, handoff | grilling, domain-modeling, codebase-design, diagnosing-bugs, tdd, code-review, handoff, research, improve-codebase-architecture, writing-for-agents |
| Ponytail | Sửa tối thiểu, review đơn giản, audit, theo dõi nợ kỹ thuật | ponytail, ponytail-review, ponytail-audit, ponytail-debt |
| OpenSpec (subset: schemas, docs, README, LICENSE) | Template proposal/design/tasks/spec cho `start`. Luật validate (ADDED/MODIFIED/REMOVED/RENAMED, SHALL/MUST, scenario) và archive được viết lại bằng Python theo `docs/` của OpenSpec, không cần Node 22 | — |
| BMad Game Dev Studio | QA, playtest, performance test cho profile Unity | gds-playtest-plan, gds-test-framework, gds-performance-test |
| SkillRouter | Engine xếp hạng lexical cho `search`, chạy qua `udk/router.mjs` với Node ≥ 20 | — |

Đã bỏ khỏi bundle: GSD, Spec Kit, BMad Method. Chúng có lifecycle, thư mục
trạng thái và CLI riêng (`.planning/`, `.specify/`, `_bmad`) trùng vai trò với
UDK, và các file từng được route (danh mục inventory, YAML runtime) không phải
hướng dẫn agent làm theo được.

Khi một guide yêu cầu tạo plan, spec, tracker, commit hay release theo kiểu
riêng, agent dùng kỹ thuật đó bên trong `tasks.md`, `trace.json` và lifecycle
của UDK. `tests/test_catalog.py` kiểm mọi guide trong `route` đọc được, và
`tests/test_autoflow.py` cùng kiểm tra mỗi guide đều có trong index tìm kiếm.
