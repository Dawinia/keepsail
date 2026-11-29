---
change: 2026-11-29-restore-serial-pytest
stage: plan
---

# 恢复串行 pytest 必需检查与 2700 s 超时

关联：#143；`2026-11-27-git-subprocess-cost` 的 C8 收尾（PR #160 已合并，合并提交 `4dbcc13`）。

## 依据

- `docs/plans/2026-11-24-verify-timeout.md`：`-n 2` 与 3300 s 是临时放宽。退出条件是本机一次完整串行
  pytest 低于 2000 s，届时恢复串行命令与 2700 s，经评审后生效；2026-12-31 是重新评估的兜底日期。
- `docs/plans/2026-11-27-git-subprocess-cost.md` 的 C8、C10：这次恢复是必需检查的变更。负责人
  2026-11-28 决定在该 Change 合并后紧接着的下一个 Change 中执行，由计划声明、owner 执行
  `policy accept`，并接受代码审查。本 Change 就是这个 Change。

## 测量依据

- 2026-11-28 在 `8286596` 上，本机完整串行 pytest 用时 1725 s（2791 passed），低于 2000 s。
  这是作者报告值（见 PR #160 描述的验收测量表），原始运行日志不在仓库中。
- `8286596` 不是本 Change 的基线。从它到基线 `4dbcc13`，`src/` 改了 3 个文件
  （`core/approval.py`、`core/delivery_policy.py`、`core/recovery.py`），测试有新增和修改。
  基线上没有重新做串行测量。1725 s 距 2700 s 上限还有 975 s。

## 承诺

### SERIAL 串行命令

`.harness/verification.yaml` 中 `pytest` 检查的命令恢复为
`[python, -m, scripts.run_project_check, pytest, -q]`，即只去掉 `-n, "2"`。

### TIMEOUT 超时

该检查的 `timeout_seconds` 从 3300 改回 2700。它低于一次性调度器上限
`ONESHOT_DISPATCHER_TIMEOUT_S = 3600`，检查级超时仍是先生效的那个。

### COMMENT 注释

该检查旁的注释改为说明现状：串行运行、实测值与出处、2700 s。原注释中的放宽理由、退出条件和
2026-12-31 兜底随放宽一起结束，不再保留。

### ONLY 只改这一项

除上述 `pytest` 检查的三处外，不改任何其他检查、`must_pass`、默认值、层开关或 `execution` 设置；
不改认可策略、产品代码、测试、`pyproject.toml` 和 `uv.lock`。`pytest-xdist` 保留在 `dev` 依赖中，
它仍可手动使用。

### RISK-BOUNDARY 风险边界声明

本 Change 修改必需检查契约：`pytest` 检查的 `command`（去掉 `-n 2`，从两个 xdist worker 改为单进程）
和 `timeout_seconds`（3300 → 2700，更严）。认可策略不变。owner 看过逐项变化后执行
`keepsail policy accept 2026-11-29-restore-serial-pytest`；作者不代为执行。

## 本 Change 按旧义务交付

- 生效的必需检查取自可信基线，所以本 Change 的 `keepsail verify` 和 `done` 运行的仍是基线上的
  `-n 2`、3300 s。新的串行命令不会在本 Change 的 verify 中执行，从下一个 Change 起生效。
- 本仓库认可策略是 v1，代码审查必需。计划审查与代码审查都由认可的 `dsh-subagent-review` 完成并导入。
- 合并闸门从基线安装的验证器已包含 `policy-acceptance/v1`（C10 的读端先行顺序已满足）。

## 风险

- 串行运行比 `-n 2` 慢（PR #160 的测量：1725 s 对 1049 s），之后每次 verify 耗时更长。这是
  `2026-11-24` 计划约定的恢复目标。
- 串行测量是单独运行的结果；`keepsail verify` 会让 pytest 与其他检查并发（`max_parallelism: 4`），
  实际耗时可能更长。如果之后的 verify 超过 2700 s，不自动回退，须另开 Change 经评审和 owner 授权。

## 文件范围（估计）

- `.harness/verification.yaml`
- `docs/plans/2026-11-29-restore-serial-pytest.md`

## 验证

- `git diff` 对 `.harness/verification.yaml` 只显示 `pytest` 检查的命令、注释和超时。
- 配置能以严格模式解析；从可信基线到候选的逐项变化只有 `pytest` 检查的 `command` 与
  `timeout_seconds` 两项，认可策略没有差异。
- `keepsail decision check`、`keepsail doc check` 通过。
- `keepsail verify`（旧必需检查）通过；认可的代码审查批准冻结的代码对象。
- `policy accept` 之后 `done` 通过，`attest verify --base origin/main --head HEAD` 通过。
- 本计划不授权合并；开 PR 前先征得负责人同意。
