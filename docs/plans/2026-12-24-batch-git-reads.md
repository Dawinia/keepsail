---
change: 2026-12-24-batch-git-reads
stage: plan
---

# 一次读完已提交的知识记录，减少每条命令启动的 Git 进程

基线 main 2ceb3a1。

## 目的

在 Windows 上启动一个 Git 进程约 70–105 ms。现在一次操作每读一条已提交的知识记录就启动一个 `git ls-tree`，所以命令随记录数变慢：
本仓库有 38 条记录，`change resume` 启动 43 个 Git 进程，约 3.7 秒；绑定了 Change 的 Codex 编辑 hook 启动 44 个，约 4–5 秒。
本 Change 让这个次数不再随记录数增长，并去掉两处同类的浪费。命令的结果不变。

## 依据

- **逐条读取**：`core/git_objects.py` 的 `regular_blob_texts` 在没有操作缓存时用一次 `ls-tree` 读完所有路径；有操作缓存时反而逐条调用
  `regular_blob_text`，每条路径一次 `ls-tree`。CLI 命令和 hook 都在操作缓存内运行。
- **重复解析基线**：`approval._read_contract_base_candidates` 的一次引用查询已经返回对象标识和类型。类型是提交时，后续代码仍用
  `git rev-parse --verify <标识>^{commit}` 再确认一次。
- **不需要的导入**：`core/ulid.py` 在模块载入时导入 `ulid`，只读命令不生成事件 id，也付出这次导入。
- 实测（测试夹具，v1 评审策略，一个进行中的 Change，可信基线分别有 5 条和 50 条记录）：`change resume` 10 次与 55 次，
  绑定的 Codex 编辑 hook 10 次与 55 次，`attest verify` 34 次与 124 次；Claude Code 的编辑 hook 都是 0 次。
- 适用的已批准知识：`p-reuse-settled-results-v2`（已定的事实不重复推导）、`d-events-per-change-append-only-v2`、`d-keepsail-core-is-base`、
  `p-design-for-open-source-users`。本 Change 不改变事件、状态、策略或层次。

## 承诺

### BATCH 读记录的 Git 次数不随记录数增长

在一次操作里读取某个提交的全部知识记录，可信基线有 5 条与 50 条时，启动的 Git 进程数相同。仓库有 replace refs、grafts 或 shallow 边界、
因而不缓存任何对象事实时，一次读取仍是如此。路径总长超过一条命令行能安全容纳的长度时分批查询，不因此失败；此时每多一批多一个进程。

### CEILING 三个入口的次数上限

工作区条件：可信基线是提交，使用 `review-recognition/v1` 策略，至多 50 条知识记录且一批能查完，没有知识信号文件，有一个进行中的 Change，
仓库没有 replace refs、grafts 或 shallow 边界。在此条件下：

- `change resume <change>` 至多启动 7 个 Git 进程；
- 已绑定 Change 的 Codex 会话，对一个文件的 `Edit` 触发的 PreToolUse hook 至多 7 个，允许和拒绝两种结果都是；
- Claude Code 对一个文件的 `Edit` 触发的 PreToolUse hook 仍为 0 个。

`attest verify` 只承诺：同一份交付，可信基线有 5 条与 50 条记录时次数相同。

### BASE 不重复确认已知的提交

仓库没有 replace refs、grafts 或 shallow 边界时，一次操作里解析可信基线、判断评审策略是否启用、读取基线上的评审策略，
不再为确认引用查询已经给出的提交而启动 `git rev-parse`。基线是标签时照旧解析到它指向的提交。
一次操作仍只用一个可信基线；写入前的 `fresh=True` 重读仍重新查询引用，基线中途移动时照旧拒绝。

### IMPORT 生成 id 时才载入 ulid

载入 CLI 和 hook 的入口、运行 `change list`，都不载入第三方包 `ulid`；第一次生成事件 id 时才载入。事件 id 的格式不变。

### UNCHANGED 行为不变

- 批量读取遇到缺失的路径、非普通文件（目录、符号链接）、非 UTF-8 内容、重复或空的路径列表，仍抛出 `ApprovalError`。
  在操作缓存内，错误消息不变：前三种各有自己的消息并指出路径，重复与空列表共用一条消息。
- 消息有两处变化。Git 本身失败时（例如提交不存在）仍是 `ApprovalError`，但消息中的 Git 命令随批量查询而变，不再指出单个路径。操作缓存之外的批量读取改用同一套检查，所以非普通文件的消息从不含路径的
  "committed policy inputs are not exact regular blobs" 变为缓存内已有的、指出路径的那一条。CLI 命令和 hook 都在操作缓存内，用户看不到后一处变化。
- 没有操作缓存时不留下任何缓存。仓库有 replace refs、grafts、shallow 边界时不缓存对象事实，每次读取都重新询问 Git。
- 缓存的条目与字节上限不变；失败的 Git 调用不缓存。

## 限制

- 只改批量读取，逐个文件的查询照旧每个一次：`attest verify` 和 `done` 中对含锚点的文件、workflow 文件的读取，次数仍随这些文件的数量增长。
- IMPORT 只对写明的入口和命令作承诺，没有逐个检查其他命令。
- 不改 YAML 的解析方式；记录数增加时，解析时间仍增加。
- 不带参数的 `status` 仍读取每个 Change 的摘要，历史越长越慢。
- 次数上限只在 CEILING 写明的条件下成立；v2 策略、有知识信号文件或更多记录时，没有给出上限。
- 单个路径本身超过系统命令行长度时照旧失败。
- 耗时取决于机器和系统，只作本机前后对比记录，不作为断言，也不作为承诺。
- 不改 `.harness/review-recognition.yaml`、`.harness/verification.yaml`、`lint.yml`、`test.yml`。没有风险边界变化。

## 文件范围（估计）

- `src/keepsail/core/git_objects.py`、`src/keepsail/core/approval.py`、`src/keepsail/core/scope_match.py`、`src/keepsail/core/ulid.py`
- `docs/limitations.md`、`docs/implementation-architecture.md`（仅在描述与新行为不符时）
- 测试：`tests/unit/core/test_git_facts.py`、`tests/unit/core/test_trusted_base_refs.py`、新增 `tests/unit/core/test_ulid.py`
  和次数测试 `tests/integration/lifecycle/test_knowledge_read_cost.py`

不放宽已有断言，不新增跳过。

## 顺序

计划获批 → `implementation start` → 先写会失败的次数测试 → 修改代码 → 跑完整检查 → 提交。
实施中若某一项必须改变行为才能成立，就去掉那一项并修订计划。`done`、代码评审、push 与合并不在本计划授权之内。

## 验收

次数用测试包装的 `subprocess.Popen` 计数，与耗时无关。第 1–4 条中改前不成立的断言，先在未改的代码上失败。

1. BATCH：在操作缓存内调用 `records_at_commit`，5 条与 50 条的次数相同；设置 replace ref、grafts、shallow 边界时各验一次，也相同。
   路径总长超过 40000 个字符的一组文件能全部读出，内容正确，次数少于路径数的十分之一。
2. CEILING：在写明的条件下，5 条与 50 条各跑一次。`change resume` 不超过 7 次；真实的 Codex hook 入口对允许和拒绝的 `Edit` 都不超过 7 次；
   Claude Code 的 hook 入口对 `Edit` 为 0 次；同一份交付的 `attest verify` 通过，且两种规模次数相同。
3. BASE：一次操作里多次解析基线、判断策略是否启用、读取基线策略，没有针对基线标识的 `rev-parse`，`for-each-ref` 只有一次。
   `origin/main` 是附注标签时，得到它指向的提交，策略判断与基线是该提交时相同。已有的"中途移动""`fresh=True`""失败不固定"测试不改断言仍通过。
4. IMPORT：在新的 Python 进程里，分别载入 CLI 与 hook 的入口模块、运行 `change list`，`ulid` 都没有载入；生成的 id 仍是 `ev_` 加 26 位 ULID，两次不同。
5. UNCHANGED：操作缓存内外各验一次：缺失、目录、符号链接、非 UTF-8、重复、空列表都抛出 `ApprovalError`；缺失、非普通文件、非 UTF-8
   的消息各不相同并含路径，重复与空列表是同一条消息。缓存内的这些消息与改前逐字相同；
   提交不存在时内外都抛出 `ApprovalError`；
   同时请求一个目录和它里面的文件时，报告该目录不是普通文件。有 replace ref 时读到的内容与 Git 按该 ref 给出的一致，且不留缓存。
   已有的缓存上限、线程、失败不缓存测试不改断言仍通过。
6. 改前改后各用同一工作区运行 `change resume`、`status`、`knowledge show`，标准输出和退出码相同；同时记录次数与本机耗时。
7. 本机（Windows）完整测试套件、`ruff check src tests scripts`、mypy、lint-imports、`keepsail knowledge check`、`keepsail doc check` 通过。
   Linux 和 macOS 由 PR 的 CI 验证，在此之前按未验证报告。
8. 计划与代码按当前认可流程评审。
