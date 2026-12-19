---
change: 2026-12-20-checks-import-allowlist
stage: plan
---

# checks import 只记录仓库内容和 GitHub 分配的标识（#186）

关联 #186，基线 main 44952c4。

## 目的

交付记录（attestation）提交到公开仓库。被记录的值只能是仓库相对路径、标识符或摘要，不能有本机路径、用户名或邮箱。
这条要求管的是 keepsail 从仓库之外带进公开记录的东西。CI 结论中每个值的来源只有三类：

1. **仓库自己已提交的内容**：可信基线检查定义中的 job 名与 workflow 文件路径、被检查提交的 sha、仓库标识 `owner/name`。它们已经公开，记录它们不增加暴露；其中写了什么由仓库作者负责，与 Git 提交中的作者信息一样不在 keepsail 的职责内。
2. **GitHub 分配的标识**：运行 id、check suite id、`status`/`conclusion` 枚举、GitHub 生成的运行页 URL（`html_url`）。
3. **GitHub 附带的其他一切**：作者、提交者、actor、头像、API 地址、检查产生方填写的 `details_url`、分支 ref、与本检查无关的运行等。

只记录第 1、2 类；第 3 类一律不进入 Change 日志，也就不进入交付记录。用这条边界而不是查找邮箱：GitHub 以后新增的字段也属于第 3 类。

## 问题与复现

`checks import` 把 GitHub API 返回的 check run 与 workflow run 原样存进 Change 日志，`attest write` 再抄进交付记录；设了 `KEEPSAIL_ACTOR` 也挡不住。#185 因此没有提交交付记录。
基线 44952c4 上用临时仓库复现（真实 Git 与 CLI，只替换 GitHub API）：`checks import` 后作者邮箱出现在 Change 日志（`events.jsonl`、`summary.json`）；生成的交付记录中邮箱 2 处、actor login 2 处；`attest verify` 照常通过。

## 核验读取的内容

合并关口离线核验 CI 结论（`core/check_conclusions.py` 的 `_verify_evidence`）：校验保留内容的摘要，再用 `ci_job_facts` 从保留的运行重新推出各 job 的事实并与记录比对。
它只采用名称在定义的 job 列表中、`head_sha` 等于被检查提交、并属于定义中那个 workflow 的运行，只读 check run 的 `id`、`name`、`head_sha`、`status`、`conclusion`、`html_url`（缺失时 `details_url`）、`check_suite.id`，
workflow run 的 `id`、`path` 中 `@` 之前的部分、`head_sha`、`check_suite_id`。这些除 `details_url` 和 ref 外都属于第 1、2 类；GitHub 的运行总有 `html_url`。

## 承诺

### RETAIN 第 3 类不进 Change 日志

产生 CI 记录时，在取摘要之前只留下核验用得到的运行，以及其中属于第 1、2 类的值；第 3 类全部去掉，包括 `details_url` 和 workflow 路径中的 ref。
选择在产生 CI 记录的核心函数中完成，不依赖调用方。对真实的 GitHub 响应，从保留内容推出的 job 事实与从完整响应推出的相同。

### VERIFY 核验不变

记录格式与核验逻辑不变：新记录通过；main 上已有的、保留了原始响应的记录照样通过；保留内容事后被改仍被拒绝。

### DOCS

`docs/implementation-architecture.md` 与相关 docstring 中"保留原始 API 响应"的说法改为本节的边界。

## 限制

- 不改写已提交的交付记录；Git 提交本身的作者信息不在范围内（#186）。
- 第 1 类内容的措辞由仓库作者负责，keepsail 不审查。
- Change 日志只追加：升级前已导入的记录不改写，`verify` 也会照原样携带它们。导入早于本改动的 Change 需重新执行 `checks import`（最新一次生效）后再 `attest write`。
- 本地检查结论与 #187 的 `gate_bypassed` 路径不在本 Change 内。

## 文件范围（估计）

- `src/keepsail/core/check_conclusions.py`
- `src/keepsail/core/conclusion_shape.py`（仅注释）
- `src/keepsail/cli/checks.py`（仅 docstring）
- `tests/unit/core/test_check_conclusions.py`
- `tests/integration/lifecycle/test_check_conclusions_flow.py`
- `docs/implementation-architecture.md`
- `docs/plans/2026-12-20-checks-import-allowlist.md`

## 验收

- 测试：导入的响应带第 3 类数据（作者、提交者、actor、头像与 API 地址、含邮箱的 `details_url`、含邮箱的 ref、无关运行及其中的个人数据）；之后 Change 日志与生成的交付记录中都没有这些值，`attest verify` 接受新记录。
- 测试：对真实形状的响应，保留内容推出的 job 事实与完整响应推出的相同。
- 测试：保留原始响应形式的旧记录仍被接受；改动保留内容中的任一值被拒绝。
- 测试：Change 先有旧形式的 CI 记录，`verify` 携带它；重新 `checks import` 后再 `verify`，携带的是新形式。
- 用本 Change 的代码对 main 上已有交付记录所在的合并范围（如 #189）运行 `attest verify`，通过。
- 复现脚本在本 Change 上重跑：日志与记录中邮箱、login 出现 0 次。
- `PYTHONUTF8=1 CI=1` 下全量 pytest、ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
- 写交付记录前检查生成的文件不含本机路径、用户名或邮箱；发现则停止，不提交。
- 计划与代码按当前认可流程评审。本计划不授权推送与合并。
