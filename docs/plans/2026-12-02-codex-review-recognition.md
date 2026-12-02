---
change: 2026-12-02-codex-review-recognition
stage: plan
---

# 认可的评审流程从 DSH 切换为 Codex（`codex-exec-review`）

## 修订说明（修订 1）

第 1 轮计划审查（认可流程 `dsh-subagent-review`，证据 `dsh-plan-7b79de613c59-a0f37ae-20261202`）拒绝，阻塞问题 1 条，经核对属实：
导入格式漏了 `validate_evidence`（`core/approval.py`）要求的顶层字段 `version`、`kind`、`subject_id`、`decision`。
PROCEDURE 第 5 步改为完整格式。非阻塞项一并处理：试跑的元数据改为附在评审包中（rollout 文件名、哈希、其中记录的 CLI 版本、
模型、推理强度、沙箱）；评审包中的计划按提交的 blob 原样导出；只有 APPROVE/REJECT 算结论；同一对象的新结论写明
`supersedes`；`provenance.policy_digest` 取可信基线的策略摘要；命令写明在 Git Bash 中运行；区分 owner 选定的值与
"把它们写进 requirements" 这一作者设计。

## 依据

- owner 2026-12-02 决定：认可的计划评审与代码评审从 `dsh-subagent-review` 改回 Codex。
  2026-11-07 改用 DSH 的唯一原因是本机 Codex CLI 连不上后端（见 `.harness/review-recognition.yaml` 的注释）；
  这个障碍已经消失。
- owner 2026-12-02 选定：模型 `gpt-6.1-terra`，推理强度 `high`，只读沙箱；process id `codex-exec-review`、issuer `codex-exec`、
  一个全新会话即独立评审者、不设协调者。（`gpt-6.2-terra` 对本机账号不可用，
  服务端返回 "not supported when using Codex with a ChatGPT account"。）
- 2026-12-02 的试跑（不导入，只保留在 scratch）：codex-cli 0.172.0，`codex exec -s read-only -m gpt-6.1-terra
  -c model_reasoning_effort="high"`，约 40 s 完成；只读沙箱拒绝了写入；`git show`、`git cat-file`、`git status` 均可用；
  回答以 SUBJECT/COMMIT/DECISION 三行结束；rollout 日志在 `<CODEX_HOME>/sessions/YYYY/MM/DD/rollout-*-<thread_id>.jsonl`，
  文件名中的 id 与 `--json` 输出首行的 `thread_id` 一致；rollout 中的 `session_meta` 记录了 `cli_version`，`turn_context`
  记录了模型、推理强度与沙箱。这些元数据（不含账号标识）附在本计划的评审包中。
- 改认可流程是风险边界变化（`core/risk_boundary.py`）：计划声明 `RISK-BOUNDARY` 承诺，owner 执行 `keepsail policy accept`。
  #159 已由 `2026-11-27-git-subprocess-cost` 解决，`2026-11-29-restore-serial-pytest` 按此路径改过必需检查。

## 承诺

### PROCESS 认可的流程

`.harness/review-recognition.yaml` 的 `process` 改为（格式仍是 `review-recognition/v1`，其余字段不变）：

- `id: codex-exec-review`，`version: codex-exec-review/v1`，`issuers: [codex-exec]`，`kinds: [plan, code]`，
  `evidence_forms: [json]`；
- `requirements.execution`：`boundary: outside-keepsail-core`、`invoker: implementation-agent`（不变），
  `reviewer: independent-codex-exec-session`、`transport: one-fresh-codex-exec-session-per-review`、
  `model: gpt-6.1-terra`、`reasoning_effort: high`、`sandbox: read-only`；
- `subject`、`retention`、`non_approval`、`retry` 不变：冻结的评审对象；保留对象标识、原始结论、来源与明确的
  approve/reject；执行失败、空结果、跳过都不算批准；阻塞问题修复后重审；
- `owner_recognition`：`id: owner-recognition-2026-12-02-codex-exec`、`recorded_on: "2026-12-02"`，其余字段不变；
- 文件头注释追加 2026-12-02 的一段，说明替换的原因与出处；
- `policy_digest` 按 `recognition_policy_digest` 重算（候选值 `877023bf76001c1d6c59a96adbee0c644125103e3979e408c7162e617f7cedff`）。

模型、推理强度和沙箱的取值由 owner 选定；把它们写进 `requirements`（因而以后换模型也是风险边界变化，由 owner 执行
`policy accept`）是作者的设计，owner 在 `policy accept` 前逐项确认。
keepsail 核心照旧不解释 `requirements`，只把它纳入策略摘要。

### PROCEDURE 运行与保留方式

这是认可流程的执行约定，由实施 agent 在 keepsail 之外执行，keepsail 不启动评审者：

1. **冻结对象**：先提交，评审包放在 `.harness/scratch/<slug>/<plan|code>-review-N/`，含 `manifest.json`
   （change、subject id、commit、各输入文件的 SHA-256，上一轮的 evidence_id 与决定）。评审包内容与 DSH 时相同
   （计划评审：候选计划、修订 diff、上一轮原文、owner 任务说明、产品文档；代码评审：已批准计划、实施 diff、
   code subject、验证摘要、实施记录、上一轮原文）。
2. **运行**：每次评审启动一个全新的会话，不复用、不 resume、不 fork：
   在 Git Bash 中运行 `codex exec -s read-only -m gpt-6.1-terra -c model_reasoning_effort="high" --json -o <包>/last-message.txt -C <仓库> - < <包>/review-prompt.txt > <包>/codex-events.jsonl`。
   不加 `--ephemeral`（需要 rollout 日志），不加任何绕过沙箱或确认的参数。没有中间协调者：这个会话本身就是独立评审者，
   只接收评审包与提示词，读不到实施 agent 的上下文。提示词要求它按冻结的提交读仓库（`git show`/`git cat-file`），
   对照产品文档判断，并在回答末尾恰好给出三行：`SUBJECT: <subject id>`、`COMMIT: <commit>`、`DECISION: APPROVE` 或
   `DECISION: REJECT`。
3. **判定是否有结论**：进程退出码非 0、出现 `turn.failed`、`last-message.txt` 为空、末尾三行缺失、出现多于一行 DECISION、
   DECISION 不是 `APPROVE` 或 `REJECT`、SUBJECT 或 COMMIT 与 manifest 不符、rollout 的 `turn_context` 中模型、推理强度或沙箱
   与认可策略不符，都视为没有结论：不导入，记下原因后重新运行一个新会话。实施 agent 不改写、
   不补充、不替评审者解释结论。
4. **保留**：`review-artifacts/<slug>/<plan|code>-review-N/` 下保存 `response.txt`（`last-message.txt` 原样）与
   `verdict.json`（subject、commit、决定行、thread_id、CLI 版本、模型、推理强度、沙箱、rollout 路径的 `<CODEX_HOME>`
   相对形式及其 SHA-256、response 的 SHA-256、manifest 的 SHA-256）。rollout 原文留在本机 `<CODEX_HOME>` 下，
   证据中只记路径形式和哈希，不写绝对路径、用户名或邮箱。
5. **导入**：`keepsail review import <change> --evidence -`，证据对象的顶层字段：
   - `version: review-evidence/v1`；
   - `evidence_id: codex-<plan|code>-<subject 前 12 位>-<head 前 7 位>-<YYYYMMDD>`；
   - `kind: plan` 或 `code`（与评审包一致）；`subject_id`：回答中 SUBJECT 行的值（须等于 manifest）；
   - `decision: approve` 或 `reject`：由 DECISION 行映射；
   - `process: {id: codex-exec-review, version: codex-exec-review/v1}`，`issuer: codex-exec`，`form: json`；
   - 同一对象已有导入的结论时（例如修复后重审），加 `supersedes: <上一条 evidence_id>`；
   - `provenance` 含 policy_digest（导入时可信基线上的认可策略摘要，合并后即 `877023bf…`）、change_id、reviewer_kind `independent_codex_exec_session`、cli_version、model、
   reasoning_effort、sandbox、thread_id、rollout 路径形式与 SHA-256、invoker、transport；
   `original_evidence` 含决定行、commit、`response_verbatim`、response 与 manifest 的 SHA-256。

### ONLY 只改这一项

除 `.harness/review-recognition.yaml` 外，不改必需检查（`.harness/verification.yaml`）、知识认可策略、产品代码、测试与文档。
`src/keepsail/adapters/reviewer/codex_cli.py` 等旧的评审者适配代码不动，本流程不使用它们。

### RISK-BOUNDARY 风险边界声明

本 Change 修改认可的评审流程：`.harness/review-recognition.yaml` 的 process 从 `dsh-subagent-review`（issuer `dsh-subagent`）
换为 `codex-exec-review`（issuer `codex-exec`），`requirements.execution` 的评审者描述随之改变并新增 transport、model、
reasoning_effort、sandbox，owner_recognition 改为 2026-12-02 的记录，policy_digest 随之改变。必需检查不变。
owner 看过逐项变化后执行 `keepsail policy accept 2026-12-02-codex-review-recognition`；作者不代为执行。

## 本 Change 按旧义务交付

- 生效的认可策略取自可信基线，所以本 Change 的计划评审与代码评审仍由 `dsh-subagent-review` 完成并导入。
- 合并前不导入任何 Codex 评审作为认可证据。合并后，从下一个 Change 起由 `codex-exec-review` 评审。
- 2026-12-02 的试跑只是传输检查，不是本 Change 的评审，不导入。

## 风险

- 单一会话没有 DSH 的"协调者 + 子代理"两层，评审者的独立性来自全新会话与只收评审包；结论真实性由 rollout 日志哈希追溯。
  本地环境是 owner 自己的，不针对本地伪造设计机制。
- `gpt-6.1-terra` 不在本机模型列表中最新一档；这是 owner 的选择。将来换模型需另开风险边界 Change。
- Codex 的用户配置（`~/.codex/config.toml`）照常加载；模型、推理强度、沙箱在命令行写死，不受其影响。

## 文件范围（估计）

- `.harness/review-recognition.yaml`
- `docs/plans/2026-12-02-codex-review-recognition.md`

## 验证

- `git diff` 对 `.harness/review-recognition.yaml` 只显示上述 PROCESS 的变化。
- 候选策略能被 `review-recognition/v1` 解析器读取，`policy_digest` 与内容一致；从可信基线到候选的风险边界比较只显示
  认可流程变化，必需检查无差异。
- `keepsail knowledge check`、`keepsail doc check` 通过。
- `keepsail verify` 通过；认可的 `dsh-subagent-review` 批准冻结的代码对象。
- owner 执行 `policy accept` 之后 `done` 通过，`attest verify --base origin/main --head HEAD` 通过。
- 本计划不授权推送与合并；开 PR 前先征得 owner 同意。
