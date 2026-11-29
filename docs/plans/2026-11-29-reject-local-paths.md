---
change: 2026-11-29-reject-local-paths
stage: plan
---

# 拒绝在导入的评审证据和新 attestation 中出现本机路径

关联：#144（G4）的"第一个 Change"。B37（未合入 main 的提交引用）不在本 Change 内。

## 复现（2026-11-29，基线 `e68db79`）

- 在临时仓库中用 `tests/integration/lifecycle/policy_repo.py` 的 `PolicyRepo` 走到 `AWAITING_PLAN_REVIEW`，
  导入一条 plan 评审证据：`original_evidence` 里放了盘符绝对路径、home 目录路径、UNC 路径、波浪号路径、
  以上级目录开头、越出仓库的相对路径，`provenance.subject_manifest` 里放了另一个盘符路径。
  `review import` 返回 0，`review_evidence_imported` 事件原样保存了全部字符串。
  原因与 issue 一致：`src/keepsail/core/approval.py` 的 `validate_evidence` 只要求 `original_evidence` 非空。
- 对当前 main 做一次性盘点（脚本未入库）：`.harness/attestations/` 共 87 个文件，47 个含本机绝对路径，
  其中 42 个含带用户名的 home 目录路径；其他已提交文件中 25 个含 home 目录路径
  （`docs/evidence/knowledge-cli-pilot/`、`docs/evidence/stable-knowledge-impact/`、`docs/knowledge-pilot/acceptance.md`、
  4 个计划文档）。issue 记录的是 attestation 86 个中 37 个、其他文件 29 个且含 2 个计划文档。issue 的盘点脚本
  没有保留，两次的匹配定义不同（本次 attestation 一侧更宽，含 POSIX 临时目录等；其他文件一侧只数 home 目录路径），
  attestation 总数的差异来自之后新增的一个文件，其余差异无法逐项对账。DOC 会写明本次使用的定义和数字，
  不沿用 issue 的数字。
- 仍在产生路径的来源：
  1. 外部评审证据：最近一次 attestation（`v3/2026-11-29-restore-serial-pytest.jsonl`）的评审原文里仍有工作目录的盘符路径；
  2. `verification_failed` 事件：`src/keepsail/sensors/verification_runner.py` 的 `make_verification_event`
     把 `failed_checks[].output_path` 写成绝对路径（`--json` 数据块已经用 `_repo_relative` 转成相对路径，事件没有）；
  3. 计划正文被原样复制进 approval subject。
  旧的内置 reviewer 运行记录（`runs[].invocation.*`、`contract_path`）已无写入方：`src/` 中只有读取方，
  `engineering/review_runs.py` 读取 `invocation`，`engineering/value_report.py` 遍历 `runs` 但不读 `invocation`。

## 证据引用模型

提交进仓库的证据中，每个引用只能是以下之一：

1. 仓库相对路径；
2. Git 对象（提交或 blob OID）；
3. 未保留在仓库中的外部对象，只记标识和摘要，不记位置：
   `{"kind": ..., "identifier": ..., "sha256": ..., "retained_in_repo": false}`。
   负责人 2026-11-26 已确认这种形式满足 `retention.original_evidence: required`。

## 承诺

### DETECT 本机路径判定

新增 `src/keepsail/core/evidence_references.py`，提供一个纯函数，遍历 JSON 值中的每个字符串（含对象的键），
返回发现的位置（JSON pointer）和类别，不返回字符串本身。规则是 fail-closed 的：凡是写法上是绝对路径或越出仓库的
相对路径都算，不按根目录清单放行。类别：

- 盘符路径：一个字母、冒号、正斜杠或反斜杠，且前面不是字母或数字（URL 的协议部分因此不会命中）；
- UNC 路径：两个反斜杠后跟主机名和反斜杠；
- file URL：协议名 file、冒号、斜杠，且协议名前面不是字母、数字或协议名允许的符号。只提到协议名而后面没有
  冒号加斜杠的文字不算；
- home 目录：波浪号后直接跟分隔符，或 HOME、USERPROFILE、HOMEPATH 环境变量写法后跟分隔符；
- POSIX 绝对路径：在字符串开头或空白、引号、反引号、括号、等号、逗号、冒号、分号、竖线之后，一个斜杠后紧跟
  路径段字符（字母、数字、点、下划线、波浪号、连字符）。不限根目录，单段也算（例如斜杠命令）。
  唯一的固定例外是空设备 `/dev/null`。URL 不会命中：协议后的冒号之后是第二个斜杠；主机名后的斜杠前面是普通字符。
  反引号包住的两个标识符之间的斜杠不会命中，因为斜杠后紧跟的是反引号而不是路径段字符；
- 越出仓库：字符串中任何不含空白的片段，反斜杠换成斜杠、按 POSIX 规范化后以上级目录开头即命中，
  正文中的片段也算。

这是字符串规则，不做语义判断，会有误报：例如 Codex 风格的子代理名（斜杠开头的多段名字）与 POSIX 路径无法区分，
会被拒绝；对于人写的文字，修正方式是改写措辞。机器生成的字段不能改写，由 ATTEST 中的两处结构性例外处理。
文档写明这些规则和误报类别。

### IMPORT 导入时拒绝

`keepsail review import` 在现有 `validate_evidence` 之后，对整条证据记录（顶层字段、`provenance`、
`original_evidence` 及任何其他字段）运行 DETECT。有发现时以 `EXIT_VALIDATION` 失败，不写任何事件，
错误信息列出 JSON pointer 和类别，并提示外部对象应按模型第 3 项记录。

检查只放在导入命令里，不放进 `validate_evidence`：后者也被回放、恢复和 attestation 校验用于历史证据
（`attestation_replay.py`、`recovery.py`、`emit_validation.py` 等），放进去会让已有历史无法校验。

评审原文中的绝对路径按 issue 开放决策 1 的 (a) 处理：拒绝导入，用相对路径的输入重新评审。

### SHAPE 外部原件的形式

任何含 `retained_in_repo` 键的对象都必须满足：`retained_in_repo` 为 `false`，`kind` 和 `identifier` 是非空字符串，
`sha256` 是 64 位小写十六进制。不满足时导入失败。keepsail 只检查形式，不获取也不核对该对象。
`retained_in_repo` 键就是外部引用的标记：没有这个键的对象不被当作外部引用，SHAPE 不检查它；
其中的位置字符串仍由 DETECT 检查。keepsail 无法从其他形状推断"这本来是一个外部引用"。

### ATTEST 新 attestation 不得含本机路径

`src/keepsail/engineering/attestation.py` 的 `verify_attestations` 对本次 diff 中新增的每个 attestation
（v1、v2、v3 都算）逐行解析 JSON 并运行 DETECT；有发现时加入阻断项，列出 slug、JSON pointer 和类别。

两处结构性例外，只在 ATTEST 中生效，按位置而不是按内容判断：

1. 计划文档正文：数组 `artifacts` 中元素的 `content` 字符串（approval subject 与 plan subject 中复制的计划原文）。
   计划文档内容按 issue 不在本 Change 内，留给后续的仓库级检查；正文中常见的指向上级目录的相对链接和
   对 shell 路径的文字说明在这里不判定。
2. keepsail 生成的 JSON pointer：数组 `obligation_changes` 中元素的 `path` 字符串
   （由 `src/keepsail/core/policy_obligations.py` 的 `_pointer` 生成）。

IMPORT 没有任何例外：评审证据中的每个字符串都按 DETECT 判定。

偏离 issue 的地方：issue 要求用已有文件的摘要清单做豁免。现有规则已经只允许新增 attestation，
修改、删除、重命名都会被阻断（`verify_attestations` 中 status 不为 `A` 的分支）。
因此已有文件既不会被本检查读取，也无法被编辑后通过，摘要清单不增加任何保护。本 Change 不加摘要清单，
改为在文档中披露已有文件的情况（见 DOC）。

### RUNNER 验证事件使用相对路径

`make_verification_event` 写入 `failed_checks[].output_path` 时，使用与 `--json` 数据块相同的
`_repo_relative` 转换。否则任何经历过一次失败验证的 Change，其新 attestation 都会被 ATTEST 阻断。
`CheckResult.output_path` 本身和终端输出不变。

同一事件中的 `failed_checks[].command` 是 `verification.yaml` 中配置的命令（插值只替换允许列表中的 `\${NAME}` 变量），
不做转换。负责人若在检查命令中配置了绝对路径，验证失败的 Change 的新 attestation 会被 ATTEST 阻断；
文档写明这一点，修正方式是使用经 PATH 解析的命令名。

实现顺序：先完成 RUNNER，再运行任何 `keepsail verify`，避免本 Change 的事件中先留下修正前的绝对路径。

### GUIDE 智能体指引

`src/keepsail/adapters/agent/claude_code.py` 和 `codex.py` 中 Review protocol 一节各加一段：评审提示词使用
仓库相对路径；仓库外保留的原件按模型第 3 项记录，不记位置；`review import` 会拒绝本机路径。
仓库根的 `AGENTS.md` 用 `keepsail sync --agents-md` 重新渲染。`review import --evidence` 的帮助文字说明这一规则，
`docs/cli-reference.md` 用 `.harness/derived-docs.yaml` 中的生成命令重新生成。

### DOC 文档与披露

新增 `docs/evidence-references.md`：引用模型、判定规则及其上限、外部原件形式、导入和 attestation 两处的行为，
以及对已有文件的披露：本次盘点数字、来源分类、不改写的理由（事件只追加、attestation 是快照、
Git 历史仍保留旧字节且仓库已公开）。

### TESTS 测试

- `tests/unit/core/test_evidence_references.py`：每个类别的命中；URL、单段斜杠命令、空设备、
  仓库相对路径、Git 范围写法、省略号、提交 OID、反引号标识符之间的斜杠、只提到 file 协议名的文字不命中；
  任意根目录下的 POSIX 绝对路径和单段斜杠命令命中；正文中越出仓库的相对路径命中；
  键名命中；返回值不含原字符串；SHAPE 的合法与非法形式。
- `review import` 的 CLI 测试：含路径的证据被拒绝且不写事件；按模型第 3 项记录外部原件的证据被接受；
  形式不合法的外部原件被拒绝。
- `tests/unit/engineering/test_attestation.py`：新增的含路径 attestation 被阻断；同一 diff 中其他已有 attestation 不被读取；
  一条带 `obligation_changes[].path` pointer 和带上级目录链接的计划正文的记录不产生阻断项；
  同一记录中其他字段里的绝对路径仍产生阻断项（两处例外只按位置生效的回归测试）。
- `tests/unit/sensors/test_verification_runner.py`：失败事件的 `output_path` 是仓库相对路径。

测试夹具中的路径使用明显虚构的值，不使用本机路径或用户名。

### OUT 不在本 Change 内

- 改写已有 attestation 或其他已提交文件；
- 计划文档内容和 `docs/evidence/**` 的仓库级检查（ATTEST 不判定 attestation 中复制的计划正文）；
- knowledge 证据和回执（`knowledge import`、`callbacks[].tool_response`）；
- B37；
- 开放决策 1 的 (b)（脱敏文本加原文摘要）；
- 不改变认可策略、必需检查或 `verification.yaml`，因此不需要 RISK-BOUNDARY。

## 生效方式与风险

- 合并门禁使用从基线安装的校验器，ATTEST 从本 Change 合并之后的下一个 Change 起生效；本 Change 自身的
  attestation 仍由旧校验器检查。本 Change 仍会让自己的证据满足新规则：评审提示词只用相对路径，
  评审会话日志按模型第 3 项记录；`attest write` 之前用新的 DETECT 扫描本 Change 的全部事件，有发现就先处理。
- 误报会让导入或合并失败（fail-closed）。缓解：规则在文档中写明，错误信息给出 JSON pointer；
  人写的文字可以改措辞或改用相对路径。keepsail 自己生成且不能改写的字段只有 ATTEST 的两处结构性例外，
  并有回归测试；以后新增的生成字段如果含有这类写法，需要在同一处登记。
- 未覆盖的已知缺口：计划正文中的绝对路径仍会随 attestation 提交，直到后续 Change 加入计划文档检查。
- 误报的已知类别：评审原文中的斜杠命令、Codex 风格的子代理名、指向上级目录的相对路径。导入被拒绝时按开放决策 1 的 (a)
  重新评审（评审提示词要求只用仓库相对路径、不写这类写法）。

## 验证

- 上述测试；
- `keepsail decision check --changed`、`keepsail doc check`；
- 完整 `keepsail verify`（运行前先向负责人确认没有其他 verify 在跑）。
