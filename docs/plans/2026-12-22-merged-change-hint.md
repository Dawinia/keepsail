---
change: 2026-12-22-merged-change-hint
stage: plan
---

# 已合并的 Change 不再无声地停在 READY_TO_MERGE

Issue #146。基线 main a1f77a5。issue 写于 11 月，其中 attestation 路径、target_ref、on-merge 的实现已过时，以基线为准。

## 目的

PR 合并并 fetch 之后，keepsail 在用户会看到的地方说明这个 Change 已经合并、在哪个提交合并，并给出归档命令。
同时，随包提供的 CI workflow 只保留在用户项目中能起作用的部分。

## 问题与复现

在临时仓库用真实 Git 和安装后的命令行走完整个 Change，分支名与 slug 不同，分别用 merge commit 和 squash 合并，再 fetch：

- `status`、`change resume`（会话启动提示）和编辑门禁都仍显示 READY_TO_MERGE，没有一处说明已合并或提到 `on-merge`；门禁还在建议“Open/merge the PR”。
- 手动运行 `keepsail on-merge` 后，状态变为 ARCHIVED。

文档说 CI 的 `on-merge` job 会归档 Change。这做不到：Change 日志只在本机，不进 Git。
在 PR 分支的全新检出里逐个运行随包 workflow 的步骤，结果是：

| 部分 | 结果 |
|---|---|
| `on-merge` | 失败：没有 Change 日志。即使成功，事件也随 CI 机器丢弃 |
| `candidate-acceptance` | 运行 keepsail 自己的测试文件，用户项目里没有 |
| `verification` | 启用评审策略时失败：要从本地日志读取计划批准 |
| `pr-validate` | 失败：要从本地日志读取 READY_TO_MERGE |
| `attest-verify` | 把用户的项目当作 keepsail 安装，没有 `pyproject.toml` 时直接失败 |
| `pr-decorate`、`decision-check`、`doc-check` | 命令正常 |

各 job 安装的 `keepsail==0.1.0` 目前不在 PyPI 上。
`keepsail attest verify` 直接在普通全新检出里运行则结果正确：完整交付通过，记录之后又改过产品内容的被拦下。

## owner 的决定（2026-12-22）

- 检测到已合并就提示，由人运行命令归档；读取类命令不写任何事件。
- 只用本地 Git 数据判断，不联网，不靠分支名；覆盖 merge commit 和 squash。
- 随包 workflow 的问题全部在本 Change 收口，不另开 issue；删除 `on-merge`。
- 删除 `verification`：`attest-verify` 已核对每项必需检查对合并内容都有通过的结论；想让 CI 独立执行检查的项目，把检查声明为 ci 来源。
- CI 中的 keepsail 用固定版本，在一处设置，所有 job 共用。

## 承诺

### DETECT 判断是否已合并

READY_TO_MERGE 的 Change，如果目标分支上有它的交付记录（attestation/v4），且记录的正是本地这次完成的交付，就算已合并。
合并提交是目标分支自身历史（first-parent）上把这份记录带进来的那个提交：merge commit 方式是合并提交，squash 方式是 squash 提交。

- 目标分支沿用 keepsail 现有的可信基线解析（远端默认分支等），不新增配置。
- 只读本地 Git 对象，不联网，不看 Change 的分支名或提交信息。
- 目标分支上的记录与本地这次交付不同（例如重新打开后又完成了一次），不报告已合并。
- 无法判断时（例如浅克隆缺少所需历史），不报告已合并，也不猜提交；`status` 说明原因。

### TELL 在哪里提示

检测到已合并时，以下每一处都写明合并提交的完整 SHA 和归档命令：

- `status` 的各种形式，包括 `--json`；
- 会话启动提示：`change resume`，以及 Claude Code 和 Codex 的 `--context` 模式；
- 编辑门禁因 READY_TO_MERGE 拦截时的信息，覆盖每一种调用方式。这时不再建议“Open/merge the PR”。

不带参数的 `status` 和 `change resume` 还会列出其他已合并但未归档的 Change，否则换到下一个 Change 后它们又会无声地停住。
例外：用 `KEEPSAIL_CHANGE_ID` 或会话绑定指定了 Change 时，只看指定的那个，与现有规则一致。

### COMMAND 命令可以直接运行

提示中的命令是完整的：指明当前安装的 keepsail 程序、工作区、提交和 Change，不含占位符，也不依赖当前目录或 PATH。
在 POSIX shell（含 Windows 的 Git Bash）中原样粘贴即可运行，运行后该 Change 变为 ARCHIVED。
程序和工作区的路径不含空格等需要引号的字符时，在 PowerShell 中同样可以直接运行。

### READONLY 只提示，不改变结论

- 上述读取命令和门禁不因检测而写入任何事件；归档只由 `on-merge` 完成。
- 门禁的允许或拦截结论不变，检测失败也不变。只有 READY_TO_MERGE 的 Change 才触发检测。

### ON-MERGE 归档命令由人运行

`keepsail on-merge` 的参数、状态迁移和输出格式不变。它的说明和错误提示不再指向 CI。
事件记录的执行者从固定的“ci”改为运行者身份，与其他由人运行的命令相同，否则每条归档记录都会写错是谁做的。

### WORKFLOW 随包 workflow 只留有用的部分

- 删除 `on-merge`、`verification`、`candidate-acceptance` 三个 job，以及只为 `on-merge` 存在的 `push` 触发器。
- `attest-verify` 在用户项目中能用：使用固定版本的 keepsail，不安装用户的项目；仍按 base 与 head 两个提交核对，失败即拦截，核对时仍断开网络。
- `pr-validate` 在全新检出里能用：核对元数据完整，并且元数据指名的 Change 在本 PR 中有交付记录。生命周期是否合规由 `attest-verify` 判断。
  本机有该 Change 日志时，`keepsail pr validate` 的判断与现在相同。
- 所有 job 从 workflow 顶部同一处设置取得要安装的 keepsail，默认是当前版本号。写入 workflow 时，`init` 和文档说明：该版本发布到 PyPI 之前默认值装不上，可以改为 CI 能访问的 Git 地址加提交号。
- 已安装旧 workflow 的项目不会自动更新，文档写明如何更新。

这改变随包模板的保证范围：CI 不再重跑本地检查，门禁程序来自固定版本，而不是 base 提交里的源码。两项都由 owner 决定。
门禁策略和必需检查仍从 base 提交读取。

### DOCS 文档与实际一致

更正所有“CI 会归档本地 Change”的说法，写明由人在 fetch 之后按提示运行命令；job 列表和合并步骤与新模板一致。

### UNCHANGED 不变的部分

本仓库自己的 `.github/workflows`、必需检查和认可策略、状态迁移表、attestation 格式、`keepsail verify` 命令都不变。
本仓库的 `merge-gate.yml` 从 base 源码构建门禁程序，并运行 `candidate-acceptance`；在这里它们测的就是 keepsail 本身。

## 限制与范围外

- 只能看到已经 fetch 的内容。交付记录后来从目标分支删除的，视为未合并。
- 没有 attestation 的合并不检测；旧格式（v1 到 v3）的记录也不检测。
- READY_TO_MERGE 是否应该阻止开始下一个 Change，不在本 Change 讨论。
- 发布到 PyPI 由 owner 决定，不在本 Change 内。发布之前，用默认值的 CI 仍装不上 keepsail。

## 文件范围（估计）

- `src/keepsail/core/merged_change.py`（新）、`src/keepsail/cli/status.py`、`src/keepsail/cli/change.py`、`src/keepsail/cli/on_merge.py`、`src/keepsail/cli/pr.py`、`src/keepsail/cli/init.py`
- `src/keepsail/daemon/hook_entry.py`、`src/keepsail/daemon/context_hook.py`、`src/keepsail/daemon/codex_context_hook.py`
- `src/keepsail/templates/keepsail_workflow.yml`
- `docs/getting-started.md`、`docs/implementation-architecture.md`、`docs/concepts.md`、`docs/limitations.md`、`docs/cli-reference.md`、`scripts/gen_cli_reference.py`
- `tests/integration/lifecycle/test_merged_change.py`（新）、`tests/integration/lifecycle/test_bundled_workflow.py`（新）、`tests/integration/lifecycle/test_trusted_verifier_workspace.py`、`tests/unit/templates/test_keepsail_workflow.py`、`tests/integration/cli/test_on_merge.py`、`tests/integration/cli/test_pr_validate.py`
- `docs/plans/2026-12-22-merged-change-hint.md`

## 验收

- A1 DETECT：真实 Git 仓库，Change 分支名与 slug 不同，merge commit 和 squash 各走完整流程；fetch 之前不提示，fetch 之后报告的提交等于实际合并提交。目标分支之后又有新提交时，结果不变。
- A2 DETECT：重新打开后再次完成的 Change、只有 Change 分支上有记录的 Change、浅克隆，都不误报；浅克隆时 `status` 说明原因。
- A3 DETECT：检测过程中只运行本地 Git 命令，断开远端后结果相同。
- A4 TELL：`status`（无参数、指定 slug、`--all`、`--json`）、`change resume`、两种 `--context` 会话启动、每一种门禁调用方式，各有测试断言完整 SHA 和命令。另一个未归档的已合并 Change 也被列出。
- A5 COMMAND：测试从各处提示中原样取出命令，不补任何参数，在仓库之外的目录、PATH 中没有 keepsail 的 shell 里运行，Change 变为 ARCHIVED；工作区路径含空格的情形在 POSIX shell 中运行。Windows 上另用 PowerShell 运行不含空格的情形。
- A6 READONLY：运行 A4 的全部读取命令前后，Change 日志逐字节相同；Git 出错时门禁仍拦截，读取命令仍正常输出。
- A7 ON-MERGE：事件的执行者是运行者身份；现有的状态、退出码和 JSON 测试不改动并通过。
- A8 WORKFLOW：测试取出模板中 `attest-verify` 和 `pr-validate` 的脚本，在没有 `pyproject.toml` 的项目的全新检出中执行：合规交付通过；记录之后改动产品内容、元数据缺失、元数据指名的 Change 没有交付记录，都被拦下。测试环境用当前源码代替从包索引下载，这一点在测试中写明。
- A9 WORKFLOW：模板只剩五个 job 和 `pull_request` 触发器；默认版本等于包的当前版本；所有安装步骤使用同一处设置。
- A10 DOCS：文档中不再有 CI 归档 Change 的说法，job 列表与模板一致。
- A11 复现脚本重跑，两种合并方式的三处提示都给出提交和命令。
- A12 全量 pytest、ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
- done 之前逐条对照以上各项，包括评审者提出的非阻塞意见。计划与代码按当前认可流程评审；连续两次 REJECT 就停下来找 owner。本计划不授权推送与合并。
