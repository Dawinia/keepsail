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

**第四版（2026-12-29）**：代码评审两次拒绝了按调用写法识别的守护测试，每次都找到它漏认的写法。原因是过去和现在在代码里没有边界。owner 同意改为分开的
模块加导入规则，只有 GUARD 和与它有关的限制、文件范围、验收改了，其他承诺不变。

**第五版（2026-12-29）**：第三、四次代码评审发现，补缓存时如果 Change 的目录恰好被手工删除或重建，会写下过时的内容。能防的已经防住，剩下的一种旧代码
也有，本 Change 消除不了，owner 同意作为例外。只有 SAME 的例外、HEAL 的最后一条和与它们有关的限制、验收改了。

**第六版（2026-12-29）**：第五、六次代码评审发现，命令和编辑门禁各用一套规则判断“哪些 Change 未完成、读不读得了”，两套不一致。owner 同意合成一套，用门禁
现有的规则。作者随后让新旧两版在 3744 种情况下运行同样的命令，逐一比较，发现 SAME 漏写了两处变化（下面第三、四处），owner 已同意。只有 SAME、HEAL 的
一条和验收改了。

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

除下面第一、四处变化外，CURRENT 的命令对同样的 Change 日志给出的归档、拒绝与不确定的结果、输出、JSON 内容和退出码都与现在相同。除第二、三、四处外，编辑
门禁的决定与现在相同。这些变化都只在 Change 的日志损坏、丢失或读不了时出现，前三处还只涉及**确实已完成**的 Change，owner 于 2026-12-29 逐条同意。
日志坏了时，标准错误里同一条警告出现的次数可能不同。另有一个例外：命令运行
期间手工删除并以同名重建 Change，见“限制”。

1. **命令不再因它失败。** 列表里某个已完成 Change 的文件后来损坏或读不了时，`on-merge` 和只列未完成的 `change list` 不再
因此失败，因为它们不再看那些文件。检查日志用 `keepsail state verify`：它检查现有的日志能否解析、
   状态转换是否成立，不发现整个被删掉的日志。

2. **门禁可能更早不再因它阻止。** 门禁怎样判断不变：跳过列表里的 Change，读其余的，读不了就阻止。变的是列表由哪些命令补齐：现在是无参数的
   `status`、`change list` 和 `report`，以后还有 CURRENT 的命令和 `change resume` 等查询当前 Change 的命令。所以一个漏记的已完成 Change
   可能更早进入列表；此后它的日志再坏掉，门禁跳过它，现在则会阻止。今天在日志坏掉之前运行一次 `status`，结果也是放行。已完成的 Change 不管着
   任何编辑。不在列表里又读不了的 Change，门禁照旧阻止。

3. **列表里的 Change 不再被这些命令移出。** 已完成的 Change 在列表里，之后它的日志被删掉，或混进了别的 Change 的事件：现在运行一次无参数的 `status` 或
   只列未完成的 `change list` 会把它移出列表，门禁随后阻止编辑；以后这些命令不看它，它留在列表里，门禁继续跳过它。`status --all`、`report` 和不带筛选的
   `change list` 照旧会移出它。

4. **打不开的日志不再被有效的摘要掩盖。** 一个 Change 不在列表里，日志打不开，摘要却还有效：现在 `on-merge` 和只列未完成的 `change list` 相信摘要，不提
   日志打不开；以后 `on-merge` 报出它、处理其他 Change、以失败退出，`change list` 报错退出，与门禁一致。这些命令也不再把这样的 Change 补进列表，所以门禁
   继续阻止；现在运行过 `status` 或 `change list` 后，已完成的那个会被补进列表，门禁就放行。

### HEAL 谁读到，谁记下

- 命令查询未完成的 Change 或当前 Change 时，读到已完成、但不在列表里的，就补进列表。因此列表缺失、损坏或漏记之后，只要列表写得进去，第一条把
  全部 Change 查过一遍的命令就补齐它，之后的命令不再重读。无参数的 `status` 不再为补全缓存读取全部 Change。
- 只要各 Change 的日志读得了，列表缺失、损坏或漏记就只会变慢，答案与列表完整时相同。
- 一个 Change 不在列表里、日志又读不了时，无法知道它是否已完成，所以按读不了的未完成 Change 报出来，不当作已完成。任何情况下都不因列表而漏掉
  该归档的 Change，“限制”里写明的错误列表除外。
- 一个不在列表里的 Change 是什么、读不读得了，门禁和 CURRENT 的命令用同一套规则判断，就是门禁现有的那套。
- 编辑门禁的 hook 仍然只读，不写列表。上述命令只写缓存，不因此写任何事件。
- 补缓存时写下的，是持有状态锁时从当前文件读到的内容，不是查询先前读到的。没有日志的 Change 不写摘要，写摘要也不新建目录，所以被删掉的 Change 不会
  因此重新出现。

### GUARD 过去和现在分开，新的命令默认只看得到现在

- 读取或重建全部 Change 的函数放在存储层单独的一个公开模块里。回答指定的 Change 和当前工作的公开模块不再提供它们，也没有哪个公开函数因为少给或
  给空一个参数就变成读取全部 Change。
- 仓库现有的导入规则（`.importlinter`，由测试运行）列明哪些命令文件可以导入这个模块：`cli/change.py`、`cli/event.py`、`cli/report.py`、
  `cli/state.py`、`cli/status.py`。名单以外的模块直接导入它，不论换什么名字、写在哪里，测试都失败。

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
- A question about current work opens no file of a Change that the list names as finished.
- A command given one Change may read that Change's files, whatever its state.
- A question about past Changes may take time in proportion to the Changes it covers. It reads the
  recorded summary of each, and a log only when its summary is missing or out of date.
- Checking, rebuilding or printing the logs themselves reads the logs.
```

与 v3 相比：第二段一字不改；第一段允许问过去 Change 的命令随它们变慢；最后一段的单个例外换成按问题划分的规则。v3 的例外包含在前两条里。
列表由谁补齐是做法，不写进记录。

## 限制

- `status --all`、`report`，以及包含已完成 Change 的 `change list`，代码和耗时不变。它们问的是过去的 Change，按 v4 符合要求。
- 列目录名和读已完成列表的时间仍随 Change 总数增长，按上表每 1000 个约 5 毫秒。列表丢失后，第一条查询的命令要读一遍所有 Change；编辑门禁在有命令
  补齐列表之前也要读。列表写不进去（例如只读的目录）时，每条命令都要重读，答案不变。
- 用 `KEEPSAIL_CHANGE_ID` 指定了未完成的 Change 时，查询当前 Change 只看那一个，所以既不变慢，也不补列表。
- 列表格式完好、内容却错把未完成的 Change 写成已完成时，`on-merge` 和只列未完成的 `change list` 会漏掉它。这是新增的依赖。编辑门禁今天已有同样的
  前提。keepsail 只在读到完成状态后写入；`state rebuild` 重建列表。写入 `docs/limitations.md`。
- **命令运行期间，手工删除一个 Change 的目录并以同名重建。** 如果恰好发生在另一个命令读完它、写下缓存之前，缓存可能记下旧 Change 的内容：
  新日志与旧日志一样长时，摘要可能是旧的；旧的已完成时，新的可能被列为已完成。编辑门禁和 CURRENT 的命令随后会据此回答，直到缓存更新。现在的刷新也
  有这个问题，但 `on-merge` 等命令以后也会补缓存，所以机会略多。keepsail 没有删除 Change 的命令，手工删除不会等它的锁，不改缓存格式就消除
  不了。owner 于 2026-12-29 同意把它作为例外，不算阻塞。`state rebuild` 可以恢复。写入 `docs/limitations.md`。
- GUARD 管到文件，不管文件里的每个命令：上面五个文件里问当前工作的命令，由 CURRENT 的文件访问测试覆盖，新加的由评审负责。它不管按名字动态导入，也
  不管 Change 日志以外的历史数据，例如交付记录。
- 写完事件后更新缓存，现在靠每个调用方记得调用 `refresh`，有两处没有调用。这只影响快慢，不影响答案；owner 同意另开 Change 处理，这里不改。
- 不移动已完成的 Change，不改事件格式、追加方式、状态折叠、列表与摘要的格式。
- 不改 v3 的正文；旧计划和旧交付记录里的编号是历史，不改。
- `p-caches-hold-lasting-facts` 说缓存缺失只会使答案变慢、不会不同，这以日志读得了为前提，owner 认可它时已经知道；本 Change 不改它。
- 认可策略、必需检查和 CI workflow 不变，所以没有 `RISK-BOUNDARY` 承诺。

## 文件范围（估计）

- `src/keepsail/store/`：`governing.py`、`_index.py`、`_summary.py`、`changes.py`、`history.py`（新增）
- `src/keepsail/cli/`：`on_merge.py`、`status.py`、`change.py`、`event.py`、`report.py`、`state.py`
- `.importlinter`、`tests/unit/test_import_contracts.py`
- `tests/integration/store/test_finished_changes_stay_closed.py`（新增）、`tests/integration/lifecycle/test_on_merge_finds_merged.py`，以及
  使用被移动函数的现有测试（只改导入和函数名，不改断言）
- `docs/limitations.md`、`docs/implementation-architecture.md`，以及其他描述这些命令读取方式的文档
- `docs/knowledge/p-reuse-settled-results-v4.md`（新增）、`docs/knowledge/p-reuse-settled-results-v3.md`
- 本计划；交付时另加交付记录

## 验收

1. **CURRENT**：测试记录实际的文件访问（打开与 stat），在有多个已完成 Change 的工作区运行 CURRENT 列出的每一个命令，没有一次访问落在列表里的
   Change 的目录内。把基线的命令代码放回去，测试失败。有测试证明：一个读不了的未完成 Change 被 `on-merge` 报出来，另一个已合并的仍归档。
2. **SAME**：现有的 `on-merge`、`status`、`change list` 测试继续通过，不放宽断言。新测试覆盖那四处变化：对第二处，列表
   补齐之后已完成 Change 的日志再坏掉，门禁的查询仍给出当前的 Change；没有补齐时，仍是“无法确立”。对第三处，运行 CURRENT 的命令后列表不变，运行
   `status --all` 后它被移出，门禁阻止。对第四处，`on-merge` 报出它并归档另一个已合并的 Change，门禁前后都阻止。门禁的现有测试继续通过。
3. **HEAL**：各日志都读得了时，列表完整、缺失、损坏、漏记四种情况下，CURRENT 的每个命令的输出和退出码都相同，该归档的 Change 都归档。缺失、损坏和
   漏记时，运行其中任一命令，或无参数的 `change resume`，列表就补齐，第二次运行不再访问已完成的 Change。已完成的 Change 既不在列表里、日志又读
   不了时，`on-merge` 报出它，已合并的其他 Change 仍归档。`status`、`change list` 和 `change resume` 运行前后，所有 Change 的日志逐字节相同。
   编辑门禁的查询不改变任何文件。对日志、摘要、列表和指定 Change 的各种情况逐一组合，命令与门禁对每个 Change 的判断一致，补缓存前后门禁的回答相同。一个 Change 在查询之后、补缓存之前被删掉时，它的目录不再出现；已完成的 Change 在这期间被同名重建时，不被列为已完成。
4. **GUARD**：导入规则在当前代码上通过；在名单以外的命令里加入一处导入（包括写在函数里的、换了名字的），检查失败。读取一个 Change 的公开函数
   收到空的 Change 时拒绝，不读取其他 Change。
5. **RECORD**：v4 的正文与本计划逐字相同，状态 ratified；v3 是 superseded 且指向 v4，正文未变；两者都带 owner 对本 Change 的认可。
6. 用同一个脚本给出改动前后在 0 / 1000 / 3000 个已完成 Change 下的耗时，写入 PR。不用耗时做测试断言。
7. 完整测试、ruff、mypy、`keepsail knowledge check` 和 `keepsail doc check` 在本地通过。PR 上的 CI 和合并门禁通过；CI 失败时先查明原因，不直接重跑。
8. 计划与代码按当前认可流程评审。push 和开 PR 之前先问 owner，合并由 owner 做。
