---
change: 2026-12-27-session-start-rules
stage: plan
---

# 会话开始时，每条适用规则都要到 agent 眼前

## 目的

已认可的知识约束会随 SessionStart hook（`keepsail change resume`）输出，但在 Claude Code 里 agent 看不全：输出超过宿主上限后，
上下文里只剩开头一小段和一个文件路径。结果是 agent 在不知道多数约束的情况下写计划和代码，冲突留到评审才可能发现。

本 Change 让会话开始的输出只给每条记录开头的规则，并保证总量不超过宿主会完整送达的大小。
owner 于 2026-12-27 同意做这件事；用第一段作为规则、放不下时的省略顺序由作者选定。

## 依据

- **宿主上限。** Claude Code 文档（https://code.claude.com/docs/en/hooks）写明：hook 的普通 stdout 上限是 10,000 字符，超过后存成文件，
  上下文中只放路径和最多前 2,000 字符，也不会要求 agent 去读那个文件。
- **现状（2026-12-27，基线 main b0bd0cc）。** 11 条适用记录的正文共 19,321 字符。本机 2026-12-04 以来，会话记录里带知识输出的 42 个会话
  全部被截断，打开过完整文件的不超过 3 个。没有进行中的 Change 时，前 2,000 字符只含第 1 条记录和第 2 条的开头，5 条 `p-*` 都不在其中。
- **可用空间。** 去掉围栏块（`review`、`check`、`counterexample`）后正文仍有 11,769 字符，放不下；每条的第一段合计 1,418 字符。
  20 个真实 Change 的状态、事件和范围部分为 1,578–4,950 字符。
- 渲染在 `core/knowledge.py` 的 `render_knowledge`，只有 `cli/change.py` 的两处调用它。
- 产品依据：`docs/product-architecture.md` 的 C3（交付适用的约束）和 F1（缺失不能无声）；`p-design-for-open-source-users`（其他用户的记录数
  和范围大小与本仓库不同，所以要有上限，而不是只让本仓库放得下）。

## 承诺

### RULE 每条适用记录给出规则

`change resume` 的文本输出对每条适用记录给出 id、级别（constraint 或 guidance）和规则。规则是正文的第一段，原文不改写。
输出说明这里只是摘录，不能代替全文，并给出查看全文的命令 `keepsail knowledge show <id>`。带 slug 与不带 slug 用同一种写法。
LIMIT 写明的省略是唯一的例外。

哪些记录适用，判断不变：有进行中的 Change 时是它适用的记录；没有或无法确定时是全局记录；没有启用知识策略时不输出记录。

### LIMIT 会话开始的输出不超过上限

不带 slug 的 `change resume`（SessionStart hook 用的形式）实际打印的文本不超过 10,000 字符。放不下时：

1. 先省略 Change 的事件和范围明细；
2. 仍放不下，省略规则文字，留下记录的 id 和级别；
3. id 也放不下，只列出放得下的那些。

每一级省略都写明省略了什么、多少条、用哪条命令查看全部。无论省略到哪一级，都保留 Change 的 id 和状态（有进行中的 Change 时）、适用记录的总数，以及阻塞原因的条数；
阻塞原因的文字放不下时同样省略并写明。

### KEEP 其他交付途径不变

- `knowledge deliver`、`knowledge export`、`knowledge show` 和 `change resume --json` 的内容不变；评审包仍带约束全文。
- `--knowledge-context` 的会话绑定流程不变。
- 知识记录的正文、编辑门禁、合并门禁都不改；`change resume` 仍然只读，不写事件。

## 限制

- **送达不等于读懂或遵守。** 本 Change 只保证规则出现在 hook 输出里，且大小在文档写明的上限内。
- **第一段是摘录，可能缺少适用条件、例外和操作要求。** 例如 `d-gate-governs-git-product` 的第一段没有路径规范化的要求；`p-reuse-settled-results-v2` 的第一段是“记住已确定的结果，不要重算”，“成本不随过去 Change 的数量增长”
  在第二段，会话开始时看不到。改记录正文要由 owner 认可，不在本 Change 内。
- 上限取自 Claude Code 当前的文档。宿主以后改小上限，keepsail 不会知道。
- 只核对了 Claude Code 的上限。Codex 默认模式的 hook 也运行 `change resume`，输出同样变短，但它的上限没有查证，不作承诺。
- 带 slug 的 `change resume` 不设上限。
- 不处理“评审指出冲突但不阻塞时要留记录”的问题；那会改变门禁，另行决定。

## 门禁与风险边界

不改变任何门禁判断，不修改认可策略、必需检查和 CI workflow，所以没有 `RISK-BOUNDARY` 承诺。

## 文件范围（估计）

- `src/keepsail/core/knowledge.py`、`src/keepsail/cli/change.py`
- `tests/integration/lifecycle/test_knowledge_use.py`、`tests/integration/cli/test_change.py`
- `docs/knowledge.md`（Session entry 一节）、`docs/adapters/claude-code.md`、`docs/implementation-architecture.md`、`docs/cli-reference.md`（由生成器更新）

## 验收

1. **RULE**：记录正文含第一段、后续段落和围栏块时，输出有 id、级别、第一段原文和查看全文的命令，没有后续段落和围栏块的内容；带 slug、不带 slug、
   没有进行中的 Change、无法确定进行中的 Change 四种情形各测一次。
2. **LIMIT**：以子进程运行 `change resume`，按实际 stdout 计字符数，下列情形都不超过 10,000：
   - 本仓库当前的 11 条记录，输出含全部 11 条规则，没有省略；
   - 范围含 1,000 个文件的 Change：规则全部保留，事件和范围写明已省略；
   - 200 条记录，规则文字放不下、id 放得下：200 个 id 和级别都在，写明省略了规则文字；
   - 200 条记录，每个 id 80 字符，id 也放不下：列出的 id 数加上写明的省略条数等于 200；
   - 单条记录的第一段就超过上限；
   - 有 500 条阻塞原因：条数正确，省略已写明。

   有进行中的 Change 的各情形都含它的 id、状态和适用记录总数；输出中给出的查看命令实际执行，以 0 退出并含被省略的内容。
3. **KEEP**：同一工作区中，`knowledge deliver`、`knowledge show`、`knowledge export` 和 `change resume --json` 的数据与基线相同（时间和编号除外）；
   `change resume` 前后 Change 日志的字节相同；现有的会话绑定测试、编辑门禁测试和合并门禁测试不修改即通过。
4. **真实宿主**：在本仓库用实施后的版本启动一个新的 Claude Code 会话，会话记录中 SessionStart 的内容是完整输出，不是“输出过大”的预览，且含 11 个 id。
5. 完整测试套件、`ruff check src tests scripts`、`mypy`、`lint-imports`、`keepsail knowledge check` 与 `keepsail doc check` 通过。
6. 计划与代码按当前认可流程评审。评审前不 push；本计划不授权推送与合并。
