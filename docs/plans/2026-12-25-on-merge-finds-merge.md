---
change: 2026-12-25-on-merge-finds-merge
stage: plan
---

# on-merge 自己找到已合并的 Change

基线 main 0ed1ff8。属于 #146。

## 目的

PR 合并后，保存 Change 日志的那个工作区不知道这件事，Change 一直停在 READY_TO_MERGE。归档要手工运行 `keepsail on-merge --commit <sha> --change <slug>`，提交号得自己去找；文档却说 CI 会归档，而 CI 的检出里没有这份日志。

本 Change 让 `keepsail on-merge` 不带 `--commit` 时自己查找：人在 `git fetch` 之后运行一次，已合并的 Change 就归档。

## 决定

owner 于 2026-12-25 同意按此方案重做。它取代 PR #202 的做法，也取代 owner 2026-12-22 “由 keepsail 自动告知”的决定：“是否已合并”只在记录合并的这条命令里查一次。因此 keepsail 不会主动说某个 Change 已经合并，要人运行 `on-merge` 才知道。

owner 于 2026-12-25 另行裁定了两个词的含义，本计划和用户文档都按此使用：

- **目标分支**：keepsail 交付所对照的分支，即 origin 的默认分支，其次 origin/main，再次本地 main（现有的解析，不改）。`attest write` 把交付记录绑定到这个分支当时的提交，合并门禁拒绝基线是别的提交的 PR。
- **已合并**：目标分支上有当前有效的那次完成的交付记录。为同一次完成重新写出的记录是同一次交付，因为完成事件和代码都相同。`on-merge` 只回答 Change 是否已交付到目标分支：只合并到别的分支的，说成没有合并到目标分支，由人用 `--commit <sha>` 归档；已交付到目标分支、还没有到别的分支（例如发布分支）的，归档，按这个定义是正确的。

合并门禁要求 PR 改动的路径与记录列出的完全一致，记录和代码因此一起进入目标分支，所以 `on-merge` 不再核对内容。随之接受一个例外：如果只有记录文件到了目标分支而代码没有到（只在绕过或没有启用合并门禁时可能发生），`on-merge` 仍会归档这个 Change。这是 owner 对“误报已合并一律阻断”这条评审标准接受的例外，代码不为它增加检查。

随包 workflow 模板的清理（其中的 `on-merge` job 等）和 `pr validate` 由另一个 Change 处理，这里不动。

## 承诺

- **FIND**：不带 `--commit` 的 `on-merge` 检查此工作区中每个 READY_TO_MERGE 的 Change，有 `--change` 时只检查那一个。目标分支上它的交付记录（attestation/v4）写的完成事件，就是本地日志中当前有效的那一次，即为已合并。除 LEAVE 所列的拒绝外，已合并的 Change 归档，执行者记为运行命令的人，提交号记为目标分支第一父历史中最近一次改动该记录的提交。通常这就是 merge 或 squash 产生的提交；用 rebase 合并时是带来记录的那个提交；记录文件后来又被改动时是后来的那个提交。
- **LEAVE**：没有合并到目标分支的，说明后不动它，退出码 0。无法判断是否合并的，或被现有前置条件拒绝的，给出原因，不动它，退出码 1；其余 Change 照常处理。“不动它”指它的日志一个字节也不变。
- **EXPLICIT**：带 `--commit` 时，选择 Change 的方式、写入的事件（包括执行者 `ci`）、输出和退出码不变。
- **HINT**：READY_TO_MERGE 的固定提示加上“合并后先 `git fetch`，再由人运行 `keepsail on-merge`”。`status`、`change resume`、会话启动和编辑钩子除这句话外不变，不查找合并。
- **MESSAGE**：“current knowledge requires an exact retained delivery” 的提示给出完整命令，包括当前的 `--expected-revision`；填上新的操作编号（提交计划时还有范围）就能执行。何时要求重新交付知识，规则不变。
- **DOCS**：用户文档不再说 CI 会归档本地的 Change，改为由人在 `git fetch` 之后运行 `on-merge`，并写明：没有 Change 日志的检出（如 CI）里 `on-merge --commit` 会失败；目标分支是哪一个，只合并到别的分支的 Change 用 `--commit <sha>` 归档；只有记录到达目标分支时也会归档及其后果。

## 限制

- 只有记录文件到了目标分支而代码没有到时，Change 也会归档（见“决定”）。归档不可撤销；日志和代码都还在，要继续这项工作需新建 Change。
- 只看本地已有的 Git 数据，目标分支以最近一次 fetch 的为准。
- 没有带交付记录就合并的，和只合并到别的分支的 Change，都会被说成没有合并到目标分支；提示里写明这时用 `--commit <sha>`。合并后又重新完成的 Change 同样算没有合并：目标分支上的是以前那次完成的交付记录。
- 浅克隆里，已合并的 Change 找不到合并提交，按“无法判断”处理，提示先运行 `git fetch --unshallow`。
- 每个工作区只处理自己保存的 Change 日志。

认可策略、必需检查和 CI 工作流都不修改，没有 RISK-BOUNDARY 声明。

## 文件范围（估计）

- `src/keepsail/cli/on_merge.py`、`src/keepsail/cli/__init__.py`（命令说明）、`src/keepsail/core/delivery_on_target.py`（新增）、`src/keepsail/core/knowledge.py`（仅提示文字）、`src/keepsail/gates/decisions.py`（仅 READY_TO_MERGE 的提示）
- `docs/getting-started.md`、`docs/implementation-architecture.md`、`docs/concepts.md`、`docs/limitations.md`、`docs/cli-reference.md`（重新生成）、本计划
- `tests/integration/lifecycle/test_on_merge_finds_merged.py`（新增）、`tests/integration/lifecycle/test_knowledge_use.py`

## 验收

测试使用真实的 Git 仓库和安装后的 `keepsail` 命令，分支名都不同于 Change 名。

1. **FIND**：merge 和 squash 两种合并，fetch 之前不归档，之后归档，提交号与执行者正确，合并后目标分支又有不改动记录的新提交也一样；rebase 合并和记录文件后来又被改动时，提交号如承诺所述；两个已合并的 Change 一次归档；合并前重新完成、再交付并合并的 Change 能归档；目标分支上是第一份记录、工作区又为同一次完成写出另一份内容不同的记录时能归档；已交付到目标分支、还没有到发布分支时能归档；`--change` 只处理指定的那个。
2. **LEAVE**：以下情形日志不变，退出码如承诺。
   - 没有合并：未 fetch、交付记录只在 Change 自己的分支上、交付之后又重新完成、只合并到别的分支。提示写明先 `git fetch`，以及没有交付记录或合并到别的分支时用 `--commit <sha>`；只合并到别的分支的那个 Change 照此能归档。
   - 重新打开的 Change 不是 READY_TO_MERGE：不带 `--change` 时不处理，带 `--change` 时拒绝。
   - 无法判断：交付记录的 Git 对象缺失、日志无法读取、浅克隆（提示 `git fetch --unshallow`，照做后能归档）。前两种情形下，另一个已合并的 Change 仍归档。
   - 前置条件拒绝：交付之后目标分支上多了一条适用的知识记录。
3. **EXPLICIT**：`tests/integration/cli/test_on_merge.py` 不修改即通过。
4. **HINT**：`status` 显示新的提示。与基线相比，`src/` 中有改动的只有“文件范围”列出的五个文件，新增的模块只被 `cli/on_merge.py` 引用。
5. **MESSAGE**：在上面的前置条件情形和一次提交计划的情形中，照提示运行命令后，原来被拒绝的操作不再因此被拒绝；`core/knowledge.py` 的差异只有提示文字。
6. **DOCS**：在 `docs/` 的用户文档中查找 `on-merge` 与归档的说法，逐处核对，并确认写有 DOCS 列出的各点；测试在没有日志的检出里运行 `on-merge --commit`，命令失败；`keepsail doc check` 通过。
7. 完整测试套件、`ruff check src tests scripts`、`mypy`、`lint-imports`、`keepsail knowledge check` 通过。
8. 计划与代码按当前认可流程评审。本计划不授权推送与合并。
