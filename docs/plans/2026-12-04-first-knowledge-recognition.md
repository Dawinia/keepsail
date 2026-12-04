---
change: 2026-12-04-first-knowledge-recognition
stage: plan
---

# 第一次批量认可：按价值复核现有知识记录，写入 owner 的产品原则

来源：`docs/plans/2026-12-01-git-resident-knowledge.md` 的 owner 决定第 9 条（第一次批量认可：复核现有 12 条 ratified，
加入 owner 的原则），排在第 2 个 Change（`2026-12-03-knowledge-use`，PR #173）之后，因为评审包和会话开始的输出要到那时才带上适用记录。
下一个 Change（Change 3）的 plan 补给、评审包与会话开始输出能否带上这些原则，就是本 Change 的检验。

## 修订说明（修订 4）

第 4 轮计划审查（证据 `codex-plan-3085b86f0643-5ec12e7-20261204`；同一对象的前一个会话自述未读完，不算结论，未导入）确认第 3 轮的问题随撤回收窄已解决，
另提出 1 个阻塞问题，经核对属实："不做"一节仍写着"除两行锚点注释"，与 ANCHORS 要删除的 9 行矛盾。改为"除 ANCHORS 列出的 9 行锚点注释"。

## 修订说明（修订 3）

第 3 轮计划审查（证据 `codex-plan-6331940cf85d-0346960-20261204`）仍拒绝 d-dangling-check 的收窄：`.harness/source-paths.yaml` 与 `.github/workflows/decision-check.yml`
同样能削弱它。三轮的阻塞都在"收窄到哪里不会漏送"上，方向不收敛。owner 2026-12-04 重新确定本 Change 的意义（owner 决定第 4、5 条）：
不再按路径收窄，保留的记录维持 global；改为按更严格的价值标准再退役 4 条记录。因此第 1–3 轮关于收窄范围的发现
随收窄一并撤销，不再适用；d-dangling-check 正文按第 2 轮的意见如实描述阻塞条件的改动保留。

## 修订说明（修订 2）

第 2 轮计划审查（证据 `codex-plan-3f8d600878ec-0f95d7d-20261204`）确认修订 1 的 3 个问题已解决，另提出 2 个阻塞问题，经核对属实：

1. **d-dangling-check 收窄到检查器文件会漏送。**锚点由 `core/anchor_scanner.py` 扫描，阻塞由 `cli/knowledge.py` 的退出码实现，改它们同样能让检查失效。
   改为 `applies_to: {paths: [src]}`。
2. **草稿正文说的比检查器做的更强。**检查器对没有 `ratified_text_hash` 的 ratified 记录只警告，并把它算作有效（`core/decision_check.py:75-94`）。
   正文改为如实描述：阻塞的是"不是 ratified 记录，或正文与哈希不符的 ratified 记录"。无哈希的 ratified 只是迁移遗留形态（认可总会写入哈希，
   合并闸门要求 ratified 正文与哈希一致），不需要在这条记录里约束。

## 修订说明（修订 1）

第 1 轮计划审查（认可流程 `codex-exec-review`，证据 `codex-plan-f2a8635ec30d-76341d9-20261204`）拒绝，3 个阻塞问题经核对属实：

1. **d-keepsail-core-is-base 收窄到 `src/keepsail/core` 会漏送。**记录本身写明违反可经由传递依赖（例如 adapters）引入，只改中间模块的
   Change 收不到它；改 `.importlinter` 合约也能削弱它。改为 `applies_to: {paths: [src, .importlinter]}`。
2. **d-state-pure-fold 的范围漏写。**作者向 owner 提议时它属于收窄到 `src` 的实现不变量，表中遗漏，导致 CHECK 的 global 集合不成立。补上 `src`。
3. **CHECK 没有覆盖 owner 要求的三个出口。**增加 Change 3 进行中时的会话开始输出，以及 Change 3 实际评审包中的导出与导入证据。

## 要解决的问题

1. Change 1 迁移时，全部记录都按默认的 `constraint` / `global` 处理，3 条仍是 `legacy-ratify`、没有 `source`。
   不少记录是 2026-06 agent 为试用 decision 机制，从现有代码描述出来的（`docs/plans/2026-06-09-capability-retirement-design.md`
   的 keep 表、提交 9a727a2、ceada54、afedee1），从未按价值复核过。适用范围过宽，会把实现细节送给与之无关的 Change。
2. owner 的产品原则只存在某个 agent 的私有记忆里（F4：知识不依赖特定 agent），后续 Change 的作者与评审者收不到。

## 已确认的 owner 决定（2026-12-04）

1. **复核的标准是价值，不是与代码是否一致。**一条知识有价值而代码不符，是实现偏差（记为缺口），不是改记录的理由；
   改写只为让正文表达真正有价值的部分。
2. **原则的分法**：只有带理由、供后续设计判断用的产品立场进入知识记录（4 条，见 PRINCIPLES）。"先问 owner"、"接受规则前先查来源"、
   "评审没读完不算结论"、"从产品目的出发诊断"是 agent 与 owner 的协作方式，已由产品架构、AGENTS.md 或认可的评审流程覆盖，
   不写成记录（"评审没读完不算结论"以后另开 Change 写进评审流程）。前三条原则为 `constraint`，"删除不打补丁"为 `guidance`，均为 global。
3. `d-dangling-check` 保留；`d-keepsail-identity-resolution-order` 与 `d-keepsail-gh-cli-not-rest` 不留（retire）。
   它们指向的代码与测试是产品功能，照常保留，只删除锚点注释。
4. **这个 Change 的意义是按价值整理知识：移除没有价值的，改正不准确的，补上缺少的原则。**按路径收窄 `applies_to` 不做：
   第 1–3 轮计划评审表明"哪些路径能削弱一条记录"是开放的语义判断，收窄换来的只是只改文档的 Change 少收几条记录，
   而漏送是交付缺口。"适用范围过宽"由移除没有价值的记录来解决，保留的记录维持 global。
5. 按更严格的价值标准，再退役 4 条：描述代码组织方式的 3 条`d-state-pure-fold`（与 `d-events-append-only` 重复）、
   `d-fixed-transition-matrix`、`d-keepsail-single-gate-policy`（其中有价值的一点已在 `d-gate-governs-git-product` 中），以及 `d-policy-replay-offline-v3`（owner 2026-12-04："退役"）。
6. 两条 proposed 记录 reject。

## 承诺

### REVIEW 现有记录的处理

作者不改任何记录的 `status`、`authority`、`applies_to`、`recognition`。保留的记录都维持 `applies_to: {global: true}`。

| 记录 | 价值 | 处理 |
|---|---|---|
| d-dangling-check | 指向未生效记录的锚点误导复核者，必须阻塞；记录不需要锚点，无锚点只警告 | 改写正文写明这个不对称的理由，并如实描述阻塞条件（附录 A） |
| d-events-append-only | 每个 Change 的追溯不可篡改，状态由日志推导（F2/C6） | 改一句：去掉对将退役的 `d-state-pure-fold` 的引用，直接写明推导是确定的（附录 A） |
| d-gate-governs-git-product | 闸门只管会进入 Git 的产品；按 gitignore 放行等于让 agent 写个文件就关掉闸门 | 不改 |
| d-keepsail-core-is-base | 分层：core 不依赖上层，带可执行检查 | 正文不变；补 `source`；由 legacy-ratify 转为正式认可 |
| d-keepsail-pitfall-is-proposed-decision | 教训记成候选记录，不另建坑点目录 | 改正一句：候选的退出是 `reject`（结果为 `retired`），不是 `retire`（只适用于 ratified） |
| d-knowledge-records | 知识的载体与认可规则 | 不改 |
| d-policy-replay-offline-v3 | 正文与已在 #143 中部分删除的 v2/v3 交付策略机制及其文件清单绑得很紧；owner 判断不留 | retire；删除 `src/keepsail/cli/attest.py` 的锚点注释 |
| d-state-pure-fold | 与 d-events-append-only 重复（后者已写明状态由日志推导、不作为权威），多出的只是实现细节 | retire；删除 `src/keepsail/core/reducer.py` 的锚点注释 |
| d-fixed-transition-matrix | 代码组织方式；产品架构明确固定的状态名不是唯一推导 | retire；删除 `src/keepsail/core/transitions.py` 的锚点注释 |
| d-keepsail-single-gate-policy | 代码组织方式；"放行不从 gitignore 推导"已在 d-gate-governs-git-product，"放行状态集合不相交"有单元测试 | retire；删除 `src/keepsail/gates/decisions.py` 的 4 处锚点注释 |
| d-keepsail-identity-resolution-order | 原价值依附于按身份判断评审独立性，该模型已被"用户认可评审流程"（product-foundations 2026-09-11）取代 | retire；删除 `src/keepsail/core/identity.py` 的锚点注释 |
| d-keepsail-gh-cli-not-rest | 来源只是"便于演示的可违反样例"，没有 owner 的选择 | retire；删除 `src/keepsail/engineering/gh.py` 的锚点注释 |
| d-no-backticked-nonexistent-identifiers（proposed） | 已过时：旧品牌名、引用已退役的记录，自述的退出条件（有恢复命令）已满足（`implementation reopen`） | reject |
| d-risk-boundary-owner-recorded（proposed） | 缺 authority/applies_to/source；内容并入 p-owner-env-not-adversary | reject |

退役的记录文件保留（不可删除），它们指向的代码与测试是产品功能，不受影响。
`src/` 中另有 4 处说明性注释提到 `d-keepsail-single-gate-policy`（`cli/gate.py`、`core/plan_paths.py`、`daemon/hook_entry.py`、
`gates/decisions.py` 第 48 行），不是锚点，不触发 dangling 检查，本 Change 不改。

### PRINCIPLES 新增的 owner 原则记录

用 `keepsail knowledge new` 提议（只产生 `proposed`），正文见附录 A：

| id | 权威 / 范围 | 来源 |
|---|---|---|
| p-owner-env-not-adversary | constraint / global | owner 2026-11-27/28（#143 讨论）；#159（v1 守卫挡住 owner）；product-architecture 的职责与信任、追溯与保证边界 |
| p-design-for-open-source-users | constraint / global | owner（#143 讨论，2026-11-27）；owner 2026-12-01（Change 1 决定第 12 条） |
| p-reuse-settled-results | constraint / global | owner（#143 讨论，2026-11-27）"记住结果，不要重跑"；Change 1 删除历史 checkpoint 重验 |
| p-delete-axiom-violations | guidance / global | owner 2026-12-04 本 Change 的任务说明 |

不加可执行检查：这些原则没有一出现就能判定违反的单一特征，加了检查也是空的（AGENTS.md 的规则）。
`p-reuse-settled-results` 有一个已知偏差：对象未变时 `done` 仍重跑全量验证；记为缺口（issue 候选，owner 决定是否开），本 Change 不改代码。

### RECOGNITION 认可只由 owner 执行

作者编辑记录文件、执行 `knowledge new`，然后把命令按决定分组交给 owner，由 owner 在自己的交互终端执行（作者不执行）：

```
keepsail knowledge recognize d-dangling-check d-events-append-only d-keepsail-core-is-base d-keepsail-pitfall-is-proposed-decision p-owner-env-not-adversary p-design-for-open-source-users p-reuse-settled-results p-delete-axiom-violations --decision ratify --by keepsail-product-owner --process keepsail-owner-knowledge --change 2026-12-04-first-knowledge-recognition
keepsail knowledge recognize d-policy-replay-offline-v3 d-state-pure-fold d-fixed-transition-matrix d-keepsail-single-gate-policy d-keepsail-identity-resolution-order d-keepsail-gh-cli-not-rest --decision retire --by keepsail-product-owner --process keepsail-owner-knowledge --change 2026-12-04-first-knowledge-recognition
keepsail knowledge recognize d-no-backticked-nonexistent-identifiers d-risk-boundary-owner-recorded --decision reject --by keepsail-product-owner --process keepsail-owner-knowledge --change 2026-12-04-first-knowledge-recognition
```

没有 supersede。改动生效约束的正文或退役它们都需要 `human_authorization`，交互确认自动记录。
owner 认可前，`knowledge check` 对改写的 3 条（d-dangling-check、d-events-append-only、d-keepsail-pitfall-is-proposed-decision）报 INTEGRITY-LOCK，是预期行为。

### ANCHORS 删除退役记录的锚点注释

删除这 9 行 `# @knowledge:<id>` 注释，否则记录退役后它们是 dangling-up，CI 失败：`src/keepsail/core/identity.py`（1 行）、
`src/keepsail/engineering/gh.py`（1 行）、`src/keepsail/core/reducer.py`（1 行）、`src/keepsail/core/transitions.py`（1 行）、
`src/keepsail/gates/decisions.py`（4 行）、`src/keepsail/cli/attest.py`（1 行）。只删注释行，代码与测试不变。这些文件不锚定任何保留的 tier-2 记录，不产生 reconcile 义务。

### CHECK 合并后的检验

owner 要求确认三个出口：plan 阶段的补给、评审包、会话开始输出。owner 执行 on-merge 之后，作者检查下列实际产物并把结果告诉 owner：

1. **会话开始（无活动 Change）**：默认 SessionStart（`change resume`）列出的 global 记录恰好是 10 条：d-dangling-check、d-events-append-only、
   d-gate-governs-git-product、d-keepsail-core-is-base、d-keepsail-pitfall-is-proposed-decision、d-knowledge-records 与 4 条 p-* 记录；退役的 6 条不出现。
2. **plan 阶段的补给**：Change 3 `knowledge deliver --scope` 的输出包含上面 10 条，其中有 4 条 p-* 记录。
3. **会话开始（Change 3 进行中）**：Change 3 完成上面的交付之后，`change resume` 输出的适用记录包含 4 条 p-* 记录。
4. **评审包**：Change 3 第一轮计划评审的评审包中，`knowledge-export.json`（由 `knowledge export --for plan` 原样导出）包含 4 条 p-* 记录的
   id 与正文；导入的评审证据 `original_evidence.knowledge_export_verbatim` 也包含它们。
5. 任一项不满足，即本 Change 未达到目的，报告 owner。这些检查只证明记录被送到，不证明 agent 或评审者理解或采纳了它们（产品架构的追溯边界）。

## 不做

- 不改产品代码与测试（除 ANCHORS 列出的 9 行锚点注释）、必需检查、认可策略、评审流程文档、AGENTS.md。
- 不写成记录：先问 owner、先查规则来源、评审没读完不算结论、从产品目的出发诊断（见 owner 决定第 2 条）。
- 不修复核对中顺带发现的小问题（`.importlinter` 注释仍指向 `docs/decisions`；`gates/decisions.py` 文档字符串说"two literals"；
  AGENTS 模板中候选"retires"的措辞；`done` 不能复用未变对象的验证），只报告 owner。
- 不按路径收窄 `applies_to`（owner 决定第 4 条）。
- 不设计产品公理的送达方式（产品架构文档目前不经知识交付送达，是另一个问题）。

## 验证

- `keepsail knowledge check`：owner 认可后干净（无 INTEGRITY-LOCK、无 dangling-up）；认可前只有预期的 INTEGRITY-LOCK。
- `keepsail knowledge bite-test d-keepsail-core-is-base` 仍为 bites（recognize 会再做一次）。
- `keepsail doc check`、`keepsail doc refs --gate`（新正文不含解析不到的反引号标识符）通过。
- `keepsail verify`（ruff、mypy、串行 pytest）通过；全量 pytest 约 2694 s，接近 2700 s 的检查上限，若因此失败，停下来问 owner，不改超时。
- 代码评审与计划评审按 `codex-exec-review/v2` 的 PROCEDURE（`docs/plans/2026-12-03-knowledge-use.md` 附录 B）执行。

## 范围（估计）

- `docs/plans/2026-12-04-first-knowledge-recognition.md`
- `docs/knowledge/` 下：d-dangling-check、d-events-append-only、d-keepsail-core-is-base、d-keepsail-pitfall-is-proposed-decision、
  d-policy-replay-offline-v3、d-state-pure-fold、d-fixed-transition-matrix、d-keepsail-single-gate-policy、
  d-keepsail-identity-resolution-order、d-keepsail-gh-cli-not-rest、d-no-backticked-nonexistent-identifiers、d-risk-boundary-owner-recorded，
  新增 p-owner-env-not-adversary、p-design-for-open-source-users、p-reuse-settled-results、p-delete-axiom-violations（均为 `.md`）
- 删除锚点注释：`src/keepsail/core/identity.py`、`src/keepsail/engineering/gh.py`、`src/keepsail/core/reducer.py`、
  `src/keepsail/core/transitions.py`、`src/keepsail/gates/decisions.py`、`src/keepsail/cli/attest.py`

## 附录 A：记录正文

### d-dangling-check（改写；其中的 review 块原样写入记录）

````text
CI checks referential integrity between code anchors and records: a dangling-up anchor blocks, a record without an anchor only warns.

```review
The whole-repo referential-integrity check (knowledge check; CI job decision-check) splits by
direction, and the asymmetry is the point. A dangling-up reference -- a code `@knowledge:` anchor
naming an id that is not a ratified record, or a ratified record whose text no longer matches
its ratified_text_hash -- BLOCKS (exit 2): an anchor pointing at nothing, at a candidate or at a superseded record tells a
re-reviewer that a binding decision lives here when none does. A dangling-down record -- a ratified
record with no code anchor -- only WARNS: a record does not need an anchor to exist; global
principles and context-only records have none, and making this direction block would fail every
such record. On any change to decision_check.py, confirm up=block / down=warn is preserved. Still
holds -> `keepsail knowledge reconcile <change> d-dangling-check --reason ...` in the Change that
modified the anchored code; broken -> do not reconcile: stop and ask the owner to revise or retire
this record.
```
````

### d-keepsail-pitfall-is-proposed-decision（只改一句）

原句（记录正文中，反引号省略）：and unlike a note it has an exit: recognition by a recognized issuer once the rule can be stated, retire once it stops being true.
改为：and unlike a note it has an exit: recognition by a recognized issuer once the rule can be stated, rejection (--decision reject, which leaves it retired) once it stops being true.
记录中 retire、--decision reject、retired 仍用反引号包裹，与原文风格一致。
其余正文不变。

### d-events-append-only（只改一句）

review 块中的原句：derived fold over it (see d-state-pure-fold), never persisted as the authority.
改为：deterministic fold over it (the same log lines always give the same state), never persisted as the authority.
其余正文不变（换行位置随之调整）。

### p-owner-env-not-adversary（constraint，global）

````text
The local repository is the owner's own environment: keepsail constrains agents within the owner's commitments and does not defend against the owner forging their own history.

Do not add signatures, per-command cryptographic replay, activation chains or other anti-tamper
machinery whose purpose is to stop the owner, or a local process acting for the owner, from
rewriting local history. A user gains nothing by forging their own records, and whether history
reached the target branch through the gate is the host's branch protection and CI, a separate
evidence layer. Owner recognition is an explicit human act, not a cryptographic identity.

When the owner changes their own decisions -- recognition policy, required checks, the authority
of knowledge -- keepsail makes the change visible and records the owner's acceptance at the Change
that carries it (a declared plan commitment such as RISK-BOUNDARY with `keepsail policy accept`,
or an interactive `keepsail knowledge recognize`). It never prevents the owner from making it: a
mechanism that blocks the owner rather than an agent is a defect.

When a reviewer or a design argues from a threat model in which the owner forges local history,
check it against this record and the product architecture instead of adding machinery.
````

### p-design-for-open-source-users（constraint，global）

````text
Keepsail is open source: design the product for its users' workflows, not for this repository's own habits.

This repository is one user of keepsail. A product rule, default or mechanism must not be justified
only by how this repository happens to work: one owner, a branch named main, one machine, Claude
Code and Codex, docs/knowledge as the records directory. Keep such things configured or resolved
(trusted-base resolution, a configurable records directory, policy-named issuers and processes,
harness-neutral CLI output), and consider existing ADR directories, teams with several recognizers,
other branch models and other agent harnesses. This repository's own conventions belong in its
knowledge records and configuration, not in keepsail code.

This does not ask for compatibility layers for formats only this repository has used: while it is
the only user (owner, 2026-12-01), renames and format changes need no user migration. Re-check that
once other users exist.
````

### p-reuse-settled-results（constraint，global）

````text
Remember a settled result; do not recompute it.

A result that is settled for an unchanged subject -- a verification or review bound to an exact
subject, a historical attestation that passed the gate, a fact derived from committed Git objects --
is recorded once and reused while that subject is unchanged. Commands do not re-derive it on every
invocation, and their cost must not grow with the number of past Changes. Recompute only when the
subject, or the rule that produced the result, changed; bind the recorded result to exactly what it
depends on so that such a change is detectable.

Known gap (2026-12-04): done reruns the full verification even when the code subject is unchanged.
````

### p-delete-axiom-violations（guidance，global）

````text
Logic that plainly contradicts the product axioms is deleted, not patched.

When existing code or a mechanism plainly contradicts docs/product-architecture.md or
docs/product-foundations.md, the Change that finds it removes it rather than adding exceptions,
flags or compatibility paths around it, and states the removal in its plan. "Plainly" means the
contradiction can be stated against a named foundation or confirmed choice, not merely that a
simpler design exists. If the removal changes an owner commitment, the recognition policy, a trust
boundary or a required check, it is the owner's decision: stop and ask.
````

## 附录 B：source 的补充

在现有 `source` 之后追加一项（没有 `source` 的新建该字段）：

- d-keepsail-core-is-base：`legacy decision ratified by the owner (d-core-is-base 3efadc9, 2026-06-27; renamed in c5a1983, 2026-10-23)`、
  `re-reviewed by value in docs/plans/2026-12-04-first-knowledge-recognition.md`
- 正文改动的 3 条（d-dangling-check、d-events-append-only、d-keepsail-pitfall-is-proposed-decision）：`re-reviewed by value in docs/plans/2026-12-04-first-knowledge-recognition.md (owner decisions of 2026-12-04)`
- 新记录的 `source` 见 PRINCIPLES 表，在 `knowledge new --source` 中逐项给出。
