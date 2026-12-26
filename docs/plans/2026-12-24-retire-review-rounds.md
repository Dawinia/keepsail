---
change: 2026-12-24-retire-review-rounds
stage: plan
---

# 删除旧评审流程的展示代码

基线 main 2ceb3a1。

## 目的

旧评审流程（轮次、评审者配置、授权、预算）的命令已在 2026-09-14 移除（86d2d84），展示它的代码还在：`src` 约 1,900 行，测试约 2,800 行。
`status` 在一些状态下因此仍依赖一份不再起作用的配置文件，文件写错时以退出码 2 失败；`report` 仍列出只统计旧评审记录的指标。本 Change 删掉这些代码。

本 Change 由负责重构的协调者在 owner 设定的目标（架构合理、性能高）下提出。owner 于 2026-12-24 确认从 `report --json` 删除下面列出的字段，并同意把计划收窄到现在的范围。

## 旧评审记录

本计划中的“旧评审记录”指 Change 日志里的这三类内容：

- 旧评审事件：`review_round_started`、`review_result_imported`、`review_run_failed`、`review_round_closed`、`review_round_authorized`、`review_budget_exceeded`、`review_verdict_recorded`；
- `code_review_failed` 事件中的 `verdict`（findings）；
- `plan_approved`、`code_review_passed` 事件上值为真的 `skipped` 标记。

现在的命令不写入这些内容。每个 Change 一份的日志在 2026-12-07 才加入，晚于旧命令的移除；本机现有的 17 份 Change 日志里没有旧评审记录。

## 承诺

### REMOVED 删除旧评审流程的展示

- 从 `src` 删除旧评审的轮次推导、治理与评审者配置的解析、评审结论的解析，以及 `status`、`report` 中展示它们的代码。只测试这些代码的测试一并删除。
- `status` 不再使用 `.harness/review-governance.yaml` 和 `.harness/review-profiles.local.yaml` 的内容，也不再输出 `reviewer`、`review_progress`。
- `report --json` 删除以下字段，文字输出和 `--brief` 去掉同一批指标，用户文档不再描述它们：
  - `findings_resolved`、`findings_open_undisposed`、`findings_wontfix`、`findings_scope`
  - `review_rounds_started`、`review_rounds_execution_failed`、`rejected_rounds`、`review_budget_hits`
  - `review_attempts_started`、`review_execution_failures`、`review_results_imported`
  - `review_runs_total`、`review_runs_with_usage`、`review_runs_with_reported_cost`
  - `authorizations`、`authorizations_total`、`review_skips`
  - `cost_breakdown` 各行的 `round`、`round_id`、`findings_raised`、`started`、`failed`

### UNCHANGED 其余输出不变

日志里没有旧评审记录时：

- `report` 的其余内容不变；
- `status` 的输出与基线在没有上述两个旧配置文件时相同。

### RESTRICT 范围外的部分不变

以下部分的代码不变：旧日志读取器与切换（`store/_legacy_log.py`、`store/_switch.py`）、事件类型表、状态转换与状态推导、`event log`、交付记录的写入与检查、
没有启用认可策略时的旧契约路径、`init` 对两个旧配置文件的保留、已退役的 `review` 子命令的提示。

## 限制

- 读取上述字段的脚本需要修改。
- 有旧配置文件的工作区不再能从 `status` 看到其中的评审者和模型；文件本身还在。
- 日志里若有旧评审记录，不保证 `report` 的数字；`event log` 仍列出它们。
- 不承诺性能提升。

## 风险边界

认可策略、必需检查和提供必需检查的 CI 工作流都不修改，所以没有 RISK-BOUNDARY 声明。
对应的文件是 `.harness/review-recognition.yaml`、`.harness/verification.yaml`、`.github/workflows/lint.yml` 和 `.github/workflows/test.yml`。

## 文件范围（估计）

- 删除：`src/keepsail/engineering/` 的 `review_runs.py`、`review_governance.py`、`review_profiles.py`，以及 `tests/unit/engineering/` 中对应的三个测试文件
- 修改：`src/keepsail/cli/status.py`、`src/keepsail/cli/report.py`、`src/keepsail/engineering/value_report.py`、`src/keepsail/core/report_facts.py`、`src/keepsail/core/review_verdict.py`
- 文档：`docs/reporting.md`、`docs/README.md`、`docs/concepts.md`、`docs/limitations.md`、`docs/implementation-architecture.md`
- 测试：`tests/integration/cli/test_status.py`、`tests/unit/store/test_index.py`、`tests/unit/cli/test_report.py`、`tests/unit/engineering/test_value_report.py`、
  `tests/unit/engineering/test_review_observations.py`、`tests/unit/core/test_review_verdict.py`、`tests/unit/core/test_ledger_expansion.py`

`status.py`、`docs/concepts.md`、`docs/limitations.md`、`docs/implementation-architecture.md` 与尚未合并的 `2026-12-22-merged-change-hint` 重叠。后合并的一方负责合入另一方，保留两边的行为。

## 验收

对比的一方是基线 2ceb3a1 的源码，两边用同一组日志。

1. **REMOVED**
   - 上面三个 `src` 文件不存在，`src` 中没有对它们的引用；`core/review_verdict.py` 只剩仍有调用方的 `read_change_events`；`cli/status.py` 不引用两个旧配置文件。
   - 新旧版本的 `report --json` 相比，少的正是上面列出的字段；`docs/` 的用户文档不再描述这些字段。
   - 列出被删除的测试和它们测的被删代码。同时测试保留行为的测试，只去掉测被删行为的部分；不新增跳过。
2. **UNCHANGED**
   - `report`：日志是一组构造的日志（外部批准与拒绝、有与没有用量和费用的结论、被取代的结论、重新打开、已披露与未披露的绕过、门禁拦截、免评审决定）和现有 Change 日志的副本。
     在不限时间、`--since`、`--until` 三种条件下，`--json` 的其余字段与基线相等；文字输出和 `--brief` 与基线逐行对比，差别只来自被删除的指标。
   - `status`：没有启用认可策略时，取等待计划评审、等待代码评审、代码评审被拒绝三种状态的 Change；启用认可策略时，取一个已有批准的 Change。
     两个旧配置文件不存在、内容正确、内容损坏时，`status`、`status --all`、`status <change>` 的文字与 `--json` 输出，与基线在没有这两个文件时相同，两个文件的字节不变。
3. **RESTRICT**
   - `src/keepsail/` 中与基线不同的文件只有“文件范围”列出的八个；“文件范围”之外的测试不修改也通过。
   - 对含有七种旧评审事件的日志，`event log` 的输出与基线相同。
   - `docs/state-machine.md`、`.gitignore`、`.harness/review-governance.yaml` 和“风险边界”列出的四个文件与基线没有差别。
4. 完整套件、`ruff check src tests scripts`、`mypy`、`lint-imports`、`keepsail knowledge check`、`keepsail doc check` 通过。
5. 计划与代码按当前认可流程评审。评审前不 push；本计划不授权推送与合并。
