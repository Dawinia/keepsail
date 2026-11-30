---
change: 2026-11-30-seed-worktree-knowledge
stage: plan
---

# 新 worktree 从可信基线初始化知识事件记录（#162）

关联：#162；受阻的 PR #163（`2026-11-29-reject-local-paths`）。

## 修订说明（修订 2）

第 1 版计划获批后，认可的代码评审（`dsh-code-8d27c0c2025f-8e95b2d-20261130`）拒绝了实现，两个阻塞问题都已核实：

1. SEED 承诺写了“任何状态均可”，但状态机在 ARCHIVED/ABANDONED 下拒绝一切事件，终态 Change 无法作为 governing Change。
   文档中“主检出用它补齐别处合并来的 Change”的说法也有误导。
2. 可信基线闭包 `knowledge_checkpoint._checkpoints` 只读 v2 attestation 和 `knowledge_checkpointed` 事件，不读 v3 attestation
   的 `snapshot.knowledge_checkpoint`。基线 `e68db79` 中 `.harness/attestations/v3/2026-11-29-restore-serial-pytest.jsonl`
   有 1 条增量事实，现有读取器读到 0 条。seed 会因此漏掉 v3 中保留的知识。

两项修复都改变已批准的承诺（SEED 的状态条件；GATE 原称合并门禁读取路径完全不变），所以提交本修订并重新评审。
其余承诺不变。

## 产品依据

本方案只从 `docs/product-architecture.md` 与 `docs/product-foundations.md` 已确认的内容推出，不引入新的产品权限或信任假设：

- **C3 适用与有界交付**：显式选择的有效约束必须交付；“未交付显式匹配的约束”是可识别的失败。新 worktree 的空视图会产生这种失败，
  所以实时视图必须包含可信基线已认可的知识。同理，可信基线闭包不能漏读已提交的 v3 checkpoint（BASELINE）。
- **F2 / C1 连续性**：记录下的知识、批准和未决事项要跨会话、跨执行者保留。新 worktree 是另一个执行检出，它的知识从已提交的可信证据恢复。
- **F1**：不得静默偏离。所以缺失、不一致或会改变视图的初始化一律拒绝，不做部分接受。
- **C4 知识演进 / 认可权**：seed 只复制可信基线中已按认可政策形成的事实，不认可、不升级任何知识，也不给 agent 新的认可权限。
  写入一条 seed 事件不等于认可了什么。
- **C6 追溯**：保留事实的来源身份和当时版本。seed 本身是一条记录下来的、绑定前缀的操作，可以追查是何时、从哪个基线初始化的。
- **职责与信任**：合并门禁仍只凭 Git 中已提交的证据校验；本地环境是负责人自己的环境，不增加防伪造机制。写入时按 Git 重算，
  是为了保证内容与可信基线一致，不是身份校验。
- **Change 是工作与授权单位**：seed 服务于即将交付、attest 的那个活跃 Change。已结束的 Change 不再交付，不需要也不应该为它在
  固定状态矩阵中开例外。
- **基础 3**：承诺变化需要新的计划评审，所以本修订走计划评审，而不是作为实现细节处理。

## 复现（本计划之前完成）

- 测试夹具（`tests.unit.core.test_knowledge.Workspace`，真实 `git worktree`）：主检出中 change-a
  交付知识并写出含 v2 checkpoint 的 attestation、提交到 main；从 main 新建 worktree，change-b 在空的
  事件记录中走到交付后 `attest write` 报 `live knowledge omits or changes trusted baseline facts`；
  把主检出的知识事件拼接到另一个 worktree 的事件记录里，读取时报
  `knowledge_corrupt: operation was not bound to its log prefix`。
- 本仓库：从 `origin/main`（`e68db79`）建临时 worktree，空事件记录上调用 `make_checkpoint` 得到同一个
  第一条错误；复制主检出的 305 条知识事件后得到第二条错误。临时 worktree 已删除。
- 可信基线 `e68db79` 的已提交 checkpoint 闭包含 279 条知识事实（13 个 checkpoint 引用），其中 3 个生效的
  constraint 版本，选择器都只限定历史 Change。

## 原因

1. 事件记录 `.harness/events.jsonl` 不入 Git、每个检出一份。实时知识视图（`report` / `deliver` /
   `check`）只由本地事件记录重放得出。新 worktree 的实时视图看不到可信基线已认可的知识。
2. 交付的 `basis_digest` 覆盖 `evaluated`，即所有当前生效版本的适用性判断；代码对象又绑定
   `knowledge_basis`（`core/approval.py` 的 `make_code_subject`）。所以空事件记录上的交付和代码对象，与
   “基线事实 + 本地增量”重建出的视图必然不同。PR #163 的交付就是 `evaluated: []`、`constraints: []`。
3. `make_checkpoint` 要求实时事件记录逐条含有基线事实，正是为了保证“实时视图 = 基线 + 增量”。

## 方案选择

**问题：只存在于已提交 checkpoint、不在本地事件记录里的基线事实，attest write 是否应直接接受？**

不接受。仅放宽 `make_checkpoint` 不能解决问题，而且会掩盖一个真实缺口：

- 合并门禁本来就只用 Git：`attest verify` 通过 `resolve_facts` 从可信基线的已提交 checkpoint 重建事实，
  不读本地事件记录。放宽 attest write 不会削弱合并门禁，但也帮不上忙。
- 实时视图仍然缺基线知识。交付、`check`、计划阶段的知识预检都在不完整的视图上进行，
  若基线里有路径选择器命中本 Change 的 constraint，worktree 会交付空集合（fail-open）。
  重建出的视图和实时视图的 `basis_digest` 不同，attest write 接着会报
  `derived knowledge changed normative facts`，PR #163 仍然写不出。
- 要让实时视图正确，每次实时读取都得从 Git 解析基线。本仓库一次 `baseline()` 约 68 s
  （同一次测量中重放 279 条事实只要 0.2 s），实时命令无法承受；加缓存就等于另一个未记录的事件记录。

**采用：提供受支持的命令，从可信基线显式初始化（补齐）本地事件记录。** 初始化是一条追加的、绑定
事件记录前缀的事件，写入时按 Git 校验，之后实时视图和 checkpoint 重建使用同一组事实。

对“知识操作绑定事件记录前缀”的影响：

- 原生知识操作不变：每条仍绑定它所在事件记录的字节前缀。直接复制别的检出的原始事件仍被拒绝。
- 初始化事件本身是一条普通的前缀绑定操作（`expected_revision` 等于写入前的事件记录摘要）。
- 它携带的是派生的保留事实（`retained-knowledge-operation/v2`，与 checkpoint 中的格式相同），
  以 `source_event_id` / `source_event_digest` 标识来源。这些事实不声称任何前缀，重放时沿用
  `_replay_fact` 已有的 `derived:` 修订标记。

## 承诺

### SEED 初始化命令

新增 `keepsail knowledge seed <change> --operation-id <id> --expected-revision <rev>`（与 `deliver` 相同的
CAS 参数）：

- 取 `resolve_contract_base` 得到的可信基线（与 attest write、attest verify 用同一个），用
  `knowledge_checkpoint.baseline` 解析已提交 checkpoint 闭包。
- 本地事件记录里已有的基线事实（原生事件压缩后或此前初始化的事实）必须与基线逐字节相等，
  否则拒绝，报 `live knowledge changes trusted baseline facts`，不写事件。
- 只追加缺失的事实，按基线顺序。没有缺失时不写事件，返回 `seeded: 0`（主检出就是这种情况）。
- 有缺失时追加一条 `knowledge_baseline_seeded` 事件，governing Change 为 `<change>`：即将在本检出交付并
  attest 的 Change，必须已存在且未结束（非 ARCHIVED/ABANDONED）。终态 Change 由状态矩阵按原规则拒绝，CLI 给出明确提示；
  不修改 `transitions.py` 的终态规则。payload 包含 `policy_digest`、`request`（`schema_version: knowledge-baseline-seed/v1`、
  `operation_id`、`expected_revision`、`change_id`、`baseline: {commit, checkpoints}`、`facts`）和 `result`
  （补齐条数）。
- 可以重复执行。基线前进后（例如另一个 worktree 交付的 Change 合并进 main），再执行一次只补新增事实。
  主检出也一样：在本检出要交付的活跃 Change 下执行，补齐别处合并进来的事实。
- 没有缺失时返回的 `baseline` 与写入时形状相同（`{commit, checkpoints}`）。

### BASELINE 可信基线闭包包含 v3 checkpoint

`knowledge_checkpoint._checkpoints` 同时读取 `attestation/v3` 记录：先用已有的 `attestation_v3.validate_v3` 校验信封与快照摘要，
再用 `expand_attestation(snapshot, for_v3=True)` 校验快照结构，然后取 `snapshot.knowledge_checkpoint`。知识未激活时的占位记录
（`knowledge-inactive/v1`）不含事实，跳过。seed、attest write 和 attest verify 共用这一闭包。

对已有证据的影响：基线 `e68db79` 中已提交的 8 个 v2 checkpoint，其 `baseline.commit` 都不含 v3 文件，所以它们记录的 checkpoint
引用与重放结果不变。此后以含 v3 文件的提交为基线的 checkpoint 会把 v3 引用记入 `baseline.checkpoints`。主检出中已原生存在的
v3 增量事实从此属于基线，不再被重复导出为新增量。

### LEDGER 事件记录读取

`load_ledger` 接受 `knowledge_baseline_seeded`：

- 策略摘要必须一致，`expected_revision` 必须等于该行之前的前缀摘要。
- 每条事实用 `_replay_fact` 重放（含结果摘要校验）。来源 ID 或操作 ID 与已有的重复即判损坏。
- 事实记入账本新字段 `seeded_facts`，不进入 `ledger["events"]`（原生事件列表保持只含原生事件）。
- 事件记录里的初始化事件被篡改、挪位或与前缀不符，都报 `knowledge_corrupt`。

### WRITE 写入校验

`emit_validation` 把 `knowledge_baseline_seeded` 交给 `knowledge.validate_event`：在锁内按 Git 重新计算
期望的 payload，要求逐字节相等；governing Change 必须已知。`events.py` 把该类型登记为已知的扩展
事件类型，它不改变 Change 状态。

### CHECKPOINT 导出

- `make_checkpoint` 的当前事实 = 原生事件压缩事实 + 初始化事实。每条基线事实必须在其中且相等。
  初始化事实不在当前可信基线里时拒绝（`seeded knowledge is not in the trusted base`），不会被当成增量导出。
  增量仍只含原生事件。
- 缺失基线事实时的错误信息补充下一步：先运行 `keepsail knowledge seed <change>`。
- v1 checkpoint（`knowledge.checkpoint`）与 `legacy_bootstrap_checkpoint` 遇到含初始化事实的账本时拒绝，
  它们无法表示派生事实。

### GATE 合并门禁只读 Git，校验代码不变

合并门禁仍只凭 Git 中已提交的证据校验。除 BASELINE 让共用的可信闭包读取器读到已提交的 v3 checkpoint 外，不改 `attest verify`、
`attestation_replay`、`validate_checkpoint` 及 attestation 格式。初始化事件不会写进
attestation：v2/v3 attestation 只投影指定的生命周期事件和 checkpoint；v1 在知识策略激活时不可用于
含初始化事实的账本（见 CHECKPOINT）。认可策略与必需检查不变，本 Change 没有风险边界。

### DOCS 文档

`docs/knowledge.md` 写明：v2 导出仍是离线校验格式，不会被隐式导入；在 worktree 中交付前先运行
`knowledge seed`；governing Change 是要交付的活跃 Change；可信闭包包含 v1/v2/v3 已提交 checkpoint；初始化之前已交付的 Change
需要按 reopen → 重新交付 → `done` → 代码审查 → attest 的顺序重来。`docs/cli-reference.md` 增加该命令，退出码与其他 knowledge
命令一致（在 `scripts/gen_cli_reference.py` 的退出码表中登记 `seed`）。

### TESTS 测试

新增 `tests/integration/lifecycle/test_knowledge_worktree_seed.py`，用真实 `git worktree`：

1. 回归：main 带有含 v2 checkpoint 的 attestation；新 worktree 的事件记录从空开始，change-b 执行 `seed`
   后走到 READY_TO_MERGE，`attest write` 成功，提交后 `attest verify`（`verify_attestations`，base 为 main）通过；
   导出的 delta 只含 change-b 的事实。
2. #163 的情形：先在空事件记录上交付，再 `seed`；`knowledge check` 报交付过期；重新交付并生成新代码对象后
   `attest write` 与 `attest verify` 通过。
3. 不初始化时 `attest write` 仍失败，并提示 `knowledge seed`；复制原始事件仍报前缀错误。
4. 事件记录已含全部基线事实时 `seed` 不写事件。
5. 本地原生事实与基线不同时 `seed` 拒绝；篡改、挪位的初始化事件读取时报 `knowledge_corrupt`；
   payload 与 Git 基线不符的初始化事件被写入校验拒绝。
6. 基线前进后再次 `seed` 只补新增事实；同一 operation ID 与 revision 重放返回原结果。
7. 以终态 Change 为 governing Change 的 `seed` 被拒绝且不写事件。
8. v3 基线：main 上提交一个带 knowledge checkpoint 的 v3 attestation，新 worktree 的 `seed` 包含其中的事实，之后 change 能
   attest write 并通过 attest verify；改动 v3 快照会被闭包读取拒绝。

## PR #163 的后续路径（不在本 Change 内执行）

本 Change 合并后，PR #163 在自己的 worktree 中 rebase 到新 main，然后：

1. `keepsail knowledge seed 2026-11-29-reject-local-paths ...`；
2. 它原有的交付是在空视图上做的（`evaluated: []`），代码对象绑定的 `knowledge_basis` 也来自空视图。
   这两项与可信基线不一致，必须重来：`implementation reopen`，重新 `knowledge deliver`，`done`（verify 并冻结新代码对象），
   对新代码对象做认可的代码审查，再 `attest write`。代码差异本身不需要改。

这是有意的：接受它原来的空视图 basis，就等于认可一次没有评估可信基线已认可知识的交付。

## 风险

- 初始化事件较大：本仓库约 2.4 MB 一行（主检出事件记录约 51 MB）。只在 worktree 中写一次，之后增量补齐。
- `seed` 写入时解析两次基线（命令计算一次，写入校验在锁内再算一次），本仓库约 2 × 68 s，与 attest write
  现有开销同量级。本 Change 不优化 `baseline()` 的耗时。
- 修改 `core/events.py`、`core/transitions.py` 会触及 `d-events-append-only`、`d-fixed-transition-matrix` 的锚点：
  只把新事件登记为已知的信息性事件，不改写、不重排已有事件，不改状态矩阵，按决策要求核对后 `decision reconcile` 并写明理由。
- BASELINE 改变共用闭包读取器：以后的 checkpoint 若以含 v3 文件的提交为基线，会多记 v3 引用。已有证据不受影响（见 BASELINE）。

## 文件范围（估计）

- `src/keepsail/core/knowledge.py`
- `src/keepsail/core/knowledge_checkpoint.py`
- `src/keepsail/core/events.py`
- `src/keepsail/core/transitions.py`
- `scripts/gen_cli_reference.py`
- `docs/state-machine.md`（生成）
- `docs/decisions/d-events-append-only.md`、`docs/decisions/d-fixed-transition-matrix.md`（reconcile 记录）
- `src/keepsail/core/emit_validation.py`
- `src/keepsail/cli/knowledge.py`
- `docs/knowledge.md`
- `docs/cli-reference.md`
- `tests/integration/lifecycle/test_knowledge_worktree_seed.py`
- `docs/plans/2026-11-30-seed-worktree-knowledge.md`

## 验证

- 上述新测试与现有知识测试（`tests/unit/core/test_knowledge.py`、`tests/integration/lifecycle/test_knowledge_*.py`、
  `test_trusted_verifier_workspace.py`）通过。
- `keepsail decision check --changed`、`keepsail decision check`、`keepsail doc check` 通过。
- `keepsail verify` 通过（运行前先确认没有其他 verify 在跑）；认可的代码审查批准冻结的代码对象。
- `done` 后在主检出 `attest write` 成功，`attest verify --base origin/main --head HEAD` 通过。
- 本计划不授权合并。
