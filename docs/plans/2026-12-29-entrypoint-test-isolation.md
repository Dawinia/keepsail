---
change: 2026-12-29-entrypoint-test-isolation
stage: plan
---

# 让检查根命令 `--help` 的测试不再影响同一进程里的其他测试

## 目的

`tests/unit/cli/test_entrypoint.py` 的 `test_root_help_lists_commands_without_importing_command_modules` 在当前进程里把命令模块从 `sys.modules`
删掉，之后不恢复。同一个 pytest 进程里排在后面的测试如果已经导入过某个命令模块，它的 monkeypatch 就打在旧模块上，而命令用的是重新导入的新模块。
`pytest-windows` 因此时好时坏。这是测试的问题，没有发现产品缺陷。

## 依据

任务由 owner 给出。以下在基线 5f8e615 上实测（Windows，Python 3.11，`pytest -n 0`）：

- 单独跑 `test_on_merge_finds_merged.py::test_a_change_worked_on_after_the_check_is_not_archived`：2 passed；先跑 `test_entrypoint.py` 再跑它：
  2 failed；反过来：全部通过。
- 用一个临时的 pytest 插件跑完整测试，在每个测试前后比较 `sys.modules` 里已加载的 `keepsail`、`tests`、`scripts` 模块：只有上面这一个测试让模块消失，
  没有测试把模块换成另一个对象。
- `tests/` 里其他接触 `sys.modules` 的地方不影响别的测试，所以不改：
  - `tests/integration/cli/test_init_windows_entrypoint.py` 和 `tests/unit/core/test_policy_acceptance.py` 的修改，以及
    `tests/unit/core/test_ulid.py` 的读取，都写在交给子进程运行的代码里；
  - `tests/unit/core/test_ledger_expansion.py` 只遍历 `sys.modules`，用 monkeypatch 替换模块里的函数，测试结束后恢复；
  - `tests/integration/cli/test_terminal_and_encoding.py` 用 `monkeypatch.setitem` 临时换入一个新模块，测试结束后恢复；
  - `tests/unit/cli/test_lazy_group.py`、`tests/unit/scripts/test_gen_cli_reference.py` 只加载自己生成的、名字不重复的临时包；
    `tests/unit/core/test_git_facts.py` 只读取。

## 承诺

### ISOLATE 不影响其他测试

`test_entrypoint.py` 不再改变同一进程里其他测试看到的命令模块。这项检查改在子进程里进行，与同一文件里检查 `init` 和 `adapter` 的两个测试一样。

### GUARANTEE 原来的保证不变

测试仍然保证：显示根命令的 `--help` 成功，不导入任何命令模块，列出的命令齐全且顺序不变。

### ONLY 只改这一个测试

除 `tests/unit/cli/test_entrypoint.py` 和本计划外不改别的文件；交付时另加本 Change 的交付记录。

## 限制

- 不改产品代码。如果发现是产品缺陷，停下来报告 owner。
- 不改 `test_on_merge_finds_merged.py`，不放宽断言，不加 skip、自动重试或固定的测试顺序，不改 CI 配置。
- 不加防止以后再出现同类测试的检查。
- 不处理命令随过去的 Change 变慢的问题。
- 更简单的办法是用 monkeypatch 删除模块、测试后恢复。没有采用：检查失败时，新导入的模块仍会留在进程里；它也看不到
  加载 `keepsail.cli` 本身时导入的命令模块。

## 门禁与风险边界

不改变门禁判断、认可策略、必需检查和 CI workflow，所以没有 `RISK-BOUNDARY` 承诺。

## 文件范围（估计）

- `tests/unit/cli/test_entrypoint.py`
- `docs/plans/2026-12-29-entrypoint-test-isolation.md`

## 验收

1. **ISOLATE**：`pytest -n 0` 先跑 `test_entrypoint.py` 再跑上面两个用例，以及反过来的顺序，都全部通过；用同样的临时插件再跑一次完整测试，
   没有测试让已加载的模块消失或被替换。
2. **GUARANTEE**：临时让 `--help` 导入一个命令模块，测试失败并指出这个模块；撤掉后通过。临时改动不提交。
3. **ONLY**：与基线相比，改动的文件只有上面列出的那些（交付时加交付记录）。
4. 完整测试、ruff、`keepsail knowledge check` 和 `keepsail doc check` 在本地通过。
5. PR 上的 `pytest-windows` 第一次运行就通过，合并门禁通过。`pytest-windows` 失败时先查明原因，不直接重跑。
6. 计划与代码按当前认可流程评审。push 和开 PR 之前先问 owner，合并由 owner 做。
