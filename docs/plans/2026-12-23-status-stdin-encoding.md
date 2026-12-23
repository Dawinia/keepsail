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
3. 本地编码不是 UTF-8 的机器上，keepsail 的读、写、输出都正确；CI 不再掩盖这类缺陷。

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

凡是决定"能不能问人"的地方，都用同一个判断；Windows 上的 NUL 等字符设备不算终端。标准输入不是终端时，
`init` 按非交互方式运行；需要人确认的命令（`knowledge recognize`、`state switch`）拒绝执行，不写入。真终端上的行为不变。

### OUTPUT 管道输出为 UTF-8

keepsail 的标准输出或标准错误不是终端时，写出 UTF-8，所有平台相同（owner 2026-12-24 决定）。用户显式设置的
`PYTHONIOENCODING` 优先。终端显示仍用终端自己的编码。没有显式设置时，字符编不出来不会使命令失败，改为转义显示。
文档说明这一点，以及 PowerShell 管道的影响。

### EXPLICIT 读写不依赖本地编码

`src`、`tests`、`scripts` 读写文本文件、解读子进程输出时，结果不随本地编码变化。外部程序的输出含非 UTF-8 字节时，
走该调用已有的失败或降级路径，不抛出未处理的异常，Windows 与其他平台相同。新增依赖本地编码的写法会使必需检查失败。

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
- 用户的检查命令和其他子进程自己输出什么编码，不由 keepsail 决定。
- GitHub 的 Windows runner 是 cp1252；GBK 只在本机验证，不进 CI。

## 文件范围（估计）

- `src/keepsail/engineering/delivery_policy.py`、`src/keepsail/core/risk_boundary.py`
- `src/keepsail/cli/`：`__init__.py`、`init_ui.py`、`init.py`、`knowledge.py`、`state.py`、`on_merge.py`，以及一个终端与输出流的公用模块
- `src/keepsail/core/identity.py`、`src/keepsail/core/scope_match.py`、`src/keepsail/engineering/gh.py`
- `src/keepsail/adapters/agent/claude_code.py`、`src/keepsail/adapters/agent/codex.py`
- `src/keepsail/daemon/hook_entry.py`、`src/keepsail/daemon/codex_context_hook.py`
- `pyproject.toml`、`.github/workflows/test.yml`、`docs/getting-started.md`
- 上述行为的测试、编码守卫测试，以及没有写明编码的现有测试

现有测试只补编码，不放宽断言，不新增跳过。`isatty` 的测试替身可随公用判断调整注入方式，断言不变。

## 顺序

计划获批 → 实施并提交 → owner 同意后 push，开 PR → CI 通过 → owner 执行 `policy accept` → 代码评审、`done`、交付记录。合并由 owner 执行。

## 验收

每个产品缺陷先有失败的测试，再修复。

1. 改了 workflow 的 Change，带与不带 `--accept-candidate-workflows` 的有效确认各验一遍：`status`（读日志与读 summary 两条路径）和
   `report` 都显示一致，`done` 与 `attest` 对"确认是否一致"的判断也都通过；不带时，合并检查仍因没有接受候选 workflow 而拒绝其 CI 结论，
   带时不因此拒绝。此后再改 workflow，两种确认在 `status` 和 `report` 都显示 STALE，`done` 与 `attest` 都拒绝。本 Change 自己的确认用修好的版本显示为 matches。
2. Windows 上标准输入为 NUL、没有设置 `CI` 时，`init`（含 GitHub 文件已存在的情况）不提问并完成；`knowledge recognize` 与 `state switch`
   拒绝且不写入，标准输出为 NUL 时同样拒绝。真终端仍被认作终端：Windows 上用真实控制台、POSIX 上用伪终端各验一次，`init` 在其中仍选择可提问的方式。
   `test_pre_tool_use_blocks_then_allows` 在同样条件下通过。`src` 里除公用判断外没有直接调用 `isatty` 的地方。
3. 以下在 Windows 与 Ubuntu 的 CI 上都验证。在本地编码为 GBK 和 cp1252 的子进程里，标准输出与标准错误分别验证：含 ✓、→、中文的内容经管道得到正确的 UTF-8，退出码不受影响；
   设置 `PYTHONIOENCODING` 时两者都按它输出；流是终端时编码不变，编不出的字符转义显示而命令不失败；hook 的阻止消息经管道也是 UTF-8。
   文档已写明管道输出的编码与 PowerShell 的影响。
4. `edit_pr_body` 交给 `gh` 的文件字节是 UTF-8；`git`、`gh` 输出含非 UTF-8 字节时，各调用走已有的失败或降级路径。
   在本地编码为 GBK 和 cp1252 时，Claude Code 与 Codex 两个 adapter 的 `inject_context` 经真实的 `keepsail change resume`
   往返，含中文、✓、— 的上下文原样到达；子进程输出解不开时不抛异常，仍按"尽力而为"返回。
5. 守卫覆盖文件读写与子进程文本模式：放入一个违例会失败，移除后通过；当前代码没有违例。
6. 本机（GBK，不设 `PYTHONUTF8`）完整套件通过；PR 上的 `pytest-windows` 日志证明没有启用 UTF-8 模式且通过，收集数与 Ubuntu 相同。
7. test.yml 的差别只有 CI 一节的两处；push 与 PR 事件的 Ubuntu 版本仍是 3.10 与 3.13。
8. ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
9. 计划与代码按当前认可流程评审。本计划不授权推送与合并。
