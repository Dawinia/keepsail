---
change: 2026-12-26-bundled-workflow-cleanup
stage: plan
---

# 随包 workflow 只保留在用户项目里能起作用的部分

基线：main f01d807。属于 #146，是 PR #203 之后剩下的部分。

## 修订说明

修订 1：第 1 轮计划评审（`codex-plan-f350df9bc2ff-32657d0-20261227`）拒绝，阻塞问题 2 条，经核对属实：GATE-CHANGE 没有写出删除
`candidate-acceptance` 的影响；DOCS 没有承诺告诉已有用户改分支保护里的必需检查。本次修订：GATE-CHANGE 改为逐个 job 列出变化，
DOCS 和验收第 4 项补上更新步骤，并写明评审的两条非阻塞意见。

修订 2：第 2 轮计划评审（`codex-plan-ef84a7359c50-afe1f1c-20261227`）拒绝，阻塞问题 1 条，经核对属实：`attest-verify` 一行没有写出旧 job
还限制交付记录所在的目录。错在做法：GATE-CHANGE 逐项列举旧 job 拦什么，列举总会漏。现在先按范围声明，表格只举主要情况。

owner 2026-12-27 先后同意作这两次修订；这不是对计划的批准。

## 目的

`keepsail init --setup-github` 给用户安装一份 CI workflow。它的一部分在用户的项目里不起作用：CI 的检出里没有
Change 日志，用户的项目也不是 keepsail。在 f01d807 上，用没有 Change 日志的检出核对的结果：

| 部分 | 结果 |
|---|---|
| `on-merge` | 失败：`merged` 不能是第一个事件。Change 由人在本地运行 `on-merge` 归档（#203） |
| `verification` | 启用评审策略时失败，因为要读本地日志；没有启用策略时能运行用户的检查 |
| `candidate-acceptance` | 安装用户的项目并运行 keepsail 自己的测试文件，用户项目里没有这些文件 |
| `pr-validate` | 失败：要读本地日志。`Change` 的值为空时反而通过 |
| `attest-verify` | 把用户的项目当作 keepsail 安装，没有 `pyproject.toml` 时失败 |

## owner 的决定（2026-12-22）

- 随包 workflow 的问题在一个 Change 里收口。
- 删除 `on-merge`、`verification`、`candidate-acceptance` 三个 job。
- CI 中的 keepsail 用固定版本，在一处设置，默认是包的版本号（尚未发布到 PyPI）。

以下不是 owner 的决定：没有启用评审策略的项目也删除 `verification`，由协调者决定，文档告诉它们改用自己的 CI job；
其余做法由作者提出。

## 承诺

### JOBS 只留五个 job

模板只有 `pr-decorate`、`pr-validate`、`attest-verify`、`decision-check`、`doc-check` 五个 job，只由 `pull_request` 触发。

### INSTALL 安装的版本在一处设置

每个 job 安装的 keepsail 都取自 workflow 顶部的 `KEEPSAIL_PACKAGE`，默认是包的当前版本。`init` 写入 workflow 时，
普通输出和引导式界面都说明：该版本发布到 PyPI 之前默认值装不上，要改用 Git 地址加完整提交号
（`--quiet` 和 `--json` 照旧不输出说明）。

### VERIFY 合并门在用户的项目里能运行

`attest-verify` 不需要用户的项目是 Python 项目，也不需要 Change 日志。合规的交付通过；交付记录写成之后又改了产品内容，
或改了已启用的策略、必需检查而没有 owner 接受的记录，都拦下。`keepsail attest verify` 命令本身不改。

### VALIDATE 不读日志也能核对 PR 的元数据

`pr validate` 新增 `--base` 和 `--head`，要一起给出，都是完整提交号。给出时不读 Change 日志，要求元数据完整，
并且这个 PR 新增或改动了元数据所指 Change 的交付记录文件。记录是否合规由 `attest-verify` 判断，它只接受新增的记录，
不接受改动已有的记录。不给出时按本地日志判断，除 `Change` 没有值时不再通过外，与现在相同。`--json` 的字段不变；
给出两个参数时 `lifecycle_check` 的两项为 false，表示没有判断。

### DOCS 文档与模板一致

- `docs/` 下的 getting-started、concepts、implementation-architecture、limitations 和 cli-reference 五份文档：job 列表与模板一致，
  不再说随包的 CI 会运行 `on-merge`，也不再说随包 workflow 的核对程序从目标分支的 base 安装。
- 写明怎样设置要安装的版本，以及 PR 能修改 workflow 文件本身，要靠人评审。
- 写明怎样更新已安装的旧 workflow：列出被删除的 `verification`、`candidate-acceptance` 和 `on-merge`；把它们从分支保护或
  ruleset 的必需检查中去掉，否则 PR 会一直等待不再运行的检查；把 `attest-verify` 加为必需检查；没有启用评审策略的项目用自己的
  CI job 运行检查。不推荐 `init --force`，它会重置 `.harness/` 下的其他文件。
- `on-merge --commit` 的帮助和"无法确定 Change"的错误不再给出 CI 的写法；它的事件、其他输出和退出码不变。

## GATE-CHANGE 拦截条件的变化

随包的 CI，以下三条是声明：

- **不再拦的**：被删除的 job（`verification`、`candidate-acceptance`、`on-merge`）和 `attest-verify` 中被删除的步骤（安装用户的项目、
  准备交付记录）以前拦下的，不论什么原因，都不再由它们拦下。`pr-validate` 以前按日志作的判断换成 VALIDATE 的判断。此后只有留下的
  五个 job 的步骤和命令会拦。
- **新拦下的**，除下一条的版本差别外，只可能是：VALIDATE 所说的不通过的情况，包括 `Change` 没有值；装不上 `KEEPSAIL_PACKAGE`。
- **规则的版本**：五个 job 都按 `KEEPSAIL_PACKAGE` 这个版本的规则判断。以前 `attest-verify` 用 base 的源码，其余安装 keepsail 的 job 写死
  `keepsail==0.1.0`。版本不同时，拦下的和放行的都可能随规则变化。

下表只举主要情况，不是全部；与上面三条不一致时以上面三条为准。

| 旧 job | 现在拦什么 | 改后 |
|---|---|---|
| `pr-decorate` | 打开 PR 时定不出 Change，或写不了元数据 | 命令不变 |
| `pr-validate` | 打开 PR 时 `pr-decorate` 失败；元数据缺失或不完整；有 `Change` 值的 PR 总是失败，因为没有日志；`Change` 为空时放行 | 前两项不变。有 `Change` 值时按 VALIDATE 判断，这个 PR 带有该 Change 的交付记录就通过；`Change` 为空时拦下 |
| `verification` | 启用策略时总是失败；没有启用策略时，例如用户的本地检查不通过，`verification.yaml` 缺失或无效 | 删除。CI 不再重跑本地检查，`attest-verify` 核对交付记录里的检查结论。打开 PR 时 `pr-decorate` 失败、元数据定不出 Change 的 PR，仍由 `pr-validate` 拦下 |
| `attest-verify` | 先把用户的项目当作 keepsail 从 base 安装，不是 keepsail 的项目总是失败；keepsail 自己的源码则按交付记录判断 | 不再安装用户的项目，任何项目都按交付记录判断，所以以前总是失败的项目，合规的交付现在能通过。`attest verify` 的判断规则不变。旧 job 还限制候选提交的 `.harness/attestations/` 下的文件，包括 PR 没有改动的：只能是普通的 `.jsonl` 文件，并且只能直接在这个目录下，或在它的 `v2`、`v3`、`v4` 目录下。现在只判断这个 PR 改动的文件 |
| `candidate-acceptance` | 安装候选项目并运行两个测试文件，安装或测试失败时拦下 | 删除。CI 不再安装候选项目，也不再运行这两个文件，这个 job 拦下的 PR 不再被它拦下。它们是 keepsail 自己的测试文件，用户的项目里没有 |
| `on-merge` | 只在推送到 `main` 后运行，不拦 PR；对交付过的 Change 总是失败 | 删除。推送到 `main` 不再触发随包的 workflow |
| `decision-check`、`doc-check` | `knowledge check`、`doc check` 不通过 | 命令不变 |

五个 job 都要先装上 `KEEPSAIL_PACKAGE` 指定的版本，装不上就失败；它们按这个版本的规则判断。合并门的核对程序因此来自这个固定的版本，
不再来自目标分支，所以这个版本和对 workflow 文件的评审是信任的一部分。

命令：`pr validate` 在元数据中 `Change` 没有值时不通过，不论是否给出 `--base` 和 `--head`；现在这种 PR 会通过。其他命令的判断不变。

本仓库的 `.github/`、必需检查和认可策略都不修改，所以没有 RISK-BOUNDARY 声明。

## 限制

- 真实的 workflow 没有在 GitHub 上运行过：测试取出模板里的脚本在本地运行，用当前源码代替安装，并替换了断网命令。
- 默认版本发布到 PyPI 之前，不改设置的 CI 装不上 keepsail。发布由 owner 决定。
- 已安装的 workflow 不会自动更新。旧 workflow 里的 `pr validate` 不带新参数，除 `Change` 为空时不再通过外，结果与现在一样。
- 没有启用评审策略的项目，删除 `verification` 后 CI 不再运行它们的检查，要用自己的 CI job。
- PR 可以修改 workflow 文件，包括要安装的版本。

## 文件范围（估计）

实现中增减文件按现有规则记录，以下不是承诺。

- `src/keepsail/templates/keepsail_workflow.yml`、`src/keepsail/cli/pr.py`、`src/keepsail/cli/init.py`
- `src/keepsail/cli/on_merge.py`（帮助、一处错误提示和注释）、`src/keepsail/cli/done.py`、`src/keepsail/cli/verify.py`（只有文档字符串）
- `docs/getting-started.md`、`docs/implementation-architecture.md`、`docs/concepts.md`、`docs/limitations.md`、
  `docs/cli-reference.md`（重新生成）、`scripts/gen_cli_reference.py`（一处退出码说明）
- `docs/plans/2026-12-26-bundled-workflow-cleanup.md`
- `tests/integration/lifecycle/test_bundled_workflow.py`（新增）、`tests/unit/templates/test_keepsail_workflow.py`、
  `tests/integration/lifecycle/test_trusted_verifier_workspace.py`、`tests/integration/cli/test_pr_validate.py`、
  `tests/integration/cli/test_init_setup_github.py`、`tests/integration/cli/test_on_merge.py`、
  `tests/integration/lifecycle/test_on_merge_finds_merged.py`（一处说明）

## 验收

1. **JOBS、INSTALL**：测试读取模板，核对 job、触发器、默认版本等于包的版本、每个安装步骤用同一处设置；包名和 Git 地址都作为一个参数
   传给 pipx；`init` 写入 workflow 时，普通输出和引导式界面的提示都含默认值的限制。
2. **VERIFY**：取出 `attest-verify` 的脚本，在没有 `pyproject.toml`、没有 Change 日志的检出里运行。合规交付通过；交付后改产品内容、
   改策略、改必需检查都以退出码 2 拦下；改策略或检查的交付，有 owner 接受的记录时通过，去掉它就拦下。`git diff` 确认
   `attest verify` 的代码没有改动。
3. **VALIDATE**：同样运行 `pr-validate` 的脚本。合规交付通过；没有元数据、`Change` 为空、名字不合法、所指 Change 的记录不在
   这个 PR 里、记录早已在 base 上，都拦下。命令的测试另外核对：只给一个参数或不是完整提交号时以退出码 2 结束；`--json` 的字段；
   不带参数时 `Change` 为空也拦下。原有的 `pr validate` 测试按原有断言通过。**GATE-CHANGE**：上面的测试之外，对照新旧模板，
   用 GATE-CHANGE 的三条声明核对每个被删除的 job 和步骤、每个留下的 job，而不只核对表中各行，结果写入实施记录。
4. **DOCS**：测试核对 getting-started 的 job 列表与模板一致；更新旧 workflow 的一节写出三个被删除的 job，要求把它们从必需检查中去掉、
   加上 `attest-verify`，并要求没有启用评审策略的项目用自己的 CI job；`on-merge` 的帮助和该错误不提 CI。其余各点人工逐处核对，结果写入实施记录。
   带 `--commit` 的既有测试按原有断言通过。`git diff` 确认 `.github/` 和 `.harness/` 的配置没有改动。
5. 完整测试套件、`ruff check src tests scripts`、`mypy`、`lint-imports`、`keepsail knowledge check`、`keepsail doc check` 通过；
   第 2、3 项的测试在有 bash 的环境运行，没有跳过。
6. 计划与代码按当前认可流程评审。本计划不授权推送与合并。
