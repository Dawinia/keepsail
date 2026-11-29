---
change: 2026-11-29-reject-local-paths
stage: plan
---

# 评审证据不再要求保留原件

关联：#144（G4）。本 Change 按负责人 2026-11-29 的决定替换 issue 中"第一个 Change"的做法（拒绝本机路径、
外部原件形式、新 attestation 检查），改为从来源上去掉原件要求。B37 不在本 Change 内。

## 复现（2026-11-29，基线 `e68db79`）

- 在临时仓库中用 `tests/integration/lifecycle/policy_repo.py` 的 `PolicyRepo` 走到 `AWAITING_PLAN_REVIEW`，
  导入一条 plan 评审证据，在 `original_evidence` 和 `provenance` 中放入盘符、home 目录、UNC、波浪号和越出仓库的
  相对路径。`review import` 返回 0，`review_evidence_imported` 事件原样保存全部字符串，之后被复制进提交的
  attestation。
- 对 main 的一次性盘点（脚本未入库）：`.harness/attestations/` 共 87 个文件，47 个含本机绝对路径，其中 42 个含
  带用户名的 home 目录路径；其他已提交文件中 25 个含 home 目录路径。issue 记录的是 86 / 37 / 29，两次的匹配定义
  不同，issue 的脚本没有保留，不逐项对账。
- 主要来源是评审证据的 `original_evidence`：外部评审原文（例如工作目录行）、会话日志位置等被整段复制进去。

## 依据：原件不参与任何判断

- 评审证据中，门禁和合并判定使用的是 `evidence_id`、`kind`、`subject_id`、`decision`、`process`、`issuer`
  和 `provenance`（含 `policy_digest`、`change_id`）。`original_evidence` 只在
  `src/keepsail/core/approval.py` 的 `validate_evidence` 中被检查是否非空；`engineering/value_report.py`
  明确不解析它。
- 认可策略 `.harness/review-recognition.yaml` 的 `process.requirements.retention.original_evidence: required`
  是不透明要求，核心只把它纳入 `policy_digest`，不解读。
- 证据由 agent 组装，按"本机环境属于负责人、不做防伪"的信任模型，原件不能证明认可；评审意见和修订过程
  已经在 git 提交历史中可查。保留原件不增加任何保证，却把本机信息带进公开仓库。

## 承诺

### EVIDENCE 核心不再要求原件

`validate_evidence` 删除"必须保留原件"的检查。`original_evidence` 变为可选：缺失、为空或存在都通过；
存在时按原样保存，不检测、不改写。其他字段的检查不变。历史证据仍然有效（只放宽，不收紧），
回放、恢复和 attestation 校验共用的这个函数因此对已有历史没有影响。知识证据
（`core/knowledge.py` 的 `knowledge-evidence/v1`、`core/knowledge_checkpoint.py`）是另一套格式，不改。

### POLICY 认可策略去掉原件要求

`.harness/review-recognition.yaml` 删除 `requirements.retention.original_evidence: required` 这一行，
在文件头注释中加一条 2026-11-29 的说明：负责人决定评审证据不再保留原件，来源是本 Change。
其余字段不变，`policy_digest` 按 `recognition_policy_digest` 重新计算并写回。

### RISK-BOUNDARY 风险边界声明

本 Change 修改已启用的认可策略：唯一的差异是 `dsh-subagent-review` 的
`requirements.retention.original_evidence`（`required` → 删除），以及随之变化的 `policy_digest`。
必需检查和 `verification.yaml` 不变。v1 的义务按 kind 展开，因此 `policy accept` 会列出 plan 和 code 两行
retention 差异。负责人看过逐项差异后，在设置了 `KEEPSAIL_ACTOR=maintainer` 的环境中执行
`keepsail policy accept 2026-11-29-reject-local-paths`；作者不代为执行。必须先设置这个变量：acceptance 事件的
actor 来自 `resolve_identity`（未设置时取 git 邮箱），会复制进提交的 v3 attestation；重复执行同一 acceptance
是幂等的，复用已有事件，事后无法替换。

### GUIDE 评审协议

`src/keepsail/adapters/agent/claude_code.py` 和 `src/keepsail/adapters/agent/codex.py` 的评审协议第 2 步改为：
结论须标明当前 subject、明确的决定和 provenance；不要把评审原文、会话日志、工作目录或其他本机位置复制进
证据，provenance 中的引用使用仓库相对路径或标识符。重新渲染根目录 `AGENTS.md`，
`examples/demo-openspec-claude/AGENTS.md` 中的同一段同步修改。

### DOC 文档

`docs/concepts.md`、`docs/getting-started.md`、`docs/implementation-architecture.md`、
`docs/adapters/claude-code.md`、`docs/adapters/codex.md` 中"保留原件"的表述改为与 EVIDENCE、GUIDE 一致。

### TESTS 测试

- `tests/unit/core/test_approval.py`：原件缺失、为空时 `validate_evidence` 通过；未知版本仍失败。
- `tests/integration/lifecycle/test_plan_authority.py`：`malformed-evidence` 用例改为删除 `provenance`
  （仍应被判为格式错误）；新增一个用例：不带 `original_evidence` 的评审证据经 `review import` 后计划获批。
- `tests/unit/adapters/test_claude_code.py`：断言评审协议含"不复制本机位置"的指引，不再断言 "original evidence"；
  codex 模板有对应测试时同样更新。
- 新增 `tests/integration/lifecycle/test_evidence_without_original.py`：用 `PolicyRepo` 走完整交付，计划评审和
  代码评审证据都不带 `original_evidence`，`done` 写出 attestation 后 `attest verify` 通过。需要时给
  `tests/integration/lifecycle/policy_repo.py` 的证据构造加一个省略原件的参数，默认行为不变。

### IDENTITY 身份与发布内容

本 Change 的事件 actor 使用 `KEEPSAIL_ACTOR=maintainer`，包括负责人执行的 `policy accept`（见 RISK-BOUNDARY）；
`done` 之后检查 attestation 中所有 actor 都不是邮箱。提交、PR 描述和 issue 评论在发布前人工检查，
不含本机路径、用户名或邮箱。

### OUT 不做

- 不做本机路径检测、拒绝或脱敏；不加 verify、CI 或 attestation 检查；
- 不改写已有 attestation 和其他历史证据文件（`docs/evidence/`、`docs/knowledge-pilot/` 等）中的本机路径，只在 issue 评论中说明；
- 不改 `verification_runner.py` 的 `output_path`；
- 不改知识证据格式；
- B37。

## 本 Change 按旧义务交付

- 生效的认可策略取自可信基线，仍要求原件；合并闸门从基线安装的校验器仍检查原件非空。
  因此本 Change 自己的计划评审和代码评审证据继续带非空 `original_evidence`（评审子代理的最终回复，
  其中没有本机路径）。新规则从下一个 Change 起生效。
- 计划评审与代码评审由认可的 `dsh-subagent-review` 完成并导入。

## 风险

- 放宽后，不带原件的证据也能导入。门禁判断不读原件，因此授权结果不变；认可仍由 process、issuer、
  `policy_digest` 和 subject 绑定决定。
- 使用方若仍自愿附带原件，本机信息仍可能进入仓库；本 Change 只通过指引减少来源，不做强制。

## 文件范围（估计）

- `.harness/review-recognition.yaml`
- `AGENTS.md`、`examples/demo-openspec-claude/AGENTS.md`
- `docs/plans/2026-11-29-reject-local-paths.md`
- `docs/concepts.md`、`docs/getting-started.md`、`docs/implementation-architecture.md`、`docs/adapters/claude-code.md`、`docs/adapters/codex.md`
- `src/keepsail/core/approval.py`
- `src/keepsail/adapters/agent/claude_code.py`、`src/keepsail/adapters/agent/codex.py`
- `tests/unit/core/test_approval.py`、`tests/integration/lifecycle/test_plan_authority.py`、
  `tests/unit/adapters/test_claude_code.py`、`tests/unit/adapters/test_codex.py`、
  `tests/integration/lifecycle/test_evidence_without_original.py`、`tests/integration/lifecycle/policy_repo.py`

## 验证

- 从可信基线到候选的策略差异只有 `requirements.retention.original_evidence` 和 `policy_digest`；必需检查无差异。
- 上述测试通过；`keepsail decision check`、`keepsail doc check` 通过。
- `keepsail verify`（旧必需检查，运行前征得负责人确认没有其他 verify 在跑）通过；认可的代码评审批准冻结的代码对象。
- 负责人在 `KEEPSAIL_ACTOR=maintainer` 下 `policy accept` 之后 `done` 通过，attestation 中没有邮箱形式的 actor，`attest verify --base origin/main --head HEAD` 通过。
- 开 PR，不合并。
