---
change: 2026-12-23-status-stdin-encoding
stage: plan
---

# 修正三处缺陷：确认误报 STALE、NUL 当成终端、非 UTF-8 环境的编码

基线 main 093073b。

## 目的

这三处缺陷是在 2026-12-23-trim-ci 中发现的，owner 要求直接修复，放在同一个 Change 里：

1. owner 的有效确认不再被 `status` 和 `report` 报成过期。
2. Windows 上标准输入是 NUL 时，keepsail 不再等人回答。
3. 弄清产品代码在本地编码不是 UTF-8 的机器上有没有同类问题，并修好找到的；CI 不再掩盖这类缺陷。

2026-12-24 实施并经过三次代码评审后，owner 同意收窄第 3 项的承诺：修好已有代码，用一项测试防止疏忽，不承诺覆盖每一种写法和设置组合。

## 依据

- **STALE**：`engineering/delivery_policy.py` 的 `risk_boundary_details` 总按"没有接受候选 workflow"算期望值，再与记录比较。
  `done` 和 `attest` 用 `core/risk_boundary.py` 的 `require_matching_acceptance`，按记录自身的标志重算。同一个问题有两处判断，
  所以带 `--accept-candidate-workflows` 的有效确认显示为 STALE。只影响显示。
- **NUL**：Windows 上 `open(os.devnull).isatty()` 实测为 True，而 `GetConsoleMode` 对它失败。直接用 `isatty` 判断的有
  `cli/init_ui.py`、`cli/init.py`、`cli/knowledge.py`、`cli/state.py`；`cli/policy.py` 经 `init_ui.py` 间接使用。
- **编码，已复现**：`knowledge show` 把含 ✓ 的记录输出到 GBK 或 cp1252 管道时抛 UnicodeEncodeError，退出码 1；
  Claude Code 的 SessionStart 上下文里，GBK 输出的"—"成为乱码；Windows 上 `subprocess` 以 `text=True` 读到解不开的字节时，
  错误发生在读取线程里，`stdout` 变成 None，调用方的 `except UnicodeDecodeError` 接不到。
- **编码，读代码得出**：`edit_pr_body` 按本地编码写临时正文，`gh` 按 UTF-8 读；`plan ready` 等命令的成功消息含 →，
  cp1252 编不出来，而事件此时已经写入，命令却以失败退出。
- 去掉 `PYTHONUTF8` 后在 GBK 机器上跑完整套件：61 个失败，逐条看到的都是测试自身没有写明编码。

## 承诺

### ACCEPTANCE 确认是否有效只有一处判断

`status`、`report` 与 `done`、`attest` 对"记录的确认是否与本次变化一致"用同一个判断，结论不会不同。
真正不一致的确认仍显示 STALE。`done`、`attest` 的判定不变。

### TERMINAL 只有真终端才算终端

`init`、`policy enable`、`knowledge recognize`、`state switch` 判断能不能问人时，都用同一个判断；Windows 上的 NUL 等字符设备不算终端。标准输入不是终端时，
`init` 按非交互方式运行；需要人确认的命令（`knowledge recognize`、`state switch`）拒绝执行，不写入。真终端上的行为不变。

### OUTPUT 管道输出为 UTF-8

`keepsail` 与 `keepsail-hook` 的标准输出或标准错误不是终端时，写出 UTF-8，所有平台相同（owner 2026-12-24 决定）。用户显式设置的
`PYTHONIOENCODING` 优先；其中只写错误处理方式（如 `:strict`）时，编码仍按这里的规则，标准输出用该处理方式。终端显示仍用终端自己的编码。没有显式设置时，字符编不出来不会使命令失败，改为转义显示。
文档说明这一点，以及 PowerShell 管道的影响。

### EXPLICIT 修好找到的编码问题，并防止疏忽

`src`、`tests`、`scripts` 里，编码测试和 Python 自带的编码警告报告出来的文本读写与子进程输出解读，都写明编码。
`git`、`gh`、`claude --version` 和两个 adapter 读取的输出含非 UTF-8 字节时，验收第 4 条列出的调用走已有的失败或降级路径，不抛出未处理的异常。
编码测试进入必需检查，拦住没有写明编码的常见直接写法。它只看代码写法；编码警告只覆盖测试走到的代码。两者都不保证没有遗漏。

### CI 在非 UTF-8 环境中运行

`pytest-windows` 去掉 `PYTHONUTF8`，在 runner 自己的编码下跑同一套测试。任务名、必需检查、测试范围不变。
同时删除 test.yml 里只对 2026-12-23-trim-ci 分支生效、合并后已失效的版本条件。

### RISK-BOUNDARY 风险边界声明

本 Change 修改必需检查所在的 `.github/workflows/test.yml`：只有 CI 一节的两处。`.harness/verification.yaml` 与认可的评审流程不变。
owner 看过变化后执行 `keepsail policy accept 2026-12-23-status-stdin-encoding --accept-candidate-workflows`；作者不代为执行。

## 限制

- PowerShell 5.1 与 7 都按 `[Console]::OutputEncoding` 解读原生命令的管道输出；它不是 UTF-8 时（例如本机默认的 GBK），
  把 keepsail 的输出接进 PowerShell 管道，非 ASCII 字符会乱码，除非先把它设为 UTF-8。这是 owner 接受的代价。
- 用户用 `PYTHONIOENCODING` 指定了编不出某些字符的编码时，按用户的设置执行，仍可能失败。
- 没有接受候选 workflow 的确认，若其余内容一致，仍显示为 matches，与 `done` 的判断相同；合并检查照旧拒绝它的 CI 结论。本 Change 不改。
- 编码测试拦不住的写法包括：经别名或 `functools.partial` 的调用、用 `**options` 传入的参数、明写 `encoding="locale"`。
- 用户把 `PYTHONIOENCODING` 设成 UTF-8 以外的编码时，两个 adapter 的 `inject_context` 会得到乱码：它启动的 keepsail 按该设置输出，
  而它按 UTF-8 解读。`src` 里目前没有地方调用 `inject_context`，本 Change 不处理。
- `adapter uninstall` 和 `sync` 的是非提问不判断终端，照旧接受管道里的回答；输入为空时中止，不写入。
- Git 中有非 UTF-8 文件名时，`knowledge check` 和 `doc refs` 照旧拒绝，现在指出是哪个文件，不再抛出 traceback。
- 用户的检查命令和其他子进程自己输出什么编码，不由 keepsail 决定。
- GitHub 的 Windows runner 是 cp1252；GBK 只在本机验证，不进 CI。

## 文件范围（估计）

- `src/keepsail/engineering/delivery_policy.py`、`src/keepsail/core/risk_boundary.py`
- `src/keepsail/cli/`：`lazy_group.py`、`init_ui.py`、`init.py`、`knowledge.py`、`state.py`、`on_merge.py`、`doc.py`
- `src/keepsail/core/`：终端与输出流的公用模块 `streams.py`、读取程序输出的 `program_output.py`、`anchor_scanner.py`、`git_paths.py`
- `src/keepsail/core/identity.py`、`src/keepsail/core/scope_match.py`、`src/keepsail/engineering/gh.py`
- `src/keepsail/adapters/agent/claude_code.py`、`src/keepsail/adapters/agent/codex.py`
- `src/keepsail/daemon/`：`hook_entry.py`、`codex_context_hook.py`、`server.py`
- `.github/workflows/test.yml`、`docs/getting-started.md`
- 上述行为的测试、编码守卫测试，以及没有写明编码的现有测试

现有测试只补编码，不放宽断言，不新增跳过。`isatty` 的测试替身可随公用判断调整注入方式，断言不变。

## 顺序

实施已完成，PR 已开，修订前的版本在 CI 上通过。此后：修订的计划获批 → owner 执行 `policy accept` → `done`、代码评审，都在本地完成 →
评审通过后 push，跑一次 CI → 导入 CI 结论，写入交付记录并 push。评审前不 push。合并由 owner 执行。

## 验收

每个产品缺陷先有失败的测试，再修复。

1. 改了 workflow 的 Change，带与不带 `--accept-candidate-workflows` 的有效确认各验一遍：`status`（读日志与读 summary 两条路径）和
   `report` 都显示一致，`done` 与 `attest` 对"确认是否一致"的判断也都通过；不带时，合并检查仍因没有接受候选 workflow 而拒绝其 CI 结论，
   带时不因此拒绝。此后再改 workflow，两种确认在 `status` 和 `report` 都显示 STALE，`done` 拒绝。
   此时 Change 未完成，`attest write` 也拒绝；对确认本身的判断由合并检查证明：已有的交付记录带着过期确认时，它以"与重算的变化不一致"拒绝。本 Change 自己的确认用修好的版本显示为 matches。
2. Windows 上标准输入为 NUL、没有设置 `CI` 时，`init`（含 GitHub 文件已存在的情况）不提问并完成，标准输入是一直开着的管道或管道里有内容时也一样；`knowledge recognize` 与 `state switch`
   拒绝且不写入，标准输出为 NUL 时同样拒绝。真终端仍被认作终端：Windows 上用真实控制台、POSIX 上用伪终端各验一次，`init` 在其中仍选择可提问的方式。
   `test_pre_tool_use_blocks_then_allows` 在同样条件下通过。`src` 里除公用判断外没有直接调用 `isatty` 的地方。
3. 以下在 Windows 与 Ubuntu 的 CI 上都验证。在本地编码为 GBK 和 cp1252 的子进程里，标准输出与标准错误分别验证：含 ✓、→、中文的内容经管道得到正确的 UTF-8，退出码不受影响；
   `PYTHONIOENCODING` 指定编码时两者都按它输出，只写错误处理方式时按 OUTPUT 一节；流是终端时编码不变，编不出的字符转义显示而命令不失败；hook 的阻止消息经管道也是 UTF-8。
   文档已写明管道输出的编码与 PowerShell 的影响。
4. `edit_pr_body` 交给 `gh` 的文件字节是 UTF-8。输出含非 UTF-8 字节时：`on-merge` 读合并提交标题、读取 `git` 用户邮箱得到"没有"；
   读取某个提交中的文件、`gh` 的查看 PR、版本检查和仓库设置报各自已有的错误；`gh` 建 PR 与 `claude --version` 照常返回，解不开的字节显示为替换字符。
   在本地编码为 GBK 和 cp1252、没有设置 `PYTHONIOENCODING` 时，Claude Code 与 Codex 两个 adapter 的 `inject_context` 经真实的 `keepsail change resume`
   往返，含中文、✓、— 的上下文原样到达；子进程输出解不开时不抛异常，仍按"尽力而为"返回。
5. 编码测试对它自带的违例样例逐个报告，对合规样例不报告；在 `src` 放入一个违例会失败，移除后通过；当前代码没有违例。
   以 `PYTHONWARNDEFAULTENCODING=1` 在本机跑完整套件，除标准库自身外没有编码警告。
6. 本机（GBK，不设 `PYTHONUTF8`）完整套件通过；PR 上的 `pytest-windows` 日志证明没有启用 UTF-8 模式且通过；
   与 Ubuntu 收集的测试只差原有平台规则排除的那些。
7. test.yml 的差别只有 CI 一节的两处；push 与 PR 事件的 Ubuntu 版本仍是 3.10 与 3.13。
8. ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
9. 计划与代码按当前认可流程评审。本计划不授权推送与合并。
