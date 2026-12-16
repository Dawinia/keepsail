---
change: 2026-12-17-gate-outside-repo
stage: plan
---

# 编辑门不再阻止仓库外的文件（#145）

关联：#145。基线：main 31b2d3e。owner 于 2026-12-17 选定 issue 中的 (b)，并在看过下面"对 Claude Code 的影响"后，
于同日确认了三点：VERDICT 中"不放行"的含义、ONE-RULE 中子目录工作区的处理、修订 `d-gate-governs-git-product` 的正文。

## 问题

`d-gate-governs-git-product` 说门只管会作为产品进入 Git 的文件，但现在的门对仓库外的文件也下结论，而且三个入口不一致。
2026-12-17 在基线上用临时仓库复现（真实的 `keepsail gate check` 与 `keepsail-hook` 进程；Codex 用会话上下文的测试夹具）：

| 目标 | Claude Code、`gate check`：`INTENT_DECLARED`、`AWAITING_CODE_REVIEW`、`READY_TO_MERGE` | Claude Code、`gate check`：`IMPLEMENTATION_IN_PROGRESS` | Codex（`--context`）：`IMPLEMENTATION_IN_PROGRESS` |
|---|---|---|---|
| 仓库外的普通文件 | 阻止 | 放行 | 阻止 |
| 同一仓库的另一个 worktree | 阻止 | 放行 | 未单独测；代码上与上一行同一分支 |
| 另一个受管理的仓库 | 阻止 | 放行 | 同上 |
| 解析不了的路径（含 NUL，只测了 Claude Code 的 hook） | 阻止 | **放行** | 未单独测；代码上同一分支 |

根因仍在：`core/paths.py` 的 `canonical_relpath` 对"在外面"和"解析不了"都返回 `None`。`decide_edit`（Claude Code 与
`gate check` 共用）把 `None` 交给状态表；`decide_codex_edit` 与 `codex_patch_paths` 遇到 `None` 一律报错，即阻止。

## 承诺

### LOCATION 先判断目标在哪里

目标按解析后的真实位置（`..` 与符号链接都已展开）归入且只归入一类：

1. **仓库内**：在当前工作区里，或在工作区所在的同一个 Git 工作树里。换一种写法（大小写、盘符前缀、别名）指到这里的也算；
   当前工作区的 `.harness/` 内容、`.claude/settings.local.json` 或 `.codex/hooks.json` 经链接落到外面的真实文件也算。
2. **受管理的其他位置**，满足任一条：
   - 在某个 Git 工作树里，而从目标向上到该工作树根之间有 `.harness/` 目录；
   - 在与当前工作区属于同一仓库的 Git 工作树里，**无论它有没有 `.harness/`**（改名前的旧提交没有）；
   - 在当前仓库自己的 Git 目录里（hooks、refs 等，各 worktree 共用），且不在当前工作区目录之内。
3. **解析不了**：路径解析失败，或者无法判断它是否属于第 2 类（例如某级 `.git` 读不出）。
4. **仓库外**：其余全部。没有 `.harness/` 的无关 Git 仓库属于这一类，这是 (b) 与 (c) 的区别。

仓库内指向外面的符号链接按它的目标归类：Git 只记录链接本身。外面指向仓库内的链接按仓库内处理。

### VERDICT 各类的结论

| 类别 | 有 Change 管着当前工作（任何状态，含会话绑定的 Change 已结束、状态无法确立） | 没有未结束的 Change |
|---|---|---|
| 仓库内 | 现有规则，一律不变 | 放行（不变） |
| 受管理的其他位置 | **阻止**，说明原因，并提示到那个工作树里开会话编辑 | 放行（不变） |
| 解析不了 | **阻止** | 放行（不变） |
| 仓库外 | **放行**，说明理由 | 放行（不变） |

- "不放行"的准确含义：**在任何状态下都阻止**，包括 `PLAN_APPROVED`、`IMPLEMENTATION_IN_PROGRESS`、`CODE_REVIEW_REJECTED`。当前
  工作区的 Change 只批准了本工作树里的改动，不能为另一个工作树授权。（owner 已确认）
- 仓库外的放行不取决于 Change 的状态，也不要求知识上下文已取回。它不跳过各集成自己的前置身份检查：子代理、回调身份不符、
  Codex 的会话或 turn 对不上时照旧阻止，这些检查不看目标在哪里。
- 调用里没有路径（旧的 Codex 模式、没有文件参数的工具）不是"解析不了"，照旧按状态表。
- 一个 Codex patch 涉及多个路径时逐个判断，有一个阻止就整体阻止；仓库外的路径不参与知识适用范围的计算。
- 放行理由：`gate check` 照常打印；hook 经现有的 notice 通道告诉调用方。理由文字不含绝对路径。

### ONE-RULE 规则只有一份

四类位置的结论写在 `gates/decisions.py`，Claude Code（含 `--context`）、Codex（`--context`）、positional 模式和 `gate check` 都读它，同一
目标、同一状态得到同一结论。判断位置的代码只回答"在哪里"，不决定放行与否。

工作区是 Git 仓库的子目录时，同一工作树里、工作区目录之外的文件属于仓库内，按状态表。Codex 现在一律阻止这类文件，为了一致会
改为按状态表。（owner 已确认）

### PROTECTED 受保护的本地文件

`.harness/gate-disabled`、`.harness/state.yaml`、`.claude/settings.local.json`、`.codex/hooks.json` 在任何状态下都不会因本 Change 的规则而
放行，直接写、用 `..` 绕、经符号链接、它们自身或所在目录是指向外面的链接，都按仓库内规则处理。

### COST 开销

仓库内的编辑不增加 Git 进程；仓库外的判断只做从目标向上逐级的文件系统检查，不启动 Git 进程，不扫描目录内容。

## 对 Claude Code 的影响（收紧）

只发生在当前工作区有未结束的 Change，且状态是 `PLAN_APPROVED`、`IMPLEMENTATION_IN_PROGRESS` 或 `CODE_REVIEW_REJECTED` 时；其他状态本来就
阻止。

| 原来放行、以后阻止 | 出路 |
|---|---|
| 用 Edit/Write 改同一仓库的另一个 worktree | 在那个 worktree 里开会话（或切换过去），由那里的 Change 管 |
| 一个会话同时改两个受管理的仓库 | 每个仓库各开会话、各有 Change |
| 改本仓库共用的 Git 目录，例如 `.git/hooks`（当前工作区是 linked worktree 时） | 由人处理 |
| 解析不了的路径 | 修好路径或链接 |

不受影响：没有未结束 Change 的工作区；工作区目录**之内**的嵌套 worktree（例如 `.claude/worktrees/`），它按仓库内规则；Shell 命令，门本来就不管。

### LIMITS 限制

- 不改仓库内的任何放行、状态表和事件格式；不管 Bash 等其他工具。
- `gate_bypassed` 事件记录绝对路径的问题另开 Change。
- 写入 `docs/limitations.md` 的已知边界：
  - 另一个仓库若只在目标的旁支子目录里有 `.harness/`，或检出的是没有 `.harness/` 的旧提交，不会被认出（同一仓库的 worktree 不受此限）；
  - 硬链接照旧不识别；
  - 用户级的 agent 配置（例如用户主目录下的 agent 设置）属于仓库外，会放行；其中可能有能关掉 hook 的开关。本地环境属于
    owner，不为此加防护（`p-owner-env-not-adversary`）。

### RECORD 知识记录

- `d-gate-governs-git-product`：本 Change 正是落实"门只管进入 Git 的产品"。但记录正文写着放行"are hard-coded path whitelists"，复核步骤要求
  "every allowance in `gates.decisions` is a literal, hard-coded path or pattern shape"；"仓库外"是按位置划定的管辖边界，不是字面路径。逐字对照不成立，
  所以不直接 reconcile。owner 已同意在本 Change 里修订正文：写明管辖边界（仓库外不归门管，受管理的工作树除外）与边界内的
  白名单是两回事，白名单的要求和"不得由 gitignore 推出"原样保留；顺带改掉已由两个 signal 指出的过时单元格（`.harness/state.yaml` 不再是
  门读取的状态）。修订后的正文由 owner 看过并执行
  `knowledge recognize`，作者不代为执行。
- `d-keepsail-single-gate-policy`：已于 2026-12-04 退役，不再约束。规则集中在 `gates/decisions.py` 由本计划的 ONE-RULE 承诺。

## 验收

每条都有测试；跨入口的用同一张用例表，分别经 Claude Code、Claude Code `--context`、Codex `--context`（Edit 与 patch）、positional、`gate check` 运行并比较
结论。

- 仓库外的普通文件：10 个状态、状态无法确立、没有 Change，都放行且有理由；在无关且没有 `.harness/` 的 Git 仓库里也放行。
- 阻止（10 个状态和状态无法确立）：有 `.harness/` 的兄弟 worktree；**没有 `.harness/` 的旧 worktree**；另一个受管理的仓库；当前工作区是 linked
  worktree 时的主检出；本仓库共用的 Git 目录；这些位置里尚不存在的文件和目录。
- 解析不了的：链接成环、含 NUL、某级 `.git` 读不出，都阻止；没有路径的调用结论与基线相同。
- 符号链接：仓库内链接指向外面的普通文件，放行；指向兄弟 worktree，阻止；外面的链接指向仓库内，与直接编辑目标的结论相同；换写法
  指向仓库内，不会被当成仓库外。
- 受保护的四个文件：直接、`..`、经链接、自身或目录链接到外面，结论都与现有的仓库内规则相同：在阻止编辑的状态下都阻止。
- 仓库内：现有的门测试结论不变。唯一需要改的预期是 `test_codex_context_hook.py` 中 `../outside.md` 由阻止变为放行。
- Codex 的混合 patch：内外各一且都允许时放行；含兄弟 worktree 的整体阻止；移动操作的来源和去向都判断。
- 调用身份不符（子代理、错误的 turn）时，仓库外的目标照旧阻止。
- `knowledge check`、`doc check`、`keepsail verify` 与 CI 通过。需要符号链接而平台不支持的用例在该平台跳过，由 CI 的 Linux 与 macOS 执行。

## 范围（估计）

- `docs/plans/2026-12-17-gate-outside-repo.md`
- `src/keepsail/gates/decisions.py`
- `src/keepsail/gates/pre_tool_use.py`
- `src/keepsail/gates/__init__.py`
- `src/keepsail/core/paths.py`
- `src/keepsail/store/context.py`
- `src/keepsail/daemon/hook_entry.py`
- `src/keepsail/daemon/codex_context_hook.py`
- `src/keepsail/cli/gate.py`
- `src/keepsail/adapters/agent/claude_code.py`
- `src/keepsail/adapters/agent/codex.py`
- `AGENTS.md`
- `examples/demo-openspec-claude/AGENTS.md`
- `docs/limitations.md`
- `docs/concepts.md`
- `docs/adapters/claude-code.md`
- `docs/adapters/codex.md`
- `docs/knowledge/d-gate-governs-git-product.md`
- `docs/knowledge/signals/d-gate-governs-git-product.6d8183ad.md`
- `docs/knowledge/signals/d-gate-governs-git-product.7b4fefa0.md`
- `tests/unit/core/test_paths_locate.py`
- `tests/unit/gates/test_pre_tool_use.py`
- `tests/unit/daemon/test_codex_context_hook.py`
- `tests/unit/daemon/test_gate_location.py`
