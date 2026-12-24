---
change: 2026-12-22-merged-change-hint
stage: plan
---

# 已合并的 Change 会被提示，由人归档

Issue #146。对比基线 main 2ceb3a1；代码评审之前合入当时最新的 main，验收中的“main”指那时的 main。本版收窄第一版的承诺，只写验收能证明的内容；owner 的决定不变。

## 目的

PR 合并并 fetch 之后，keepsail 提示这个 Change 已经合并，并给出归档命令。
同时，随包提供的 CI workflow 只保留在用户项目中能起作用的部分。

必须成立的只有三条：

1. 不把没合并的说成已合并。“已合并”指目标分支上有本地这次交付的记录。
2. 门禁的允许或拦截结论不变。
3. 读取命令不写事件。

## 问题与复现

在临时仓库用真实 Git 走完整个 Change，再用 merge commit 或 squash 合并并 fetch：
`status`、`change resume` 和编辑门禁都仍显示 READY_TO_MERGE，不提已合并，也不提 `on-merge`。

文档说 CI 的 `on-merge` job 会归档 Change。这做不到：Change 日志只在本机，不进 Git。
在全新检出里逐个运行随包 workflow 的步骤：

| 部分 | 结果 |
|---|---|
| `on-merge` | 失败：没有 Change 日志 |
| `candidate-acceptance` | 运行 keepsail 自己的测试，用户项目里没有 |
| `verification` | 启用评审策略时失败：要读本地日志 |
| `pr-validate` | 失败：要读本地日志 |
| `attest-verify` | 把用户的项目当作 keepsail 安装，没有 `pyproject.toml` 时失败 |
| `pr-decorate`、`decision-check`、`doc-check` | 命令正常 |

## owner 的决定（2026-12-22）

- 检测到已合并就提示，由人运行命令归档；读取类命令不写任何事件。
- 只用本地 Git 数据判断，不联网，不靠分支名；覆盖 merge commit 和 squash。
- 随包 workflow 的问题全部在本 Change 收口，不另开 issue；删除 `on-merge`。
- 删除 `verification`：`attest-verify` 已核对每项必需检查对合并内容都有通过的结论；想让 CI 独立执行检查的项目，把检查声明为 ci 来源。
- CI 中的 keepsail 用固定版本，在一处设置，所有 job 共用。

## 承诺

### DETECT 判断是否已合并

- READY_TO_MERGE 的 Change，目标分支上有它的交付记录（attestation/v4），且记录的正是本地这次完成的交付，就算已合并。
- 目标分支沿用现有的可信基线解析，不新增配置。
- 检测不联网，不看 Change 的分支名或提交信息。
- 目标分支上的记录与本地这次交付不同（例如合并后重新打开又完成了一次），不报告已合并。
- 检测出错，或浅克隆缺少查找提交所需的历史时，不报告已合并；`status` 说明原因。

提示同时给出一个提交号：目标分支自身历史（first-parent）上最近一次改动这份记录的提交。
用 merge commit 或 squash 合并、之后没有再改过记录时，它就是合并提交。
它只是提示信息：`on-merge` 原样记下它，没有判断依赖它。

### TELL 在哪里提示

检测到已合并时，以下位置写明完整提交号和归档命令：

- `status`（无参数、指定 slug、`--all`），包括 `--json`；
- `change resume`，以及 Claude Code 和 Codex 的 `--context` 会话启动；
- 编辑门禁因 READY_TO_MERGE 拦截时的信息，这时不再建议“Open/merge the PR”。

能确定当前 Change 时，不带参数的 `status` 和 `change resume` 还列出其他已合并但未归档的 Change；用 `KEEPSAIL_CHANGE_ID` 指定了未完成的 Change 时，只看指定的那个。
没有指定 Change 的会话启动最多列出 5 个，其余给出数量。

### COMMAND 命令可以直接运行

- 命令写明当前安装的 keepsail 程序、工作区、提交和 Change，不含占位符，不依赖当前目录或 PATH；运行后该 Change 变为 ARCHIVED。
- 在 POSIX shell（含 Windows 的 Git Bash）中可以直接运行，路径含空格时也可以。
- 路径不含需要引号的字符时，在 PowerShell 中也可以直接运行。

### READONLY 只提示，不改变结论

- 上述读取命令和门禁不因检测写入事件；归档只由 `on-merge` 完成。
- 门禁的允许或拦截结论不变，检测出错时也不变。

### ON-MERGE 归档命令由人运行

- 参数、状态迁移和输出格式不变。说明和错误提示不再指向 CI。
- 事件的执行者从固定的 `ci` 改为运行者身份，取法与 `attest write` 相同。

### WORKFLOW 随包 workflow 只留有用的部分

- 删除 `on-merge`、`verification`、`candidate-acceptance` 三个 job 和 `push` 触发器。
- `attest-verify` 不安装用户的项目；按 base 与 head 两个提交核对，不合规就失败。仍用原来的 `sudo unshare --net` 方式运行。
- `pr-validate` 在没有 Change 日志的检出里，核对必填字段都有值，并且本 PR 新增或改动了所指 Change 的交付记录文件；不看记录内容，那由 `attest-verify` 判断。（不传 base 与 head 手动运行时，只看当前提交中有没有这个文件。）
  有该 Change 日志时判断不变。没有指名 Change，或名字不合法的，都拦下。
- 所有 job 从 workflow 顶部同一处设置取得要安装的 keepsail，默认是当前版本号。`init` 的普通文字输出和文档说明：该版本发布到 PyPI 之前默认值装不上，可以改为 CI 能访问的 Git 地址加提交号。
- 已安装的旧 workflow 不会自动更新，文档写明如何更新。

这改变随包模板的保证范围：CI 不再重跑本地检查，门禁程序来自固定版本，而不是 base 提交里的源码。两项都由 owner 决定。
门禁策略和必需检查仍从 base 提交读取。

### DOCS 文档与实际一致

文档不再说 CI 会归档本地 Change，改为由人在 fetch 之后按提示运行命令；job 列表与新模板一致。

### UNCHANGED 不变的部分

本仓库的 `.github/workflows`、必需检查和认可策略、状态迁移表、attestation 格式和 `keepsail verify` 的行为不变。

## 限制与范围外

- 目标分支是 origin 的默认分支（Git 没有记下是哪个时取 `origin/main`），都读不到时是本地 `main`。它不是 PR 的目标时（例如 origin 是自己的 fork），以它为准，提示写明是哪个分支。
- 合并后又改过记录文件、用 rebase 合并、或本地有 grafts 等特殊 Git 设置时，提交号可能不是合并提交。
- 只能看到已经 fetch 的内容。记录后来从目标分支删除的，视为未合并。没有 attestation 或只有旧格式（v1 到 v3）记录的合并不检测。
- PR 可以改 workflow 文件本身，这一点靠人评审。
- READY_TO_MERGE 时，编辑 hook 会多启动少量 Git 进程。
- workflow 的测试用当前源码代替安装，并替换了断网命令；真实 workflow 没有在 GitHub 上跑过。
- 发布到 PyPI 由 owner 决定。发布之前，用默认值的 CI 装不上 keepsail。
- READY_TO_MERGE 是否应该阻止开始下一个 Change，不在本 Change 讨论。

## 文件范围

检测与提示：

- `src/keepsail/core/merged_change.py`（新）：判断是否已合并，生成归档命令。
- `src/keepsail/gates/next_step.py`（新）：各处提示共用的回答。
- `src/keepsail/store/merge_results.py`（新）、`src/keepsail/store/_layout.py`：缓存检测结果，使编辑 hook 不必每次重查；缓存可以随时删除。
- `src/keepsail/core/state.py`、`src/keepsail/core/reducer.py`、`src/keepsail/store/_summary.py`：状态中增加当前完成事件的编号，用来区分两次交付。
- `src/keepsail/store/governing.py`：列出未完成的 Change，用于提示其他已合并的。
- `src/keepsail/cli/status.py`、`src/keepsail/cli/change.py`、`src/keepsail/gates/pre_tool_use.py`、`src/keepsail/daemon/hook_entry.py`、`src/keepsail/daemon/context_hook.py`、`src/keepsail/daemon/codex_context_hook.py`：显示提示的位置。

归档命令与 workflow：

- `src/keepsail/cli/on_merge.py`、`src/keepsail/cli/__init__.py`：执行者与说明。
- `src/keepsail/templates/keepsail_workflow.yml`、`src/keepsail/cli/pr.py`、`src/keepsail/cli/init.py`：模板、`pr validate`、安装说明。
- `src/keepsail/cli/done.py`、`src/keepsail/cli/verify.py`：只删去文档字符串中对已删除 job 的描述。

文档：

- `docs/getting-started.md`、`docs/implementation-architecture.md`、`docs/concepts.md`、`docs/limitations.md`
- `docs/cli-reference.md`（生成）、`scripts/gen_cli_reference.py`（`pr validate` 的退出码说明）
- `docs/knowledge/p-merge-is-told-human-archives.md`、`docs/knowledge/p-bundled-ci-works-in-user-projects.md`：owner 否决的两条候选，按规则以 retired 留存。
- `docs/plans/2026-12-22-merged-change-hint.md`

测试：

- `tests/integration/lifecycle/test_merged_change.py`（新）、`tests/integration/lifecycle/test_bundled_workflow.py`（新）
- `tests/integration/cli/test_on_merge.py`、`tests/integration/cli/test_pr_validate.py`、`tests/integration/cli/test_init_setup_github.py`
- `tests/integration/lifecycle/test_trusted_verifier_workspace.py`、`tests/unit/templates/test_keepsail_workflow.py`

## 验收

除注明的以外都是自动测试，使用真实 Git 仓库；Change 分支名与 slug 不同。

- A1 DETECT 报告：merge commit 和 squash 各走完整流程，fetch 之前不提示，之后提示，提交号等于实际合并提交；目标分支又有无关提交、断开远端后不变。代码评审拒绝后再完成、合并前重新打开再完成的 Change 也能报告。记录之后又被改动时，提交号是那次改动。
- A2 DETECT 不误报：只有 Change 分支上有记录、合并后重新打开、重新打开后又完成一次、本地替换引用（`git replace`）指向已交付内容，都不报告。浅克隆缺历史、交付记录的 Git 对象丢失时不报告，`status` 说明原因。
- A3 DETECT 目标分支：默认分支改名、没有远端时用本地 `main` 两种情形，提示写明分支。检测只启动读取本地数据的 Git 命令，并禁止按需下载对象。
- A4 TELL：TELL 列出的每个位置都断言完整提交号和命令，门禁包括 Claude、Codex、位置参数、`gate check` 和两种 `--context` 调用。另有测试覆盖其他已合并的 Change、`KEEPSAIL_CHANGE_ID`、最多 5 个。
- A5 COMMAND：从各处提示中原样取出命令，在仓库之外、PATH 中没有 keepsail 的 shell 里运行，Change 变为 ARCHIVED；含空格的路径用 POSIX shell，Windows 上另用 PowerShell 运行不含空格的情形。
- A6 READONLY：运行 A4 的读取和门禁调用前后，Change 日志逐字节相同。未合并、已合并、交付记录的 Git 对象丢失三种情形下，A4 的门禁调用仍拦截产品文件，草稿目录仍允许写，读取命令正常退出。
- A7 ON-MERGE：执行者是运行者身份，给定的提交原样记下；帮助和无法确定 Change 时的错误不提 CI；现有的状态、退出码和 JSON 断言不变。
- A8 WORKFLOW 脚本：取出模板中 `attest-verify` 和 `pr-validate` 的脚本，在没有 `pyproject.toml` 的项目的全新检出中执行。合规交付通过；记录之后改产品内容、策略或必需检查，元数据缺失或必填字段为空，所指 Change 在本 PR 中没有交付记录，都被拦下。
- A9 WORKFLOW 结构：只有五个 job 和 `pull_request` 触发器；默认版本等于包的当前版本；所有安装步骤使用同一处设置；`init` 写入时说明默认值的限制。
- A10 DOCS：getting-started 的 job 列表与模板一致（测试）。检索 README、docs 和 examples，没有 CI 归档 Change 的说法（人工）。
- A11 不变的部分：与 main 比较，`.github/`、必需检查和认可策略、`core/transitions.py`、attestation 模块没有差异，`cli/verify.py` 只有文档字符串不同（人工）。
- A12 全量 pytest、ruff、mypy、lint-imports、`keepsail knowledge check`、`keepsail doc check` 通过。

计划与代码按当前认可流程评审；连续两次 REJECT 就停下来找 owner。本计划不授权推送与合并。
