---
change: 2026-12-04-knowledge-capture-and-decay
stage: plan
---

# 知识的沉淀入口与腐烂信号：收尾声明、Git 中的信号文件、owner 队列

关联：#167（对 guidance 的 challenge 永远不算未解决）、#175（过时注释与模板措辞）。来源：
`docs/plans/2026-12-01-git-resident-knowledge.md` 的 owner 决定 5（"C4 的沉淀入口纳入（第 3 个 Change）"）与"不做"一节
（"候选的捕获入口、腐烂信号与队列、`revisit_when`（第 3 个 Change）"）。

## 修订说明（修订 5）

第 5 轮计划审查（证据 `codex-plan-354cd2856d6d-9c42473-20261204`）拒绝了修订 4，1 个阻塞问题经核对属实：收尾后新建、又在 `done`
前删掉文件的候选，在 base 与 head 中都不存在，比较不到，也绕过了候选只能经 reject 退出的生命周期。改为：`knowledge new` 在有
Change 时先在追溯中追加 `knowledge_noted`（kind `candidate`：记录 id、正文哈希），它是一个事实；本 Change 的候选是追溯中的
candidate note 与 head 相对可信基线的新记录 id 的并集；追溯中记过的候选在 head 中必须仍存在（任何状态），否则收尾与闸门拒绝。

## 修订说明（修订 4）

第 4 轮计划审查（证据 `codex-plan-679ee9df27e7-82c0dc6-20261204`）拒绝了修订 3，2 个阻塞问题经核对属实：

1. **收尾后提出、又在 `done` 前被认可或拒绝的候选会从比较中消失。**改为：本 Change 的候选是 head 中存在、可信基线中不存在的
   全部记录 id（不论当前状态）。新记录只能经 `knowledge new` 以 `proposed` 进入，之后被认可或拒绝也仍属于这个集合；
   集合由 base 与 head 两个提交得出，闸门可重放。
2. **knowledge-context 模式的会话开始不走 `change resume`。**该模式下 SessionStart 调用 context hook，输出 JSON 摘要。改为：
   context hook 的会话开始摘要同样带上队列摘要（单独的 `knowledge_queue` 字段，标明是 owner 的复核队列、不是约束知识），
   两条路径都测试。

## 修订说明（修订 3）

第 3 轮计划审查（证据 `codex-plan-9bc7b3a01189-218146b-20261204`）拒绝了修订 2，2 个阻塞问题经核对属实：

1. **收尾声明会挡住独立工作判定。**`knowledge check --change` 同时是 `--paths` 独立工作判定的入口，要求收尾声明会让实施中途的
   判定失败。改为：只有 `done`（`implementation_complete`）与合并闸门要求当前的收尾声明；`knowledge check --change` 只在输出中
   报告收尾声明的状态（`close_out` 字段：缺失、过期或当前），不作为阻塞；`--paths` 完全不看它。
2. **事实按"此刻未解决"计算，会让收尾后提出又解决的 challenge 从比较中消失。**改为：事实是追溯中**出现过**的 challenge、豁免与
   doubt（不论之后是否解决），收尾声明的 `facts` 与之比较；只有仍未解决的 challenge、豁免与 doubt 需要处置。

## 修订说明（修订 2）

第 2 轮计划审查（证据 `codex-plan-a2cd1d74a684-ba36173-20261204`）拒绝了修订 1，2 个阻塞问题经核对属实：

1. **认可没有绑定到具体事实。**"记录带有本 Change 的新认可"会让一次较早的认可关闭之后才提出的 doubt、challenge 或豁免。
   改为：`knowledge recognize` 在本 Change 的追溯中追加一条 `close-signals` note，逐项写明它关闭的事实与信号文件；
   只有排在该事实之后的 `close-signals` 才能关闭它。
2. **收尾声明没有记下它覆盖了哪些事实。**新事实若立刻带着信号文件出现，旧声明仍被判为当前的。改为：close-out note 写明它
   覆盖的事实 id；之后出现任何新事实（候选、challenge、豁免、doubt）都使它过期，与是否已有信号文件无关。

非阻塞项：doubt 信号的 `ref` 统一为它的 operation id；CARRY 与闸门的措辞改为"有信号文件，或被记录在案的认可关闭"。

## 修订说明（修订 1）

第 1 轮计划审查（`codex-exec-review/v2`，证据 `codex-plan-b221f8cfd584-3f7336a-20261204`）拒绝了上一版，2 个阻塞问题经核对属实：

1. **认可关闭信号后，收尾声明又要求它。**重新 ratify 不解决 challenge（解决仍靠 uphold 或版本不再适用），豁免也一样，
   所以"每个未解决事实都要有信号文件"与"认可删除信号"冲突。改为：一个事实**已处置**，当且仅当有对应信号文件，或该记录在
   head 带有本 Change 的新认可（见 CAPTURE 的"已处置"定义）；追溯本身不变。
2. **Change 内新建又删除的 doubt 信号不留痕迹。**改为：`knowledge signal` 先在追溯中追加一条 `knowledge_noted`（kind `doubt`），
   再写文件；收尾声明与闸门按追溯中的 doubt note 判定它是否已处置。在同一 Change 中建立又关闭的信号保留在该 Change 的追溯
   （attestation）中，不再声称"留在 Git 历史"。

非阻塞项一并处理：`knowledge check --paths` 只让 constraint 的未解决 challenge 阻塞（现行代码重建阻塞时不分权威），补测试；
固定版本 CLI 写明为独立虚拟环境中从提交 `57a31d1` 非 editable 安装。

## 要解决的问题

载体（Change 1）、交付与使用（Change 2）、第一次按价值复核（#174）已经就位。知识闭环还缺进口和出口：

- **进口**：值得记的东西只靠 agent 自觉 `knowledge new`。owner 的裁定、评审中的质疑、Change 收尾时的经验，没有固定的时刻
  让"有没有该记的东西"被问到。
- **出口**：记录不再成立或不再有价值时，没有任何东西提醒 owner 复核。Change 中的 challenge 与豁免只存在于本地事件日志；
  未解决的 challenge 只要依赖路径没改，合并就放行，之后只留在 attestation 里，再也不会出现在任何人面前。

依据（只引用已确认的内容）：

- **C4 / F3**：知识可以形成候选、被检验、修订、取代、退役，依据与权威变化要保留。
- **领域含义**：知识的状态（candidate、effective、challenged、superseded、retired）与权威（guidance、constraint）是独立的维度；
  "Recognition does not make knowledge permanently true"；语义场景 2：反证可以 challenge 一条知识。
- **F2 / C1**：未解决事项要跨会话保留。
- **覆盖边界**：自动抽取不在 keepsail 的保证范围内；keepsail 不做语义判断。
- **F4**：入口不能依赖某个 harness。

由此 keepsail 的角色是结构性的，不判断价值：(1) 在固定时刻把"有没有该沉淀的东西"变成显式声明；(2) 把候选与信号连同
来源保存在 Git 里，跨过合并；(3) 在 owner 会看到的地方汇总，由 owner 批量处理。

## 已确认的 owner 决定（2026-12-04）

1. 问题界定如上。
2. 入口：Change 收尾时必须有一条知识收尾声明（本 Change 提出的候选，或显式"无"及理由）；`knowledge new` 记下来源 Change。
3. 腐烂信号只来自对价值的质疑：challenge（不分权威）、豁免、"记录不再成立"的疑问、到期的复核条件。代码与记录不吻合、
   锚点消失都不是信号（记录的去留看价值，不看代码是否吻合）。
4. 信号的载体：记录目录下每个信号一个 Git 文件（S2），随 Change 合并；owner 的认可动作关闭它们。不从历史 attestation 推导
   （违反 `p-reuse-settled-results`）。
5. 队列：候选与信号可以合并进可信基线（Q2）；会话开始显示数量与最久一项的时长，同一记录的信号合并展示；不阻塞工作。
   "合并前必须处理"（Q1）作为团队策略选项不在本 Change。
6. #167：对 guidance 的 challenge 记为"未解决但不阻塞"，并进入队列。reject（"这里不采纳"）不产生信号；challenge 产生信号。
7. 闸门改动按 Change 1 的先例在 GATE-CHANGE 中逐项声明，不走 `policy accept`。
8. 顺带修 #175。`done` 对未变对象重跑验证留在 #149；#170 不做；全量 pytest 接近 2700 s 超时的问题本 Change 不处理，
   owner 在本 Change 结束后处理。
9. 只有产品原则写成记录，协作习惯不写：收尾提示与 AGENTS 指引照此措辞，不鼓励把流程习惯变成候选。

## 承诺

### CAPTURE 知识收尾声明

- 新命令 `keepsail knowledge close-out <change> --operation-id <id> --expected-revision <rev> [--none "<reason>"]`：
  1. 计算本 Change 的候选：追溯中 candidate note 的记录 id，与工作树中存在、可信基线中不存在的全部记录 id（不论当前状态：
     新记录只能以 `proposed` 进入，之后被认可或拒绝仍计入）的并集；candidate note 记过的记录在工作树中已不存在时拒绝，
     提示候选只能经 `knowledge recognize --decision reject` 退出；
  2. 计算本 Change 追溯中需要处置的事实：未解决的 challenge（任何权威）、owner 授权的豁免、doubt note；对还没有处置的，
     写出信号文件（见 SIGNALS）；
  3. 在追溯中追加一条 `knowledge_noted`，kind `close-out`：`candidates`（id 列表）、`facts`（它覆盖的全部事实 id：
     challenge 与 doubt 的 operation id、豁免的 evidence id）、`signals`（信号文件路径列表）、`none_reason`（候选为空时必填，
     非空时不允许）；
  4. 输出本 Change 的 challenge、豁免、带理由的 reject，以及提示：owner 的裁定、评审中的原则性意见、踩到的产品层面的坑，
     如果是会约束以后产品工作的原则，用 `knowledge new` 提出；协作习惯不写成记录。
- **事实与顺序**：本 Change 的事实是追溯中**出现过**的 challenge（任何权威，不论之后是否被 uphold 或版本不再适用）、owner 授权的
  豁免、doubt note 与 candidate note（候选只计入 `candidates` 与 `facts`，不需要处置），各有 id，并在本 Change 的追溯中有先后顺序（追溯是追加的）。
- **需要处置的事实**：仍未解决的 challenge（没有 uphold 且版本仍适用）、全部豁免与全部 doubt。已解决的 challenge 不需要信号。
- **已处置**：一个需要处置的事实已处置，当且仅当 (a) 存在 `ref` 等于其 id 的信号文件，或 (b) 追溯中**排在它之后**的某条
  `close-signals` note（见 RECOGNIZE）列出了它，且该 note 指向的记录在 head 带有本 Change 的新认可。较早的认可不能关闭较晚的事实。
  challenge 是否阻塞仍只按 uphold 与版本是否适用判定，与此无关。
- **当前的收尾声明**：最新一条 close-out 的 `candidates` 等于上面第 1 步的集合，`facts` 等于本 Change 追溯中出现过的全部事实 id，
  且每个需要处置的事实都已处置。close-out 之后出现的任何新事实或新候选都使它过期（不论是否已有信号文件、之后是否被解决），
  重跑即可；`close-signals` note 与 uphold 结论不是事实，不使它过期。
- `implementation_complete`（`done`）在启用知识策略时要求当前的收尾声明；合并闸门对 head 提交同样判定（见 GATE-CHANGE）。
  未启用策略时不要求。`knowledge check --change` 只在输出的 `close_out` 字段报告状态（缺失、过期或当前及原因），不因此失败；
  `knowledge check --change --paths`（独立工作判定）不看收尾声明。
- `knowledge new` 增加 `--change`（默认活动 Change）并写入 `proposed: {change, at}`；`source` 照旧必填。有 Change 且启用知识策略时，
  命令先在该 Change 的追溯中追加 candidate note（自己生成 operation id、按当时的 revision 追加），再写记录文件。
- 合并闸门同样要求：追溯中每条 candidate note 的记录在 head 中存在。

### SIGNALS 腐烂信号文件

- 位置：`<records_dir>/signals/<record-id>.<8 位十六进制>.md`。记录加载只读记录目录的直接子文件，子目录不会被当作记录。
- 格式：YAML frontmatter + 正文（理由）：`schema_version: knowledge-signal/v1`、`record`、`kind`
  （`challenge` | `exemption` | `doubt`）、`change`、`raised_at`、`text_hash`（被质疑时的正文哈希）、`authority`、`ref`
  （challenge 与 doubt 的 operation id、豁免的 evidence id）。文件名中的十六进制取自除文件名外内容的摘要。
- 新命令 `keepsail knowledge signal <record-id> --change <c> --operation-id <id> --expected-revision <rev> --reason "..."`：
  对任意 ratified 记录，先在追溯中追加 `knowledge_noted`（kind `doubt`：记录 id、当时的正文哈希、理由），再写出 `doubt`
  信号文件（`ref` 为该 operation id）。不影响本 Change 的工作。reconcile 时判断记录不再成立，改为"写 doubt 信号并停下来问 owner"（reconcile 义务照旧）。
- 信号不是记录，没有权威，不进入交付、导出或适用集合。

### QUEUE owner 队列与会话开始

- 新命令 `keepsail knowledge queue`（只读，读工作树的记录目录）：本 Change 之外也可用。列出
  (a) 候选（`proposed` 记录，含 `proposed.at` / `proposed.change`，旧候选无日期则显示未知）；
  (b) 按记录分组的信号（数量、种类、最早的 `raised_at`、各自的 Change 与理由）；
  (c) 复核到期的记录（见 REVISIT）。JSON 输出与文本输出两种（沿用现有 CLI 约定）。
- 会话开始在两条路径上都给出同一份队列摘要：候选 N 条、信号 M 条（涉及 K 条记录）、复核到期 R 条、最久一项 X 天，
  及 `keepsail knowledge queue`。全为 0 时不输出。
  - 默认 SessionStart（`change resume`，有无活动 Change 都一样）：在适用记录之后加一行文本。
  - knowledge-context 模式（SessionStart 调用 context hook，`daemon/context_hook.py`）：会话开始的 JSON 摘要增加 `knowledge_queue`
    字段（同样的数字与命令，并注明这是 owner 的复核队列，不是需要获取或采纳的约束知识）；该模式会话开始失败时输出的说明
    同样附上这一行。摘要的体积上限照旧。
- 不阻塞任何工作，不计算时间以外的阈值。

### REVISIT 复核条件

- 记录可带可选字段 `revisit: {after: YYYY-MM-DD, when: "<条件说明>"}`，`after` 必填、`when` 可选。
- `revisit`、`proposed` 与 `source` 一样不属于权威字段：不进入 `authority_fields`、版本摘要和交付比较，改动不需要认可。
- 日期到了（`after` 不晚于当天）就进入队列 (c)；没有日期的条件不触发，避免永久噪声。
- `knowledge new` 与 `knowledge recognize` 增加 `--revisit-after` / `--revisit-when`。

### RECOGNIZE 认可关闭信号

- `knowledge recognize <id>...` 的任何决定（ratify、supersede、retire、reject）在同一动作中删除这些记录的信号文件，
  并在输出中列出被关闭的信号。owner 复核后认为记录照旧成立：对它重新 ratify（不改字段），即关闭信号并更新认可时间；
  `--revisit-after` 可同时改下次复核日期。
- 同一动作在 `--change` 指定的 Change 的追溯中追加一条 `knowledge_noted`（kind `close-signals`）：被决定的记录 id、关闭的事实 id
  （本 Change 中提出的）与删除的信号文件路径（含可信基线中已有的）。命令自己生成 operation id 并按当时的 revision 追加，
  owner 不需要额外参数。
- 关闭只是删除文件。已进入可信基线的信号，内容留在 Git 历史中；同一 Change 中建立又关闭的信号，事实和关闭都留在该 Change
  的追溯（attestation）中。

### ISSUE-167 guidance 的 challenge

- 视图中 challenge 未解决的条件改为：没有 uphold，且被质疑的版本仍在本 Change 的适用集合中（constraint 或 guidance）。
- 只有 constraint 的未解决 challenge 阻塞依赖它的路径；guidance 的未解决 challenge 出现在 `unresolved_challenges`，
  不进入 `blocking_reasons`，收尾时转成信号。`knowledge check --paths`（独立工作判定）同样只让 constraint 的 challenge 阻塞。
- `uphold` 对任何权威的 challenge 都可以记录并解决它，语义不变。

### CARRY 未解决事项跨过合并

由 CAPTURE 与 GATE-CHANGE 合起来保证：合并时本 Change 的每个事实（未解决的 challenge、豁免、doubt），要么在 head 提交中有
信号文件，要么被排在它之后、记录在案的认可（`close-signals`）关闭。

### GATE-CHANGE 闸门改动声明

不改 `.harness/review-recognition.yaml` 与 `.harness/verification.yaml`，不是 keepsail 意义上的风险边界，按第 1 个 Change 的
先例在此逐项声明，由 owner 2026-12-04 的确认和认可的计划审查放行：

1. `attest-verify` 的知识部分（`_knowledge_attestation`）新增：启用策略时，追溯中每条 candidate note 的记录在 head 中存在，
   且本 Change 追溯中最新的 close-out 按 head 提交判定是当前的（候选集合按 base 与 head 的记录计算；信号文件与 `close-signals` 所需的认可都读 head 提交，事实顺序取自追溯）；
   否则拒绝。
2. 同一处新增：base 中存在、head 中被删除的信号文件，必须出现在本 Change 某条 `close-signals` note 中，且该 note 的记录在 head
   带有本 Change 的新认可（`recognition.change_id` 为本 Change，且认可与 base 不同）；否则拒绝。head 中的信号文件必须可解析且 `record` 在 head 中存在。
3. 视图的 challenge 判定按 ISSUE-167 改变：guidance 的未解决 challenge 不阻塞，但须已处置（第 1 条）。
4. 新的 note kind `close-out`、`doubt`、`close-signals`、`candidate` 只是 `knowledge_noted` 的 kind，随事件进入 attestation 快照；attestation 格式版本不变。

## 与适用记录的关系

plan 阶段交付（`knowledge deliver --scope`，见评审包中的 `knowledge-export.json`）给出 9 条 constraint 与 1 条 guidance。逐条说明本计划如何遵守：

- `d-keepsail-pitfall-is-proposed-decision`：负面知识仍记成 `proposed` 记录。信号目录不是平行的坑点库：信号不承载知识内容，
  只指向一条已有记录、说明对它价值的质疑；它有出口（认可动作关闭）；队列中的数量是计算出来的，不是手工维护的计数。
- `d-knowledge-records`：仍是一条记录一个文件、四种状态；不增加 challenged 状态，"被质疑"由信号文件表达。新增的 `revisit`、
  `proposed` 是非权威字段，与 `source` 同类；改变权威仍只能经认可。本 Change 改 `core/decisions.py`，按 reconcile 义务复核。
- `d-events-append-only`：close-out 是追加的 `knowledge_noted` 事件；不改写已有事件。
- `d-dangling-check`、`d-keepsail-core-is-base`、`d-gate-governs-git-product`：不改这些行为；新模块放在 `core` 内且不引用上层；
  #175 只改 `gates/decisions.py` 等文件的注释，不改放行清单。
- `p-reuse-settled-results`：队列只读当前记录目录；闸门只读 base、head 两个提交与本 Change 的追溯，不读历史 attestation。
- `p-design-for-open-source-users`：信号目录随可配置的记录目录；一个信号一个文件，团队并行的 Change 不会冲突；入口是 CLI 与
  模板指引，不依赖某个 harness；Q1 留作以后可配置的团队策略。
- `p-owner-env-not-adversary`：删除信号的闸门规则针对 agent 静默丢弃信号；owner 用认可动作关闭信号，不被阻止。
- `p-delete-axiom-violations`（guidance）：reconcile 中"不再成立就停下来问 owner"的口头约定，改为留下信号文件。

## 本 Change 自己按旧义务交付

- 合并闸门用 base（57a31d1 或合并时的 main）的代码验证，旧代码不认识 `close-out` note，所以本 Change 不写它。本 Change 的
  全部生命周期命令（knowledge deliver、plan ready、implementation start/record、done、review import、attest write）用独立虚拟环境
  中从提交 `57a31d1` 非 editable 安装（`pip install git+file://<仓库>@57a31d1`）的固定版本执行，实施中改动源码不影响它。新代码的收尾、信号、队列与闸门由测试和临时仓库中的端到端演示检验，结果附在 PR 中。
- 认可策略取自可信基线（`codex-exec-review/v2`）：计划与代码评审包都原样放入 `knowledge export` 的输出。
- 第一次批量认可欠的检验（#174 的计划 CHECK 第 2 部分）在本 Change 中完成：4 条 p-* 记录是否出现在 plan 阶段
  `knowledge deliver --scope` 的输出、活动 Change 的会话开始输出、计划评审包的 `knowledge-export.json`、导入证据的
  `knowledge_export_verbatim`。任一处缺失即报告 owner，不绕过。

## ISSUE-175 过时注释与模板措辞

按 #175 列出的位置：`.importlinter` 注释中的旧目录；`src/keepsail/gates/decisions.py` 的 docstring 与现状核对；
`gates/decisions.py`、`daemon/hook_entry.py`、`cli/gate.py`、`core/plan_paths.py` 中引用已退役
`d-keepsail-single-gate-policy` 的注释改为直接说明设计理由；AGENTS 模板对候选"retires"的说法改为 `--decision reject`。
只改注释和措辞，不改行为。

## DOCS 文档与指引

- `docs/knowledge.md`：新增"沉淀与复核"一节（收尾声明、信号、队列、复核条件、认可关闭信号），更新 challenge 一段（#167）
  与 Reconcile 一段（不再成立时写 doubt 信号）。
- AGENTS 模板（`engineering/agents_md_render.py`）的知识部分：收尾前运行 `knowledge close-out`；对记录有价值上的怀疑用
  `knowledge signal`；只把产品原则提成候选。重新生成 `AGENTS.md` 与 `examples/demo-openspec-claude/AGENTS.md`，
  控制新增篇幅（#153）。
- CLI 参考随命令更新；`doc check` 通过。

## 验证

### 语义场景（每条对应测试）

1. 启用策略、Change 未做收尾声明：`done`、闸门都拒绝，提示 `knowledge close-out`；做了之后通过。`knowledge check --change` 不因此
   失败，`close_out` 字段报告缺失。
1a. 尚未 close-out 时，以及 close-out 之后又记了一条 guidance challenge、一条 constraint challenge（声明因此过期）时：
   `knowledge check --change --paths <独立路径>` 都通过；对 constraint challenge 的依赖路径阻塞，对 guidance challenge 的依赖路径不阻塞。
2. 没有候选：不带 `--none` 的 close-out 拒绝；带理由通过。有候选时带 `--none` 拒绝。
3. 收尾后再 `knowledge new` 一条候选，或再记一条 challenge：声明过期，`done` 拒绝；重跑 close-out 后通过。
4. 对 guidance 的 challenge（#167）：出现在 `unresolved_challenges`，不阻塞依赖路径（`knowledge check --change` 与
   `--paths <依赖路径>` 两种判定都不阻塞）；close-out 为它写出信号文件；uphold 后不再需要信号。对 constraint 的 challenge
   行为不变（两种判定都阻塞依赖路径）。
5. 依赖路径未改动、constraint challenge 未解决：合并闸门要求 head 中有对应信号文件；有则放行（不再丢失）。
6. owner 授权的豁免：close-out 写出 `exemption` 信号。
7. `knowledge signal` 写出 `doubt` 文件；记录加载不把 `signals/` 下的文件当作记录；信号不进入交付与导出。
8. 删除信号文件而该记录没有本 Change 的新认可：闸门拒绝；`knowledge recognize` 同一动作删除信号并更新认可：闸门放行。
8a. 认可与收尾的先后（challenge 与豁免各一遍）：close-out 之后 owner 对该记录重新 ratify（删除信号）：声明仍是当前的，
   `done` 与闸门通过；先重新 ratify 再 close-out：不再写出信号，声明是当前的。
8b. `knowledge signal` 写出 doubt 后删除文件、没有认可：close-out 重新写出它；闸门对缺少文件且未被关闭的 doubt 拒绝；
   之后 owner 认可该记录（`close-signals` 列出它）时放行。
8c. 先认可记录 K，再对 K 提出新的 doubt、guidance challenge、豁免（各一遍），再删除其信号文件：本地与闸门都判为未处置
   （较早的认可不能关闭较晚的事实）。
8d. close-out 之后再 `knowledge signal`（立刻有信号文件）、再记豁免：旧声明过期，`done` 与闸门拒绝；重跑 close-out 后通过。
8g. close-out（`--none`）之后 `knowledge new` 一条候选，再在 `done` 前删掉它的文件：本地 close-out、`done` 与闸门都拒绝，
   提示用 reject 退出；改为 owner reject 后重跑 close-out，通过。
8f. close-out（`--none`）之后 `knowledge new` 一条候选，再由 owner ratify（另一遍：reject）后才 `done`：旧声明仍过期，本地与
   闸门都拒绝；重跑 close-out 后 `candidates` 含它，通过。
8e. close-out 之后记一条 challenge 并在 `done` 前 uphold（另一遍：被质疑的版本不再适用）：旧声明仍过期，本地与闸门都拒绝；
   重跑 close-out 后 `facts` 含该 challenge、它不需要信号，通过。
   close-out 之后 owner 认可并关闭已覆盖的事实：声明仍是当前的。
9. `knowledge queue`：候选、按记录分组的信号、到期复核三类都列出；默认会话开始的摘要行与 context 模式会话开始的
   `knowledge_queue` 字段数字与之一致，全为 0 时不输出。
10. `revisit`、`proposed` 改动不使交付过期，不需要认可；`revisit.after` 未到期不进入队列。
11. 未启用知识策略：不要求收尾声明，队列命令仍可只读使用。
12. 闸门只读 base 与 head 两个提交和本 Change 的追溯；close-out note 在 attestation 快照中的重放结果与本地一致。

### 必需检查

`keepsail verify`（ruff、mypy、pytest 串行）、`keepsail knowledge check`、`keepsail doc check` 通过；
`attest verify --base origin/main --head HEAD` 通过。

## 范围（估计）

- `src/keepsail/core/knowledge.py`、新增 `src/keepsail/core/knowledge_signals.py`、`core/decisions.py`、`core/knowledge_records.py`、
  `core/attestation_replay.py`
- `src/keepsail/cli/knowledge.py`、`cli/change.py`、`cli/done.py`、`src/keepsail/daemon/context_hook.py`
- #175：`.importlinter`、`src/keepsail/gates/decisions.py`、`src/keepsail/daemon/hook_entry.py`、`src/keepsail/cli/gate.py`、
  `src/keepsail/core/plan_paths.py`
- `src/keepsail/engineering/agents_md_render.py`、`AGENTS.md`、`examples/demo-openspec-claude/AGENTS.md`、`docs/knowledge.md`、
  `docs/cli-reference.md`
- 测试：`tests/unit/core/test_knowledge.py`、新增 `tests/unit/core/test_knowledge_signals.py`、`tests/unit/core/test_decisions.py`、
  `tests/integration/lifecycle/test_knowledge_use.py`、新增 `tests/integration/lifecycle/test_knowledge_capture.py`、`tests/integration/lifecycle/test_knowledge_gate.py`、
  `tests/unit/engineering/test_agents_md_render.py`、
  `tests/integration/adapter/test_codex_context.py`、`tests/integration/adapter/test_claude_context.py`
- `docs/plans/2026-12-04-knowledge-capture-and-decay.md`

## 不做

- 不改必需检查（`.harness/verification.yaml`，含 pytest 超时）、评审认可策略、知识认可策略、attestation 格式版本。
- "合并前必须处理候选与信号"的团队策略（Q1）；按数量或时长的阻塞阈值。
- 自动从计划、评审证据中抽取候选；判断候选或信号的价值。
- 代码评审批准之后的评审意见：要进入候选须 reopen 或留给后续 Change，本 Change 不另设入口（写进文档的已知限制）。
- `done` 复用未变对象的验证（#149）；#169；#170。
