---
change: 2026-12-24-split-core-approval
stage: plan
---

# 拆分 core/approval.py，消除 core 内的循环依赖

起草时的基线是 main 2ceb3a1，下文的数字都取自它。实施时的基线是合入前两个 Change 之后的 main（见“顺序”），届时数字会变，承诺与验收不变。

## 目的

`core/approval.py` 有 1,414 行，把五类不同的规则放在一起：记录的规范化与摘要、计划与代码 subject、评审证据、认可策略与可信基线、批准的延续。
`src` 里有 43 个其他文件引用它，core 的 17 个模块因此互相循环引用，只能靠函数内导入避开加载错误。本 Change 按职责把它拆开，消除循环，并让检查守住结果。

这是纯搬移，不改变任何规则。它是重构的第 2 步，由负责重构的协调者在 owner 设定的目标（架构合理、性能高）下提出，范围也由协调者确定，owner 尚未单独确认。

## 依据

- **循环**：把函数内导入算进来，core 有一个 17 个模块的循环：approval、change_log、completion_transaction、delivery_policy、effective_policy、events、
  git_objects、knowledge、knowledge_records、knowledge_signals、policy_snapshot、reconcile、reducer、state、strict_yaml、transitions、verification_config。
- **成因**：多数模块只是要用 `approval.py` 里的错误类型和摘要函数；`approval.py` 自己又调用 knowledge 与 effective_policy；events 与 completion_transaction 互相引用。
- **已试搬**：在源码副本中搬移后，core 的循环为零；按验收第 1、3、4 条的方法比较，结果都相同。
- **daemon 依赖 cli**：只有 `daemon/context_hook.py` 引用 `cli/knowledge.py` 的两个函数，它因此载入 cli 包和 click。
- **现有约束没有全部进入必需检查**：`.importlinter` 有三条约束，CI 只通过已批准的知识记录运行 `core-is-base` 一条；另外两条所属的记录还是候选，CI 不运行。
- **“core 无 I/O”与实际不符**：core 的 63 个文件中，11 个直接启动子进程，24 个直接读写文件或启动子进程。
  `docs/implementation-architecture.md` 第 10 节却说 core 不含 I/O。

## 承诺

### SPLIT 按职责拆开

`approval.py` 只保留批准本身的规则，也就是验收第 1 条列出的那些定义。其余定义搬到按职责划分的模块，`events.py` 中展开完成事务的 `effective_event_lines` 同样搬走。
不留兼容转发：没有只为转发旧名称而存在的模块，仓库内的引用都改为从新位置导入。

### ACYCLIC core 内没有循环导入

core 各模块的静态 `import` 语句，模块级与函数内合在一起，没有循环。

### DAEMON hook 不依赖命令行

`keepsail.daemon` 的静态 `import` 语句不直接或间接到达 `keepsail.cli`。两者共用的知识操作放在两者都可以依赖的位置。

### GUARD 由必需检查守住

ACYCLIC 与 DAEMON 两条，连同 `.importlinter` 中现有的三条约束，都在必需检查 pytest 中运行；静态 `import` 语句违反其中任何一条时，pytest 失败。

### SAME 搬移不改内容，列出的流程结果不变

- 搬走的定义与基线内容相同，差别只限验收第 1 条列出的几种。
- 验收第 3 条列出的命令流程和第 4 条列出的 hook 场景，输出、退出码和写出的文件与基线逐字节相同。
- 实施时仓库中已提交的 v4 交付记录，解析、展开和重新写出的结果与基线逐字节相同。

其他命令和情形由第一项与现有测试支持，不另作逐字节的保证。

### WORDING 如实描述 core

`docs/implementation-architecture.md` 与 `core/__init__.py` 不再说 core 或其中读取 Git、文件的模块是 pure 的，也不再说 core 不含 I/O，改为说明：

- core 不依赖上层（`cli`、`gates`、`sensors`、`engineering`），也不导入 `keepsail.store`，由导入约束检查；
- 从日志推导状态（`core/reducer.py`、`core/transitions.py`、`core/state.py`）只用传入的值，自己不读文件、不启动子进程；
- core 的其他模块中，有的读取 Git、读写工作区文件或运行检查命令。

选择修正文字而不是把 I/O 分出去，理由是：分出去要改动 24 个文件，每处都要重新划分读取与判断，不再是纯搬移，也就不能用“内容相同”来证明行为不变。

## 限制

- **已知缺陷，本 Change 不修**：计划重新批准后，如果没有重新执行 `implementation record`，`done` 不报缺少评估，代码评审和 `verify` 也能通过，
  直到 `attest write` 才拒绝。原因是写入检查与交付检查对“哪份评估有效”各有一套判断。重构的第 3 步统一规则时修复；本 Change 之后表现与基线相同，由验收第 3 条验证。
- 不合并重复的规则，不改变任何判断；发现的其他问题只记录，不顺手修。
- **导入检查只看静态的 `import` 语句**。用字符串写出、运行时才载入的模块名看不到，例如 `cli/__init__.py` 的命令表和 `cli/group_options.py` 的错误类型表。
- daemon 内部三个模块、sensors 内部四个模块各有一个循环，本 Change 不处理。
- `approval.py` 自己要用的名称（例如 `ApprovalError`）仍会出现在它的命名空间里，从那里导入不会报错；验收只检查仓库内没有这样的引用。
- 直接导入 keepsail 内部模块的外部 Python 代码可能失败，需要改用新位置。
- 不承诺性能提升。
- `docs/product-architecture.md`、`docs/product-foundations.md` 和已批准的知识记录不修改。`d-keepsail-core-is-base` 中的“pure foundation”指不依赖上层，仍然成立。

## 风险边界

不修改 `.harness/review-recognition.yaml`、`.harness/verification.yaml`、`.github/workflows/lint.yml` 和 `.github/workflows/test.yml`，
所以没有 RISK-BOUNDARY 声明。实施中若需要改动其中任何一个，先停下来修订计划。

## 文件范围（估计）

试搬改动 83 个现有文件，新增 8 个，绝大多数只改导入语句：

- `src/keepsail/core/`：`approval.py`、`events.py`、`effective_policy.py`、`__init__.py`，新增约 7 个模块，另有 25 个文件改导入
- `src/keepsail/cli/`：13 个文件，其中 `knowledge.py` 搬出两个函数，其余只改导入
- `src/keepsail/daemon/context_hook.py`、`src/keepsail/engineering/`（2 个改导入，新增 1 个）、`src/keepsail/sensors/verification_runner.py`、`src/keepsail/store/`（3 个改导入）
- `tests/`：34 个文件，只改导入位置、被替换对象所在的模块和守卫中登记的文件名；另加运行导入约束的测试
- `.importlinter`、`pyproject.toml`（import-linter 的最低版本）、`docs/implementation-architecture.md`、`docs/product-architecture-coverage.md`（两处指向 `approval.py` 的链接）

## 顺序

1. **先等两个 Change 合并**，再合入新的 main，在它上面重做搬移，然后才 `implementation start`：
   - `2026-12-24-batch-git-reads`：重叠 `core/approval.py`（可信基线的读取，正是要搬走的部分）、`core/git_objects.py`、
     `tests/unit/core/test_git_facts.py`、`tests/unit/core/test_trusted_base_refs.py`，可能还有 `docs/implementation-architecture.md`。它还改 `core/scope_match.py` 和 `core/ulid.py`，本 Change 不改这两个文件。
   - `2026-12-24-retire-review-rounds`：重叠 `cli/status.py`、`core/report_facts.py`、`tests/unit/core/test_ledger_expansion.py`、`docs/implementation-architecture.md`。
2. **`2026-12-22-merged-change-hint` 与本 Change 谁先合，由 owner 决定。** 重叠 `cli/` 的 `change.py`、`done.py`、`init.py`、`pr.py`、`status.py`、`verify.py`，
   `core/reducer.py`、`daemon/context_hook.py`、`tests/unit/core/test_git_facts.py`、`tests/integration/lifecycle/test_trusted_verifier_workspace.py` 和 `docs/implementation-architecture.md`。
   它新增的 `core/merged_change.py` 在函数内从 `core.approval` 导入 `resolve_contract_base_ref`，而这个函数会搬走；它的 `tests/integration/lifecycle/test_bundled_workflow.py` 也从那里导入两个会搬走的函数。两边合并时这两处不报冲突，运行时才失败。
   - 它先合：本 Change 在含有它的 main 上重做搬移，把这两处一并改为新的导入位置。
   - 本 Change 先合：它合入新的 main 时，除解决冲突外，要把这两处改为新的导入位置，并运行 mypy 与完整套件；只看有没有冲突发现不了这个问题。
3. `events.py`、`completion_transaction.py` 和 `core/__init__.py` 带有已批准记录的锚点。提交前对照 `d-events-per-change-append-only-v2` 与 `d-keepsail-core-is-base` 复核并登记。

## 验收

下面的“基线”都指实施时所在的 main。

1. **SPLIT 与内容相同**
   - `approval.py` 的顶层定义恰好是：`approval_record`、`validate_approval`、`continued_approval_lineage`、`validate_retained_lineage`、`_validate_retained_lineage`、
     `validate_implementation_assessment`、`plan_approval_is_applicable`、`has_unresolved_candidate`、`PlanReviewSituation`、`PlanReviewStanding`、`plan_review_standing`、`authorizing_event` 和 `__all__`；
     `__all__` 不含其他模块定义的名称。
   - `src`、`tests`、`scripts` 中，没有从 `keepsail.core.approval` 导入上面之外的名称，也没有从 `keepsail.core.events` 导入 `effective_event_lines`。每个新模块都至少有一个从基线搬来的定义。
   - 去掉全部导入语句后，逐个比较 `src` 中的顶层定义和语句：除模块说明、`__all__` 和 `_submit_logged` 改名为 `submit_logged`（含引用处）外，与基线一一对应，内容相同，没有增加或减少。
2. **ACYCLIC、DAEMON、GUARD**
   - 新增的两条约束在基线代码上失败，在新代码上通过。
   - 在代码副本中逐一放入五种违例：core 中一个只由函数内导入形成的循环；daemon 经另一个模块间接导入 cli；core 导入 `engineering`；core 导入 `store`；cli 直接导入 `store` 的私有模块。
     每一种都使运行约束的测试失败，移除后通过。
3. **SAME，命令流程**：固定时钟、事件 ID、计时、Git 提交时间、操作者和工作区目录，用基线与新代码各跑一遍下面的流程。所有输出和退出码、工作区中除 `.git` 外的所有文件，逐字节相同。
   基线自己跑两遍也逐字节相同，证明比较有效。
   - 策略分别为 v1、v2 需要代码评审、v2 不需要代码评审；每种依次经过提交计划、计划被拒绝、修订后批准、实施、完成、交付。
     每个阶段运行 `status`、`report`、`change resume`、`knowledge show`、`knowledge check`、`verify`、`attest verify`、`done`、`implementation start` 和内容无效的 `review import`，不论成功还是被拒绝。
   - v1 策略下，记录评估后修订计划并重新批准，不再记录评估：两个版本的 `done` 与 `verify` 都以 0 退出，`attest write` 都以 1 退出，文字相同（即“限制”中的已知缺陷）。
4. **SAME，hook 与旧记录**
   - 用与第 3 条相同的固定方法，经真实的 hook 入口分别以 Claude Code 和 Codex 的方式运行：没有批准的计划时编辑被阻止；实施中编辑被允许；上下文模式下的会话开始、提交提示、
     读完上下文之前编辑被阻止、上报读取结果、读完之后编辑被允许。两个版本的输出、退出码和写出的文件逐字节相同。
   - 实施时已提交的每一份 v4 交付记录（2ceb3a1 上有 14 份），两个版本展开的结果相同，重新写出的字节都与原文件相同。
5. **WORDING**
   - `docs/implementation-architecture.md` 和 `core/__init__.py` 中，除描述状态推导的 “pure fold” 外，不再用 pure 形容 core 或 core 的模块（现在有第 7 节的 `core/knowledge.py`、第 10 节和模块表三处，以及 `core/__init__.py` 的首行），也没有说 core 不含 I/O 的句子；WORDING 一节的三点都写在第 10 节，`core/__init__.py` 写有第一点。
   - 第一点提到的约束在第 2 条中运行。第二点的三个文件中，没有打开文件、读写路径或启动子进程的调用。
   - `docs/product-architecture.md`、`docs/product-foundations.md` 和 `docs/knowledge/` 中已批准的记录与基线没有差别。
6. **现有测试**：基线收集到的每一项测试仍被收集，多出的只有运行导入约束的测试。现有测试文件中没有一行 `assert` 被修改或删除，没有新增跳过或预期失败。
7. 完整套件、`ruff check src tests scripts`、`mypy`、`lint-imports`、`keepsail knowledge check` 与 `keepsail doc check` 通过。
8. 计划与代码按当前认可流程评审。评审前不 push；本计划不授权推送与合并。
