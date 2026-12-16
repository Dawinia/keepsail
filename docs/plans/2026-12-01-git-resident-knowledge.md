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

## 修订说明（修订 1）

第 1 轮计划审查（认可流程 `dsh-subagent-review`，证据 `dsh-plan-3f3fe898969d-aa3a29a-20261201`）拒绝了上一版，
4 个阻塞问题均经核对属实，处理如下；方向（载体、生效时点、认可、单提交闸门）未被质疑，不变。

1. **policy accept 走不通。**keepsail 的风险边界只由 `.harness/review-recognition.yaml` 与 `.harness/verification.yaml`
   两个文件决定（`core/risk_boundary.py`），本 Change 两者都不改，`policy accept` 会拒绝，也产不出 v3。
   owner 2026-12-01 确认：不走 `policy accept`；闸门与 CI 的改动在本计划 GATE-CHANGE 中逐项声明，由 owner 已给出的
   授权和认可的计划审查放行；本 Change 交付普通 v2 attestation。
2. **不能删除 v2 输出。**本仓库评审策略是 `review-recognition/v1`，普通 Change 只能产出 v2。改为 v1/v2/v3 三种格式都保留，
   只替换其中的知识部分；统一格式另开 Change（owner 2026-12-01 决定）。只删除 `v1-bootstrap`。
3. **闸门漏掉了承载权威的字段。**直接改 `authority`、`applies_to`、删除记录、改记录目录，都能不经认可缩小约束。
   改为按 id 逐条对比 base 与 head 的完整记录集（见 GATE），记录不可删除，代码锚点不再参与适用范围。
4. **处置的批准基准被改了。**改为：影响对照的是本 Change 交付该旧版本时记录的批准；challenge 对照提出时记录的批准
   （见 IMPACT）。含义与现行一致：对照"依赖这条知识时的那个批准"。

非阻塞项：`cli/decision.py` 保留（只剩 `reconcile`/`betray`）；同一个 Change 换 checkout 继续不受支持，作为已有限制
写明；历史计划与证据中的旧路径不改。

## 修订说明（修订 5）

第 5 轮计划审查（证据 `dsh-plan-d723af324bf0-49f7e9a-20261201`）确认此前阻塞项均已解决，新提出两条，均为本计划内部不一致，
不涉及新的 owner 决定：

1. **`uphold`、`apply`、`not_applicable` 没有命令入口。**保留 `knowledge import --evidence`，只用于本 Change 的结论
   （见 CONCLUSIONS）；删除的是其中针对版本的 recognition 导入。
2. **闸门对 `supersede` 与正文改动没有要求 `human_authorization`。**改为：凡是改动一条生效约束的正文、权威、适用范围，
   或取代、退役它，都必须带 `human_authorization`；新增约束或扩大范围可由策略内的流程认可。
   `knowledge recognize` 的交互确认本身就记为 `human_authorization`（确认人、时间、确认时展示的记录与改动摘要）。

非阻塞项：补会话上下文 v4 与旧清单可读的场景；写明新代码在本 Change 中只用于文件级的记录维护；措辞更正；
代码评审后刷新交付走 `implementation reopen` 再 `done`；`d-events-append-only` 新正文写明本地日志也保存每个 Change
自己的知识过程事件。

## 修订说明（修订 4）

第 4 轮计划审查（证据 `dsh-plan-268c5f639f73-181fe5a-20261201`）确认此前阻塞项均已解决，只剩一条：本 Change 认可全局记录
`d-knowledge-records` 却不交付给自己，需要 owner 决定。owner 2026-12-01 决定：本 Change 是唯一例外，按旧协议交付，
新目录中的全部记录从合并后才对后续 Change 生效（见"已确认的 owner 决定"第 17 条）。

非阻塞项一并处理：challenge 的 `uphold` 用现有认可策略已有的 `disposition` 流程类别记录（策略文件不改）；增加本 Change
自身例外的场景；`745b240` 只固定 CLI 代码，checkpoint 的基线取 attest 时的实际可信基线；交付在代码评审后刷新时需要新的
代码对象与评审；`knowledge check --change` 保留 `--paths`；"4 条记录"的集合写明；`docs/product-foundations.md` 与
`docs/README.md` 中指向旧目录的链接纳入修改（只改链接）；GATE-CHANGE 补充载荷格式、Stop hook 与 `.harness/knowledge.yaml`；
新认可的记录必须有 `source`；锚点数量更正；闸门第 4 条措辞改为"按 CHALLENGE"。

## 修订说明（修订 3）

第 3 轮计划审查（证据 `dsh-plan-4ff905d2ab1e-e1b0448-20261201`）确认此前的阻塞项除新记录的形状外均已解决，新提出：

1. **challenge 失去了解决路径。**删掉处置后，challenge 一旦提出就永远阻塞依赖它的路径。补上"challenge 的裁决"
   （见 CHALLENGE）：认可流程维持原约束，或 owner 授权豁免，或记录本身被取代/退役后随交付过期消失。
2. **本 Change 自己不交付新记录。**本 Change 按旧协议交付（生命周期用固定版本 CLI，旧账本里没有记录），
   新目录里的记录（含新记录 `d-knowledge-records`）从合并后才对后续 Change 生效。这与"改策略的 Change 按旧义务交付"
   同理；本节和 OLD-OBLIGATIONS 写明这是唯一的例外，新协议的交付行为在临时仓库的端到端演示中检验。
3. **`legacy-ratify` 要求"与 base 完全相同"会拒绝正常的 reconcile。**改为只看承载权威的字段与 `recognition` 是否未变。
4. **新记录 `d-knowledge-records` 缺 review 块**，按现文是 tier-3，reconcile 会拒绝。补上 review 块（tier-2），锚在
   `core/decisions.py`。

非阻塞项：`recognition` 记录 `human_authorization` 的出处；`knowledge-trace/v1` 带 digest，新闸门拒绝新增的旧格式
checkpoint；`core/reducer.py` 纳入范围以登记历史事件类型；`knowledge check` 保留 tier-1 可执行检查；`recognize` 在认可
带 check 的记录前照旧做咬合测试；tier-2 数量更正为"现有 8 条 + 新记录 = 9 条"；补场景；写明测量方法；
`doc refs --gate` 只检查文档里反引号中的标识符（不检查路径），被删除的函数名若仍出现在非计划文档中，随文档改写处理，
`done` 前必须通过。

## 修订说明（修订 2）

第 2 轮计划审查（证据 `dsh-plan-df98f28ffa4c-2819e39-20261201`）确认修订 1 的第 1–3 条已解决，拒绝理由：

1. **处置的批准基准仍与现行不同**（第 1 轮第 4 条未解决）。owner 指出问题在更前面：v2 合入 main 说明它已对 main 生效，
   允许"继续按 v1"本身就会让违反现行约束的代码合入。改为：默认按 main 上生效的版本；继续用旧版本是须 owner 授权的豁免；
   删除 continue/adjust/reapprove 处置，调整与重新批准走现有实施与 plan 修订流程。批准基准的问题随之消失。见 IMPACT。
2. **本 Change 自己会让 `knowledge check --gate-reconcile` 失败。**锚点关键字改名会改动所有带锚点的源码文件，9 条 ratified
   tier-2 记录全部变成 suspect，需要 reconcile；固定版本 CLI 只认 `docs/decisions` 和 `@decision:`，改名后做不了。
   改为：记录维护（`knowledge recognize`、`decision reconcile`、`knowledge check`）用本 Change 的新 CLI，在新目录上执行；
   只有生命周期命令用固定版本 CLI。见"本 Change 自己按旧义务交付"。
3. **`@decision:d-decision-records` 不能机械替换**：它被取代后，锚点要改指 `d-knowledge-records`。
4. **新记录 `d-knowledge-records` 的 frontmatter 没写**：已补上。

非阻塞项一并处理：`recognition` 本身纳入闸门对比；`supersede`/`retire` 不再是独立命令，只是 `recognize` 的决定；
会话上下文的 v2/v3 清单保持可读；`docs/state-machine.md`（生成文档）纳入范围；"记录只增不改正文"的说法改正。

## 修订说明（修订 1）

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
3. `attest verify` 与 `decision check` 的改动必须公开并经 owner 授权。（修订 1：keepsail 的 `policy accept` 只覆盖
   评审策略与 `verification.yaml`，不适用于本 Change；改为在 GATE-CHANGE 中逐项声明，owner 已授权。）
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
14. 不走 `policy accept`，闸门与 CI 改动在计划中逐项声明（修订 1）。
15. attestation 的 v1/v2/v3 格式本次保留，统一格式另开 Change（修订 1）。
16. 知识改版对在途 Change：默认按 main 上生效的版本；继续用旧版本是须 owner 授权的豁免；删除 continue/adjust/reapprove
    处置与执行记录，调整与重新批准走现有流程（修订 2）。
17. 本 Change 是唯一例外：按旧协议交付（当前适用集合为空），本 Change 中认可的记录（含新记录 `d-knowledge-records`
    与改写的 3 条）从合并后才对后续 Change 生效（修订 4）。

## 承诺

### CARRIER 单一知识载体

- 知识记录是 `docs/knowledge/<id>.md`（由 `docs/decisions/` 改名而来），一条记录一个文件，id 即文件名，
  正文锁哈希。目录可在 `.harness/knowledge.yaml` 的 `records_dir` 配置，默认 `docs/knowledge`。
- 状态保持现有四种：`proposed`（候选）、`ratified`（生效）、`superseded`、`retired`。
- frontmatter 新增：
  - `authority`：`constraint` 或 `guidance`；
  - `applies_to`：`global: true`，或 `paths: [...]`（POSIX 相对段前缀，同现行 selector 语义，不支持 glob）。
    适用范围只由记录自己声明；源码里的 `@knowledge:<id>` 锚点只用于一致性检查（tier-2 suspect），不参与适用范围，
    否则删掉一个锚点就能缩小交付范围；
  - `source`：来源列表（出处与原文或引用）。经 `recognize` 新认可的记录必须有；迁移来的旧记录可以没有，
    其来源由 Git 历史与原 ratify 字段提供；
  - `recognition`：认可记录（见 RECOGNITION）。
- 现有 25 条记录按原 id 原样迁移。已 ratified 的补 `authority: constraint` 和 `applies_to: global`
  （它们现在在 context 模式下对所有 Change 交付，迁移不缩小交付范围，不悄悄解除约束），
  `recognition` 标为 `legacy-ratify`，保留原 `ratified_by`/`ratified_at`，并注明"待 owner 批量复核"。
  范围的收窄留给第一次批量认可。
- 现行知识协议里的 5 个版本不迁移：它们的 selector 都只指向各自已归档的 Change，实际是那些 Change 的
  承诺；它们的交付与认可记录留在原 attestation 里，含义不变。
- 源码锚点关键字 `@decision:` 改为 `@knowledge:`（`src/` 中 26 处、`tests/` 中 37 处）。例外：`core/decisions.py` 上的 `@decision:d-decision-records`
  改指新记录 `@knowledge:d-knowledge-records`（前者被取代后不再是 ratified，留着会成为 dangling-up）。
- CLI 并入一个组：`keepsail knowledge new | show | list | recognize | import | check | deliver | record`
  （`import` 只用于本 Change 的结论，见 CONCLUSIONS）。
  取代、退役都是 `recognize` 的决定（`--decision ratify|supersede|retire|reject`），同样需要交互确认或 `--evidence`，
  没有绕过确认的独立命令。`keepsail decision` 组只保留 `reconcile` 与 `betray` 两个命令：现有 9 条 tier-2 记录的正文写着这两个
  命令名，第 2 个 Change 把 reconcile 改为 Change 追溯里的声明时，连同这两个命令和整个组一起删除；
  这些正文在第 2 个 Change 之后的第一次批量认可里改写，避免同一批记录被重新认可两次。`knowledge check` 是全仓一致性检查
  （原 `decision check`）；加 `--change <id>` 时同时检查该 Change 的交付义务（原 `knowledge check <change>`），`--paths` 照旧用于
  检查声明为独立的动作是否依赖未解决的 challenge。

### RECOGNITION 认可只由认可的人或流程做出

- 认可策略仍是可信基线上的 `.harness/knowledge-recognition.yaml`（v1 格式不变）。`human_issuers` 与
  `processes` 决定谁能认可、撤销、取代。团队可以把对知识目录的 PR 审批登记为一个认可流程。
- `keepsail knowledge recognize <id>... --decision ratify|supersede|retire|reject --by <issuer>`：一次处理多条；
  列出每条正文后，要求在交互终端里输入确认短语；没有交互终端时拒绝，除非用 `--evidence -` 提供
  认可流程的结论（与现行 evidence 字段相同：process、issuer、decision、original_evidence）。
  这不是防 owner 伪造的机制，只是让"认可"成为一个明确的人工动作，agent 在正常流程里做不了。
- `knowledge recognize` 在交互终端中的确认本身记为 `human_authorization`：确认人、时间、确认时展示给确认人的记录 id 与
  承载权威字段的改动摘要。通过 `--evidence` 提交的流程结论若需要人的授权，必须另附 `human_authorization`。
- 写入记录的 `recognition`：decision、by、process、at、`human_authorization`（需要时：授权人、时间、原话或其出处的引用），
  以及认可后该记录承载权威字段的摘要
  （status、authority、applies_to、正文哈希、supersedes、superseded_by）。改动一条生效约束的正文、权威或适用范围，
  或取代、退役它，都要求 `human_authorization`（keepsail 不判断正文改动是收紧还是放宽，一律要求）；新增约束、扩大适用范围、
  认可或改动 guidance，可由策略内的流程认可。
- `knowledge new` 只产生 `proposed`。生效、取代、退役这三个改变权威的动作只能经由 `recognize`。
- AGENTS.md 模板改为：agent 只提候选，永远不执行 `recognize`。
- 认可一条带 `check` 的记录前，照旧先做咬合测试（反例必须让检查失败），与现行 `decision ratify` 相同。
- 可信基线上没有启用的 `.harness/knowledge-recognition.yaml` 时，`knowledge recognize` 拒绝并提示先由 owner 启用策略
  （文档给出最小策略样例）；此时只能提候选，已有 ratified 记录（含 `legacy-ratify`）照旧有效。

### DELIVERY 交付读同一来源，交付点不变

- 适用集合 = 当前树上 `ratified` 记录中，`applies_to` 为 global，或路径匹配该 Change 的
  估计范围 ∪ 实际覆盖 ∪ code subject 清单（含改名两端）。路径上下文缺失时为 unknown，阻塞，同现行。
- 交付义务只在可信基线启用了认可策略时生效（同现行）；未启用时，记录仍可用 `knowledge show/list` 读取。
- 交付点和义务不变：`implementation_started`、`implementation_complete`、`code_review_passed`、
  `merged` 之前，必须有一份与当前适用集合一致的交付记录；`plan_ready` 仍不检查（第 2 个 Change 改）。
- 交付记录（本地日志 `knowledge_delivered`，新 schema）保存：每条记录的 id、文本哈希、正文、认可记录、
  所用路径上下文、basis。
- **basis 只绑定结果（#147 的选项 a，owner 已确认）**：basis = 策略摘要 + 生效批准 + 适用集合（id 与文本哈希）
  + 本 Change 的 challenge 与豁免。路径照样记录在交付里供追溯，但不参与摘要。
  只改了不相关路径的提交不再让交付失效。
- 读 records 的 I/O 只在边界：工作树读文件，或在某个提交上一次 `ls-tree` 加批量读 blob。
  计算适用集合、basis、过期原因的是纯函数，参数为（记录、Change 状态、该 Change 的知识事件、策略），
  不妨碍"一次操作内固定 git 快照、核心不做 I/O"那个 Change。

### TRACE 追溯只针对这个 Change

- 本地日志里保留的知识事件只属于各自的 Change：交付、statement、challenge、acquisition、
  context-acquisition、emitted、applicability 结论（含豁免）。不再有跨 Change 保留、
  checkpoint、seed、legacy bootstrap。
- attestation 的三种格式都保留，按现有条件选用（v1：未启用知识协议；v2：启用知识协议的普通 Change；v3：评审策略为 v2
  或改了策略的 Change）。v2 与 v3 快照中的 `knowledge_checkpoint` 字段换成
  `{"schema_version": "knowledge-trace/v1", "records_commit": <head>, "digest": ...}`（带 digest，现行 v2 读取器要求），，并把本 Change 的知识事件当作普通生命周期事件
  放进快照（现在它们被剔出生命周期行）；v1 本来就是本 Change 事件的原样副本，不需要改。交付里的正文按文本哈希对应
  Git 中的记录。
- 不再向本地日志追加 `knowledge_checkpointed`。
- 交付时供给的版本可以在以后任意提交上恢复：每次交付都保存了当时的正文与认可记录；记录正文的每次变化都经过认可，
  旧版本留在 Git 历史中，被取代的记录文件本身也保留（不可删除），supersedes 链可追溯。

### IMPACT 知识变化对在途 Change：默认按 main 上生效的版本（修订 2，owner 2026-12-01 决定）

- 一条知识被别的 Change 改版、退役或改了适用范围并合入 main 后，在途 Change B 并入 main 时，这个版本就对 B 生效。
  B 原来的交付随之过期（basis 中的适用集合变了），`done`、代码评审与合并闸门都要求 B 重新交付当前适用集合，
  实施也要符合新版本。"影响"就是这次过期：`knowledge check` 与过期提示列出哪些记录新增、改版或不再适用。
- 按新版本调整是否需要重新批准，走现有规则：不改变已批准的承诺（目标、验收、明确限制），是批准范围内的实施调整，
  由 agent 处理并经代码评审；改变了承诺，走 plan 修订与认可审查（C2）。不另设"重新批准"机制。
- 例外只有一种：**豁免**。B 要不受某条生效记录的某个版本约束（例如继续按旧版本做），必须有 owner 授权的
  `not_applicable` 适用性结论，绑定 Change、记录 id 与版本文本哈希，带 `human_authorization`（沿用现行
  applicability 结论的规则），记在 B 的追溯中，合并闸门核对它。`apply` 结论（认可流程判定适用）保留，用于路径上下文未知的情况。
- 删除处置结论（continue / adjust / reapprove / not_applicable 四种 disposition）、执行记录（execution）、影响对象与
  其批准基准，以及 trigger 快照、legacy proof、approval 槽位重建。
- challenge 不释放约束；依赖它的动作等待裁决，独立工作可以继续。语义同现行。
- 本 Change 不会遇到在途 Change：日志里除本 Change 外没有未结束的 Change。

### CONCLUSIONS 本 Change 的结论入口（修订 5）

- `keepsail knowledge import <change> --evidence -` 保留，只接受针对本 Change 的结论，证据格式沿用 `knowledge-evidence/v1`
  （evidence_id、kind、subject_id、decision、process、issuer、original_evidence、provenance、authorization_effect）：
  - `applicability`：decision 为 `apply` 或 `not_applicable`，subject 为"记录 id + 文本哈希"，带 `target_change_id`；
    `not_applicable`（豁免）必须是 `requires-human-authorization` 并附 `human_authorization`；
  - `disposition`：decision 只有 `uphold`，subject 为 challenge id。
- issuer/process 必须在认可策略中登记了对应类别（策略已有 `applicability` 与 `disposition`，文件不改）。
- 这些结论写在本 Change 的本地日志，随 attestation 进入追溯；合并闸门用 base 的策略核对它们。
- 删除的是 `knowledge import` 中针对知识版本的 `recognition` 结论（改由 `knowledge recognize` 写入记录文件）。

### CHALLENGE challenge 的裁决（修订 3）

- 本 Change 的 agent 或评审者对某条记录的某个版本提出 challenge（声明依赖路径或 global）。challenge 不解除约束；
  依赖它的路径上的动作阻塞，独立工作可以继续（同现行）。
- 阻塞在以下任一情况下解除：
  1. 认可流程给出 `uphold` 结论（约束维持，工作照约束做），入口见 CONCLUSIONS；
  2. owner 授权的豁免（`not_applicable`，带 `human_authorization`）：该 Change 不受此版本约束；
  3. 被质疑的版本不再生效（经认可被取代或退役，并已进入本 Change 的树）：challenge 随之失效，交付按新集合过期重做。
- 结论记在该 Change 的本地日志，随 attestation 进入追溯；合并闸门核对：依赖未解决 challenge 的路径不能有改动，
  或者该 challenge 已按上述方式解决。

### GATE 合并闸门只读两个提交

对每个新增的 v2 或 v3 attestation，知识部分只做这些，读取 base 和 head 两个提交上的记录。
base 的记录从 base 的配置目录读，head 的记录从 head 的配置目录读，按 id 对应：

1. head 上的记录全部可解析，ratified 正文哈希一致；每条 ratified 记录都有 `recognition`。
   `legacy-ratify` 只允许出现在承载权威的字段与 `recognition` 都与 base 相同的记录上；`reconciled_*` 等不承载权威的
   字段变化不影响这一点（reconcile 照常可用）。
2. base 上的每条记录在 head 上都存在：记录不可删除，只能退役（退役后文件保留）。
3. 与 base 相比，承载权威的字段（status、authority、applies_to、正文哈希、supersedes、superseded_by、recognition）有任何不同的记录，
   以及 head 上新出现且不是 `proposed` 的记录，必须带有新的 `recognition`：issuer/process 在 **base** 的认可策略里，
   且其记录的字段摘要与 head 上的字段一致。base 上 `authority: constraint` 且 ratified 的记录，若正文、authority、
   applies_to 中任一项不同，或状态变为 superseded/retired，还必须带 `human_authorization`（只有 applies_to 扩大、其余不变时除外）。base 上未改动的旧记录（含 `legacy-ratify`）照旧有效。
4. 用 head 上的记录和 code subject 清单计算适用集合，扣除本 Change 中有 owner 授权的豁免后，与本 Change 最后一次交付一致；
   未解决的 challenge 按 CHALLENGE 处理；code subject 中的 `knowledge_basis` 与这次交付的 basis 一致（交付在代码评审后刷新，
   就需要 `implementation reopen`、重新交付、`done`，并取得对新代码对象的评审，同现行）。
5. 新增的 attestation 若仍带旧的 knowledge-checkpoint，拒绝（合并后的 Change 都用 knowledge-trace/v1）。
6. 不读取任何历史 attestation 或 checkpoint。

成本只取决于当前记录数和本 Change 的事件数，不随合并的 Change 数量增长。

### DELETE 删除

- `core/knowledge_checkpoint.py` 整个文件（闭包、重放、compact facts、legacy bootstrap）。
- `core/knowledge.py` 中：全日志知识重放、propose 与针对版本的 recognition 导入（applicability 与 `uphold` 结论保留，
  见 CONCLUSIONS）、版本/当前状态表、
  prefix 绑定的回溯校验、trigger v2 信封、legacy proof、v1 checkpoint 读取、`retain_checkpoint`。
  写入时的并发 CAS 保留，但 revision 改为该 Change 的知识事件摘要，不再是整个日志的字节摘要
  （其他 Change 的事件不再造成冲突）。
- attestation 的 `v1-bootstrap` 输出，以及 v2/v3 中 checkpoint 的生成（`make_checkpoint`）。v1/v2/v3 三种格式本身保留。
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
执行前检查的语义不变。已写下的 v2/v3 清单（manifest）保持可读，旧会话的追溯不受影响。

### DOCS 文档

改写 `docs/knowledge.md`；更新 `docs/implementation-architecture.md`、`docs/knowledge-context.md`、
`docs/adopting.md`、`docs/architecture-fitness.md`、`docs/limitations.md`、`docs/README.md`、
`docs/product-foundations.md`（只改指向旧目录的链接）、`docs/cli-reference.md`（生成）、`docs/state-machine.md`（生成）、
`docs/product-architecture-coverage.md`（覆盖情况），以及 AGENTS.md 模板与本仓库 AGENTS.md、示例 AGENTS.md。

### GATE-CHANGE 闸门与 CI 改动声明

本 Change 不改 `.harness/review-recognition.yaml` 与 `.harness/verification.yaml`，因此不是 keepsail 意义上的风险边界
Change，不使用保留的 `RISK-BOUNDARY` 承诺，也不需要 `policy accept`（会被拒绝）。下列改动由 owner 2026-12-01 明确授权，
经本计划的认可审查放行；CI 层由分支保护负责：

1. CI 作业 `attest-verify` 的知识验证语义（见 GATE），以及 v2/v3 中知识载荷的格式：字段名仍是 `knowledge_checkpoint`，
   内容改为 `knowledge-trace/v1`，读取器随之改变。本 Change 自己仍由 base 上的旧验证器验证。
2. CI 作业 `decision-check`：命令改为 `keepsail knowledge check --gate-reconcile`，扫描目录与锚点关键字改名，
   新增记录 frontmatter 校验；tier-1 可执行检查、dangling 检查、正文哈希锁与 tier-2 suspect 检查照旧保留。
3. `merge-gate.yml` 中 `candidate-acceptance` 的测试列表（其中的知识测试文件被删除或改写）。
4. decision 的认可从此受 `.harness/knowledge-recognition.yaml` 约束（收紧，不放宽）。策略文件本身不改。
5. Stop hook 的提交前一致性检查（authoring-time）改为读取 `docs/knowledge/`，行为不变。

已知缺口，另开 issue：keepsail 的风险边界检测不覆盖 `.harness/knowledge-recognition.yaml`、新增的 `.harness/knowledge.yaml`
（`records_dir`）与 CI workflow，
这三类改动对使用者不会被标出。

## 本 Change 自己按旧义务交付

- 合并闸门用 **base 的代码**验证新 attestation（`merge-gate.yml` 从 BASE_SHA 安装验证器）。所以本 Change 的
  attestation 必须是旧格式：普通 v2 + knowledge-checkpoint/v2。`745b240` 只固定 CLI 的代码；checkpoint 的基线取
  `attest write` 时的实际可信基线（main 前进了就先并入 main 再写）。
- 本地 `keepsail` 是从工作树 editable 安装的，实现过程中它的行为会变。为此，本 Change 的全部生命周期命令
  （plan ready、implementation start/record、knowledge deliver、done、review import、attest write）都用一个
  从 `745b240` 非 editable 安装的固定版本执行：`<venvs>/keepsail-745b240`。新代码中的生命周期、交付与闸门部分只由测试和
  一个临时仓库里的端到端演示检验；本 Change 中真正使用新 CLI 的只有文件级的记录维护（见下）。PreToolUse hook 只读生命周期状态，保持现状。
- 两套 CLI 分工：**生命周期命令**用固定版本；**记录维护**（`knowledge recognize`、`decision reconcile`、`knowledge check`、
  `knowledge new`）用本 Change 的新 CLI，作用在改名后的 `docs/knowledge/` 和 `@knowledge:` 锚点上。CI 的 decision-check
  作业装的是 head 的代码，检查的也是同一套新规则。固定版本只认旧目录，做不了这些。
- 记录相关的实施顺序：
  1. 实现新载体、`knowledge recognize` 和 `knowledge check`，改名目录与锚点，迁移现有 25 条记录（见 CARRIER）。
  2. 本 Change 的改动使 4 条现有 ratified 记录（`d-events-append-only`、`d-decision-records`、`d-dangling-check`、
     `d-keepsail-pitfall-is-proposed-decision`）的正文不再成立，另需新建 1 条记录。由 owner 在自己的终端用新的 `knowledge recognize` 处理
     （作者起草文字，owner 确认并执行）：
     - `d-events-append-only`：正文收窄为"Change 生命周期事件日志（含每个 Change 自己的知识过程事件）"，
       `--decision ratify`（重新认可新正文）；这是对生效约束正文的改动，owner 的交互确认记为 `human_authorization`；
     - 新记录 `d-knowledge-records`：`authority: constraint`，`applies_to: {global: true}`，`source` 指向本计划，
       正文说明记录目录、格式、四状态与"只由认可的人或流程改变权威"，带 review 块（tier-2），锚在 `core/decisions.py`
       （起草稿见 `.harness/scratch/<slug>/owner-record-drafts.md`，不入库）；先 `knowledge new`，再 `--decision ratify`；
       同时对 `d-decision-records` 执行 `--decision supersede`（`superseded_by: d-knowledge-records`），同样记下
       `human_authorization`；
     - `d-dangling-check`、`d-keepsail-pitfall-is-proposed-decision`：命令名、关键字随改名更新，`--decision ratify`。
       另外，`d-dangling-check` 现有正文把 dangling-up/dangling-down 两个方向写反了（代码里 dangling-up 是"锚点指向
       非 ratified 的 id"，阻塞），新正文按代码的实际行为写，请 owner 一并确认。
  3. 锚点改名会改动所有带锚点的源码文件，tier-2 记录都会变成 suspect：现有 ratified tier-2 中除被取代的
     `d-decision-records` 外的 8 条，加上新记录，共 9 条。按它们正文的指示，由作者逐条复核锚定的代码，仍成立则用新 CLI 执行 `decision reconcile`，写明理由；
     不成立则 `decision betray` 并停下来问 owner。
  4. 提交前 `knowledge check --gate-reconcile` 必须通过（与 CI 的 decision-check 作业相同）。
- **唯一的例外（owner 2026-12-01 决定）：本 Change 自己不按新协议交付。**它的交付义务按旧协议在旧账本上计算（当前适用约束为空集），
  新目录中的记录（含新记录）从本 Change 合并后才对后续 Change 生效，与"改策略的 Change 按旧义务交付"同理。
  新协议的交付、检查、豁免、challenge 裁决与闸门，在临时仓库的端到端演示中完整走一遍，结果附在 PR 中。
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

测量方法：同一台 Windows 机器；耗时用命令前后的墙钟时间；git 调用数用 `GIT_TRACE` 输出中的进程启动行计数。
改前数字取 2026-11-30 的实测；改后在本仓库（`attest write`/`verify` 的知识部分）和一个合成仓库（50 个已合并 Change）上
各测一次，结果与原始输出附在 PR 中；完整串行 pytest 的耗时也记录。

### 语义场景（每条对应测试）

1. **新 worktree / 新 clone**：基线里有一条 global 生效约束，新 worktree 里的 Change 交付时就收到它，
   不需要任何 seed。
2. **跨 checkout 一致**：同一提交上，两个 checkout 算出的适用集合相同。
3. **生效时点**：Change A 认可一条新约束，未合并前 Change B（另一分支）收不到；A 合并、B 并入 base 后，
   B 的交付失效并收到新约束。
4. **agent 不能认可**：没有交互终端、也没有认可流程结论时，`knowledge recognize` 拒绝；直接手改 frontmatter
   把 proposed 改成 ratified，合并闸门拒绝（`recognition` 缺失或 issuer 不在策略里）。
5. **改动生效约束需要 owner 授权**：把生效约束改成 guidance、缩小范围、改正文、取代、退役，没有 `human_authorization` 时拒绝；
   新增约束或只扩大范围，策略内的流程认可即可。
5a. **直接改记录绕不过闸门**：不改状态和认可字段，只改 `authority`、`applies_to` 或正文，合并闸门拒绝；删除记录文件，
   拒绝；改 `records_dir` 并只搬走部分记录，拒绝（按 id 对比）；删掉源码里的锚点，适用集合不变。
6. **在途选择变化（场景 4）**：B 按记录 K 的 v1 交付后，v2（与 v1 相反）先合入 main；B 并入 main 后交付过期，
   `done` 与合并闸门要求重新交付含 v2 的集合；没有 owner 授权的豁免时，B 不能带着 v1 的交付合并。
6a. **豁免需要 owner 授权**：B 对 K@v2 的 `not_applicable` 结论缺少 `human_authorization` 时被拒绝；有授权时，合并闸门接受
   不含 K@v2 的交付，且该豁免出现在 B 的 attestation 中。
6b. **调整改变承诺时走 plan 修订**：按 v2 调整需要改验收标准时，必须提交 plan 修订并获认可审查，旧批准不覆盖。
7. **challenge 不释放约束**：challenge 之后，依赖它的路径仍受阻，独立路径可以继续。
7a. **challenge 的裁决**：`uphold` 后阻塞解除、约束照旧适用；owner 授权的豁免后阻塞解除且交付不含该版本；
   被质疑的版本经认可被取代后，challenge 失效、交付过期需重做；缺少 `human_authorization` 的豁免被拒绝。
8. **#147**：只改不相关路径的提交后，交付仍然有效；改到匹配路径后失效。
9. **追溯恢复**：记录被取代后，从 attestation 和 Git 能恢复当时交付的正文与认可来源。
10. **历史不受影响**：现有 `.harness/attestations/` 字节不变；含旧知识事件的日志能正常推导所有 Change 的状态。
10a. **legacy 记录可 reconcile**：一条 `legacy-ratify` 记录只改了 `reconciled_*`，新闸门接受；改了 `applies_to`
    而没有新认可，拒绝。
10b. **本 Change 的例外**：本 Change 的旧协议交付为空集，其 v2 attestation 由旧验证器通过；合并后的第一个 Change
    在新 worktree 中交付时收到 `d-knowledge-records` 等全局记录。
10c. **会话上下文**：context 模式下 authority 为 `context-authority/v4`，适用记录合成一组；一份已有的 v3 清单仍能读出
    当时供给的版本与接收记录。
11. **成本不随历史增长**：在有 50 个已合并 Change 的合成仓库上，attest verify 的 git 调用数与只有 1 个时相同。

### 已有限制（不在本 Change 解决）

一个 Change 的生命周期记录（批准、交付、评审导入）只在它所在 checkout 的本地日志里。新 worktree 能收到基线上的全部知识，
但不能接着做另一个 checkout 里的同一个 Change。这是生命周期层面的既有限制，与知识存放无关，另开 issue 记录。

### 必需检查

`keepsail verify`（ruff、mypy、串行 pytest，2700 s）、`knowledge check`、`doc check`、`doc refs --gate`。

## 范围（估计）

源码：`src/keepsail/core/reducer.py`（登记历史事件类型）、`src/keepsail/core/knowledge.py`、`core/knowledge_checkpoint.py`（删除）、`core/decisions.py`、
`core/decision_check.py`、`core/authoring_check.py`、`core/check_runner.py`、`core/anchor_scanner.py`、
`core/doc_refs.py`、`core/context.py`、`core/emit_validation.py`、`core/events.py`、`core/transitions.py`、
`core/approval.py`、`core/recovery.py`、`core/attestation_format.py`、`core/attestation_replay.py`、
`core/attestation_v3_verify.py`、`engineering/attestation.py`、`engineering/attestation_v3.py`、
`engineering/agents_md_render.py`、`engineering/value_report.py`、`cli/knowledge.py`、`cli/decision.py`（只保留 reconcile/betray）、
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
- 统一 attestation 的 v1/v2/v3 格式（owner 2026-12-01：另开 Change）。
- 扩展风险边界检测到 `.harness/knowledge-recognition.yaml` 与 CI workflow（另开 issue）。
- 修改历史计划（`docs/plans/`）与证据（`docs/evidence/`）中对 `docs/decisions/` 的引用：它们是当时的记录。
  若 `doc refs --gate` 因此报错，在实施中处理并用 `implementation record` 记录。

## owner 已确认的执行细节（2026-12-01）

1. #147 选项 a：basis 只绑定适用结果，路径只记录不参与摘要。
2. 认可的人工动作：owner 在自己的终端里执行 `keepsail knowledge recognize` 并输入确认短语；团队流程用 `--evidence`。
3. 本 Change 的生命周期命令用从 `745b240` 非 editable 安装的固定 CLI 执行。
4. 正文不再成立的 4 条记录由 owner 在实施开始时处理（作者起草，owner 执行）。
