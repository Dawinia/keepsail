---
change: 2026-11-29-reject-local-paths
stage: plan
---

# 评审证据不再要求保留原件（#144）

关联：#144（G4）、PR #163。基线：main `7f34051`。本文取代同名的旧计划，目标与范围不变，按当前 main 重写。

## 为什么重新开始

- 旧计划由 `dsh-subagent-review` 批准，main 现在只认可 `codex-exec-review`；运行记录也已换成每个 Change 一份日志，旧的单一日志
  不迁移。owner 2026-12-16 同意用上一版 keepsail 放弃旧 Change，再用同一个 slug 重新开始。旧的评审记录只留在本地旧日志里，
  不作为本次的依据。
- **披露：分支上已有旧计划下完成的实现提交，早于本计划的批准。** 合入 main 时，两个冲突文件
  （`.harness/review-recognition.yaml`、`docs/implementation-architecture.md`）先取 main 的版本；其余文件自动合并，已含旧实现。
  代码评审覆盖相对 main 的全部差异，不沿用旧结论。

## 修订说明（修订 1，2026-12-16）

代码评审 `codex-code-4600e35d192d-56a3f58-20261216` 拒绝：验收写着提交中没有邮箱，而每个 Git 提交都带作者邮箱，署名行也带地址，
这条标准按字面无法满足。它本意是约束写进公开内容的文字。owner 同意改为不含 Git 作者信息和署名行。同时处理两条非阻塞意见：
DOC 增加 `docs/limitations.md`；"问题"一节更准确地说明原件的作用。核心行为、策略、风险边界与不做的事都不变。

## 问题

`core/approval.py` 的 `validate_evidence` 要求评审证据的 `original_evidence` 非空，认可策略也写着
`retention.original_evidence: required`。导入者为满足它，把评审原文、会话日志位置、工作目录整段抄进证据，这些内容随
attestation 进入公开仓库，其中有本机路径和用户名。

原件的内容不参与实质判断：门禁和合并判定用的是 subject、决定、process、issuer 和 provenance；`original_evidence` 在评审证据中只被检查
是否非空，`engineering/value_report.py` 明确不解析它。它随整条证据计入证据摘要，所以已绑定证据里的原件不能改写，本 Change 也不改写。证据由 agent 组装，按 `p-owner-env-not-adversary` 不做防伪，
原件也就不增加保证。owner 因此决定去掉这个要求，而不是检测或脱敏路径（2026-11-29 决定，2026-12-16 确认目标不变）。

## 承诺

### EVIDENCE 核心不再要求原件

`validate_evidence` 不再检查 `original_evidence`：缺失、为空或存在都通过；存在时原样保存，不检测、不改写。其他字段的检查不变。
这只放宽、不收紧，历史证据仍然有效。

### POLICY 认可策略只去掉这一条

`.harness/review-recognition.yaml` 删除 `requirements.retention.original_evidence`，在文件头加一条有日期的说明，
`policy_digest` 重算为 `610b3531ebf8caecb1ac8daa3eb86b4b51660c5d0beff1414fb2059eef1c3f99`。`codex-exec-review` 的其余配置，
包括 `owner_recognition`，全部不变。从下一个 Change 起，`2026-12-02-codex-review-recognition` 计划 PROCEDURE 中关于
`original_evidence` 内容的约定不再是必需。

### RISK-BOUNDARY 风险边界声明

本 Change 修改已启用的认可策略：plan 和 code 两类评审的 `requirements.retention.original_evidence` 从 `required` 变为不存在，
`policy_digest` 随之改变。必需检查不变。由 owner 看过逐项差异后执行
`keepsail policy accept 2026-11-29-reject-local-paths`，实施者不代为执行。

### GUIDE 评审协议

Claude Code 与 Codex 的评审协议模板第 2 步改为：结论标明当前 subject、明确的决定和 provenance；不把评审原文、会话日志、工作目录
或其他本机位置抄进证据，引用文件用仓库相对路径或标识符。根目录 `AGENTS.md` 和
`examples/demo-openspec-claude/AGENTS.md` 的同一段一致。

### DOC 文档

`docs/concepts.md`、`docs/getting-started.md`、`docs/implementation-architecture.md`、`docs/adapters/claude-code.md`、
`docs/adapters/codex.md`、`docs/limitations.md` 中关于评审证据"保留原件"的说法改为与 EVIDENCE、GUIDE 一致；前五份说明不抄本机位置是
指引，keepsail 不检查。
`docs/implementation-architecture.md` 保留 main 对 attestation/v4 的全部说明。

### LIMITS 不做

- 不检测、不拒绝、不脱敏本机路径；不加 verify、CI 或 attestation 检查；使用方自愿附带原件时，本机信息仍可能进入仓库。
- 不改写已有 attestation 和历史文件。
- 不改知识认可证据（`core/knowledge.py` 的 `knowledge-evidence/v1`），它是另一套格式，仍要求原件。
- 不处理 `gate_bypassed` 事件里的绝对路径，另开 Change。
- 不处理 issue 中的 B37。

## 本 Change 按旧义务交付

生效的策略和校验取自可信基线，仍要求原件非空，所以本 Change 自己的评审证据带 `original_evidence`，内容只有决定行、提交、
回答与评审包清单的 SHA-256，不含回答原文；provenance 保留会话标识和会话日志的 SHA-256，不写日志位置。
回答原文留在本地评审包里。这是 owner 2026-12-16 同意的做法。

## 验收

- `tests/unit/core/test_approval.py`：原件缺失、为空、存在时都通过，存在时原样保留；未知版本仍失败。
- `tests/integration/lifecycle/test_evidence_without_original.py`：计划和代码评审证据都不带原件，走完交付并通过
  `attest verify`。它改用 main 现有的 Change 日志读取接口。
- `tests/integration/lifecycle/test_plan_authority.py`：格式错误的用例改为缺 `provenance`，期待的错误文字随之更新，仍被拒绝。
- `tests/unit/adapters/test_claude_code.py`、`tests/unit/adapters/test_codex.py`：协议含新指引，不再含 "original evidence"。
- 相对基线的策略差异只有 POLICY 所列内容；必需检查无差异。
- `keepsail knowledge check`、`keepsail doc check`、`keepsail verify` 通过；必需检查的结论从候选提交的 CI 导入。
- 相对基线的文件改动、提交消息正文、PR 描述和新 attestation 中没有本机路径、本机用户名或邮箱。Git 的作者与提交者信息，以及
  `Co-Authored-By` 署名行，不在此列。

## 范围（估计）

`.harness/review-recognition.yaml`、`AGENTS.md`、`examples/demo-openspec-claude/AGENTS.md`、本计划、上述六份文档、
`src/keepsail/core/approval.py`、`src/keepsail/adapters/agent/claude_code.py`、`src/keepsail/adapters/agent/codex.py`、
上述五个测试文件和 `tests/integration/lifecycle/policy_repo.py`。

推送前先征得 owner 同意；实施者不合并 PR。
