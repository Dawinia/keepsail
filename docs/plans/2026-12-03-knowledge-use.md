---
change: 2026-12-03-knowledge-use
stage: plan
---

# 知识的使用：plan 阶段交付、评审包与会话开始带上适用约束、reconcile 改为 Change 追溯中的声明

关联：#166（教程文档）、#168（只改 source 导致交付过期）。来源：`docs/plans/2026-12-01-git-resident-knowledge.md`
列出的第 2 个 Change。#167 放到第 3 个 Change；#169 不做；#170 等 owner 决定。

## 修订说明（修订 2）

第 2 轮计划审查（证据 `codex-plan-c76ce6e3c2a0-d2a764b-20261203`）确认修订 1 的两个问题已解决，另提出 2 个阻塞问题，经核对属实：

1. **批准会改变 basis，plan 导出在批准后无法成立。**basis 含 `approval_id` 与 `plan_subject_id`（`core/knowledge.py:632-638`），
   导入批准后交付即过期，新交付的 basis 也不可能等于批准前写入 plan subject 的 basis。改为：plan 导出只在该 plan subject 等待计划评审时有效
   （它的用途就是这一轮评审），批准或拒绝之后拒绝并说明原因；code 导出只在当前 code subject 等待代码评审时有效。删除"交付在后续交付点
   仍然当前"这句错误陈述：批准后照现行规则重新交付（basis 含批准，是现行行为）。场景 4 按真实迁移改写。
2. **只记了导出的哈希，没保留原文。**改为导出原文随导入证据保存：`original_evidence.knowledge_export_verbatim`（与 `response_verbatim` 同样做法），
   进入本 Change 的本地日志和 attestation；`review-artifacts` 下同时保存一份副本。闸门暂不允许写 `review-artifacts` 时先留在评审包的
   `retained/` 下，导入证据本身不受影响。

## 修订说明（修订 1）

第 1 轮计划审查（认可流程 `codex-exec-review`，证据 `codex-plan-f189b2a70cb7-9d4022d-20261203`）拒绝，2 个阻塞问题经核对属实：

1. **修订后的范围被当成新旧范围的并集。**`_context`（`core/knowledge.py:566-580`）以状态中已有的 `scope.files` 为起点再加
   `extra_paths`；计划被拒后把范围从 A 换成 B，算出来的是 A ∪ B，`plan_ready` 写入 B 之后这份交付立刻不再当前。写入端的
   `prepare`（`:817-822`）也不带前瞻路径重算。改为：plan 阶段的路径上下文是"这次 `plan_ready` 生效后的状态"，范围用替换而不是追加，
   交付请求带上这份范围，`prepare` 用同一份范围重算（见 PLAN-DELIVERY）。新增缩小/替换范围后再导出的测试。
2. **新流程不完整，且沿用了不兼容的流程版本。**策略改为 `codex-exec-review/v2` 后，按旧 PROCEDURE 导入 `codex-exec-review/v1`
   的证据会被 `core/approval.py:780-781` 拒绝。附录改为给出完整的新 PROCEDURE（v2 身份、导出文件的保留与哈希）。

非阻塞项一并处理：增加锚定文件改名的测试、写入端新旧比较的测试；导出测试走真实的批准与 code subject 迁移，不只构造 basis。

## 要解决的问题

产品目的是“决策和知识约束 agent”。第 1 个 Change 把知识放进了 Git，但 agent 干活的关键节点还拿不到约束，也没人对照约束检查：

1. 写计划时拿不到约束。`plan_ready` 不检查交付（`core/knowledge.py` 的 `validate_event` 显式跳过它），约束要到
   `implementation_started` 才第一次起作用。这时计划已经批了，返工成本最高。
2. 评审者和新会话看不到约束。keepsail 不组装评审包（`review prepare` 已退役），认可的 Codex 流程的评审包里也没有约束。
   默认的 SessionStart（`change resume`）只附一段原始 JSON。
3. reconcile 是某一个 Change 的行为，却以 `reconciled_*` 指纹戳的形式写进长期记录文件，并由一组独立的 `keepsail decision`
   命令完成，与 Change 生命周期脱节。CI 的 `decision-check` 跑的是 PR 自己的代码，PR 可以连检查本身一起改掉。
4. #166：教程和概念文档还在教已删除的命令。#168：只改 `source` 就让所有在途交付过期。

## 已确认的 owner 决定（2026-12-03）

1. 问题定义如上。
2. reconcile 的新语义：基线是可信基线。一条 ratified tier-2 记录的锚定文件在本 Change 的 diff 里有改动时，本 Change 的追溯里
   必须有针对它的 reconcile 声明，否则阻断。没改到的不需要声明，“从未 reconcile”这个状态取消。dangling 与完整性检查不变。
3. reconcile 闸门放在 `attest-verify`（用可信基线的代码运行）。`decision-check` 去掉 tier-2，保留 dangling、完整性与 tier-1。
4. 评审包带约束：新增只读导出命令；认可流程的 requirements 要求评审包包含这份导出（风险边界，owner 执行 `policy accept`）。
5. 本 Change 自己改到的锚定代码，由作者逐条写复核说明放进代码评审包，并在 PR 中公开这个缺口（只有本 Change 有这个缺口）。
6. 13 条带戳记录的正文在本 Change 内改写：作者起草，owner 用 `knowledge recognize` 认可。
   `d-tier2-reconcile-touches-scope`（proposed）由 owner 退役。

## 承诺

### PLAN-DELIVERY plan 阶段交付

- 交付义务扩展到 `plan_ready`：可信基线启用了认可策略时，`plan_ready` 之前必须有一份与当前适用集合一致的交付，且没有阻塞项。
  其余交付点（`implementation_started`、`implementation_complete`、`code_review_passed`、`merged`）不变。
- plan 阶段的路径上下文是**这次 `plan_ready` 生效后的状态**：范围取本次 `--scope`（**替换**状态中已有的 `scope.files`，不追加；
  不给 `--scope` 时取 reducer 在这次事件后保留的范围），再加上会保留下来的实际覆盖与 code subject 路径（只有实施后修订计划时才非空）。
  `_context` 增加一个 `scope_override` 参数实现这一点，`extra_paths` 的追加语义不变。
- `knowledge deliver` 新增 `--scope`（与 `plan ready` 相同的格式）。交付请求带上这份范围；写入端 `prepare` 用请求中的范围重算适用集合，
  与交付比较；`plan ready` 的检查（`validate_event` 对 `plan_ready`）用事件载荷中的范围重算。三处用同一个 `scope_override`。
  `plan_ready` 写入之后状态中的范围就是这份范围。计划获批后 basis 含批准（现行行为），`implementation_started` 之前照现行规则重新交付。没有路径上下文时，非 global 约束仍按现行规则得到 unknown 并阻塞。
- plan subject 中的 `knowledge_basis` 取这份交付的 basis，不再在有阻塞项时照样写入。
- 计划被拒后修订再 `plan ready`，适用集合按新的范围重新检查。

### EXPORT 评审用的约束导出

- 新命令 `keepsail knowledge export <change> --for plan|code`，只读，不写事件。输出 JSON：change、对应的 subject id
  （plan：最近一次 plan subject；code：当前 code subject）、basis 摘要，以及最近一次交付中的约束和 guidance，每条包含
  id、authority、applies_to、文本哈希与正文。
- 只在该 subject 正等待评审时有效：`--for plan` 要求 Change 处于 `AWAITING_PLAN_REVIEW` 且最近一次 plan subject 尚无结论；
  `--for code` 要求处于 `AWAITING_CODE_REVIEW` 且当前 code subject 尚无结论。此时还要求交付是当前的、交付的 basis 等于该 subject 记录的
  `knowledge_basis`。任一条件不满足就报错并给出原因与下一步（重新 `knowledge deliver`、刷新 subject，或"该对象已有结论，不再导出"）。
  这保证评审者看到的约束就是这个 subject 绑定的那一份；批准会改变 basis，所以导出不在结论之后使用。
- 未启用认可策略时，命令报“无交付义务”并退出非 0，不猜测。

### RISK-BOUNDARY 认可流程要求评审包包含约束导出

`.harness/review-recognition.yaml` 的 process 改动（格式仍是 `review-recognition/v1`）：

- `version: codex-exec-review/v2`（导入证据的 `process.version` 必须随之改为 v2，否则 `core/approval.py:780-781` 拒绝；完整流程见附录 B）；
- `requirements` 新增：
  ```yaml
  knowledge:
    packet: knowledge-export-for-the-exact-subject   # keepsail knowledge export <change> --for <kind> 的原样输出
    reviewer_use: check-against-each-constraint-in-addition-to-own-judgment
    not_an_upper_bound: true
    inapplicable_or_outdated_constraint: state-explicitly
  ```
- `owner_recognition`：`id: owner-recognition-2026-12-03-knowledge-packet`、`recorded_on: "2026-12-03"`，其余不变；
  文件头注释追加 2026-12-03 一段；`policy_digest` 按 `recognition_policy_digest` 重算。
- 必需检查（`.harness/verification.yaml`）不变。
- keepsail 核心仍不解释 `requirements`，不校验评审者是否用了导出；导出命令只保证内容与 subject 一致。
- 评审提示词（流程外约定，本计划附带一份模板，见 PROCEDURE）写明：除评审者自己的判断外，还要逐条对照导出中的约束；
  清单不是检查范围的上限；认为某条约束不适用或已过时，要明确写出。
- 导出原文随导入证据保存：`original_evidence.knowledge_export_verbatim`（原样）与 `knowledge_export_sha256`，因此进入本 Change 的本地日志与
  attestation，可在任何时候还原评审者收到的约束；`review-artifacts` 下另存副本，`verdict.json` 记录其 SHA-256。

owner 看过逐项变化后执行 `keepsail policy accept 2026-12-03-knowledge-use`；作者不代为执行。

### PROCEDURE 流程约定的更新

本计划附录 B 给出完整的新 PROCEDURE（取代 `docs/plans/2026-12-02-codex-review-recognition.md` 中的版本，那份已归档的计划不改），
从 owner `policy accept` 且本 Change 合并之后的下一个 Change 起使用。与旧版的差别只有：流程版本为 `codex-exec-review/v2`；
评审包加入 `knowledge-export.json`；提示词加入约束段落；`verdict.json` 与导入证据记录导出文件的 SHA-256。

### SESSION 会话开始

- 默认 SessionStart（`change resume`）在策略启用时，把现在附加的原始 `report()` JSON 改为可读的约束清单：每条的 id、authority、
  正文，以及阻塞项和下一步命令；`--json` 输出不变。
- 没有活动 Change 时，策略启用则列出 global 约束（id、authority、正文）；未启用时不输出，同现行。
- `--knowledge-context` 模式的分页、接收观察与执行前检查不变。

### RECONCILE reconcile 改为追溯中的声明

- `knowledge_noted` 新增一种 note：`reconcile`，字段为 `record_id`、`text_hash`（声明时 head 上记录正文的哈希）、
  `anchors`（该记录全部锚定文件 → 声明时的指纹，算法同现行 `fingerprint_file`）、非空 `reason`。它不要求依附某次交付
  （tier-2 记录未必在适用集合里）。写入命令：`keepsail knowledge reconcile <change> <record-id> --reason ...`，
  指纹由命令从工作树计算，作者不手填。
- 判定（纯函数，本地与闸门共用）：取 head 上的 ratified tier-2 记录（有 review 块、无可执行检查）；它的锚定文件 = head 上带它锚点的文件 ∪
  base 上带它锚点的文件；与 base...head 的变更文件（含改名两端）有交集时，本 Change 必须有一条针对它的 reconcile note，
  且最新那条的 `text_hash` 等于 head 的正文哈希、`anchors` 等于 head 上全部锚定文件的指纹。之后又改了锚定代码，就要重新声明。
- 复核后认为记录已不成立：不写 reconcile，停下来交给 owner（记录的改写或退役按现行认可流程走）。不再有 `betray`。
- 本地：`done` 与 `knowledge check --change <c>` 用同一个函数提前报出缺少或过期的声明；diff 取 `resolve_contract_base` 的
  merge-base 到工作树。

### GATE-CHANGE 闸门与 CI 改动声明

这两项不改 `.harness/review-recognition.yaml` 与 `.harness/verification.yaml`，不是 keepsail 意义上的风险边界，按第 1 个 Change 的先例
在此逐项声明，由 owner 2026-12-03 的授权和认可的计划审查放行：

1. `attest-verify` 的知识部分新增上面的 reconcile 判定（读 base、head 两个提交上的记录、锚点、源码范围配置与本 Change 的知识事件）。
   旧的知识事件与 attestation 格式不变；新 note 只是 `knowledge_noted` 的一种 kind，随本 Change 的事件进入快照。
2. `decision-check` 作业的命令从 `keepsail knowledge check --gate-reconcile` 改为 `keepsail knowledge check`：去掉 tier-2 suspect /
   unreconciled，保留 tier-1 可执行检查、dangling 检查与正文哈希锁。`--gate-reconcile` 选项删除。

### DELETE 删除

- `keepsail decision` 命令组整个删除（`cli/decision.py`，以及在 `cli/__init__.py` 中的注册）。
- `Decision` 的 `reconciled_anchors`、`last_reconciled_*`、`last_reconcile_kind`、`last_betrayed_*` 字段：不再写出；解析时作为
  历史字段接受并忽略（旧提交上的记录仍可读），`knowledge check` 对仍带这些字段的记录给出警告。本 Change 从全部记录中删除它们。
- `decision_check.run_check` 中的 suspect / unreconciled 计算与 `CheckResult` 的对应字段。

### RECORDS 记录正文

- 13 条 tier-2 记录：删除 `reconciled_*` 戳（非权威字段，不需要认可）；正文中指向 `decision reconcile/betray` 的部分改为新命令和新语义。
  作者起草，放在 `.harness/scratch/2026-12-03-knowledge-use/record-drafts.md`（不入库），owner 在自己的终端执行
  `knowledge recognize`；约束类记录的正文变化同时记下 owner 的 `human_authorization`。
- `d-tier2-reconcile-touches-scope`（proposed）：它描述的“盖戳改动记录文件、从而越出范围”的问题在新机制下不再存在，由 owner 退役。

### ISSUE-168 交付比较

- 交付是否当前，按每条记录的权威字段与正文哈希比较（与 basis 用同一个身份：`authority_digest`），不再比较整条版本字典。
  `source`、`recognition` 的证据细节照旧记录在交付里供追溯，但不参与比较。本地 `current_delivery`、`deliver` 的 stale 判定、
  写入时的 `prepare` 与闸门的 `_knowledge_attestation` 用同一个比较函数。
- `stale_detail` 按实际不同的记录给出原因。

### DOCS 文档

#166：改写 `docs/getting-started.md` 与 `docs/concepts.md` 中的知识部分（当前命令与 `@knowledge:` 锚点），并把这两个文件加入
`doc check` 的命令名同步检查。另外更新 `docs/knowledge.md`、`docs/implementation-architecture.md`、`docs/product-architecture-coverage.md`、
`docs/cli-reference.md`（生成）、`docs/state-machine.md`（若生成结果变化）、AGENTS.md 模板（`engineering/agents_md_render.py`、
`templates/keepsail_workflow.yml`）及本仓库与示例的 AGENTS.md、`.github/workflows/decision-check.yml` 注释。

## 本 Change 自己按旧义务交付

- 合并闸门用 base（f801f53 或合并时的 main）的代码验证，因此本 Change 的 attestation 是现行 v2 + `knowledge-trace/v1`，
  不含新 note。本 Change 的全部生命周期命令（plan ready、implementation start/record、knowledge deliver、done、review import、
  attest write）用从 `f801f53` 非 editable 安装的固定版本执行；新代码的生命周期、导出、reconcile 与闸门由测试和临时仓库中的
  端到端演示检验，结果附在 PR 中。
- 生效的认可策略取自可信基线：本 Change 的计划评审与代码评审仍按 `codex-exec-review/v1` 完成。作者自愿在两个评审包中附上本
  Change 当前交付的约束（用固定版本的 `knowledge show --change` 输出），但这不是认可条件。
- 本 Change 改到的锚定代码：旧的戳被本 Change 删除，新 note 旧验证器不认，因此任何自动 tier-2 闸门都覆盖不到。作者对每条
  锚定文件被改到的 tier-2 记录写一段复核说明（记录 id、改动、为什么仍成立），放进代码评审包由 Codex 一并审查，并在 PR 中公开说明。
  合并后由新闸门覆盖后续 Change。
- 记录维护（`knowledge recognize`、`knowledge check`）用本 Change 的新 CLI；owner 在自己的终端执行认可。

## 验证

### 语义场景（每条对应测试）

1. 启用策略，没有交付就 `plan ready`：拒绝，提示 `knowledge deliver --scope`；交付后通过，plan subject 的 basis 等于交付的 basis。
2. 有路径约束、`plan ready` 不给 `--scope`：unknown 阻塞；给出匹配范围后通过。
2a. 计划被拒后把范围从 A 换成 B（缩小与替换两种）：按 B 交付、`plan ready` 通过，只适用于 A 的约束不在交付中；之后 `knowledge export --for plan`
   对新 plan subject 成功。写入端 `prepare` 对带旧范围的交付请求拒绝（新旧比较）。
3. 只改某条记录的 `source` 并提交：在途交付仍是当前的（#168）；改正文：交付过期，原因指出那条记录。
4. 走真实迁移：`knowledge deliver` → `plan ready` → `export --for plan` 成功（输出等于交付的约束正文，subject 为该 plan subject）→ 导入批准 →
   `export --for plan` 拒绝（已有结论）→ 重新交付（basis 含批准）→ `implementation start` → `done`（生成 code subject）→ `export --for code` 成功 →
   导入代码批准 → `export --for code` 拒绝。另测：等待评审期间交付过期（如记录正文改了）时导出拒绝；计划被拒后 `export --for plan` 拒绝，
   修订并再次 `plan ready` 后对新 subject 成功。
5. 改了某条 tier-2 记录的锚定文件、没有 reconcile note：`knowledge check --change`、`done`、闸门都拒绝；写 note 后通过；
   写 note 后再改锚定文件：拒绝，要求重新声明。
6. 锚定文件没被改到：不需要 note。锚点从文件中删除（base 有、head 无）：需要 note。锚定文件改名（两端都计入变更）：需要 note，
   note 的指纹按 head 上的新路径。
7. 闸门读取 base 与 head 的记录和锚点，不读工作树；新 note 在 attestation 快照中的重放结果与本地一致。
8. 旧记录带 `reconciled_*` 字段：可解析，`knowledge check` 警告；`keepsail decision` 已不存在。
9. 默认 SessionStart：有活动 Change 时输出可读约束清单；无活动 Change 时列出 global 约束；未启用策略时无输出。
10. `decision-check` 的新命令对 dangling、正文哈希不符、tier-1 检查失败仍然失败。
11. `doc check` 覆盖 getting-started 与 concepts 的命令名。

### 必需检查

`keepsail verify`（ruff、mypy、pytest 串行）、`keepsail knowledge check`、`keepsail doc check` 通过；owner `policy accept` 之后
`done` 通过，`attest verify --base origin/main --head HEAD` 通过。

## 范围（估计）

- `src/keepsail/core/knowledge.py`、`core/knowledge_records.py`、`core/decisions.py`、`core/decision_check.py`、`core/anchor_scanner.py`、
  `core/approval.py`、`core/attestation_replay.py`、`core/transition_guard.py`、`core/doc_check.py` 或 `core/doc_refs.py`
- `src/keepsail/cli/knowledge.py`、`cli/plan.py`、`cli/change.py`、`cli/done.py`、`cli/__init__.py`、删除 `cli/decision.py`
- `src/keepsail/engineering/agents_md_render.py`、`src/keepsail/templates/keepsail_workflow.yml`、`scripts/gen_cli_reference.py`
- `.harness/review-recognition.yaml`、`.github/workflows/decision-check.yml`
- `docs/knowledge/*.md`（13 条改写 + 1 条退役）、上面 DOCS 列出的文档、`AGENTS.md`、`examples/demo-openspec-claude/AGENTS.md`
- 对应测试：`tests/unit/core/test_knowledge.py`、`test_knowledge_records.py`、`test_decisions.py`、`test_decision_check.py`、
  删除 `tests/unit/cli/test_decision.py`、`tests/integration/lifecycle/test_knowledge_gate.py`、`tests/unit/cli/` 下 plan/change/knowledge
  相关测试、`tests/unit/engineering/test_agents_md_render.py`、e2e 中提到 reconcile 的两处
- `docs/plans/2026-12-03-knowledge-use.md`

## 不做

- 不改必需检查（`.harness/verification.yaml`）、知识认可策略、attestation 格式版本。
- 不让核心校验评审者是否使用了导出。
- challenge 的沉淀入口与腐烂信号（第 3 个 Change，含 #167）；#169；#170。
- 第一次批量认可（之后单独的 Change）。

## 附录 A：评审提示词中关于约束的段落（模板）

> 评审包中的 `knowledge-export.json` 是本对象绑定的适用约束（keepsail 导出，原样）。除你自己的判断外，还要逐条对照这些约束检查本对象；
> 这份清单不是检查范围的上限。认为某条约束不适用或已过时，明确写出理由。违反一条 constraint 是阻塞问题。

## 附录 B：`codex-exec-review/v2` 的 PROCEDURE（完整）

由实施 agent 在 keepsail 之外执行，keepsail 不启动评审者：

1. **冻结对象**：先提交。评审包放在 `.harness/scratch/<slug>/<plan|code>-review-N/`，含 `manifest.json`（change、subject id、commit、
   各输入文件的 SHA-256、上一轮的 evidence_id 与决定）。内容：
   - 计划评审：候选计划（提交中的 blob 原样）、修订 diff、上一轮原文、owner 任务说明、产品文档；
   - 代码评审：已批准计划、实施 diff、code subject、验证摘要、实施记录、上一轮原文；
   - 两者都含 `knowledge-export.json`：`keepsail knowledge export <change> --for <plan|code>` 的原样输出，其中的 subject id 必须等于 manifest。
     命令失败就不评审，先按它给出的下一步处理。
2. **运行**：每次评审启动一个全新的会话，不复用、不 resume、不 fork。在 Git Bash 中运行
   `codex exec -s read-only -m gpt-6.1-terra -c model_reasoning_effort="high" --json -o <包>/last-message.txt -C <仓库> - < <包>/review-prompt.txt > <包>/codex-events.jsonl`。
   不加 `--ephemeral`，不加任何绕过沙箱或确认的参数。没有中间协调者。提示词要求按冻结的提交读仓库，对照产品文档判断，包含附录 A 的段落，
   并在回答末尾恰好给出三行：`SUBJECT: <subject id>`、`COMMIT: <commit>`、`DECISION: APPROVE` 或 `DECISION: REJECT`。
3. **判定是否有结论**：进程退出码非 0、出现 `turn.failed`、`last-message.txt` 为空、末尾三行缺失、多于一行 DECISION、DECISION 不是
   `APPROVE`/`REJECT`、SUBJECT 或 COMMIT 与 manifest 不符、rollout 的 `turn_context` 中模型、推理强度或沙箱与认可策略不符，都视为没有结论：
   不导入，记下原因后重新运行一个新会话。实施 agent 不改写、不补充、不替评审者解释结论。
4. **保留**：`review-artifacts/<slug>/<plan|code>-review-N/` 下保存 `response.txt`（`last-message.txt` 原样）与 `verdict.json`（subject、commit、
   决定行、thread_id、CLI 版本、模型、推理强度、沙箱、rollout 路径的 `<CODEX_HOME>` 相对形式及其 SHA-256、response、manifest 与
   `knowledge-export.json` 的 SHA-256），以及 `knowledge-export.json` 原样副本。keepsail 闸门不允许写该目录时，保存在评审包的 `retained/` 下，
   状态允许后再移过去，并在 verdict 中注明。导出原文的权威保存位置是第 5 步的导入证据，不依赖这个目录。
   不写绝对路径、用户名或邮箱。
5. **导入**：`keepsail review import <change> --evidence -`，证据对象的顶层字段：
   - `version: review-evidence/v1`；`evidence_id: codex-<plan|code>-<subject 前 12 位>-<head 前 7 位>-<YYYYMMDD>`；
   - `kind`、`subject_id`（等于 manifest 与回答中的 SUBJECT 行）；`decision: approve|reject`（由 DECISION 行映射）；
   - `process: {id: codex-exec-review, version: codex-exec-review/v2}`，`issuer: codex-exec`，`form: json`；
   - 同一对象已有结论时加 `supersedes: <上一条 evidence_id>`；
   - `provenance`：policy_digest（导入时可信基线上的认可策略摘要）、change_id、reviewer_kind `independent_codex_exec_session`、cli_version、model、
     reasoning_effort、sandbox、thread_id、rollout 路径形式与 SHA-256、invoker、transport；
   - `original_evidence`：决定行、commit、`response_verbatim`、`knowledge_export_verbatim`（`knowledge-export.json` 原样），以及 response、manifest
     与 `knowledge_export_sha256`。导入前核对 `knowledge_export_verbatim` 中的 subject id 等于 `subject_id`。
