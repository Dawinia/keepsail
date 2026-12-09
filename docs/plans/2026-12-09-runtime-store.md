---
change: 2026-12-09-runtime-store
stage: plan
---

# 运行时存储收口：每一份运行时数据只有一个负责模块

来源：owner 在本会话中的决定（2026-12-09）。背景：#179（分支 `2026-12-08-gate-source-of-truth`，CODE_REVIEW_REJECTED，暂停）。

## 要解决的问题

#179 让已结束的 Change 的目录可以移动之后，代码评审第 5–9 轮反复报出同一类缺陷：代码先拿到某个 Change 的日志路径，
用之前该 Change 已被另一个 keepsail 进程移走。每轮只修被点名的地方，下一轮又在别处出现同类问题。根源在 main 的架构：

- **路径是公开的值。** src 中 93 处直接调用 `change_events_path` / `change_log_paths`（31 个文件），`EventWriter(<路径>)`
  在 21 处由调用方构造；CLI、daemon、sensors、engineering、adapters 各层自己拿路径、自己读写文件。
- **派生与校验函数的输入是路径，不是内容。** `derive_state`、`read_change_events`、`load_ledger`、`read_inputs` 被调用 82 处，
  `emit_validation`、`review_basis`、`transition_guard`、`delivery_policy`、`pr_metadata` 的函数接收 `events_file`，在内部再读，
  并用 `workspace_of_log(path)` 由路径反推工作区。
- **一条命令多次定位并完整读同一个日志**（例如 `plan ready`：派生状态、写入前缀、校验、写后派生、刷新各读一次）。
- **同样的写法也出现在其他运行时数据上**：context 会话记录由 `core/context.py` 与两个 daemon hook 各自拼路径、各自加锁；
  验证结果目录、操作日志、门拦截记录同样由各处自行拼路径。另有两份已无人使用的数据：`.harness/sensor-results/`（只有 `init`
  创建，无人读写）与 `.harness/pending-reviews/`（只有 `status` 读取其中的 `draft.packet.json`，src 中已无写入者）。

文档 `docs/implementation-architecture.md` §10 写的是"纯逻辑留在 core/、不做 I/O，I/O 放在专门模块"，但只有 import-linter
的 `core-is-base` 合同被执行，它只管层间导入方向，不管谁持有运行时文件路径、谁做 I/O，于是偏离逐处累积。

## 依据

- **d-events-per-change-append-only**：每个 Change 自己的日志是该 Change 的事实源，只追加，状态是确定性折叠；读写一个 Change
  只读写它自己的日志。本 Change 不改变其任何义务，只改变实现它的代码位置。
- **d-state-pure-fold**：状态是对事件日志的纯左折叠。
- **d-keepsail-core-is-base**：core 是基础层，不导入 cli/gates/sensors/engineering。
- **p-reuse-settled-results-v2**：命令成本不随过去的 Change 数增长；已确立的结果不重算。
- **p-delete-axiom-violations**（guidance）与 owner 决定：同一原则一次覆盖全部适用范围，不保留旁路。
- **p-design-for-open-source-users**：worktree、多 agent 并发等使用方式不以本仓库习惯为准（见"限制"中的 worktree 一条）。

## 已确认的 owner 决定（2026-12-09）

1. 架构不合理，先在单独的 Change 里解决；#179 之后在新基础上重做归档。
2. 原则：**keepsail 自己写的每一份运行时数据只有一个负责模块**；该模块独自决定位置、加锁与读取一致性，其他代码调用它，
   拿到的是值，不持有运行时文件路径。一次覆盖全部运行时数据，而不只是 Change 日志。
3. 不在原则内：owner 编辑的配置（`.harness/*.yaml` 等输入）与放在 Git 中的记录（知识记录、attestation）。
4. 门的判定（是否以事实源为准）不在本 Change 内，仍归 #179；门只改为经负责模块取得它今天读取的同一份数据。
5. 守卫：import-linter 合同加测试；以一般原则的措辞提出一条知识记录候选，可执行检查覆盖整份清单，由 owner 认可。
6. 一个 Change 完成，不拆分。
7. worktree：运行时数据按 checkout 存放（被 gitignore），新 worktree 中没有 Change，门因此放行——这是产品问题，不在本 Change 内，
   另行记录（开 issue 前先问 owner）。

## 承诺

### PRINCIPLE 原则写入架构文档

- `docs/implementation-architecture.md` §10 增加一条设计原则：keepsail 自己写的每一份运行时数据只有一个负责模块；该模块独自
  决定位置、加锁与读取一致性；其他代码按标识（Change id、会话等）调用它，拿到的是值（不可变的快照），不持有运行时文件路径、
  不自行读写这些文件。同时更新 §10 的模块表与文中仍写着 `.harness/events.jsonl` 为日志位置的描述，使之与实现一致。

### LAYERS 分层

- 新增顶层包 `keepsail.store`，位于 `keepsail.core` 与上层（cli、daemon、gates、sensors、engineering、adapters）之间：
  - `keepsail.core` 是对值的领域逻辑（解析、折叠、校验、投影），不导入 `keepsail.store`，不读写任何运行时数据。core 读取 Git
    对象与 owner 配置的现状不在本 Change 内（见"限制"）。
  - 上层只经 `keepsail.store` 的公开接口接触运行时数据。
  - 存储位置、文件锁、原子写入、旧单一日志读取器等是 `keepsail.store` 的私有部分，只有 `keepsail.store` 内部可以导入。

### INVENTORY 运行时数据清单与负责模块

| 运行时数据 | 位置 | 负责模块 |
|---|---|---|
| Change 记录：日志、派生摘要、Change 锁、completion 日志；派生索引 `state.yaml` 与其锁；旧单一日志与一次性切换 | `.harness/changes/<id>/`、`.harness/state.yaml`、`.harness/.state.lock`、`.harness/events.jsonl` 及切换锁 | `keepsail.store` 的 Change 部分 |
| context 会话记录（会话指针、启动、条目、清单、陈述、回执、轮次）及其锁 | `.harness/operation-logs/context/` | `keepsail.store` 的 context 部分 |
| 尽力而为的操作日志 | `.harness/operation-logs/<子目录>/` | `keepsail.store` 的操作日志部分 |
| 门拦截记录 | `.harness/gate-blocks.jsonl` | `keepsail.store` 的门拦截部分 |
| 验证运行归档 | `.harness/verification-results/` | `keepsail.store` 的验证结果部分 |
| 观察进程的 pid 与日志 | `.harness/daemon.pid`、`.harness/daemon.log` | `keepsail.daemon.server`（已是唯一使用者，进程自身的文件） |
| agent 宿主配置及备份 | `.claude/settings.local.json`、`.codex/hooks.json` 及其备份 | 对应的 agent adapter（`init` 的展示路径改由 adapter 提供） |

- 删除无人使用的数据：`init` 不再创建 `.harness/sensor-results/`；`status` 不再读取 `.harness/pending-reviews/`
  （src 中已无写入者），`core.paths.pending_reviews_dir` 删除。gitignore 块的内容不变。
- 明确不属于运行时数据：`.harness/scratch/`（agent 自己的工作笔记，keepsail 只在门中按路径规则判断）、`.harness/gate-disabled`
  （owner 的开关，hook 只读其存在）、`.harness/review-profiles.local.yaml` 与其他 owner 配置、Git 中的记录。
- 实施中若发现清单外的运行时数据，加入清单并按同一原则处理，在实现记录中列出。

### CHANGE-ACCESS Change 记录的访问

- 调用方按 Change id 访问。读取得到一个**视图**：一次读取该 Change 日志所得的不可变值；状态、该 Change 的事件、knowledge
  ledger 与知识输入、报告事实、检查结论都由这个值派生。公开接口不返回运行时文件路径。
- 写入按 id：负责模块在该 Change 的锁内读取日志并以读到的内容校验，然后追加，返回追加后的视图；completion 事务与其恢复在
  负责模块内完成。列出全部 Change、派生摘要与 `state.yaml` 的维护也在负责模块内。
- "由 Change id 找到它的存储位置"只在负责模块的一处实现——#179 的归档只需改这一处及其加锁，调用方不变。
- 派生与校验函数（reducer、事件读取、ledger 折叠、知识输入、写入前校验、评审依据、风险边界、交付义务、PR 元数据、
  attestation 构建等）只接收视图或其值，不接收日志路径，不由路径反推工作区。attest 回放副本由其字节构造视图。
- 一致性与 main 相同：不加锁的读取看到某一时刻的完整前缀，末尾不完整行的处理不变；写入的锁内"校验 → 追加"不变；锁顺序不变
  （Change 锁先于状态锁，从不嵌套）。

### OTHER-STORES 其余运行时数据

- 清单中其余各项同样只经负责模块访问：调用方按标识读写，拿到值；锁（例如 context 会话锁）只由负责模块持有，daemon hook 不再
  自己加锁或拼路径。

### GUARD 守卫

- `.importlinter` 增加合同：`keepsail.core` 不导入 `keepsail.store`；`keepsail.store` 的私有部分只被 `keepsail.store` 导入。
  现有 `core-is-base` 合同与其知识记录不改。
- 一个测试扫描 src：清单中的运行时位置只在其负责模块中出现；该测试对一个最小反例确实失败。
- 以 `keepsail knowledge new` 提出一条约束候选，措辞为一般原则（每一份运行时数据只有一个负责模块，其余代码拿值、不持有其路径），
  可执行检查覆盖整份清单，并经 `keepsail knowledge bite-test` 确认会拦截。认可由 owner 进行；认可之前不附加 `@knowledge:` 锚点。

### COST 读取次数

- 一条命令对同一个视图的派生不再重复读日志；写入返回追加后的视图，命令不为写后状态再读一次。验收用读取计数测试：
  `plan ready`、`status <id>`、`implementation record` 与一次 PreToolUse hook 调用中，相关 Change 日志的读取次数不多于其所需的视图数。

## 限制

- 不改变用户可见的行为：事件格式、日志位置、`state.yaml` 与 `summary.json` 的内容、门的决定、CLI 输出与退出码不变；唯一例外是上面
  列出的两项无人使用数据的删除。不实施归档，不改门的判定。
- `d-events-per-change-append-only`、`d-state-pure-fold` 的义务不变；其锚点随代码移动，完成后复核并 reconcile。
- core 中读取 Git 对象与 owner 配置的现状不在本 Change 内（属于更大的纯逻辑/I/O 分离问题，未出现本类缺陷）。
- 运行时数据按 checkout 存放的现状不变（worktree 问题另行记录）。
- 测试的断言不变；测试中直接构造日志位置的准备代码改为使用测试辅助函数或公开接口（tests 不受上述合同约束）。
- 门的放行规则（`gates.decisions` 中硬编码的路径白名单）不变（`d-gate-governs-git-product`）。
- 不引入新的锁、缓存或后台进程；不为旧接口保留兼容层（`p-design-for-open-source-users`：目前没有其他用户）。
- hook 直接加载工作区源码：每一步的中间状态都必须可运行；hook 导入的文件整体写入并先做导入与 `load_state_snapshot` 冒烟检查。

## 验收

- `lint-imports`（全部合同）、守卫测试（含反例失败）、`ruff`、`mypy` 通过。
- 全量测试通过，且除测试准备代码与两项删除对应的测试外，断言不变。
- 读取计数测试（COST）通过。
- src 中 `keepsail.store` 以外不再出现 `change_events_path`、`change_log_paths`、`EventWriter(`、`exclusive_file_lock`、
  `context_path` 或清单中的运行时位置字符串；派生与校验函数的签名不含日志路径参数。
- 知识约束候选已提出并 bite-test 为"bites"；`keepsail knowledge check --changed`、`keepsail doc check` 与 `keepsail verify` 通过；
  `d-events-per-change-append-only`、`d-state-pure-fold` 复核后 reconcile。
- `docs/implementation-architecture.md` 按 PRINCIPLE 更新。

## 范围（估计）

- `docs/implementation-architecture.md`、`docs/knowledge/`（新候选记录）、`.importlinter`
- 新增 `src/keepsail/store/`；由 `src/keepsail/core/` 移入其中或改为接收值：`paths.py`、`writer.py`、`post_emit.py`、`state_yaml.py`、
  `state_snapshot.py`、`active_change.py`、`log_switch.py`、`_legacy_log.py`、`file_lock.py`、`gate_blocks.py`、`context.py`、
  `knowledge.py`、`reducer.py`、`review_verdict.py`、`emit_validation.py`、`review_basis.py`、`transition_guard.py`、`review_bundle.py`
- `src/keepsail/cli/`、`src/keepsail/daemon/`、`src/keepsail/sensors/verification_runner.py`、`src/keepsail/engineering/`
  （`attestation.py`、`delivery_policy.py`、`pr_metadata.py`、`operation_log.py`、`value_report.py`）、`src/keepsail/adapters/`
  （`framework/openspec.py`、`framework/superpowers.py`）、`src/keepsail/gates/` 中使用上述接口的文件
- 相应的单元、集成与端到端测试，及 `tests/` 中的测试辅助函数
