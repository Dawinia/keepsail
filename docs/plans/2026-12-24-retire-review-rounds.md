---
change: 2026-12-24-retire-review-rounds
stage: plan
---

# 删除旧评审轮次的展示代码

基线 main 2ceb3a1。

## 目的

旧评审流程（轮次、评审者配置、授权、预算）的命令在 2026-09-14 移除，读取和展示它的代码还在：`src` 约 1,900 行，测试约 2,800 行。
它们让 `status` 依赖一份已经不起作用的配置文件，让 `report` 列出一批只统计旧评审记录的指标。本 Change 把它们删掉。

本 Change 由负责重构的协调者在 owner 设定的目标（架构合理、性能高）下提出，范围也由协调者确定。

## 依据

- **旧评审事件不再产生。** 写入它们的代码在 86d2d84（2026-09-14）移除。`status <change>` 读该 Change 的日志；`report` 平时读由这些日志生成的摘要，摘要缺失或过期时才从日志重新生成。
  每个 Change 一份的日志在 2026-12-07 才加入，之前的旧日志只用于切换判断，两个命令都不从中取内容。
  `src` 里现在没有写入这些事件的代码；本仓库 11 个 Change 的日志里也没有。
- **`status` 的旧评审展示仍会走到，但没有有用内容。** 条件是：Change 没有新契约的批准、候选计划或评审证据，状态是等待计划评审、等待代码评审或代码评审被拒绝，
  并且存在 `.harness/review-governance.yaml`。这时显示的是配置里的评审者信息和旧评审进度；
  旧评审事件不再产生，所以进度为零（日志里若有这种事件，会显示轮次计数和过期的来源）。配置文件写错时，`status` 以退出码 2 失败。
- **`report` 的旧评审指标没有新的数据来源。** 除旧评审事件外，它们只统计 `code_review_failed` 中的 findings 和批准事件的 `skipped` 标记，现在的命令都不写这两项。
  对本仓库 11 个 Change 日志的副本运行基线版本的 `report --json`，REPORT 一节列出的字段都是零、空、`false` 或固定文字。
- **评审结论解析没有别的用处。** `core/review_verdict.py` 中除 `read_change_events` 外，只有旧评审代码在用，或者已没有调用方。
- `docs/product-foundations.md` 的迁移政策：历史事件保留当时的含义，但“保留证据不要求继续支持旧行为”，也不为假设中的外部用户增设兼容层。

## 承诺

### STATUS 不再读取旧评审配置

`status` 的结果与 `.harness/review-governance.yaml`、`.harness/review-profiles.local.yaml` 是否存在、内容是否正确无关，
都等于没有这两个文件时的结果。`reviewer`、`review_progress` 两个 JSON 字段和对应的文字只在有旧配置文件时出现，今后不再出现。

### REPORT 只报告仍会产生的记录

`report` 不再输出旧评审流程的指标。`--json` 删除这些字段：

- `findings_resolved`、`findings_open_undisposed`、`findings_wontfix`、`findings_scope`
- `review_rounds_started`、`review_rounds_execution_failed`、`rejected_rounds`、`review_budget_hits`
- `review_attempts_started`、`review_execution_failures`、`review_results_imported`
- `review_runs_total`、`review_runs_with_usage`、`review_runs_with_reported_cost`
- `authorizations`、`authorizations_total`、`review_skips`
- `cost_breakdown` 每行的 `round`、`round_id`、`findings_raised`、`started`、`failed`

其余字段的名称不变，含义只在旧评审记录上有变化。旧评审记录指旧评审事件、`code_review_failed` 中的 findings 和批准事件的 `skipped` 标记。

- 日志里若有旧评审事件，基线把它们计入 `cost_breakdown`、`review_records_*`、`review_tokens`、`review_reported_cost_usd` 和 `review_component_subtotals`，今后不再计入。
- `changes_touched` 仍把旧评审事件当作该 Change 在那个时间有过活动。同一轮次或同一次运行重复记录时，基线只算第一条的时间，今后每条都按自己的时间算，
  所以限定时间范围时，这个数可能比基线大。

日志完好且没有旧评审记录时，其余字段的值不变；日志已损坏时的差别见“限制”。
文字输出和 `--brief` 去掉同一批指标，其余信息保留。文档与输出一致。

### REMOVED 旧代码真正离开

旧评审的轮次推导、治理与评审者配置读取、评审结论解析，从 `src` 中删除，不留兼容入口。只测试它们的测试一并删除。
`init` 为了原样保留已有的两个旧配置文件，仍会读它们的字节，但不解析内容；这部分不在删除之列。

### RESTRICT 不在范围内的部分保持不变

- 旧日志读取器 `store/_legacy_log.py` 与切换代码 `store/_switch.py` 不在范围内，保持不变。
- 事件类型表、状态转换表、状态推导、`event log`，以及写入、读取和检查交付记录的代码不变。旧评审事件的名称仍可识别，
  `attest verify` 的 `budget_holds` 与 skip 披露也保留。
- 没有启用认可策略的工作区走的旧契约路径不变。
- 用户已有的两个旧配置文件不删除、不改写；`init` 对它们的保留方式和 `.gitignore` 条目不变。本仓库自己的 `review-governance.yaml` 也不删除。
- 已退役的 `review` 子命令继续给出原有的退役提示。

## 限制

- **`report --json` 减少字段是用户可见的变化**，读取这些字段的脚本需要修改。它由协调者在 owner 设定的重构目标下提出，owner 于 2026-12-24 确认删除这些字段。
- 有旧配置文件的工作区不再能从 `status` 看到配置里的评审者、模型等信息；文件本身还在。
- Change 日志里若有旧评审记录（现在只可能是手工写入或从别处带来的），其中的用量、费用、findings 和授权在 `status` 与 `report` 中都看不到了；`event log` 仍会列出这些事件。
- **升级后，每个 Change 的日志会重新读取一次。** 升级前已经损坏、却被旧摘要掩盖的日志会因此显现，结果与基线没有摘要时相同。
  命令可能以退出码 2 失败。门禁的判断也可能改变：日志不是合法的 UTF-8 时，原来允许的编辑可能被阻止；完成记录那一行的 JSON 损坏时，原来被阻止的编辑可能被允许。
- 不承诺性能提升。

## 风险边界

本 Change 不改变已启用的认可策略、必需检查的约定，也不改变提供必需检查的 CI 工作流，所以没有 RISK-BOUNDARY 声明。
对应的文件是 `.harness/review-recognition.yaml`、`.harness/verification.yaml`、`.github/workflows/lint.yml` 和 `.github/workflows/test.yml`，都不修改。
实施中若需要改变其中任何一项，先停下来修订计划。

## 文件范围（估计）

- 删除：`src/keepsail/engineering/` 的 `review_runs.py`、`review_governance.py`、`review_profiles.py`，以及 `tests/unit/engineering/` 中对应的三个测试文件
- 修改：`src/keepsail/cli/status.py`、`src/keepsail/cli/report.py`、`src/keepsail/engineering/value_report.py`、`src/keepsail/core/report_facts.py`、`src/keepsail/core/review_verdict.py`
- 文档：`docs/reporting.md`、`docs/README.md`、`docs/limitations.md`、`docs/implementation-architecture.md`、`docs/concepts.md`
- 测试：`tests/integration/cli/test_status.py`、`tests/unit/store/test_index.py`、`tests/unit/cli/test_report.py`、`tests/unit/engineering/test_value_report.py`、
  `tests/unit/engineering/test_review_observations.py`、`tests/unit/core/test_review_verdict.py`、`tests/unit/core/test_ledger_expansion.py`

`status.py` 和其中三份文档（`docs/concepts.md`、`docs/limitations.md`、`docs/implementation-architecture.md`）与尚未合并的 `2026-12-22-merged-change-hint` 重叠。后合并的一方负责合入另一方，两边的行为都要保留。

## 验收

第 1 至 4 条的对比，用基线 2ceb3a1 的源码在同一组日志上产生的输出和它写下的摘要。除第 4 条单独说明的损坏日志外，这些日志都完好。

1. **STATUS**：没有启用认可策略的工作区中，三个 Change 分别处于等待计划评审、等待代码评审、代码评审被拒绝，其中一个的日志含有旧评审事件。
   两个旧配置文件各自分为不存在、内容正确、内容损坏三种情况，共九种组合，各运行 `status`（用 `KEEPSAIL_CHANGE_ID` 依次指定三个 Change）、`status --all`、`status <change>`，
   文字与 `--json` 各一遍：退出码都是 0，输出都与基线版本在两个文件都不存在时相同，运行前后两个文件的字节不变。
   启用认可策略、已有批准的 Change 在两个文件不存在和内容损坏时各运行一遍，输出也与基线版本相同。`cli/status.py` 中不再引用这两个文件。
2. **REPORT，没有旧评审记录的日志**：准备一组日志，包含外部批准与拒绝、有与没有用量和费用的结论（用量既有总数也有只含分项的）、被取代的结论、重新打开、
   已披露与未披露的绕过、门禁拦截、免评审决定；另用本仓库现有 Change 日志的副本。
   新旧版本的 `report --json` 相比，恰好少 REPORT 一节列出的字段，其余字段逐项相等；基线输出中被删除的字段都是零、空、`false` 或固定文字。
   文字输出和 `--brief` 与基线逐行对比，差别只来自被删除的指标。
3. **REPORT，有旧评审记录的日志**：在第 2 条的那组日志里加入旧评审记录，每种旧评审事件至少一条：导入与失败（带用量、费用和 findings）、轮次开始与关闭、授权、预算、结论记录；
   再加上带 findings 的 `code_review_failed` 和带 `skipped` 的批准。新版本的 `report --json` 应当是：
   - `changes_touched` 等于在所选时间范围内有事件的 Change 数，旧评审事件也算，重复的旧评审事件按各自的时间算。
     其他事件的计法与基线相同：重复导入的同一条外部证据只算第一次。其中一个 Change 在所选范围内只有旧评审事件：范围包含该事件时计入，不包含时不计入。
   - 其他每个字段都等于去掉这些旧评审事件、findings 和 `skipped` 标记之后的值。

   文字输出和 `--brief` 也与去掉之后的输出相同，只有 Change 数按上面的规则。`event log` 仍列出这些旧评审事件。
4. 第 2、3 条都在三种时间条件（不限、`--since`、`--until`）下，从两种起始状态各检查一遍：已有基线版本写下的摘要，和没有摘要。
   两种起始状态的结果相同。
   另取已经损坏而大小不变的日志（不是合法 UTF-8、完成记录与校验值不符、某一行 JSON 损坏、文件读不出），从已有基线摘要的状态开始，
   `report`、`status`、`change list` 和门禁的结果都与基线没有摘要时相同。
   `docs/` 中的用户文档不再描述被删除的字段，`docs/reporting.md` 说明旧评审记录只影响 `changes_touched`。
5. **REMOVED**：三个文件不存在，`src` 中没有对它们的引用；`review_verdict.py` 中每个留下的函数都有 `src` 内的调用方；
   `cli/status.py`、`cli/report.py`、`engineering/value_report.py`、`core/report_facts.py` 中不再出现任何旧评审事件的名称。
   被删除的测试逐个列出，并说明它测的是哪段被删代码；同时测试保留行为和被删行为的，只去掉后一部分。其他测试不放宽断言、不新增跳过。
6. **RESTRICT**：`src/keepsail/` 中只有“文件范围”列出的八个文件（三个删除、五个修改）与基线不同，所以旧日志读取器与切换、事件类型、状态转换与推导、
   交付记录、旧契约路径、`init` 和已退役的 `review` 子命令的代码都没有改动；它们现有的测试不修改也通过。
   `docs/state-machine.md`、`.harness/review-governance.yaml`、`.gitignore` 和“风险边界”一节列出的四个文件与基线没有差别。
7. 完整套件、`ruff check src tests scripts`、`mypy`、`lint-imports`、`keepsail knowledge check` 与 `keepsail doc check` 通过。
8. 计划与代码按当前认可流程评审。评审前不 push；本计划不授权推送与合并。
