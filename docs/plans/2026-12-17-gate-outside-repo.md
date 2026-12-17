---
change: 2026-12-17-gate-outside-repo
stage: plan
---

# 编辑门不再阻止仓库外的文件（#145）

关联：#145。基线：main 31b2d3e。owner 于 2026-12-17 选定 issue 中的 (b)，并在看过下面"对 Claude Code 的影响"后，
于同日确认了"不放行"的含义，并同意修订 `d-gate-governs-git-product` 的正文。

> 修订 1（2026-12-17）：计划评审 `codex-plan-750ffad7b75a-fef6c27-20261217` 拒绝。按其发现：写明四类位置的判断顺序与嵌套工作树的归属；
> 写明"受管理"取自 owner 选定的 (b) 原文；把"没有 Change 时不变"与"解析不了照样拦"的关系说清；把各入口一致的范围限定为位置规则，
> 保留 `--context` 现有的上下文就绪检查；补全影响与测试预期。owner 的选择未变。
>
> 修订 2（2026-12-17）：计划评审 `codex-plan-c23936a0933e-ba33150-20261217` 拒绝。前三条发现是原始要求的字面范围问题，owner 当日逐条裁定，
> 见"owner 的裁定"。第四条是本文写错：`--context` 的上下文检查排在 scratch 与计划文档放行之后，改为"现有检查及其顺序不变"。另外分清
> 会话绑定的 Change 已结束的情形，补全影响清单。
>
> 修订 3（2026-12-17）：计划评审 `codex-plan-991923f6f531-30d13e1-20261217` 拒绝：子目录工作区之外的同仓库文件既要"仓库内规则不变"，又要在
> `--context` 模式下放宽，两者矛盾。owner 当日撤回这项放宽（裁定 4），"仓库内的规则一律不变"从此没有例外。另外写明没有绑定 Change 的
> `--context` 会话属于哪一列，并按此改正影响清单和验收。

## owner 的裁定（2026-12-17）

前三条说明"不放行其他受管理的工作树"和"解析不了的照样拦"的适用范围，第四条撤回一项更早的确认。都优先于更早的说法：

1. **嵌套在当前工作区目录里的 worktree 或仓库**：按仓库内规则，与现在一样。它不经过"仓库外放行"，所以本 Change 没有打开新的通路。
2. **从目标向上找不到 `.harness/` 的其他仓库**（`.harness/` 只在旁支子目录，或检出的是没有它的旧提交）：不算受管理，放行，写进
   limitations。这是 (b) 的原文定义；owner 知道这类文件因此在任何状态下都能改。当前仓库自己的 worktree 不适用这一条，没有 `.harness/` 也拦。
3. **没有 Change 管着当前工作时，解析不了的路径**：照旧放行。此时门对所有文件都不设限。
4. **工作区是 Git 仓库的子目录时，同一工作树里、工作区目录之外的文件**：每个入口都保持现状。owner 曾同意让 `--context` 模式改为按状态表，
   现已撤回，本 Change 不做这项放宽。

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

目标按解析后的真实位置（`..` 与符号链接都已展开）**依次**判断，归入第一个符合的类别，因此只属于一类：

1. **仓库内**：在当前工作区目录里（含嵌套在其中的其他工作树，例如 `.claude/worktrees/`），或在工作区所在的同一个 Git 工作树里。换一种写法（大小写、盘符前缀、别名）指到这里的也算；
   当前工作区的 `.harness/` 内容、`.claude/settings.local.json` 或 `.codex/hooks.json` 经链接落到外面的真实文件也算。
2. **受管理的其他位置**，满足任一条：
   - 从目标向上逐级查找，到某个 Git 工作树的根为止（含根）有 `.harness/` 目录，外层的工作树也算；
   - 在与当前工作区属于同一仓库的 Git 工作树里，**无论它有没有 `.harness/`**（改名前的旧提交没有）；
   - 在当前仓库自己的 Git 目录里（hooks、refs 等，各 worktree 共用），且不在当前工作区目录之内。
3. **解析不了**：路径解析失败，或者无法判断它是否属于前两类（例如某级 `.git` 读不出）。
4. **仓库外**：其余全部。没有 `.harness/` 的无关 Git 仓库属于这一类，这是 (b) 与 (c) 的区别。

嵌套工作树归入第 1 类、"受管理"的含义，都按上面的 owner 裁定：

- **"受管理"用 owner 选定的 (b) 的原文定义**："outside paths are allowed unless walking up from the target finds a Git work tree containing
  `.harness/`"，即从目标向上能找到管它的 `.harness/`，与 keepsail 自己查找工作区的方式相同。owner 另外加严了一点：当前仓库的其他 worktree
  没有 `.harness/` 也算。从目标向上找不到 `.harness/` 的其他仓库，按这个定义不受管理（见 LIMITS）。

仓库内指向外面的符号链接按它的目标归类：Git 只记录链接本身。外面指向仓库内的链接按仓库内处理。

### VERDICT 各类的结论

| 类别 | 有 Change 管着当前工作，或无法确立有没有 | 没有 Change 管着当前工作 |
|---|---|---|
| 仓库内 | 各入口现有的规则，一律不变 | 放行（不变） |
| 受管理的其他位置 | **阻止**，说明原因，并提示到那个工作树里开会话编辑 | 放行（不变） |
| 解析不了 | **阻止** | 放行（不变） |
| 仓库外 | **放行**，说明理由 | 放行（不变） |

- 右列只有一种情形：不带会话的入口（Claude Code 普通模式、positional、不带会话的 `gate check`）确定没有未结束的 Change。其余都属于左列：任何状态的
  未结束 Change；Change 或其状态无法确立；所有 `--context` 会话，包括绑定的 Change 已经结束的，以及没有绑定 Change 的（现在就按无法确立处理）。
- 右列是现状，本 Change 不改（owner 裁定 3）。
- "不放行"的准确含义：**在任何状态下都阻止**，包括 `PLAN_APPROVED`、`IMPLEMENTATION_IN_PROGRESS`、`CODE_REVIEW_REJECTED`。当前
  工作区的 Change 只批准了本工作树里的改动，不能为另一个工作树授权。（owner 已确认）
- 仓库外的放行不取决于 Change 的状态，也不要求知识上下文已取回。它不跳过各集成自己的前置身份检查：子代理、回调身份不符、
  Codex 的会话或 turn 对不上时照旧阻止，这些检查不看目标在哪里。
- 调用里没有路径（旧的 Codex 模式、没有文件参数的工具）不是"解析不了"，各入口的结论照旧。
- 一个 Codex patch 涉及多个路径时逐个判断，有一个阻止就整体阻止；仓库外的路径不参与知识适用范围的计算。
- 放行理由：`gate check` 照常打印；hook 经现有的 notice 通道告诉调用方。理由文字不含绝对路径。

### ONE-RULE 规则只有一份

四类位置的结论写在 `gates/decisions.py`，Claude Code（含 `--context`）、Codex（`--context`）、positional 模式和 `gate check` 都读它，对同一
目标得到同一分类；后三类的结论在各入口完全相同。仓库内的文件，每个入口的结论都与基线相同：
同一张状态表、同样的几项放行，`--context` 模式另有上下文检查；scratch、计划文档、计划 artifact 的放行早于状态表和上下文检查，这个顺序也不变。
判断位置的代码只回答"在哪里"，不决定放行与否。

工作区是 Git 仓库的子目录时，同一工作树里、工作区目录之外的文件属于仓库内，所以同样保持现状（owner 裁定 4）：不带会话的入口按状态表，
Claude Code 与 Codex 的 `--context` 模式一律阻止。两种模式在这类文件上的差别是现有的，本 Change 不消除，写进 limitations。

### PROTECTED 受保护的本地文件

`.harness/gate-disabled`、`.harness/state.yaml`、`.claude/settings.local.json`、`.codex/hooks.json` 在任何状态下都不会因本 Change 的规则而
放行，直接写、用 `..` 绕、经符号链接、它们自身或所在目录是指向外面的链接，都按仓库内规则处理。

### COST 开销

仓库内的编辑不增加 Git 进程；仓库外的判断只做从目标向上逐级的文件系统检查，不启动 Git 进程，不扫描目录内容。

## 对 Claude Code 的影响

放宽只有仓库外的文件：普通模式下，在原本阻止的状态里，以及 Change 或其状态无法确立时，由阻止变为放行；`--context` 模式现在一律阻止这类文件，
以后一律放行，包括绑定的 Change 已结束或没有绑定 Change 的会话。

收紧只发生在普通模式，当前工作区有未结束的 Change，且状态是 `PLAN_APPROVED`、`IMPLEMENTATION_IN_PROGRESS` 或 `CODE_REVIEW_REJECTED` 时；其他状态，以及
`--context` 模式，本来就阻止下表各项。

| 原来放行、以后阻止 | 出路 |
|---|---|
| 用 Edit/Write 改同一仓库的另一个 worktree（在当前工作区目录之外） | 在那个 worktree 里开会话（或切换过去），由那里的 Change 管 |
| 一个会话同时改两个受管理的仓库 | 每个仓库各开会话、各有 Change |
| 改本仓库共用的 Git 目录，例如 `.git/hooks`（当前工作区是 linked worktree 时） | 由人处理 |
| 解析不了的路径 | 修好路径或链接 |

不受影响：普通模式下没有未结束 Change 的工作区；仓库内的所有文件；工作区目录**之内**的嵌套 worktree（例如 `.claude/worktrees/`），它按仓库内规则；Shell 命令，门本来就不管。

### LIMITS 限制

- 不改仓库内的任何放行、状态表和事件格式；不管 Bash 等其他工具。
- `gate_bypassed` 事件记录绝对路径的问题另开 Change。
- 写入 `docs/limitations.md` 的已知边界：
  - 工作区是 Git 仓库的子目录时，工作区目录之外的同仓库文件，`--context` 模式一律阻止，其他入口按状态表；
  - 按 (b) 的定义，从目标向上找不到 `.harness/` 的其他仓库不算受管理，即使它的旁支子目录或别的检出里有 `.harness/`；在那个位置开会话，
    keepsail 同样不会管它。当前仓库的 worktree 不受此限；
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

每条都有测试；跨入口的用同一张用例表，分别经 Claude Code、Claude Code `--context`、Codex `--context`（Edit 与 patch）、positional、`gate check` 运行，
比较后三类位置的结论；仓库内的文件则与各入口自己的基线比较，没有例外。以下除另有说明外都指 VERDICT 表左列的情形。

- 仓库外的普通文件：10 个状态（已结束的两个只有 `--context` 会话会遇到）、状态无法确立、没有绑定 Change 的 Claude Code `--context` 会话，都放行且有理由；在无关且没有 `.harness/` 的 Git 仓库里也放行。
- 阻止（10 个状态和状态无法确立）：工作区目录之外、有 `.harness/` 的兄弟 worktree；**没有 `.harness/` 的旧 worktree**；另一个受管理的仓库；当前工作区是 linked
  worktree 时的主检出；本仓库共用的 Git 目录；这些位置里尚不存在的文件和目录。
- 解析不了的：链接成环、含 NUL、某级 `.git` 读不出，都阻止；没有路径的调用结论与基线相同。
- 没有 Change 管着当前工作（表的右列，只在不带会话的入口出现）：四类位置都放行，与基线相同。
- 子目录工作区之外的同仓库文件：不带会话的入口按状态表；两个 `--context` 入口在上下文已就绪且状态允许编辑时仍然阻止。都与基线相同。
- `--context` 未就绪时：scratch 与计划文档照旧放行，其他仓库内文件照旧阻止，仓库外的文件放行。
- 从目标向上找不到 `.harness/` 的其他仓库：放行（owner 裁定 2）。
- 符号链接：仓库内链接指向外面的普通文件，放行；指向兄弟 worktree，阻止；外面的链接指向仓库内，与直接编辑目标的结论相同；换写法
  指向仓库内，不会被当成仓库外。
- 受保护的四个文件：直接、`..`、经链接、自身或目录链接到外面，结论都与现有的仓库内规则相同：在阻止编辑的状态下都阻止。
- 仓库内：现有的门测试结论不变。嵌套在工作区目录里的工作树结论不变。需要改的既有预期只有
  `test_codex_context_hook.py` 中对 `../outside.md` 的断言（patch、Edit、Write）：由阻止变为放行。
- Codex 的混合 patch：内外各一且都允许时放行；含兄弟 worktree 的整体阻止；移动操作的来源和去向都判断。
- 调用身份不符（子代理、错误的 turn、没有绑定的 Codex 会话）时，仓库外的目标照旧阻止。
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
