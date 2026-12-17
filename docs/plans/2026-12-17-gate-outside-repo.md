---
change: 2026-12-17-gate-outside-repo
stage: plan
---

# 编辑门不再阻止仓库外的文件（#145）

关联 #145，基线 main 31b2d3e。owner 于 2026-12-17 选定 issue 中的 (b)。前四版计划被评审拒绝后，按 owner 的意见整篇重写：
只保留需求本身和 owner 的裁定，去掉作者自行添加的规则。

## 门的目的（owner 于 2026-12-17 确认）

产品实施必须先有获批的计划（`docs/product-architecture.md` 的 F1 与已确认选择）。门守护的就是这一点：agent 准备改产品，而当前的批准不覆盖
这次改动时，当场拦下。它拦的是正常的编辑操作，不是安全边界：Bash 不归它管，合并关口和 CI 才是底线，也不防事先布置的链接
（`p-owner-env-not-adversary`）。由此得出：仓库外的文件不是产品，放行；别的受管理工作树里是产品，但当前批准不覆盖，拦；分不清是不是产品，拦。
何时适用、有哪些先行情形，以 RULES 为准。

## 问题

`d-gate-governs-git-product` 说门只管会作为产品进入 Git 的文件，但现在门也拦仓库外的文件。根因：`core/paths.py` 的
`canonical_relpath` 对"在外面"和"解析不了"都返回 `None`，调用方分不出两者。已在基线上用临时仓库复现：

- Claude Code 普通模式与 `gate check` 把 `None` 交给状态表：`INTENT_DECLARED`、`AWAITING_CODE_REVIEW`、`READY_TO_MERGE` 时阻止仓库外的文件；
  `IMPLEMENTATION_IN_PROGRESS` 时全部放行，连兄弟 worktree、其他受管理的仓库和含 NUL 的路径也放行。
- Codex `--context` 在 `IMPLEMENTATION_IN_PROGRESS` 时也阻止仓库外的文件。

## 承诺

### RULES 四条规则

位置只看真实位置，工作树目录里的一切（含 `.git/`）都算在那个工作树里，没有按文件名另设的例外。
按编辑目标的真实位置（`..` 与符号链接都已展开）依次判断，用第一条符合的：

1. **仓库内：保持各入口现在的结论。** 包括：
   - 当前工作区目录里的一切，含嵌套在其中的 worktree 或仓库；
   - 工作区是 Git 仓库的子目录时，同一工作树里、工作区目录之外的文件。
2. **工作区目录之外、受 keepsail 管理的其他位置：阻止**，并说明原因。包括：
   - 从目标向上逐级查找，某一级有 `.harness/` 目录，且那一级在 Git 工作树里；
   - 当前仓库的其他 worktree，没有 `.harness/` 的也算。
3. **解析不了，或无法判断是否符合前两条：阻止。**
4. **其余都是仓库外：放行**，并告诉调用方理由，理由里不含绝对路径。

第 2、3、4 条不看 Change 处于什么状态，状态无法确立时也适用。本文说"带会话的入口"，指 Claude Code 与 Codex 的
`--context` 模式，以及给出会话的 `gate check`；其余是"不带会话的入口"。下列情形先于这四条，各入口的行为都保持现状：

- 没有 `.harness/`，`gate-disabled` 已启用，或入口不识别的工具或输入；
- 不带会话的入口确定没有未结束的 Change（现在全部放行）；
- 调用读不出、没有给出路径、patch 格式不合法，或者没有通过集成自己的身份检查（回调、子代理、Codex 的会话与 turn）。

一个 Codex patch 涉及多个路径时逐个判断，有一个阻止就整体阻止。

### ONE-PLACE 规则只写一份

上面第 2、3、4 条的结论只写在 `gates/decisions.py`。Claude Code（普通与 `--context`）、Codex `--context`、positional 和 `gate check` 都用它，
不各自另写这三条的结论；判断"在哪里"的代码只回答位置。

### RECORD 知识记录

`d-gate-governs-git-product` 的正文要求每项放行都是写死的路径白名单，而"仓库外放行"是按位置划出的管辖边界，逐字对照不成立，所以不直接
reconcile，而是修订正文：先写明门的管辖边界，即上面的四条规则，以及上文门的目的；对仓库内放行的原有要求保留（写死的
白名单、按真实位置比较、不得由 gitignore 推出）；四个受保护文件 `.harness/gate-disabled`、`.harness/state.yaml`、`.claude/settings.local.json`、
`.codex/hooks.json` 不在任何白名单里，写明这一条同样按真实位置判断，不防事先把它们做成链接。最后这点缩小了原文的字面范围，owner 已同意；顺带改正已有 signal 指出的 `.harness/state.yaml` 过时说明。修订后的正文由 owner 看过后执行
`knowledge recognize`，作者不代为执行。

## owner 的裁定（2026-12-17）

- "不放行"指任何状态下都阻止。
- 嵌套在工作区目录里的 worktree 或仓库按仓库内处理，和现在一样。
- 从目标向上找不到 `.harness/` 的其他仓库不算受管理，放行。
- 没有未结束的 Change 时，解析不了的路径照旧放行。
- 子目录工作区之外的同仓库文件保持各入口的现状（先前同意的放宽已撤回）。
- 受保护的文件事先被做成链接时不作专门处理，按真实位置判断，可能因此放行。

## 对 Claude Code 的影响

- 放宽：仓库外的文件不再被阻止（RULES 中先于四条规则的情形除外，例如身份检查没通过）。
- 收紧：普通模式有未结束的 Change，且状态是 `PLAN_APPROVED`、`IMPLEMENTATION_IN_PROGRESS`、`CODE_REVIEW_REJECTED` 时，
  原来能改第 2、3 条所指的位置，以后不能。
  例如在一个会话里改工作区目录之外的另一个 worktree 或另一个受管理的仓库，以后要到那边开会话；从 linked worktree
  改主检出 `.git/` 里的文件，以后由人来做。工作区目录之内的不受影响。
  普通模式的其他状态，以及 `--context` 模式，本来就阻止这些位置。

## 写入 docs/limitations.md 的边界

- 当前仓库以外的另一个仓库，从目标向上找不到 `.harness/`（只在旁支子目录里有，或检出的是没有它的旧提交）时，按仓库外放行。
- 受保护的文件、`.harness/` 或其他目录若是链接，按解析后的真实位置判断：指向仓库外或指向已放行的位置（如当前 Change 的 scratch 目录）时会放行。
- 裸仓库这类布局里，共用的 Git 目录不在任何工作树目录里；从它向上找不到 `.harness/` 时按仓库外放行。
- 工作区是子目录时，同一工作树里、工作区目录之外的文件：带会话的入口一律阻止，其他入口按状态表。这是现有差别。
- 用户级的 agent 配置通常在仓库外，会放行；本地环境属于 owner，不加防护（`p-owner-env-not-adversary`）。
- 硬链接照旧不识别。

不在本 Change 内：`gate_bypassed` 事件记录绝对路径的问题；Bash 等门不管的工具。

## 验收

除"照旧的情形"一行外，用例都以 RULES 中先于四条规则的情形不出现为前提：门已启用，身份检查已通过，并且有 Change 管着当前工作，或它的状态无法
确立。各入口只在这个前提下互相比较；仓库内的结论只与该入口自己的基线比较。

| 要求 | 测试 |
|---|---|
| 仓库外放行 | 10 个状态和状态无法确立时，仓库外的普通文件、没有 `.harness/` 的无关 Git 仓库里的文件都放行，并有理由。已结束的两个状态只在带会话的入口测 |
| 受管理的位置阻止 | 同样的状态下，下列位置都阻止，它们都在工作区目录之外：兄弟 worktree（有和没有 `.harness/`）、另一个受管理的仓库、从 linked worktree 看主检出的 `.git/`。目标尚不存在时也一样 |
| 解析不了的阻止 | 链接成环、含 NUL、在工作区目录之外且无法判断归属（`.git` 读不出）的都阻止 |
| 仓库内不变 | 现有门测试的仓库内结论不变；嵌套 worktree、工作区目录之内的 `.git/`、子目录工作区之外的同仓库文件与基线相同；同一文件换写法不会变成仓库外 |
| 符号链接 | 仓库内的普通链接指向仓库外的普通文件，放行；指向工作区目录之外的兄弟 worktree，阻止；外面的链接指向仓库内，与直接编辑相同 |
| 受保护的文件 | 四个文件是工作区里的普通文件或尚不存在时，直接写、用 `..`、经指向它们的链接写，结论都与基线相同：状态表阻止编辑的状态下都阻止，没有白名单或第 4 条放行它们 |
| 照旧的情形 | 没有 `.harness/`、`gate-disabled` 已启用、不带会话且没有未结束的 Change、没有路径、身份检查不通过时，各入口与自己的基线相同 |
| 规则一份 | 第 2、3、4 条用同一张用例表经每个入口运行（Codex 含 Edit 与 patch），得到表中的结论；混合 patch 有一个阻止就整体阻止，移动的来源和去向都判断 |

既有测试中只有 `test_codex_context_hook.py` 对 `../outside.md` 的断言（patch、Edit、Write）要由阻止改为放行。需要符号链接而平台不支持的用例在该平台跳过，
由 CI 的 Linux 与 macOS 执行。`knowledge check`、`doc check`、`keepsail verify` 与 CI 通过。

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
