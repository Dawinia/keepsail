---
change: 2026-12-28-settled-results-record
stage: plan
---

# 让“成本不随过去 Change 的数量增长”在会话开始时就能看到

## 目的

会话开始时，每条知识记录只显示正文第一段（PR #207）。`p-reuse-settled-results-v2` 的第一段只说“记住已确定的结果，不要重算”；
“命令成本不随过去 Change 的数量增长”在第二段，agent 在会话开始时看不到。

本 Change 用新记录 `p-reuse-settled-results-v3` 取代 v2，把两项要求都放进第一段，并写明 owner 已经接受的唯一例外。
同时认可一条已经提出的候选 `p-caches-hold-lasting-facts`。

## 依据

- 任务由 owner 给出。owner 于 2026-12-28 看过 v3 全文和下列事实后决定：写明 #179 的例外；一并认可 `p-caches-hold-lasting-facts`；
  知识队列里的另外两项（`d-events-per-change-append-only-v2` 的 doubt、候选 `d-runtime-store-single-owner`）不动。
- 第一版计划的验收写的是输出中没有 `p-reuse-settled-results-v2`。代码评审指出，本 Change 进行中时它作为文件名出现在文件范围里。owner 于
  2026-12-29 同意把验收改为“v2 不再作为适用的记录出现”。承诺和记录不变。
- **例外的来源。** 2026-12-15（#179，`docs/plans/2026-12-08-gate-source-of-truth.md`）owner 接受：查找当前 Change 时列出所有 Change 的目录名，
  并读取已结束 Change 的列表。v2 没有写，只留下 signal `docs/knowledge/signals/p-reuse-settled-results-v2.6349f8db.md`。
- **例外在基线 main 285cfca 上仍成立。** 查找在 `src/keepsail/store/governing.py` 的 `governing_change`，不打开已知结束的 Change 的文件。
  合成数据实测（Windows，已结束的 Change 为 0 / 1000 / 3000 个）：1.4 / 6.7 / 17.1 ms。
- **候选与代码相符。** `src/keepsail/store/_summary.py` 和 `governing.py` 使用的两个缓存（Change 摘要、已结束列表）都符合
  `p-caches-hold-lasting-facts`：摘要按日志大小核对，列表只记不会再变的事实。其他派生文件没有逐一核对。

## 承诺

### TEXT 新记录的文字

提出 `p-reuse-settled-results-v3`，级别 constraint，全局适用，正文逐字如下：

```text
Remember a settled result; do not recompute it. The cost of a command must not grow with the number of past Changes; the one accepted exception is stated at the end.

A result that is settled for an unchanged subject -- a verification or review bound to an exact
subject, a historical attestation that passed the gate, a fact derived from committed Git objects --
is recorded once and reused while that subject is unchanged. Commands do not re-derive it on every
invocation. Recompute only when the subject, or the rule that produced the result, changed; bind the
recorded result to exactly what it depends on so that such a change is detectable.

The exception, accepted by the owner on 2026-12-15 (#179): finding out which unfinished Change
governs the work may list the directory names of all Changes and read the list of finished Changes.
It must not open any file of a Change known to be finished.
```

与 v2 相比：

- “成本不随过去 Change 的数量增长”从第二段移到第一段，要求不变；
- 新增最后一段的例外，以及第一段指向它的半句。例外只含 owner 在 #179 接受的内容；
- 其余义务一字不改。

### RECOGNIZE 由 owner 认可

owner 在交互终端运行 `keepsail knowledge recognize`，在 `done` 之前完成：

- 认可 `p-reuse-settled-results-v3` 和 `p-caches-hold-lasting-facts`（后者正文、级别和适用范围不变）；
- 用 v3 取代 `p-reuse-settled-results-v2`。这会关闭 v2 的那一个 signal，并删除它的文件。

作者不代为运行，也不手工改记录的状态、级别、适用范围和正文。

### ONLY 只改知识记录

只改动上述三个记录文件、那一个 signal 文件和本计划；交付时另加本 Change 的交付记录。不改产品代码、测试、门禁、认可策略、必需检查和 workflow。
旧计划和旧交付记录里的 v2 编号是历史，不改。

## 限制

- **现有代码有不符合这条要求的地方，本 Change 不修，也不写成例外。** 核对时发现，成本随过去 Change 的数量增长的还有：
  - 不带 `--change` 的 `on-merge`（PR #203）读取每个 Change 的摘要，包括已结束的：1000 个约 2.6 s；
  - `change list`、`report`、`status --all` 和没有用 `KEEPSAIL_CHANGE_ID` 指明 Change 的无参数 `status` 读取每个 Change 的摘要：1000 个约 2.0 s。
    其中 `change list`、`report` 和无参数 `status` 读摘要写在 owner 批准过的 `docs/plans/2026-12-06-delivery-cost-from-axioms.md` C1 里；
  - 写事件的命令读一次已结束列表（1000 个约多 0.2 ms），新 Change 写第一个事件时列一次目录名；
  - 不带 slug 的 `event` 列表、`state verify`、`state rebuild` 读取每个 Change 的日志。

  这些在 v2 下同样如此，本 Change 不改变它们与要求的关系。前两类已报告给 owner，是否修改由 owner 另行决定。
- 第一段能在会话开始时看到，不等于 agent 会遵守。
- 新记录合并前只对本 Change 生效；合并后才对其他 Change 生效。

## 门禁与风险边界

不改变门禁判断、认可策略、必需检查和 CI workflow，所以没有 `RISK-BOUNDARY` 承诺。

## 文件范围（估计）

- `docs/knowledge/p-reuse-settled-results-v3.md`（新增）
- `docs/knowledge/p-reuse-settled-results-v2.md`
- `docs/knowledge/p-caches-hold-lasting-facts.md`
- `docs/knowledge/signals/p-reuse-settled-results-v2.6349f8db.md`（删除）
- `docs/plans/2026-12-28-settled-results-record.md`

## 验收

1. **TEXT**：v3 的正文与本计划中的文字逐字相同，级别 constraint，全局适用。
2. **RECOGNIZE**：v3 和 `p-caches-hold-lasting-facts` 的状态是 ratified，v2 是 superseded 且指向 v3；三个文件都带 owner 对本 Change 的认可和
   `human_authorization`；`p-caches-hold-lasting-facts` 的正文与基线相同；`keepsail knowledge queue` 不再列出它和 v2 的 signal，
   另外两项仍在。
3. **会话开始**：实际运行 `keepsail change resume`（不带 slug）两次：本 Change 进行中时在本仓库运行；没有进行中的 Change 时，在可信基线已含
   本 Change 的克隆中运行，代表合并后的状态。两次输出中 v3 的规则都含“do not recompute it”和“must not grow with the number of past Changes”，
   适用记录共 12 条，其中没有 `p-reuse-settled-results-v2`，总长不超过 10,000 字符。本 Change 进行中时，v2 的文件名会出现在它的文件范围里，
   因为本 Change 修改那个文件；这不算作适用的记录。
4. **ONLY**：与基线相比，改动的文件只有上面列出的那些（交付时加交付记录）。
5. `keepsail knowledge check`、`keepsail doc check` 和完整测试通过；PR 上的合并门禁通过。
6. 计划与代码按当前认可流程评审。push 和开 PR 之前先问 owner，合并由 owner 做。
