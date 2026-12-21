---
change: 2026-12-21-scope-check-own-changes
stage: plan
---

# scope 写错当场提示，检查只列本分支的改动（#151）

关联 #151，基线 main 99a8db0。

## 目的

1. `scope.files` 写错时，在写下它的那条命令里就提示。
2. `scope-vs-plan-final` 只列出这个分支自己的改动，并说明它和谁比较。

这项检查仍是提醒：不决定验证结果，也不预告合并门禁的结论。

## 问题与复现

在临时仓库（真实 Git、安装后的命令行程序、基线 99a8db0）中分别复现：

| 场景 | 结果 |
|---|---|
| 本地 `main` 落后，分支已合并较新的 `origin/main` | `verify` 把别人改的 `other.txt` 列为超出 scope；只把本地 `main` 更新后再跑，它消失 |
| `plan ready --scope '[pkg, pkg/, nosuch/]'` | 退出码 0，没有任何提示；之后 `pkg/x.txt` 被列为超出 scope |
| scope 声明了 `中文.txt`，分支只改了它 | 被列为超出 scope，报告中显示为 `"\344\270\255\346\226\207.txt"` |

原因：比较对象写死为本地 `main`；`plan ready` 不看条目的形态；检查按行读取 Git 输出，而 Git 默认给非 ASCII 路径加引号并转义。

## 承诺

### BASE 与可信基线比较，并写明是哪个

比较对象不再是写死的本地 `main`，而是 keepsail 解析可信基线时得到的那个 ref，与交付策略、必需检查的读取来源是同一个：
远端默认分支（`origin/HEAD`），没有时用 `origin/main`，都没有时才用本地 `main`。有没有启用交付策略，解析方式都一样。

只要做了比较，报告和 `verify`、`done` 的文字输出就写明所用的 ref 和提交，检查通过时也写。
解析不出基线或 Git 不能比较时，与现在相同：不断言有偏差，写明没有比较及原因。

说明：issue 提到的 `target_ref` 不是策略的字段，只是 CI 传给 `attest verify` 的参数，本地没有这个值。上面的可信基线是它在本地的对应物。

### OWN 只列本分支的改动，路径按原样比较

列出的是分支相对于与基线的共同祖先所做的改动；从基线合并进来的文件不出现。
路径按 Git 记录的原名读取和比较，不受 Git 引号转义和系统默认编码影响。已声明的非 ASCII 文件名不再被误报，报告中显示原名。

### SCOPE-HINT 写 scope 时提示不可能匹配的条目

`plan ready` 对下列每个条目给出一条警告，写明条目原文，并说明合并门禁只按精确文件路径匹配、应逐个列出文件：

- 目录：以斜杠结尾，或在工作区中是一个目录（子模块除外，它在 Git 中就是一条路径；指向目录的符号链接同理）；
- 不能指向仓库内某个文件的写法：空路径、仓库根、绝对路径、跳出仓库的路径，以及含 `*` 或 `?` 且没有同名文件的写法。

只警告：退出码、写入的事件和记录的 scope 与现在完全相同。警告写到标准错误，`--json` 的标准输出不变。
尚不存在的普通文件路径不警告，因为计划常常声明将要新增的文件。

### SHOWN 没通过时显示为警告

`scope-vs-plan-final` 有超出 scope 的文件时，在给人和程序看的结果中状态是 `warning`，不是 `fail`：
`verify` 与 `done` 的 `--json` 结果行、运行归档的 `summary.json`。文字输出（非 `--quiet`）同时列出这些文件；现在它们完全不出现在文字输出里。
退出码、整体结论、JSON 的字段名和整体状态不变。其他检查（包括用户自己配置的非必需检查）的状态不变。

写入 Change 日志和交付记录的检查结论仍记为 `fail`：合并门禁用目标分支上的代码校验这些记录，它只认识固定的状态词。

### GATE-UNCHANGED 合并门禁不变

合并门禁按精确路径集合匹配的规则、必需检查的内容、内置检查的标识与版本、交付记录格式都不变。目录条目依然不覆盖其中的文件。

## 限制

- 尚不存在且没有以斜杠结尾的目录名，写 scope 时无法与新文件区分，不提示；之后的检查仍会列出其下的文件。
- PR 的目标不是默认分支时，本地仍与默认分支比较；输出会写明所用的 ref。
- 从基线以外的分支合并进来的提交，仍算作本分支的改动。
- 改名仍只列出新路径，与现在相同。
- 另有两处读取 Git 路径时没有关闭引号转义：`knowledge check --changed` 的改动列表，以及按提交列出文件的函数。它们不影响本检查，未在本 Change 复现，不改；交付时告知 owner。

## 文件范围（估计）

- `src/keepsail/sensors/verification_runner.py`、`src/keepsail/sensors/__init__.py`
- `src/keepsail/core/approval.py`（只让已有的基线解析同时给出 ref 名，解析规则不变）
- `src/keepsail/cli/plan.py`、`src/keepsail/cli/verify.py`、`src/keepsail/cli/done.py`
- `tests/unit/sensors/test_verification_runner.py`、`tests/unit/cli/test_plan.py`、`tests/unit/cli/test_verify.py`、`tests/unit/cli/test_done.py`
- `docs/reporting.md`、`docs/getting-started.md`（其中一个示例把目录写进 scope）、`docs/cli-reference.md`（生成）
- `docs/plans/2026-12-21-scope-check-own-changes.md`

## 验收

- BASE：本地 `main` 落后且分支合并了较新远端时不列出合并进来的文件；分别覆盖默认分支名不是 `main`、没有 `origin/HEAD`、只有本地 `main`、没有任何基线四种情况，并核对输出中的 ref 和提交。
- OWN：含中文、空格和引号的文件名（平台不允许的字符除外），声明后通过；未声明时以原名列出。在不设置 UTF-8 环境变量的 Windows 上同样成立。
- SCOPE-HINT：每类条目各有测试；正常文件、尚不存在的文件、子模块不警告；有无警告时事件内容、退出码和 `--json` 标准输出相同。
- SHOWN：`verify` 与 `done` 的 JSON、归档和文字输出显示 `warning`；退出码为 0；写入日志的结论仍为 `fail` 且能通过现有的结论校验；用户配置的非必需检查失败时仍为 `fail`。
- GATE-UNCHANGED：合并门禁现有测试不改动并通过。
- 复现脚本在本 Change 上重跑，三种场景都得到预期结果。
- 全量 pytest、ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
- 计划与代码按当前认可流程评审。本计划不授权推送与合并。
