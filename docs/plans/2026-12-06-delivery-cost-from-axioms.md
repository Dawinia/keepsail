# 交付成本：done、检查结论与事件记录的重新设计

关联：#149（verify 无复用）、#150（review 只能在 verify 之后）、`p-reuse-settled-results` 的已知缺口。
状态：重写稿（2026-12-07）。本工作不走 keepsail 生命周期（owner 决定，2026-12-06）。此前各版的评审记录在
`.harness/scratch/2026-12-06-delivery-cost-from-axioms/`。

## 0. 本计划批准什么

一份完整计划、一次交付：事件按 Change 记录；必需检查的结论来自认可来源、由 keepsail 导入并核验（与 review 结论同一结构）；
`done` 只冻结候选；一种交付记录格式与合并门禁；相应删除；产品与测试的成本根因；本仓库的配置。

owner 已决定（2026-12-06 / 12-07）：
1. keepsail 不再在交付路径上要求本地执行完整项目检查；必需检查仍是义务，结论由认可来源给出，keepsail 导入并核验来源、对象与明确结论。
2. 历史不迁移：旧 `.harness/events.jsonl` 原样保留，除一次切换判定外不读取；新 Change 用新格式。
3. 删除 v1–v3 attestation 的写入与核验。 4. `report` 不读旧档案。
5. 可以修订 `d-events-append-only`（由 owner recognize）。 6. 本仓库 CI 的 macOS pytest 只跑一个 Python 版本。

## 1. 现状（读码与测量）

- **`done` 同步执行全部检查。** `cli/done.py:465-477` 以 `Activity(type="cli_done")` 调度 `VerificationRunner`，跑全部层；
  `emit_validation.py:94-98` 规定 `implementation_complete` 之前必须有 `verification_passed`，`:536-562` 要求
  `current_verification` 与事件的 `subject_id` 相同。本仓库 pytest 串行一次约 2481–3063 s，超时 2700 s。
- **检查结果随无关输入失效。** `subject_id`（`core/approval.py:1154-1205`）包含 `approval_id`、`knowledge_basis`；
  review 被拒后 `implementation reopen` 清空 `current_verification`（`reducer.py:190-200`），必须再 `done`、再跑一遍全部检查。
- **review 只能在 `done` 之后。** 代码 review 证据只对 `current_code_subject` 有效，它由 `implementation_complete` 设置（`reducer.py:180-189`）。
- **每个命令读全部历史。** 写入时 `writer.emit_many` 读全文件并展开全部行（`writer.py:192-202`），校验做全量 `derive_state_from_lines`
  （`emit_validation.py:247`），`load_ledger` 重放所有 Change 的知识事件（`knowledge.py:611-645`），写后刷新再全量 fold 并把所有
  Change 写进 `state.yaml`（`post_emit.py:40-76`），context gate 对整个日志前后取 hash（`context.py:775-802`）。
  本仓库日志 57 MB、117 个 Change，`keepsail status` 3.8 s。
- **跨 Change 的依赖**（逐项读码）：completion transaction、展开的 compact attestation 与恢复封套中的事件 id 在全日志范围查重（`events.py:247-319`，普通事件不查重）；知识 operation id 与 evidence id
  共用全局命名空间（`knowledge.py:924-938`）；`context_observations` 标识全局查重（`:482`）；适用性结论按知识版本全局索引，但读取时只认
  `target_change_id` 为本 Change 的（`:538`、`:697-699`）；`_supplied_version` 找不到交付 id 时搜所有 Change 的交付（`:1016-1024`）；
  `positions` 是全 ledger 的序号，只用于 Change 内排序（`:1037-1126`）；framework adapter 去重收集所有 Change 的 `(change_id, type)`
  （`adapters/framework/openspec.py:152-161`、`superpowers.py:88-97`）；活动 Change 的选择读 `state.yaml` 中全部非终结 Change
  （`active_change.py:25-39`）。除此之外，reducer 对每个 Change 独立 fold，没有跨 Change 读取。
- **同一命令内重复推导。** 一个 59 s 的集成测试里，同一组 ref 的 `for-each-ref` 280 次（`resolve_contract_base` 222 次，主要来自
  `knowledge.policy_configuration` 与 `current_versions`），同一 commit 的 `ls-tree` 94 次。
- **合并门禁。** `merge-gate.yml` 用 base 上构建的 verifier、在无网络命名空间里执行 `attest verify`，只核验本次 diff 新增的 attestation，
  历史 attestation 不再核验。离线、纯 Git 是现有设计（记录 `d-keepsail-merge-gate-pure-git`、`d-policy-replay-offline-v3` 已非现行，
  但本计划保留这一性质，见 C4.3）。现行的 `p-owner-env-not-adversary` 写明：是否经过门禁到达目标分支由宿主的分支保护与 CI 负责。
- **CI 模板**（`src/keepsail/templates/keepsail_workflow.yml:72-86`）已有在 CI 中运行 `keepsail verify` 的 job。
- **CI 耗时**（run 47624807903，main）：`test` workflow 约 10 分钟；ubuntu pytest 每版本 3.0–3.5 分钟，macOS pytest（3.10、3.13）9–10 分钟；
  CI 跑 pytest 本身，不经过 `keepsail verify`。本机 Windows 串行 41–51 分钟。平台差异主要来自子进程开销，而子进程数量来自上面列出的
  重复推导、`done` 中执行检查与全量 fold，被每个重型测试十几到三十次命令调用放大；重型测试各自从头搭建批准前缀
  （`PolicyRepo.approve`、`Workspace._approve`、未用模板的 `gate_workspace`）。

## 2. 依据与推导（`docs/product-architecture.md`）

依据原文：Commitment 含 "acceptance obligations"；F1 "must not … present unmet obligations as completion"；C5 "Enforce preconditions and
configured checks"，可识别失败含 "laundering a required check failure"；Evidence "bound to its object, version and coverage"；
职责：执行属于 execution harness 或 "recognized external process … may execute automatically"，Keepsail "validates recognized source, object
and explicit conclusion"；"Unchecked, failed, no-conclusion and passed are different states"；"CI execution and required branch protection are
separate evidence layers"；场景 3：跳过验收测试是改变义务，需要授权；"Owner-controlled recognition is not cryptographic identity"。

- R1 必需检查是验收义务（Commitment、F1）。
- R2 改变必需检查需要授权（场景 3）；在 keepsail 可观察的范围（仓库中的检查定义）执行，不可观察的（宿主分支保护设置）披露。
- R3 宣告交付完成之处，必须对要交付的内容看到每项必需检查"通过"；未检查、失败、无结论都不是通过（F1、状态区分）。
- R4 结论绑定被检查的内容与检查定义的版本（Evidence）。选择：不再绑定批准 id 与知识基础，因为它们不改变检查的内容与定义。
- R5 检查由执行方或认可的外部流程执行；keepsail 核验来源、对象与明确结论，不重新执行实质工作（职责划分）。选择：检查结论采用与 review 结论相同的记录与核验结构。
- R6 只对观察到的事实作保证；CI 的执行与分支保护是另一证据层（Trace 边界）。

选择（不由公理唯一推出）：认可哪些来源（owner 的认可政策）；完成在合并门禁宣告、`done` 只冻结候选；review 与检查不规定先后；
成本按 `p-reuse-settled-results`（ratified）复用已确定的结果、命令成本不随过去的 Change 数增长。

## 3. 承诺

### C1 事件按 Change 记录

1. 每个 Change 的事件写在它自己的日志文件里，追加、不改写；该 Change 的状态是对这份文件的确定性 fold。
2. 读取、写入校验、写后刷新、context gate、`status <change>`、hook 都只读涉及的 Change 的文件；成本不随终结 Change 的数量增长。
   列出 Change 的命令（`change list`、无参数 `status`、`report`）只读各 Change 的状态摘要，不 fold 其事件。
3. 第 1 节列出的跨 Change 依赖全部改为 Change 内：事件 id、知识 operation / evidence id、context observation 标识在 Change 内唯一；
   适用性结论、交付版本查找、`positions`、adapter 去重只在本 Change 内。实施中发现第 1 节以外的跨 Change 读取时停下报告。
4. 切换：新版本第一次在某仓库运行且尚无切换记录时，读一次旧日志（若存在），按现有 fold 判断有无非终结 Change：
   - 有：拒绝工作并列出它们，说明可用旧版本完成或放弃，或由 owner 显式确认放弃；确认后写切换记录（旧日志 sha256、被放弃的 Change、owner 的确认），使用新格式；
   - 没有或旧日志不存在：写切换记录，使用新格式；
   - 无法解析：拒绝并报告。
   此后 keepsail 不再读取或检查旧日志。这一次直接切换取代 `product-foundations.md` 中"进行中 Change 逐项判断原批准"的迁移选择。
5. completion transaction 的原子写入与崩溃恢复在单个 Change 的文件内保持现有保证。

### C2 必需检查的结论：认可来源、导入、核验

1. **定义与来源（owner 的认可政策）：** trusted base 的 `.harness/verification.yaml` 列出必需检查，每项声明一个认可来源：
   - **local**：命令定义（现状）；由 keepsail 执行（`keepsail verify`），keepsail 即执行方。
   - **ci**：workflow 文件路径与一个或多个确切的 check-run（job）名称；所列 job 全部成功才算该项通过。
   Change 中改动 `verification.yaml` 或它所列的 workflow 文件，属于风险边界改变：需要计划中的 RISK-BOUNDARY 声明与 owner 的 `policy accept`，
   否则合并门禁阻止（R2）。改动 `verification.yaml` 的 Change 仍按 trusted base 的旧定义交付（local 来源由 keepsail 按 base 定义执行）。
   **改动所列 workflow 文件的 Change：** CI 运行的是候选中的 workflow，无法按旧定义检查。这种情况下，只有当该 Change 的 `policy accept` 明确接受
   "本次交付的 ci 检查按候选中的新 workflow 定义"时，门禁才接受这些 ci 结论，并在输出中写明；否则阻止。这是 owner 显式承担的风险改变
   （"changed risk acceptance needs appropriate authorization"），不是对旧义务的满足。
2. **检查结论记录**（两种来源同一形状）：检查项 id、来源（local：该检查的完整生效定义 digest——命令、shell、工作目录、环境（含继承的 defaults）、超时、capture、must_pass，与现有 `required_check_contract` 的 `definition_digest` 相同；或 workflow 路径 + job 名 + 被检查 commit 中这些 workflow 文件的 blob digest）、被检查的 commit、
   该 commit 的产品内容（树去掉 attestation 路径）、每项结果（通过 / 失败 / 超时 / 启动失败 / 取消 / 跳过 / 无结论）、原始证据与 digest。
3. **local 导入：** `keepsail verify` 执行后记录；运行开始与结束时工作区须清洁、产品内容等于被检查 commit 的树（观察边界是前后两次快照，
   运行中改动又恢复无法观察，披露）。同一产品内容、同一定义已有通过结论时直接复用，不再执行（可显式重跑；`p-reuse-settled-results`）。
4. **ci 导入：** 本地命令（联网，经 `gh`）读取宿主对指定 commit 的 check runs，记录每个所列 job 的结论、run id、URL、head sha、workflow 路径，
   原始 API 响应作为原始证据。导入时核对：该 commit 的产品内容等于当前候选的产品内容；每项必需检查的每个所列 job 都存在且已完成；
   缺失、进行中、跳过、取消、失败都记为相应状态，不记为通过。只支持 GitHub；其他宿主使用 local 来源（披露）。
5. **核验（合并门禁，离线、只用 Git）：** attestation 携带检查结论记录；verifier 核对：
   - 来源与 trusted base 的 `verification.yaml` 一致（local 定义 digest，或 workflow 路径与 job 名）；ci 来源的 workflow blob digest 与被检查 commit 中的实际文件一致，
     且等于 trusted base 中的版本——不等时须有 C2.1 所述的 owner 显式接受；
   - 覆盖每一项必需检查，每项通过；
   - 记录中的 commit 在仓库中可读，且其树去掉 attestation 路径等于要合并的 head 去掉 attestation 路径；
   - 原始证据保留、digest 一致，且从原始证据中解析出的每个 job 的名称、workflow 路径、head sha 与结论，与记录中的来源、commit 与结果一致
     （local 来源同样核对原始结果与记录一致）。
   任一不满足即阻止。
6. **披露的限制（R6，与 review 证据边界相同）：** 不核验 CI 是否如实执行、API 响应或本地运行是否被伪造（`p-owner-env-not-adversary`）；
   检查所调用的候选脚本、测试与配置属于交付内容，由适用的 code review 覆盖，政策不要求 code review 时不被覆盖；GitHub `pull_request` 运行
   检查的是 head 合入 base 的内容而结论记在 head commit 上，结论按宿主语义绑定 head commit；分支保护是否要求这些 job 是宿主层的事。
7. `status` 对当前候选逐项显示检查状态（未检查 / 失败 / 无结论 / 通过）；attestation 写入要求全部通过。

### C3 `done` 只冻结候选

1. `done` 检查现有前置条件（实现评估与覆盖、相关路径工作区清洁、无未决候选、计划基础、交付义务、知识校验），运行 keepsail 自己的 baseline 检查，
   记录 `implementation_complete`（候选 = 现有 code subject）。不执行项目检查；删除 `--skip-verify`。
2. 状态机改变（批准本计划即批准；除此之外不改转换矩阵与编辑门禁矩阵）：
   - `implementation_complete` 不再要求先有 `verification_passed`；`merged` 不再要求 `current_verification`（必需检查由合并门禁按 C2 核验）。
   - `CODE_REVIEW_REJECTED` 下允许直接 `done`，冻结新候选回到 `AWAITING_CODE_REVIEW`；旧 review 结论不适用于新候选（与现在相同）。
3. 检查结论与 code review 结论之间没有先后要求。

### C4 一种交付记录格式与合并门禁

1. attestation 只有一种新格式；v1–v3 的写入与核验全部删除。已提交的旧 attestation 文件不动，也不再被核验（现状如此）。
2. 新格式覆盖当前门禁对新交付接受的全部政策情形（base 上无认可政策、`review-recognition/v1`、`review-recognition/v2`），义务与现在相同：
   plan 批准与认可；按政策的 code review 或 no-review 绑定；必需检查（按 C2）；baseline 检查；code subject 重算与清单等于 PR 路径；实现记录与覆盖；
   知识交付、追溯、close-out、reconcile；风险边界声明与 policy accept（含 C2.1 的 workflow 文件）；门禁绕过披露；跳过 review 无 override 时阻止。
3. 合并门禁保持纯 Git、离线。

### C5 删除

- `done` 中的检查调度与 `--skip-verify`；以 `approval_id` / `knowledge_basis` 为身份的检查证据（由 C2.2 取代）。
- 历史恢复：`change recover`、`historical_change_recovered`、日志中 `attestation/v2` 行的展开（`events.py:266-324`）及只为它们服务的代码。
- v1–v3 attestation 的写入、展开与核验，及只为它们服务的代码。
- `report` 只统计新格式的 Change。
- 被删除行为的专属测试随之删除，在实施记录中逐个列出；每项保留的义务都保留或新增能阻止违规的测试。

### C6 成本根因

1. 一个命令只解析一次 trusted base 并在整个命令中使用；已有"写入前重新核对 base"之处保持核对。披露：命令执行期间 base 移动，到下一个命令才被看到。
2. 由完整对象 id 决定的 Git 事实在一个命令内只读一次（沿用 `git_fact_scope`），CLI 与 hook 入口都建立作用域。
3. `failed_checks` / 检查结论每项带状态，失败摘要写明超时。
4. 重型生命周期测试复用已搭好的批准前缀模板（沿用 `conftest.py` 的做法），不删测试、不减断言。

### C7 本仓库的配置（风险边界，见第 6 节）

1. `verification.yaml`：ruff、mypy、pytest 改为 ci 来源，分别指向 `lint.yml` 与 `test.yml` 中的确切 job 名；pytest 指向所列的 ubuntu、macOS pytest job
   与 `e2e` job（矩阵 job 用 `-m "not e2e"`，两者合起来等于现在的完整 `pytest -q`）。
2. CI 覆盖不少于现在的本地定义：`lint.yml` 的 ruff 改为检查 `src tests scripts`（与 `verification.yaml` 现有命令相同）。
   `test.yml`：macOS pytest 只跑一个 Python 版本（3.13，owner 决定）。其余 job、命令与超时不变；不启用 xdist（未决定）。
3. `templates/keepsail_workflow.yml` 与文档说明 ci 来源的配置和导入步骤。

### C8 知识记录与文档

- **顺序：** 修订后的 `d-events-append-only` 先提交并由 owner recognize，生效后才实施 C1；修订只改存放位置（按 Change），保留追加、不改写、确定性 fold。
- 修订 `p-reuse-settled-results`：删去已关闭的"已知缺口"一行。修订文本由 owner recognize，不由实施者 recognize。
- `product-foundations.md` 的迁移段按 C1.4 更新。修改锚定代码后按规则 reconcile，记录不再成立时 signal 并报告。

## 4. 限制（不改变）

- 不放宽 C4.2 列出的任何义务；不改编辑门禁矩阵；除 C3.2 外不改状态转换。
- 除 C7 外不改任何必需检查的内容与超时。
- 不改写旧日志与旧 attestation 文件；除 C1.4 外不读取旧日志。

## 5. 验收

- `done` 不执行项目检查：检查需数分钟的 Change，`done` 在数秒内完成。
- local：同一产品内容与定义下第二次 `verify` 不执行；命令不变而环境、工作目录、超时或继承的 defaults 改变时，旧结论不复用；改产品内容、改定义、工作区不清洁、前后快照内容不同、仅改 attestation 路径，各有测试。
- ci 导入（`gh` 以符合真实 API 形状的替身注入；原始证据保留足以关联 job 与 workflow 路径的响应）：同名 job 来自不同 workflow 时不被误认；所列 job 全部成功记为通过；缺失、进行中、跳过、取消、失败各记为相应状态；commit 产品内容不等于候选时拒绝导入。
- 门禁：来源与 base 定义不一致、缺某项、某项未通过、commit 产品内容不等于 head（去掉 attestation 路径）、commit 不可读、digest 不符、
  原始证据中的结论 / job / head sha 与记录不一致（例如原始为失败而记录为通过），各自阻止；全部满足时通过。
  改动 `verification.yaml` 或所列 workflow 文件而无 RISK-BOUNDARY 与 `policy accept` 时阻止。被检查 commit 的 workflow 与 base 不同：无"按新定义检查"的接受时阻止，
  有接受时通过且输出写明；记录的 workflow digest 与被检查 commit 中的文件不符时阻止。
- review 可在检查结论之前导入；`CODE_REVIEW_REJECTED` 下直接 `done` 可用；attestation 写入在检查未全部通过时拒绝。
- C4.2 每项义务、每种政策情形各有一个门禁阻止违规的测试。
- 一个 Change 的命令在有 0 个与 50 个终结 Change 的仓库中读取的日志字节相同。
- 切换判定的四个分支各有测试；切换后的命令不读取旧日志。
- 全部测试、ruff、mypy、`knowledge check`、`doc check` 通过；记录改动前后的 CI `test` 总时长、各平台 pytest job 时长与本地串行耗时。

## 6. 交付

- 本工作不走 keepsail 生命周期（owner，2026-12-06）；分阶段提交（记录修订经 owner recognize → C1 → C2/C3 → C4/C5 → C6 → C7 与其余 C8），一个 PR。push 与建 PR 前先问 owner。
- **owner 的例外：** 本 PR 的门禁 verifier 从 base 构建，只认识旧格式，本 PR 不写 attestation，由 owner 在 keepsail 之外合并（同 PR #177）；
  C7 的风险边界改变无法用 `policy accept` 记录，由 owner 在 PR 描述中显式接受（`p-owner-env-not-adversary`：可见并记录接受）。
- 实施前在本计划下评审（codex-exec-review）；连续两轮 REJECT 即停下报告 owner。实施完成后做一次 code review。

## 7. 先前已写的代码

工作区中未提交的"第 1 步 A"改动：ref 存储字节缓存（`git_facts.ref_snapshot` 与 `approval._cache_candidates`）由 C6.1 取代，删除；
`tracked_files_at_commit` 按 sha 缓存、hook 入口作用域、`failed_checks` 的 `status` 与超时摘要符合 C6，保留。
