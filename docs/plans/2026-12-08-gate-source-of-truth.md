---
change: 2026-12-08-gate-source-of-truth
stage: plan
---

# 编辑门向 Change 记录的 owner 提问，不再自己读缓存（#179）

关联：#179。基线：main fa03f43。本文从产品架构、已认可的知识记录和基线代码重新推导，取代此前各版计划（历史见旧分支
`2026-12-08-gate-source-of-truth`）。

## 问题

编辑门要回答一个问题：**现在有没有未结束的 Change 管着这次编辑，它处于什么状态。** 它的答案来自 `.harness/state.yaml`，而这个文件是
派生缓存。文件缺失、读不出或含未知字段时，门得到 `state=None`，与"没有 Change"相同，于是放行。

2026-12-15 在基线上复现：`INTENT_DECLARED` 的 Change，编辑源码被阻止；给它的 state.yaml 条目加上 `unknown_field: 1`，或删除
state.yaml，编辑被放行。

`done`、`verify`、`change resume`、`knowledge new` 在没有指定 Change 时经 `read_active_change_id` 读同一个文件，同样会把"读不出"
当成"没有"。

## 推导

| 步 | 结论 | 依据 |
|---|---|---|
| 1 | "有没有 Change、什么状态"的权威答案在各 Change 自己的日志里，缓存不能给出"没有" | `d-events-per-change-append-only-v2`；F1 |
| 2 | 日志由 `keepsail.store` 的 Change owner 读取并保证一致，所以这个问题应由 owner 回答，门和命令得到的是值 | owner 决定 2026-12-09：每个运行时存储只有一个 owner |
| 3 | owner 已有核对方法：摘要记着折叠时的日志大小，大小不符就重新折叠。缺的只是把它用到这个问题上 | `store/_index.py` 的 `_current_summary` |
| 4 | 改完后 state.yaml 没有读者。没有读者的缓存连同它的修复逻辑一起删除 | `p-delete-axiom-violations` |
| 5 | state.yaml 还承担一个作用：让门不必打开已结束的 Change。这个作用要保留 | `p-reuse-settled-results-v2` |
| 6 | 应当缓存的是"已结束"，不是"未结束"。终态不可逆（47 种已知事件没有一种能离开终态），所以"已结束"一经确立就不会过时；漏记一条只会多读一次日志。漏记"未结束"则等于放行 | 同上；`core/transitions.py` |
| 7 | Change 只会增加、不会消失，终态不可逆，因此门不加锁也能得到在某一时刻成立的答案 | 由 6 和"目录不移动"得出 |
| 8 | 日志读不出时答案是"不知道"，不能当作"没有"；门据此阻止 | F1；"实施须有已批准的计划" |
| 9 | 人绕过门是受治理的偏离，必须可见；现在记录失败会被悄悄吞掉 | F1 "visible handling of governed deviations" |

### 为什么不把已结束的 Change 移到归档目录

早先的方案用移动目录来区分是否结束。按上面的推导它不是必需的：是否结束已经写在日志里，用位置再表达一次是第二份表示；而移动使
Change 会从列表中消失，步骤 7 不再成立，于是需要成员锁、两处位置的查找、Windows 上目录内有打开文件时的处理，还要取代一条已认可的
记录。

代价：门仍要列出全部 Change 的**目录名**，但不打开已结束 Change 的任何文件。本机实测（中位数）：

| Change 数 | 列目录名 | 读"已结束"清单 | 对比：打开每个摘要 |
|---|---|---|---|
| 1000 | 2.2 ms | 0.25 ms | 144 ms |
| 5000 | 11 ms | 1.2 ms | 732 ms |

现在解析本仓库的 state.yaml 需要 11.7 ms。`p-reuse-settled-results-v2` 写着成本"must not grow with the number of past Changes"；本计划
满足"已确立的结果不重算"，但列名字与读清单仍随总数增长（每千个约 2.5 ms）。owner 于 2026-12-15
裁定：不归档，接受这项列目录的开销。

## 承诺

### AXIOM 产品公理

在 `docs/product-architecture.md` "Necessary consequences include …" 一段之后加入 owner 已确认的下面一段，逐字不改：

> Recorded authority is read from its authoritative record. A derived view such as a cache, index or summary may speed up that
> reading, but its absence or unreadability does not show that no commitment applies: while the authoritative record can be
> read, control follows it (required by the confirmed approval choices, since a derived-view fault is not a commitment change);
> when it cannot be read, control does not proceed as though the commitment were absent (required by F1 and the approved-plan
> choice). Overriding that outcome is a visible, human-only deviation (F1); an override that cannot be recorded where it
> normally would be is disclosed rather than silent (selected by the product owner, 2026-12-08).

### ONE-ANSWER 一个问题，一个回答者

- Change 记录的 owner 提供唯一的查询，回答"哪个未结束的 Change 管着当前工作，它的状态是什么"。编辑门、`gate check`、绕过记录，以及未指定
  Change 时的 `done`、`verify`、`change resume`、`knowledge new`、`status` 都用它。`--context` 模式的 Change 由会话绑定，不需要选取，其状态照旧
  从该 Change 的日志得出。
- 这是关于整个工作区的查询，与列表命令同类：它查看每个未结束的 Change，某个摘要不可用时读那个 Change 自己的日志。命令选定 Change
  之后，仍只读写该 Change 的日志。
- 回答只有三种：某个 Change 及其状态；没有未结束的 Change；**无法确立**（指出是哪个 Change 或哪一部分、原因、出路）。第三种不会以前两种
  的形式出现。
- 状态与该 Change 的日志一致。摘要只在日志大小相符且每个字段都能按当前结构解释时使用；缺失、损坏、落后、版本不符、字段多出或
  类型不对时，由日志重新折叠。
- 每个回答都在查询期间的某一时刻成立，与并发的创建、追加、结束怎样交错无关；有限次尝试内得不到这样的回答即为无法确立。
- 旧的单一日志还没有完成一次性切换、而它有内容时，回答是无法确立，出路是运行任一 keepsail 命令完成切换判断；查询不读旧日志。切换规则本身
  不变（`docs/product-foundations.md`"过渡与范围"）。
- 什么算一个 Change 沿用现有定义：有日志。没有完整事件写入过的目录（被拒绝的命令留下的空目录、创建中途被中断）不是 Change，不阻止
  编辑。有摘要而日志不在、日志读不出、日志有完整的行却得不出状态，属于无法确立。
- 选取规则：`KEEPSAIL_CHANGE_ID` 指定的优先，否则取最近活动的（现有规则）。有两处变化：指定的 Change 已结束或不存在时按未指定处理，
  不因此放行（现在 hook 会放行）；上述命令也遵从这个指定（现在只有 hook 遵从），命令行写明的 Change 仍最优先。指定的 Change 未结束时
  只看它。未指定时，任何一个 Change 无法确立，整个回答就是无法确立，因为它可能正是管着当前工作的那个。

### GATE 编辑门

- 没有未结束的 Change：放行。有：按现有决策表。无法确立：阻止产品编辑，说明原因和出路（修复所指的文件，或由人使用
  `.harness/gate-disabled`）；已知 Change 时，其 scratch 区仍可写。`done`、`verify`、`knowledge new` 遇到无法确立时报错退出，`change
  resume`（会话开始时使用）与 `status` 在输出中说明；都不说成"没有活动 Change"。
- 得到回答的过程中出现异常，按无法确立处理，在 Claude、Codex、positional 三种协议下都是阻止。没有 `.harness/`、看不懂的调用形态照旧
  放行。

### SETTLED 缓存只记已确立的事实

- 删除 state.yaml 及其读写、修复逻辑。改为记录已结束的 Change 的清单，由 owner 私有。
- 清单缺失、损坏或漏记时，受影响的 Change 照常读取。它的日志可读时，答案不变，只是变慢；日志也读不出时，按 ONE-ANSWER 为无法确立。
  清单出错永远不会使回答变成"没有"。写入事件的命令补上自己的 Change，列表命令补齐全部。门不写缓存。
- 选取 Change 时，不打开清单中 Change 的任何文件。会话绑定的 Change 不经选取：它在会话期间结束后，门仍读它的日志，按决策表的终态阻止，
  不改选别的 Change。
- v2 记录允许的例外（索引缺失时，一个 Change 的命令去重新折叠其他 Change）不再需要，随 state.yaml 一起删除。

### DEVIATION 绕过可见

- 绕过记入管着当前工作的 Change；`--context` 模式下记入会话绑定的 Change（现在 Codex 路径没有使用会话的绑定）。
- 没能记入时，无论是目标无法确立、日志读不出还是写入失败，hook 都经当前协议告诉调用方"这次绕过未被记录"及原因，不改写到别处。写入
  过程报错、无法判定是否已落盘时，说明"无法确认是否记录"。
  确认没有未结束的 Change 时没有可绕过的约束，不需要记录。

### 限制

- 不改决策表、三项放行、事件格式、追加方式和状态折叠规则；不移动 Change 目录；不引入防伪造机制。
- 保持存储边界：`store` 以外没有运行时路径，`core` 不导入 `store`。
- 保证的范围：任意一点的单次中断之后，下一次查询的回答仍正确；keepsail 进程间的并发；缓存缺失、截断、无法解析、落后或与当前结构不符。
- 不在范围内，写入 `docs/limitations.md`：hook 没有运行，或在送出响应之前被终止（它既不能阻止，也不能告知，属于 C5 的集成覆盖边界）；
  结构正确但内容不实的缓存；keepsail 以外的程序改动日志；列目录时漏掉早已存在条目的文件系统。

## 实现形态（说明，不是承诺）

- 查询放在 store 的公开接口，替换 `store/state_index.py`。"没有"返回空值，"无法确立"抛出专门的异常，因此 `PreToolUseGate` 中
  `state=None` 即"没有 Change"的含义保持不变，并且变为真实。
- 步骤：列名字，去掉清单中的，读其余各个的状态；再列一次名字，并核对每个没有读出终态者的日志大小，包括
  还没有日志或没有完整事件的目录（它可能在两次之间写入首个事件）。没有新名字、大小未变，则全部读数在第二次列目录开始时同时成立；
  否则补读变化的部分并重新核对全部，次数有限。核对用的大小取自读到的内容本身，不在读取后另取；`KEEPSAIL_CHANGE_ID` 指定的 Change 参与
  同一次核对，它中途出现即重来。
- 清单写在 `.harness/changes/` 下的隐藏文件，已被 gitignore 覆盖；在现有 state 锁内更新。
- 摘要按字段名与类型严格解码，供所有读者共用。Windows 上替换正被门读取的缓存文件会短暂失败，写入方重试；门读不到缓存则改读日志。绕过写入后也刷新摘要，避免门反复折叠。
- hook 冷启动：`store.changes` 的导入比 `store.state_index` 多约 60 ms，查询模块不应带入写入路径的依赖。
- 旧的 state.yaml 文件留在原处无人读取；gitignore 条目与 `d-gate-governs-git-product` 列出的保护保留。`state rebuild` 重建摘要与清单。

顺序（hook 直接导入本工作树，每步之后都要能运行）：严格解码与清单 → 查询 → 门与 hook 协议 → 其他命令 → 删除 state.yaml → 公理与文档。

## 知识记录

- `d-events-per-change-append-only-v2`：全部义务仍成立，其索引修复例外不再被用到。复核后 reconcile，并提交 signal 说明该句可在下次修订时
  删去。
- `d-gate-governs-git-product`：规则不变；表中"state.yaml 是门读取的状态"一格不再准确，提交 signal 由 owner 决定。
- `p-reuse-settled-results-v2`：列目录名随 Change 总数增长，是 owner 于 2026-12-15 接受的例外。提交 signal 记下这一例外，是否改文字由
  owner 决定。
- 提出候选：缓存只能记不会过时、漏记只会变慢的事实，不能作为"没有"的依据。由 owner 认可与否。

## 验收

- #179：`PLAN_REJECTED` 的 Change，在摘要中加未知字段、删除或损坏摘要、删除或损坏清单，以及保留一份含未知字段的旧 state.yaml，源码编辑都被
  阻止，计划文档的放行照旧。
- 三种回答各有测试，覆盖 ONE-ANSWER 中列出的每种情形，并在门、`gate check` 与各命令上得到一致的结果。清单可用与不可用，交叉
  摘要损坏与日志读不出。旧日志未切换且有内容时为无法确立。
- 交错：读到 A 未结束之后 B 创建且 A 结束，不得回答"没有"；B 的空目录早已存在，读过 B 之后 B 写入首个事件、A 随后结束，也不得回答
  "没有"；读取期间追加、新建，或指定的 Change 中途出现，回答仍对应某一时刻；重试用尽为无法确立。
- 对不存在的 Change 执行 `plan ready` 被拒后，门的结论不变。
- 三种协议 × 异常与无法确立：都是阻止。三种协议 × 三种未记录原因：调用方都收到说明；追加报错而无法判定时，说明
  的是"无法确认"。`--context` 绕过记入会话绑定的 Change；会话绑定的 Change 中途结束后，编辑被阻止。
- 成本：1 个与 1000 个已结束的 Change，门打开的文件集合相同，不包含已结束 Change 的文件；清单缺失时结论相同。
- `src` 中没有 state.yaml 的读写；存储边界的契约与守护测试、`knowledge check`、`doc check`、`keepsail verify` 通过。

## 范围（估计）

- `src/keepsail/store/`：`state_index.py`（替换）、`_index.py`、`_layout.py`、`_switch.py`、`changes.py`、`runtime_area.py`
- `src/keepsail/daemon/`：`hook_entry.py`、`context_hook.py`、`codex_context_hook.py`
- `src/keepsail/cli/`：`gate.py`、`done.py`、`verify.py`、`change.py`、`knowledge.py`、`status.py`、`state.py`、`init_plan.py`
- `src/keepsail/gates/pre_tool_use.py`（仅无法确立时的说明）
- `docs/`：产品架构、覆盖、实现架构、限制、概念、入门、CLI 参考、Claude Code 适配器；`docs/knowledge/`
- 读取或断言 state.yaml 的测试
