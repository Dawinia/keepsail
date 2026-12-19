---
change: 2026-12-20-checks-import-allowlist
stage: plan
---

# checks import 只保留核验需要的 CI 字段（#186）

关联 #186，基线 main 44952c4。

## 目的

交付记录（attestation）提交到公开仓库。被记录的值只能是仓库相对路径、标识符或摘要，不能有本机路径、用户名或邮箱。
`checks import` 目前把 GitHub API 返回的 check run 与 workflow run 原样存进 Change 日志，`attest write` 再把它们抄进交付记录；
其中 workflow run 的 `head_commit` 带提交作者与提交者的姓名和邮箱，`actor`、`triggering_actor` 带账号 login、头像与 API 地址。
设了 `KEEPSAIL_ACTOR` 也挡不住。#185 因此没有提交交付记录。

本 Change 按核验实际读取的字段做白名单，在导入时、取摘要之前选出，其余一律不存。用白名单而不是查找邮箱：GitHub 以后新增的字段也不会进入记录。

## 复现（基线 44952c4，临时仓库）

真实 Git 与真实 CLI，只替换 GitHub API。返回的 workflow run 带 `head_commit.author/committer` 邮箱和 `actor.login`：
`checks import` 后邮箱出现在 Change 日志（`events.jsonl`、`summary.json`）；`attest write` 生成的记录中邮箱 2 处、login 2 处；`attest verify` 照常通过。

## 核验需要哪些字段

合并关口离线核验 CI 结论（`core/check_conclusions.py` 的 `_verify_evidence`）：校验保留内容的摘要，再用 `ci_job_facts` 从保留的运行重新推出各 job 的事实，与记录比对。
`ci_job_facts` 只读：

- check run：`id`、`name`、`head_sha`、`status`、`conclusion`、`html_url`、`details_url`、`check_suite.id`；
- workflow run：`id`、`path`、`head_sha`、`check_suite_id`。

此外证据结构要求 `repository`（`owner/name`）。这些值都是标识符（运行 id、job 名、提交 sha、状态、check suite id）、
仓库相对路径（`path` 为 workflow 文件路径加 ref）或指向该公开仓库运行页面的 URL。`repository` 和 URL 中的 owner 是仓库标识的一部分，不是提交者的账号数据。

## 承诺

### RETAIN 只保留上述字段

CI 结论的保留证据中，每个 check run 与 workflow run 只含上节列出的字段（GitHub 返回了哪些就留哪些，`check_suite` 只留 `id`），在取摘要之前选出。
其余字段（作者、提交者、actor、头像、API 地址、仓库对象等）不进入 Change 日志，也就不进入交付记录。选择在产生 CI 记录的核心函数中完成，不依赖调用方。

### VERIFY 核验不变

记录格式与核验逻辑不变：新记录用同样的摘要校验和事实推导通过；main 上已有的、保留了原始响应的记录照样通过；保留内容事后被改仍被拒绝。

### DOCS

`docs/implementation-architecture.md` 与相关 docstring 中"保留原始 API 响应"的说法改为"保留核验所需字段"。

## 限制

- 不改写已提交的交付记录（#186 范围外）；Git 提交本身的作者信息不在范围内。
- Change 日志只追加：升级前已导入的记录不改写。导入时间早于本改动的 Change 需重新执行 `checks import`（最新一次生效）后再 `attest write`。
- 本地检查结论（`verify`）与 #187 的 `gate_bypassed` 路径不在本 Change 内。

## 文件范围（估计）

- `src/keepsail/core/check_conclusions.py`
- `src/keepsail/core/conclusion_shape.py`（仅注释）
- `src/keepsail/cli/checks.py`（仅 docstring）
- `tests/unit/core/test_check_conclusions.py`
- `tests/integration/lifecycle/test_check_conclusions_flow.py`
- `docs/implementation-architecture.md`
- `docs/plans/2026-12-20-checks-import-allowlist.md`

## 验收

- 测试：导入带作者、提交者、actor 及其他多余字段的响应后，Change 日志与生成的交付记录中都没有这些值，只有上述字段；`attest verify` 接受新记录。
- 测试：保留原始响应形式的旧记录仍被接受；改动保留字段中的任一值被拒绝。
- 用本 Change 的代码对 main 上已有交付记录所在的合并范围（如 #189）运行 `attest verify`，通过。
- 复现脚本在本 Change 上重跑：日志与记录中邮箱、login 出现 0 次。
- `PYTHONUTF8=1 CI=1` 下全量 pytest、ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
- 写交付记录前检查生成的文件不含本机路径、用户名或邮箱；发现则停止，不提交。
- 计划与代码按当前认可流程评审。本计划不授权推送与合并。
