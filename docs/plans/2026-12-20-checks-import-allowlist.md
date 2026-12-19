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

本 Change 只保留核验实际用到的运行和字段，并且每个保留值都属于可列举的一类（id、提交 sha、仓库内容中的名称或路径、GitHub 枚举、GitHub 生成的运行页 URL、仓库标识），在导入时、取摘要之前选出。用白名单而不是查找邮箱：GitHub 以后新增的字段也不会进入记录。

## 复现（基线 44952c4，临时仓库）

真实 Git 与真实 CLI，只替换 GitHub API。返回的 workflow run 带 `head_commit.author/committer` 邮箱和 `actor.login`：
`checks import` 后邮箱出现在 Change 日志（`events.jsonl`、`summary.json`）；`attest write` 生成的记录中邮箱 2 处、login 2 处；`attest verify` 照常通过。

## 核验需要哪些字段

合并关口离线核验 CI 结论（`core/check_conclusions.py` 的 `_verify_evidence`）：校验保留内容的摘要，再用 `ci_job_facts` 从保留的运行重新推出各 job 的事实，与记录比对。
`ci_job_facts` 只读：

- check run：`id`、`name`、`head_sha`、`status`、`conclusion`、`html_url`、`details_url`（仅在没有 `html_url` 时）、`check_suite.id`；
- workflow run：`id`、`path`（只用 `@` 之前的 workflow 文件路径）、`head_sha`、`check_suite_id`。

它只采用名称在检查定义的 job 列表中、`head_sha` 等于被检查提交、并且属于定义中那个 workflow 的运行。证据结构另要求 `repository`（`owner/name`）。

## 承诺

### RETAIN 只保留核验需要的运行和字段，每个值都可归类

CI 结论的保留证据在取摘要之前选出，选择在产生 CI 记录的核心函数中完成，不依赖调用方。核验能用到的运行才保留：
check run 的名称在定义的 job 列表中、`head_sha` 等于被检查提交；workflow run 的 workflow 文件路径等于定义中的 workflow、`head_sha` 等于被检查提交。
每个保留的运行只含下列值，每个值都属于一类：

| 字段 | 值的类别 |
|---|---|
| check run `id`、`check_suite.id`；workflow run `id`、`check_suite_id` | GitHub 分配的整数 id；不是整数则不保留 |
| `head_sha` | 被检查提交的 sha |
| check run `name` | 可信基线检查定义中的 job 名（仓库内容） |
| workflow run `path` | 定义中的 workflow 文件路径（仓库相对路径）；去掉 `@` 之后的 ref |
| `status`、`conclusion` | GitHub 规定的枚举值；不在其中的值不保留，按"无结论"处理 |
| check run `html_url` | GitHub 为该运行生成的页面 URL，含仓库标识与运行 id |
| `repository` | 仓库标识 `owner/name` |

`details_url` 由检查的产生方填写，可以指向任意地址，不保留；GitHub 的运行总有 `html_url`。其余字段（作者、提交者、actor、头像、API 地址、仓库对象、ref 等）都不进入 Change 日志，也就不进入交付记录。
对真实的 GitHub 响应，从保留内容推出的 job 事实与从完整响应推出的相同。`repository` 与 URL 中的 owner 是仓库标识的一部分，不是提交者的账号数据。

### VERIFY 核验不变

记录格式与核验逻辑不变：新记录用同样的摘要校验和事实推导通过；main 上已有的、保留了原始响应的记录照样通过；保留内容事后被改仍被拒绝。

### DOCS

`docs/implementation-architecture.md` 与相关 docstring 中"保留原始 API 响应"的说法改为"保留核验所需的字段"。

## 限制

- 不改写已提交的交付记录（#186 范围外）；Git 提交本身的作者信息不在范围内。
- Change 日志只追加：升级前已导入的记录不改写，`verify` 也会照原样携带它们。导入早于本改动的 Change 需重新执行 `checks import`（最新一次生效）后再 `attest write`。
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

- 测试：导入的响应在被排除的字段中带作者、提交者、actor 数据，在 `details_url`、workflow `path` 的 ref、不匹配的运行（其他名称、其他提交、其他 workflow）、非整数 id、枚举外的 `status`/`conclusion` 中带邮箱、用户名或本机路径；之后 Change 日志与生成的交付记录中都没有这些值，每个保留值属于上表的一类，`attest verify` 接受新记录。
- 测试：对代表性的真实形状响应，保留内容推出的 job 事实与完整响应推出的相同。
- 测试：保留原始响应形式的旧记录仍被接受；改动保留字段中的任一值被拒绝。
- 测试：Change 先有旧形式的 CI 记录，`verify` 携带它；重新 `checks import` 后再 `verify`，携带的是新形式。
- 用本 Change 的代码对 main 上已有交付记录所在的合并范围（如 #189）运行 `attest verify`，通过。
- 复现脚本在本 Change 上重跑：日志与记录中邮箱、login 出现 0 次。
- `PYTHONUTF8=1 CI=1` 下全量 pytest、ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
- 写交付记录前检查生成的文件不含本机路径、用户名或邮箱；发现则停止，不提交。
- 计划与代码按当前认可流程评审。本计划不授权推送与合并。
