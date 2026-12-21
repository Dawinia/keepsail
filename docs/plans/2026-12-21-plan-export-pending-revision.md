---
change: 2026-12-21-plan-export-pending-revision
stage: plan
---

# 有计划在等审查，就能导出它对应的约束（#180）

关联 #180，基线 main 99a8db0。

## 目的

只要有计划在等审查，就能导出它对应的约束，和 Change 处于什么状态无关。

认可的评审流程要求每个评审包都带上 `knowledge export` 的输出。实施期间用 `plan redeclare --plan` 提交的计划修订同样要评审，
`review import` 也接受它的结论，导出却拒绝它，这一类评审包因此无法按要求制作。

## 问题与复现

基线 99a8db0 上用临时仓库（真实 Git，安装后的命令行程序）：计划获批、开始实施、`plan redeclare --plan` 提交修订，
状态仍是 `IMPLEMENTATION_IN_PROGRESS`，修订为 `pending`。

- `knowledge export --for plan`：退出码 2，"the plan export is valid only in AWAITING_PLAN_REVIEW"。
- 紧接着 `review import` 导入同一份修订的批准：退出码 0。

原因：导出用生命周期状态判断有没有计划在等审查，导入看的是候选计划本身。两处各写了一份判断。

原限制来自 docs/plans/2026-12-03-knowledge-use.md 的 EXPORT，理由是结论会改变 basis。这个理由只说明导出不能用于已有结论的计划，
不说明必须处于 `AWAITING_PLAN_REVIEW`：修订得到结论之前，生效的批准不变，修订记录的 basis 与当前交付仍可一致。
本计划取代该处对 `--for plan` 的状态限制，其余不变。

## 承诺

### AWAITING 一处判断

"这个 Change 的计划评审处于哪种情形"只有一处判断，`knowledge export --for plan` 与 `review import` 都用它，不各写一份。
它给出下表五种情形之一；除 Change 是否结束外，不看生命周期状态。

| 情形 | 含义 | `review import`（与现在相同） | `--for plan` |
|---|---|---|---|
| 等审查 | 有候选计划，未撤回，还没有结论 | 接受首个结论，结论生效 | 导出 |
| 已有结论 | 候选计划已被拒绝或已获批准，或内容相同的计划以前有过结论 | 不带 `supersedes` 就拒绝；带了则照现有规则处理 | 拒绝 |
| 已撤回 | 候选计划被撤回 | 只留档，不生效 | 拒绝 |
| 没有提交 | 从未提交过候选计划，或重新声明后还没有提交 | 拒绝，没有对象 | 拒绝 |
| 已结束 | Change 已归档或放弃 | 拒绝 | 拒绝 |

所以"等审查"就是 `review import` 会接受首个结论的情形，导出只在这一种情形下可用。以下两件事不属于这处判断，各自照旧：

- 结论写的是另一个对象（旧计划的迟到结论）：这是结论本身的问题，导入只留档。
- 生命周期迁移表是否允许结论对应的事件：见"限制"中的 `PLAN_APPROVED`。

### EXPORT 导出

等审查时，`--for plan` 导出绑定到这份候选计划的约束，输出格式不变，其中的 subject 就是这份候选计划，不是已获批的旧计划。

其余四种情形照样拒绝（退出码 2），并说明是哪一种。获批后候选计划不再单独保留，这时要说"已有结论"，不能说"没有提交"。

交付方面的现有要求不变：最近一次交付必须是当前的，且与候选计划记录的 basis 一致，否则拒绝。
此时给出的下一步必须在当前状态下可行；例如实施期间的修订不能再提示 `plan ready`。

### IMPORT 导入的行为不变

`review import` 改用上述同一处判断，但接受什么、拒绝什么、写入哪些事件都与现在相同，如上表所列。

### CODE `--for code` 的行为不变

接受条件、输出与拒绝信息都不变。

## 限制

- 不改变"内容相同的计划以前有过结论就不再导出"这条现有规则。
- 不改事件格式、状态折叠、生命周期迁移表和评审认可策略。
- 复现时另外发现：在 `PLAN_APPROVED`（获批后、开始实施前）提交的修订，`review import` 会被迁移表拒绝
  （`plan_approved` 不能从 `PLAN_APPROVED` 发出），执行 `implementation start` 之后才能导入。按本计划的目的，这时可以导出；
  导入在该状态下的限制属于迁移表，是已有的另一个问题，本 Change 不改，单独报告给 owner。
- `store/_legacy_log.py` 是旧版读取器的副本，不改。

## 文件范围（估计）

- `src/keepsail/core/approval.py`、`src/keepsail/core/emit_validation.py`、`src/keepsail/core/knowledge.py`
- `src/keepsail/cli/review.py`、`src/keepsail/cli/knowledge.py`
- `tests/unit/core/test_approval.py`、`tests/integration/lifecycle/test_knowledge_use.py`
- `docs/knowledge.md`、`docs/getting-started.md`
- `docs/plans/2026-12-21-plan-export-pending-revision.md`

## 验收

- 提交修订后能导出，subject 等于该修订；覆盖能提交修订的每个状态：`PLAN_APPROVED`、`IMPLEMENTATION_IN_PROGRESS`、
  `AWAITING_CODE_REVIEW`、`CODE_REVIEW_REJECTED`、`READY_TO_MERGE`。首次计划在 `AWAITING_PLAN_REVIEW` 下照旧能导出。
- 除 `PLAN_APPROVED` 外，在上述每个状态下导出之后，`review import` 接受同一份修订的结论，再导出则被拒绝。
- 拒绝的情形各有一例，退出码 2，信息指明是哪一种：已拒绝、已批准（首次计划与修订各一例）、内容相同的计划以前有过结论、已撤回、
  没有提交、重新声明后没有提交、已放弃。
- 导入的各条路径各有一例，写入的事件与基线相同：首个结论、以 `supersedes` 替换、不带 `supersedes` 的第二个结论被拒绝、
  已撤回只留档、旧对象的迟到结论只留档。
- 交付过期时拒绝；首次计划与实施期间的修订各一例，按提示操作后能导出，并核对导出的 subject 与 basis。
- 现有的 `review import` 测试和 `--for code` 测试不改动并通过。原来断言"实施期间不能导出"的测试按本计划改为断言能导出。
- 有测试证明导出与导入用的是同一处判断。
- 复现脚本在本 Change 上重跑，导出成功。
- 全量 pytest、ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
- 计划与代码按当前认可流程评审。本计划不授权推送与合并。
