---
change: 2026-12-30-store-refreshes-caches
stage: plan
---

# 写事件后，由存储层自己更新缓存

## 目的

写完事件后更新该 Change 的缓存（摘要和已完成列表），现在靠每个调用方记得再调用一次 `changes.refresh`。漏掉时没有任何东西会发现：现在就漏了两处。

## 依据

任务由 owner 于 2026-12-30 给出，是 `2026-12-29-skip-finished-changes` 商定另做的。以下在基线 8339173 上核对过。

**根因**：缓存是存储层的内部事务，更新它却是公开的第二步。`append` 把写完的日志值交给调用方，调用方再原样交回 `refresh`。

**为什么仍在写入时更新，而不是等下一次读取再补**：编辑门禁只读，不能补缓存。写入时不更新，下一条命令补上之前，门禁每次判断都要重读日志。

**现状**

- 漏掉的两处：`attest write --disclose-gate-bypass`；sensor 崩溃和超时的事件。
- `.harness/.state.lock` 打不开时，事件已经写入，多数命令却报 traceback 或普通错误并以非零退出。照着报错重跑 `change start`，会多写一条事件。
  `on-merge`（不带 `--commit`）和门禁绕过记录则忽略这种失败。缓存文件本身写不进去，已经一律忽略。
- `status <slug>` 只读不写事件，也调用 `refresh`，同样因为锁打不开而失败；无参数的 `status` 不会。
- 日志锁和 `.state.lock` 先后取得，从不同时持有。

作者在临时目录做了原型，让新旧两版在 16848 种日志、缓存和锁的状态与命令的组合下运行，逐一比较。CHANGED 列出了全部差异，owner 于 2026-12-30 逐项同意；其中第 2 项的警告种类是第一次评审后
补全的。

## 承诺

### WRITE 写事件就包含更新缓存

- `changes.append`、`emit` 和 `recover_completion` 成功后，返回之前由存储层更新该 Change 的摘要和它在已完成列表里的记录。
- 产品代码只有这三个入口能写 Change 的日志。新增写事件的地方，不需要任何额外步骤。
- 存储层之外不再有写事件之后更新缓存的调用，漏掉的两处随之更新。

### FAIL 缓存更新失败不影响写入的结果

- 事件写入成功后，更新缓存时的任何错误都不传给调用方，也不提示：命令照常成功。写入本身失败或结果不确定时，照旧报告。
- 缓存没更新时，后面的读取按日志大小看出它过期，答案不变，只是变慢。
- `status <slug>` 照旧顺带更新该 Change 的缓存。更新失败时照常回答。

### CHANGED 只有这些行为变化

除下列变化外，命令的输出、JSON 和退出码，以及编辑门禁的判断，都与现在相同。

1. `.state.lock` 打不开等原因使缓存更新失败时，写事件的命令和 `status <slug>` 不再因此失败，见 FAIL。命令因此会继续做完后面的步骤。
2. 漏掉的两处现在会折叠一次日志。日志里有折叠时会警告的内容时，标准错误里同样的警告会多出现一次：时间倒退超过 60 秒、不合法的转换、损坏或不认识的事件、
   无效的计划或代码 subject 等。
3. sensor 对一个已完成的 Change 崩溃或超时，而它的日志先前已被删掉、清空或混进别的 Change 的事件：现在它留在已完成列表里，门禁跳过它；以后它像其他
   写入之后一样被移出列表，门禁会重新看它，可能因此阻止。只会更严。

### SAFE 不死锁，不多读

- 更新缓存在放开该 Change 的日志锁之后进行，两把锁从不同时持有。
- 写入后更新缓存用刚写完的日志值；没有别的写入插进来时，不再读日志。除锁文件和旧日志的切换记录外，
  只读写这一个 Change 的文件和已完成列表，不打开别的 Change 的文件。列表的格式和读写方式不变：它仍整份读取，有变化时整份重写。
- 编辑门禁的判断仍然只读，不更新缓存。

### GUARD 存储层之外没有更新缓存的接口

- 公开模块不再提供 `refresh`，也不提供别的“接收日志值、更新缓存”的函数。更新函数本身不以任何公开名出现在公开模块里。
- 实现它的私有模块，由仓库现有的导入规则（`.importlinter` 的 `store-private`）禁止在存储层之外直接导入。不写识别调用写法的测试。

## 限制

- 列出过去或当前 Change 的查询照旧自己补缓存（`load_summary`、`load_unfinished`、`load_summaries`），代码不变。`status <slug>` 用存储层的一个读取
  函数，它读一次日志并记下读到的内容。有人在写事件后多调用它，只是多做一次，不会出错，GUARD 不拦。
- GUARD 不管按名字动态导入，也不管经公开模块的私有属性访问。以后若有人在存储层里另写一个公开函数把更新函数包起来，检查发现不了，靠代码评审。
- 一个 sensor 一次返回多条事件时，每条之后都更新一次缓存；现在是全部写完后更新一次；第 2 项的警告也会相应
  多出现几次。目前没有命令会走到：产品只运行两个内置 sensor，每次最多返回一条。
- 漏掉的两处各多一次缓存更新的时间，实测约 5 毫秒。
- 等待 `.state.lock` 没有时限，和现在一样；漏掉的两处以后也会等。
- 手工删除并以同名重建 Change 的例外（`docs/limitations.md`）不变。
- 不改日志、摘要和列表的格式，不改旧计划、旧交付记录和已认可记录的正文。
- 发现但不在这里修：`attest write <不存在的 Change> --disclose-gate-bypass` 报 traceback；`pr emit-opened` 的提示指向旧的
  `.harness/events.jsonl`。
- 认可策略、必需检查和 CI workflow 不变，所以没有 `RISK-BOUNDARY` 承诺。

## 文件范围（估计）

- `src/keepsail/store/`：`_index.py`、`_writer.py`（只改注释）、`changes.py`
- `src/keepsail/cli/`：`adapter.py`、`attest.py`、`change.py`、`checks.py`、`done.py`、`implementation.py`、`on_merge.py`、`plan.py`、`policy.py`、`pr.py`、
  `review.py`、`status.py`、`verify.py`（只改注释）
- `src/keepsail/daemon/framework_observer.py`、`src/keepsail/daemon/hook_entry.py`、`src/keepsail/engineering/knowledge_operations.py`、
  `src/keepsail/sensors/dispatcher.py`，以及 `src/keepsail/adapters/framework/` 下 `openspec.py`、`superpowers.py` 的注释
- `tests/integration/store/test_writes_keep_the_caches.py`（新增），以及使用 `refresh` 的现有测试（只改取得缓存或使更新失败的方式；断言不放宽，只有
  `refresh` 返回的重新折叠数随接口消失，由“缓存文件恢复为正确内容”证明）、`tests/unit/test_import_contracts.py`、`tests/unit/store/test_runtime_store_guard.py`
- `docs/limitations.md`、`docs/implementation-architecture.md`
- 本计划；交付时另加交付记录

## 验收

1. **WRITE**：测试证明三个入口写完后，摘要与日志一致，已完成列表与状态一致。每个会写事件的命令、hook 和后台入口各有一例，包括漏掉的两处；把基线的代码放回去，
   这两处的测试失败。
2. **FAIL**：锁打不开、缓存文件写不进去、折叠出错时，三个入口仍返回写入后的日志值，事件恰好写入一次，之后的读取仍给出正确的状态。`status <slug>` 在锁打不开时
   与锁正常时输出相同。写入失败和结果不确定时的现有测试继续通过。
3. **CHANGED**：第一次代码评审之前，新旧两版跑遍日志、缓存、锁的状态与命令的组合，比较输出、退出码、写入的事件和门禁的判断，差异只有上面列出的几种，
   结果交给 owner。
4. **SAFE**：测试证明更新缓存时日志锁已经放开。两个进程同时写同一个 Change、同时写不同的 Change，都能结束，没有丢失的事件，最后的缓存与日志一致。
   已完成的 Change 有 0 个和 50 个时，写一条事件打开的文件相同。现有的日志读取次数测试继续通过，不放宽。门禁的查询不改变任何文件，现有测试继续通过。
5. **GUARD**：导入规则在当前代码上通过；在存储层外加入一处对更新函数的导入，检查失败。测试检查公开模块的公开名（包括 `__all__` 里的）都不是更新函数本身。
6. 用同一个脚本在同一台机器上测改动前后写一条事件并更新缓存的耗时，已完成的 Change 有 0 / 1000 / 3000 个，写入 PR。每一档改动后的中位数不比改动前高出 25% 以上。
   不用耗时做测试断言。
7. 完整测试、ruff、mypy、`keepsail knowledge check` 和 `keepsail doc check` 在本地通过；替换 `os` / `Path` 函数的测试在 Python 3.10 和 3.13 上也通过。改到
   `d-events-per-change-append-only-v2` 锚定的代码，重新核对并 reconcile。PR 上的 CI 和合并门禁通过；CI 失败时先查明原因，不直接重跑。
8. 计划与代码按当前认可流程评审。push 和开 PR 之前先问 owner，合并由 owner 做。
