---
change: 2026-12-29-skip-finished-changes
stage: plan
---

# 问当前工作的命令不再读已完成的 Change

## 目的

`on-merge`（不带 `--change`）、无参数的 `status` 和 `change list --active` 问的都是当前工作，却读取每一个过去的 Change，所以越用越慢。
`p-reuse-settled-results-v3` 不允许这样。

## 依据

任务由 owner 给出。owner 于 2026-12-29 要求从产品架构找根因，不局限于原来的两个命令，并同意下面的根因、做法、扩大的范围和一处行为变化。
以下在基线 7d7d353 上核对过。

**根因**

1. “已完成”是永久的事实，但存储层只让命令读“一个 Change”或“全部 Change”。按已完成列表跳过已完成的 Change，只有
   `store/governing.py` 会做。其他命令只能全部读出来再筛。
2. 已完成列表靠列出全部 Change 的命令顺带补全。无参数的 `status` 已经有了答案，仍读全部摘要，就是为了这个。实测：列表损坏后再完成一个
   Change，列表里只剩这一个；此后连续运行 `change resume`，每次都重读所有已完成的 Change，却不记下来，直到运行一次 `status`。
3. 记录按“命令”写要求，与本来就要列出全部历史的命令矛盾，只能逐个加例外。`p-reuse-settled-results-v2` 送达过 PR #203
   （`on-merge` 自己查找已合并的 Change），违反它的写法仍通过了计划和代码评审：没有测试守着它。

**耗时**（合成数据，Windows，Python 3.11，在进程内运行整条命令，中位数，毫秒）

| 已完成的 Change | 0 | 1000 | 3000 |
|---|---|---|---|
| `on-merge` | 3 | 1560 | 4787 |
| `status` | 74 | 793 | 2298 |
| `change list --active` | 3 | 730 | 2258 |
| 对照：`governing_change` | 1 | 5 | 16 |

## 承诺

### CURRENT 问当前工作的命令不读已完成的 Change

- 存储层提供“未完成的 Change”这一查询：列出全部 Change 的目录名，去掉已完成列表里的，读取其余的。编辑门禁的查询与它共用“列目录名、去掉
  已完成的”这一步。
- `on-merge`（不带 `--change` 和 `--commit`）、无参数的 `status`、`change list --active`，以及 `change list --state` 指定一个未完成的状态时，
  不打开已完成列表里任何 Change 的文件，也不对它们逐个 stat。
- 读不了的未完成 Change 照旧报出来：`on-merge` 拒绝它并继续处理其他 Change；`change list` 照旧报错退出。

### SAME 结果不变

除下面一处外，上述命令对同样的 Change 日志给出的归档、拒绝与不确定的结果、输出、JSON 和退出码都与现在相同。

**唯一的变化（owner 于 2026-12-29 同意）**：列表里某个已完成 Change 的文件后来损坏或读不了时，`on-merge` 和只列未完成的 `change list` 不再
因此失败，因为它们不再看那些文件。检查历史记录是否完好用 `keepsail state verify`。

### HEAL 谁读到，谁记下

- 命令查询未完成的 Change 或当前 Change 时，读到已完成、但不在列表里的，就补进列表。因此列表缺失、损坏或漏记之后，第一条完成这种查询的命令补齐
  它，之后的命令不再重读。无参数的 `status` 不再为补全缓存读取全部 Change。
- 列表缺失、损坏或漏记只会变慢：不漏掉该归档的 Change，答案与列表完整时相同。
- 编辑门禁的 hook 仍然只读，不写列表。

### GUARD 新的命令默认受约束

有测试列明哪些命令可以使用“全部 Change”的读取方式。命令代码在这个名单之外直接调用它们时，测试失败。

### RECORD 用 v4 取代 v3

提出 `p-reuse-settled-results-v4`，级别 constraint，全局适用，正文逐字如下。owner 在 `done` 之前在交互终端认可它，并用它取代 v3。

```text
Remember a settled result; do not recompute it. The cost of a command must not grow with the number of past Changes, unless the command is asked about past Changes; the end of this record says what may be read for which question.

A result that is settled for an unchanged subject -- a verification or review bound to an exact
subject, a historical attestation that passed the gate, a fact derived from committed Git objects --
is recorded once and reused while that subject is unchanged. Commands do not re-derive it on every
invocation. Recompute only when the subject, or the rule that produced the result, changed; bind the
recorded result to exactly what it depends on so that such a change is detectable.

What may be read of past Changes follows from the question, not from the command:

- Any command may list the directory names of all Changes and read the list of finished Changes.
- A question about current work opens no file of a Change that the list names as finished. A
  finished Change missing from the list is read once and added to it.
- A command given one Change may read that Change's files, whatever its state.
- A question about past Changes may take time in proportion to the Changes it covers. It reads the
  recorded summary of each, and a log only when its summary is missing or out of date.
- Checking, rebuilding or printing the logs themselves reads the logs.
```

与 v3 相比：第二段一字不改；第一段允许问过去 Change 的命令随它们变慢；最后一段的单个例外换成按问题划分的规则。v3 的例外包含在前两条里。

## 限制

- `status --all`、`report`，以及包含已完成 Change 的 `change list`，代码和耗时不变。它们问的是过去的 Change，按 v4 符合要求。
- 列目录名和读已完成列表的时间仍随 Change 总数增长，每 1000 个几毫秒。列表丢失后，第一条查询的命令要读一遍所有 Change；编辑门禁在有命令补齐
  列表之前也要读。
- 列表格式完好、内容却错把未完成的 Change 写成已完成时，`on-merge` 和 `change list --active` 会漏掉它。这是新增的依赖。编辑门禁今天已有同样的
  前提。keepsail 只在读到完成状态后写入；`state rebuild` 重建列表。写入 `docs/limitations.md`。
- GUARD 只识别按名字直接调用，不识别改名或间接调用，那些由评审负责。它也不检查 Change 日志以外的历史数据，例如交付记录。
- 不移动已完成的 Change，不改事件格式、追加方式、状态折叠、列表与摘要的格式。
- 不改 v3 的正文；旧计划和旧交付记录里的编号是历史，不改。
- 编辑门禁的判断不变，认可策略、必需检查和 CI workflow 不变，所以没有 `RISK-BOUNDARY` 承诺。

## 文件范围（估计）

- `src/keepsail/store/`：`governing.py`、`_index.py`、`_summary.py`、`changes.py`
- `src/keepsail/cli/`：`on_merge.py`、`status.py`、`change.py`
- `tests/integration/store/test_finished_changes_stay_closed.py`、`tests/unit/store/test_whole_history_guard.py`（新增），以及受影响的现有测试
- `docs/limitations.md`、`docs/implementation-architecture.md`，以及其他描述这些命令读取方式的文档
- `docs/knowledge/p-reuse-settled-results-v4.md`（新增）、`docs/knowledge/p-reuse-settled-results-v3.md`
- 本计划；交付时另加交付记录

## 验收

1. **CURRENT**：测试记录实际的文件访问（打开与 stat），在有多个已完成 Change 的工作区运行 CURRENT 列出的每一个命令，没有一次访问落在列表里的
   Change 的目录内。把基线的命令代码放回去，测试失败。有测试证明：一个读不了的未完成 Change 被 `on-merge` 报出来，另一个已合并的仍归档。
2. **SAME**：现有的 `on-merge`、`status`、`change list` 测试继续通过，不放宽断言。新测试覆盖那一处变化。
3. **HEAL**：列表完整、缺失、损坏、漏记四种情况下，CURRENT 的每个命令的输出和退出码都相同，该归档的 Change 都归档。缺失、损坏和漏记时，运行
   其中任一命令，或无参数的 `change resume`，列表就补齐，第二次运行不再访问已完成的 Change。编辑门禁的查询不改变任何文件。
4. **GUARD**：当前代码通过；在名单以外的命令里加入一处调用，测试失败。
5. **RECORD**：v4 的正文与本计划逐字相同，状态 ratified；v3 是 superseded 且指向 v4，正文未变；两者都带 owner 对本 Change 的认可。
6. 用同一个脚本给出改动前后在 0 / 1000 / 3000 个已完成 Change 下的耗时，写入 PR。不用耗时做测试断言。
7. 完整测试、ruff、mypy、`keepsail knowledge check` 和 `keepsail doc check` 在本地通过。PR 上的 CI 和合并门禁通过；CI 失败时先查明原因，不直接重跑。
8. 计划与代码按当前认可流程评审。push 和开 PR 之前先问 owner，合并由 owner 做。
