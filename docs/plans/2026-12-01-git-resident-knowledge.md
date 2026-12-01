---
change: 2026-12-01-git-resident-knowledge
stage: plan
---

# 知识记录放进 Git：单一载体、owner 批量认可、闸门只读一个提交

关联：#162（新 worktree 写不了 attestation）、#147（交付每次提交都失效）、#156（交付体积）。
取代已 abandon 的 `2026-11-30-seed-worktree-knowledge`。

这是三个 Change 中的第 1 个：

1. 本 Change：载体、认可、交付读取来源、追溯、合并闸门。
2. 交付时点与对象：plan 阶段给出适用集合，写进 plan/code 评审对象和会话开始时的输出；reconcile 改为
   Change 追溯里的声明；DSH 流程改版后由 owner 重新认可。
3. 沉淀入口与防腐：owner 裁定、评审 challenge、Change 收尾的提问，以及腐烂信号，进入 owner 的批量队列。

第 2 个 Change 合并后，做一个只改知识记录的小 Change：第一次批量认可（复核现有 12 条 ratified，
并把 owner 的产品原则入库）。它用新闸门验证；下一个 Change 的 plan 评审能否收到这些原则，就是试点的检验。
放在第 2 个 Change 之后，是因为评审包要到那时才包含适用约束。

## 产品依据

只引用 `docs/product-architecture.md` 与 `docs/product-foundations.md` 已确认的内容。

- **Purpose / F2 / C1**：产品知识跨 Change、跨会话长期存在，替换会话或执行者时要能恢复。现在知识状态来自
  每个 checkout 各一份、被 gitignore 的 `.harness/events.jsonl`，新 worktree、新 clone、协作者机器上都恢复不了。
- **C3**：明确为全局或经显式规则选中的生效约束必须交付。新 worktree 里基线已生效的约束算成空集，能交付，
  `knowledge check` 也通过，直到 `attest write` 才失败（语义场景 1：交付缺口）。同一 checkout 内，未合并的
  Change A 的认可会立刻对 Change B 生效，换个 checkout 就不生效，"生效"随 checkout 而变。
- **C4**："agent 可以提出候选，候选不因此获得权威"；"把规则写进知识文档本身不构成认可"。现在 AGENTS.md
  让 agent 自己 `decision ratify`，`ratified_by` 取 git config 身份，分不清是谁认可的。
- **C6**：追溯的对象是"这个 Change 收到了什么、当时的版本、来源"。现在 checkpoint 携带本地日志里所有不在
  基线中的知识事实（包括其他 Change 的），单条最大 13 MB，日志里 26 条共 23 MB。
- **F4**：知识不依赖特定 agent。owner 的原则目前只存在某个 agent 的私有记忆里。
- **职责边界**：本地仓库是 owner 自己的环境，不为防 owner 伪造历史设计机制；历史是否过闸由分支保护和
  CI 负责（另一层证据）。

## 已确认的 owner 决定（2026-12-01）

1. 长期知识放进 Git 记录；本地事件日志只保留每个 Change 自己的过程记录。
2. 一条知识对**其他** Change 生效的时点：它的认可随所属 Change 合并进可信基线时。之前只对所属 Change 生效。
3. `attest verify` 与 `decision check` 的改动是必需检查的改动：写 `RISK-BOUNDARY` 承诺，owner 执行
   `policy accept`。
4. 当前代码不再重验历史 checkpoint；历史 attestation 字节不动，含义由当时的 CI/分支保护证明。
5. C4 的沉淀入口纳入（第 3 个 Change）。
6. 认可是 owner 的批量动作；agent 只能提候选。
7. `docs/decisions` 这种记录形式作为唯一知识载体，补上缺的维度；事件日志里的知识版本存储删除。
8. reconcile 戳移出记录文件（第 2 个 Change）。
9. 第一次批量认可：复核现有 12 条 ratified，加入 owner 的原则（试点）。
10. `d-events-append-only` 收窄为 Change 生命周期事件日志，由 owner 重新认可。
11. 评审包加入适用约束，DSH 流程需重新认可（第 2 个 Change）。
12. 目录改名：只有本项目在用，不需要用户迁移；但设计要照顾其他开源用户。
13. seed Change 已 abandon。

## 承诺

### CARRIER 单一知识载体

- 知识记录是 `docs/knowledge/<id>.md`（由 `docs/decisions/` 改名而来），一条记录一个文件，id 即文件名，
  正文锁哈希。目录可在 `.harness/knowledge.yaml` 的 `records_dir` 配置，默认 `docs/knowledge`。
- 状态保持现有四种：`proposed`（候选）、`ratified`（生效）、`superseded`、`retired`。
- frontmatter 新增：
  - `authority`：`constraint` 或 `guidance`；
  - `applies_to`：`global: true`，或 `paths: [...]`（POSIX 相对段前缀，同现行 selector 语义，不支持 glob）；
    带 `@knowledge:<id>` 锚点的文件也算匹配路径；
  - `source`：来源列表（出处与原文或引用），可选；
  - `recognition`：认可记录（见 RECOGNITION）。
- 现有 25 条记录按原 id 原样迁移。已 ratified 的补 `authority: constraint` 和 `applies_to: global`
  （它们现在在 context 模式下对所有 Change 交付，迁移不缩小交付范围，不悄悄解除约束），
  `recognition` 标为 `legacy-ratify`，保留原 `ratified_by`/`ratified_at`，并注明"待 owner 批量复核"。
  范围的收窄留给第一次批量认可。
- 现行知识协议里的 5 个版本不迁移：它们的 selector 都只指向各自已归档的 Change，实际是那些 Change 的
  承诺；它们的交付与认可记录留在原 attestation 里，含义不变。
- 源码锚点关键字 `@decision:` 改为 `@knowledge:`（63 处，机械替换）。
- CLI 并入一个组：`keepsail knowledge new | show | list | recognize | supersede | retire | check | deliver |
  record`。`keepsail decision` 组只保留 `reconcile` 与 `betray` 两个命令：现有 9 条 tier-2 记录的正文写着这两个
  命令名，第 2 个 Change 把 reconcile 改为 Change 追溯里的声明时，连同这两个命令和整个组一起删除；
  这些正文在第 2 个 Change 之后的第一次批量认可里改写，避免同一批记录被重新认可两次。`knowledge check` 是全仓一致性检查
  （原 `decision check`）；加 `--change <id>` 时同时检查该 Change 的交付义务（原 `knowledge check <change>`）。

### RECOGNITION 认可只由认可的人或流程做出

- 认可策略仍是可信基线上的 `.harness/knowledge-recognition.yaml`（v1 格式不变）。`human_issuers` 与
  `processes` 决定谁能认可、撤销、取代。团队可以把对知识目录的 PR 审批登记为一个认可流程。
- `keepsail knowledge recognize <id>... --decision ratify|retire|reject --by <issuer>`：一次处理多条；
  列出每条正文后，要求在交互终端里输入确认短语；没有交互终端时拒绝，除非用 `--evidence -` 提供
  认可流程的结论（与现行 evidence 字段相同：process、issuer、decision、original_evidence）。
  这不是防 owner 伪造的机制，只是让"认可"成为一个明确的人工动作，agent 在正常流程里做不了。
- 写入记录的 `recognition`：decision、by、process、at、文本哈希；改变生效约束的权威或适用范围、退役生效约束，
  仍要求 `human_authorization`（同现行规则）。
- `knowledge new` 只产生 `proposed`。`ratify`/`supersede`/`retire` 这三个改变权威的动作都经由 `recognize`。
- AGENTS.md 模板改为：agent 只提候选，永远不执行 `recognize`。

### DELIVERY 交付读同一来源，交付点不变

- 适用集合 = 当前树上 `ratified` 记录中，`applies_to` 为 global，或路径匹配该 Change 的
  估计范围 ∪ 实际覆盖 ∪ code subject 清单（含改名两端）。路径上下文缺失时为 unknown，阻塞，同现行。
- 交付点和义务不变：`implementation_started`、`implementation_complete`、`code_review_passed`、
  `merged` 之前，必须有一份与当前适用集合一致的交付记录；`plan_ready` 仍不检查（第 2 个 Change 改）。
- 交付记录（本地日志 `knowledge_delivered`，新 schema）保存：每条记录的 id、文本哈希、正文、认可记录、
  所用路径上下文、basis。
- **basis 只绑定结果（#147 的选项 a，owner 已确认）**：basis = 策略摘要 + 生效批准 + 适用集合（id 与文本哈希）
  + 本 Change 的 challenge 与处置。路径照样记录在交付里供追溯，但不参与摘要。
  只改了不相关路径的提交不再让交付失效。
- 读 records 的 I/O 只在边界：工作树读文件，或在某个提交上一次 `ls-tree` 加批量读 blob。
  计算适用集合、basis、影响的是纯函数，参数为（记录、Change 状态、该 Change 的知识事件、策略），
  不妨碍"一次操作内固定 git 快照、核心不做 I/O"那个 Change。

### TRACE 追溯只针对这个 Change

- 本地日志里保留的知识事件只属于各自的 Change：交付、statement、challenge、acquisition、
  context-acquisition、emitted、execution、applicability 与 disposition 结论。不再有跨 Change 保留、
  checkpoint、seed、legacy bootstrap。
- 新 attestation（v3 信封不变）中，快照的 `knowledge_checkpoint` 字段换成
  `{"schema_version": "knowledge-trace/v1", "records_commit": <head>}`，并把本 Change 的知识事件当作普通
  生命周期事件放进快照（现在它们被剔出生命周期行）。交付里的正文按文本哈希对应 Git 中的记录。
- 不再向本地日志追加 `knowledge_checkpointed`。
- 交付时供给的版本可以在以后任意提交上恢复：记录只增不改正文，被取代的版本仍在 Git 历史与 supersedes 链中；
  交付本身也保存了正文。

### IMPACT 影响与质疑语义保留，实现简化

- 交付过的记录（id + 文本哈希）不在当前适用集合里（被取代、退役、适用范围变化），就是一个影响，
  需要认可流程处置：continue / adjust / reapprove / not_applicable，语义同现行。
- 处置使用该 Change 当前的生效批准。删除 trigger 快照、legacy proof、approval 槽位重建这些只为日志重放服务的机制。
- challenge 不释放约束；依赖它的动作等待裁决，独立工作可以继续。语义同现行。
- 本 Change 不会遇到在途 Change：日志里除本 Change 外没有未结束的 Change。

### GATE 合并闸门只读一个提交（RISK-BOUNDARY）

对每个新增的 v3 attestation，知识部分只做这些，读取 base 和 head 两个提交上的记录：

1. 记录目录在 head 上可解析；ratified 正文的哈希一致；状态或 `recognition` 相对 base 发生变化的记录，
   其 `recognition` 来自 base 上策略认可的 issuer/process，需要 `human_authorization` 的变化带有它。
   base 上未改动的旧记录（含 `legacy-ratify`）照旧有效。
2. 用 head 上的记录和 code subject 清单计算适用集合，与本 Change 最后一次交付一致；没有未处置的影响；
   未解决的 challenge 按现行规则处理。
3. 不读取任何历史 attestation 或 checkpoint。

成本只取决于当前记录数和本 Change 的事件数，不随合并的 Change 数量增长。

### DELETE 删除

- `core/knowledge_checkpoint.py` 整个文件（闭包、重放、compact facts、legacy bootstrap）。
- `core/knowledge.py` 中：全日志知识重放、propose 与 recognition import、版本/当前状态表、
  prefix 绑定的回溯校验、trigger v2 信封、legacy proof、v1 checkpoint 读取、`retain_checkpoint`。
  写入时的并发 CAS 保留，但 revision 改为该 Change 的知识事件摘要，不再是整个日志的字节摘要
  （其他 Change 的事件不再造成冲突）。
- attestation 的 `v2` 与 `v1-bootstrap` 输出（新 Change 都是 v3；`v1` 无知识的旧格式保留）。
- 历史事件类型（`knowledge_proposed`、`knowledge_imported`、`knowledge_operation_v2`、`knowledge_checkpointed`
  等）登记为"历史、不参与计算"，读取时不报警告、不影响生命周期状态。日志本身不改。
- `core/recovery.py` 里针对知识闭包的拒绝逻辑随闭包删除而简化。

### HISTORY 历史含义不变

- `.harness/attestations/` 下所有已提交文件一个字节都不改。它们记录的是当时交付了什么、当时通过了闸门；
  当前代码不再重验。
- 已归档 Change 在 `change resume` 里不再显示旧知识视图，其知识追溯以 Git 中的 attestation 为准。
- `docs/knowledge.md` 改写为新协议，并写明旧格式（knowledge-checkpoint/v1、v2、legacy bootstrap）的字段含义，
  作为阅读历史 attestation 的说明。

### OPEN 照顾其他用户

- 不假设只有一个 owner：认可者由策略列出，可以是多人或某个流程。
- 不假设分支模型：生效时点用现有的可信基线解析器，不写死 `main`。
- 不依赖某个 harness：交付通过 CLI 输出；Claude/Codex hook 是可选适配器，改为读新来源。
- 记录目录可配置，避免与已有 ADR 目录冲突。
- 本仓库的原则作为本仓库的知识记录入库，不写进 keepsail 代码。

### CONTEXT 会话上下文模式改为读记录

`--knowledge-context` 模式（Codex 已安装）的 authority 把原来分开的 `conventions`（全部 ratified decision）和
`knowledge`（匹配的版本）合成一组"适用记录"，schema 升为 `context-authority/v4`。分页、接收观察、
执行前检查的语义不变。

### DOCS 文档

改写 `docs/knowledge.md`；更新 `docs/implementation-architecture.md`、`docs/knowledge-context.md`、
`docs/adopting.md`、`docs/architecture-fitness.md`、`docs/limitations.md`、`docs/cli-reference.md`（生成）、
`docs/product-architecture-coverage.md`（覆盖情况），以及 AGENTS.md 模板与本仓库 AGENTS.md、示例 AGENTS.md。

### RISK-BOUNDARY 风险边界声明

本 Change 修改：

1. 必需检查 `attest-verify` 的知识验证语义（见 GATE）。
2. 必需检查 `decision-check`：命令改为 `keepsail knowledge check --gate-reconcile`，扫描目录与锚点关键字改名，
   新增记录 frontmatter 校验。
3. `merge-gate.yml` 的 `candidate-acceptance` 测试列表（其中的知识测试文件被删除或改写）。
4. 认可策略的适用范围：原来不受策略约束的 decision 认可，从此受 `.harness/knowledge-recognition.yaml` 约束
   （收紧，不放宽）。策略文件本身不改。

owner 看过逐项变化后执行 `keepsail policy accept 2026-12-01-git-resident-knowledge`；作者不代为执行。

## 本 Change 自己按旧义务交付

- 合并闸门用 **base 的代码**验证新 attestation（`merge-gate.yml` 从 BASE_SHA 安装验证器）。所以本 Change 的
  attestation 必须是旧格式：v3 信封 + knowledge-checkpoint/v2，基于 base `745b240` 的闭包。
- 本地 `keepsail` 是从工作树 editable 安装的，实现过程中它的行为会变。为此，本 Change 的全部生命周期命令
  （plan ready、implementation start/record、knowledge deliver、done、review import、attest write）都用一个
  从 `745b240` 非 editable 安装的固定版本执行：`<venvs>/keepsail-745b240`。新代码只由测试和一个
  临时仓库里的端到端演示检验。PreToolUse hook 只读生命周期状态，保持现状。
- 本 Change 的改动使某几条已 ratified 记录的正文不再成立。在 `implementation start` 之后、提交代码之前，
  由 owner 用固定版本 CLI 处理（我起草文字，owner 执行）：
  - `d-events-append-only`：收窄为"Change 生命周期事件日志"，重新 ratify；
  - `d-decision-records`：由新记录 `d-knowledge-records`（目录、格式、四状态、认可方式）取代；
  - `d-dangling-check`、`d-keepsail-pitfall-is-proposed-decision`：正文里的命令名、路径、关键字随改名更新，
    重新 ratify。
- 计划审查和代码审查都用认可的 `dsh-subagent-review`（现行 v1 流程，第 2 个 Change 才改评审包）。

## 验证

### 测量（改前基线来自 2026-11-30 本机实测）

| 项目 | 改前 | 目标 |
|---|---|---|
| `knowledge_checkpoint.baseline` | 148 s，855 次 git 调用，54 MB | 删除 |
| `attest write` | 最长 211 s | 知识部分 < 2 s |
| `attest verify`（知识部分） | 随合并的 Change 数增长 | 只读两个提交，< 2 s |
| 每次知识命令的 git 调用 | 数十到数百次 | 常数次 |
| 本地日志增长 | 每次 attest 追加一个 checkpoint（最大 13 MB） | 不再追加 |
| 知识相关测试耗时 | `test_knowledge_delivery` 213 s、`unit/core/test_knowledge` 179 s | 实测记录，不设硬门槛 |

在临时仓库里对新代码实测上述项目，结果写进 PR 描述；完整串行 pytest 的耗时也记录。

### 语义场景（每条对应测试）

1. **新 worktree / 新 clone**：基线里有一条 global 生效约束，新 worktree 里的 Change 交付时就收到它，
   不需要任何 seed。
2. **跨 checkout 一致**：同一提交上，两个 checkout 算出的适用集合相同。
3. **生效时点**：Change A 认可一条新约束，未合并前 Change B（另一分支）收不到；A 合并、B 并入 base 后，
   B 的交付失效并收到新约束。
4. **agent 不能认可**：没有交互终端、也没有认可流程结论时，`knowledge recognize` 拒绝；直接手改 frontmatter
   把 proposed 改成 ratified，合并闸门拒绝（`recognition` 缺失或 issuer 不在策略里）。
5. **约束降级需要 owner 授权**：把生效约束改成 guidance、缩小范围、退役，没有 `human_authorization` 时拒绝。
6. **在途选择变化（场景 4）**：B 交付过的记录在 base 上被取代，B 合并前必须有处置；continue/adjust/reapprove 语义同现行。
7. **challenge 不释放约束**：challenge 之后，依赖它的路径仍受阻，独立路径可以继续。
8. **#147**：只改不相关路径的提交后，交付仍然有效；改到匹配路径后失效。
9. **追溯恢复**：记录被取代后，从 attestation 和 Git 能恢复当时交付的正文与认可来源。
10. **历史不受影响**：现有 `.harness/attestations/` 字节不变；含旧知识事件的日志能正常推导所有 Change 的状态。
11. **成本不随历史增长**：在有 50 个已合并 Change 的合成仓库上，attest verify 的 git 调用数与只有 1 个时相同。

### 必需检查

`keepsail verify`（ruff、mypy、串行 pytest，2700 s）、`knowledge check`、`doc check`、`doc refs --gate`。

## 范围（估计）

源码：`src/keepsail/core/knowledge.py`、`core/knowledge_checkpoint.py`（删除）、`core/decisions.py`、
`core/decision_check.py`、`core/authoring_check.py`、`core/check_runner.py`、`core/anchor_scanner.py`、
`core/doc_refs.py`、`core/context.py`、`core/emit_validation.py`、`core/events.py`、`core/transitions.py`、
`core/approval.py`、`core/recovery.py`、`core/attestation_format.py`、`core/attestation_replay.py`、
`core/attestation_v3_verify.py`、`engineering/attestation.py`、`engineering/attestation_v3.py`、
`engineering/agents_md_render.py`、`engineering/value_report.py`、`cli/knowledge.py`、`cli/decision.py`（删除）、
`cli/__init__.py`、`cli/attest.py`、`cli/change.py`、`cli/done.py`、`daemon/context_hook.py`、
`daemon/codex_context_hook.py`、`daemon/hook_entry.py`，以及带 `@decision:` 锚点的源码文件。

其他：`docs/decisions/*` → `docs/knowledge/*`、新记录 `docs/knowledge/d-knowledge-records.md`、上面 DOCS 列出的文档、
`AGENTS.md`、`examples/demo-openspec-claude/AGENTS.md`、`.importlinter`、`pyproject.toml`、
`scripts/audit_brand_names.py`、`.github/workflows/decision-check.yml`、`.github/workflows/merge-gate.yml`、
相关测试文件，以及本计划。实施中新增的文件用 `implementation record` 记录。

## 不做

- plan 阶段交付、评审包加入约束、会话开始时交付、reconcile 改为声明（第 2 个 Change）。
- 候选的捕获入口、腐烂信号与队列、`revisit_when`（第 3 个 Change）。
- 第一次批量认可（第 2 个 Change 之后的独立小 Change）。
- 跨仓库知识、语义召回、自动抽取。
- 改动认可策略文件的格式。

## owner 已确认的执行细节（2026-12-01）

1. #147 选项 a：basis 只绑定适用结果，路径只记录不参与摘要。
2. 认可的人工动作：owner 在自己的终端里执行 `keepsail knowledge recognize` 并输入确认短语；团队流程用 `--evidence`。
3. 本 Change 的生命周期命令用从 `745b240` 非 editable 安装的固定 CLI 执行。
4. 正文不再成立的 4 条记录由 owner 在实施开始时处理（作者起草，owner 执行）。
