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
返回发现的位置和类别，不返回字符串本身。值中的发现报告该值的 JSON pointer；键中的发现报告所在对象的
JSON pointer 加一个固定的"键"标记，不包含键的文字。

下面的"路径段字符"指 ASCII 字母、数字、点、下划线、波浪号、连字符。边界规则统一为"前一个字符不是路径段字符
（对斜杠类规则，也不是斜杠或反斜杠）"，而不是列举允许的前导字符，因此中文、全角标点、Markdown 和引号包裹
都按边界处理。类别：

1. 盘符路径：一个 ASCII 字母、冒号、正斜杠或反斜杠，且前一个字符不是 ASCII 字母或数字。
2. UNC 路径：两个反斜杠、至少一个非空白非反斜杠字符、再一个反斜杠，且前一个字符不是反斜杠；
   或者两个正斜杠、至少一个路径段字符、再一个正斜杠，且前一个字符不是路径段字符、冒号或斜杠
   （URL 中协议后的两个斜杠前面是冒号，因此不会命中）。
3. file URL：大小写不敏感的协议名 file 后跟冒号和斜杠，且前一个字符不是字母、数字、加号、点或连字符。
   只提到协议名而后面没有冒号加斜杠的文字不算。
4. home 目录：前一个字符不是路径段字符的波浪号后直接跟分隔符；或 HOME、USERPROFILE、HOMEPATH 的
   环境变量写法后直接跟分隔符。
5. POSIX 绝对路径：一个斜杠，前一个字符不是路径段字符、斜杠或反斜杠，后一个字符是路径段字符。
   不限根目录，单段也算（例如斜杠命令）。另外，前一个字符不是路径段字符的一个或两个连字符加字母
   （命令行选项）后直接跟这样的斜杠，也算。唯一的固定例外是空设备路径本身（后面不再跟路径段字符）。
   URL 不会命中：协议冒号后的斜杠后面是斜杠，主机名后的斜杠前面是路径段字符。
   反引号包住的两个标识符之间的斜杠不会命中，因为斜杠后紧跟的是反引号。
6. 越出仓库：找出每个上级目录步骤（两个点后跟分隔符，且前一个字符不是路径段字符）；从它向两侧扩展到由
   路径段字符和分隔符组成的最长连续片段；反斜杠换成斜杠、按 POSIX 规范化后以上级目录开头即命中。
   片段以斜杠开头的交给第 5 类。因此 Markdown 链接、反引号、括号、引号中的写法都会命中，
   仓库内的写法（先进入子目录再返回）不命中。

这是字符串规则，不做语义判断，有已知的两类局限，写进文档：

- 误报：斜杠命令、Codex 风格的子代理名（斜杠开头的多段名字）、对 shell 路径的文字说明等，与路径无法区分，
  都会命中。人写的文字的修正方式是改写措辞。
- 漏报：不符合上述写法的位置（例如用文字描述的路径、含空格的路径中空格之后的部分、非 ASCII 段之前的相对上级
  目录写法）不保证被发现。规则保证的是上面列出的写法，而不是"任何路径"。

已在一次性原型上验证（脚本未入库）：按上述规则和 ATTEST 的两处例外，87 个已有 attestation 中有 50 个产生发现，
绝大多数落在 issue 列出的来源字段上，其余是旧 reviewer 输出中的文字（例如以斜杠开头的子代理名）和
implementation record 理由中的路径；下文 TESTS 的命中与不命中用例在原型上都得到预期结果。

### IMPORT 导入时拒绝

`keepsail review import` 在现有 `validate_evidence` 之后，对整条证据记录（顶层字段、`provenance`、
`original_evidence` 及任何其他字段）运行 DETECT。有发现时以 `EXIT_VALIDATION` 失败，不写任何事件，
错误信息列出 JSON pointer 和类别，并提示外部对象应按模型第 3 项记录。

检查只放在导入命令里，不放进 `validate_evidence`：后者也被回放、恢复和 attestation 校验用于历史证据
（`attestation_replay.py`、`recovery.py`、`emit_validation.py` 等），放进去会让已有历史无法校验。

评审原文中的绝对路径按 issue 开放决策 1 的 (a) 处理：拒绝导入，用相对路径的输入重新评审。

### SHAPE 外部原件的形式

任何含 `retained_in_repo` 键的对象都必须恰好有四个键：`kind`、`identifier`、`sha256`、`retained_in_repo`。
`retained_in_repo` 为 `false`，`kind` 和 `identifier` 是非空字符串，`sha256` 是 64 位小写十六进制。
多出的键（例如另记一个位置）或不满足以上条件时导入失败。keepsail 只检查形式，不获取也不核对该对象。
`retained_in_repo` 键就是外部引用的标记：没有这个键的对象不被当作外部引用，SHAPE 不检查它；
其中的位置字符串仍由 DETECT 检查。

### ATTEST 新 attestation 不得含本机路径

`src/keepsail/engineering/attestation.py` 的 `verify_attestations` 对本次 diff 中新增的每个 attestation
（v1、v2、v3 都算）逐行解析 JSON 并运行 DETECT；有发现时加入阻断项，列出 slug、JSON pointer 和类别。

两处例外，只在 ATTEST 中生效，按精确位置判断，不按数组名或内容：

1. 计划文档内容：位置以 `plan_subject/artifacts/<序号>/content`、`subject/artifacts/<序号>/content`、
   `plan_subject/commitments/<序号>/text` 或 `subject/commitments/<序号>/text` 结尾，且持有该数组的对象的
   `subject_id` 以 `plan:` 开头（即 approval subject 与 plan subject 中复制的计划原文和承诺文字，
   承诺文字的复制见 `src/keepsail/core/approval.py`）。
   计划文档内容按 issue 不在本 Change 内，留给后续的仓库级检查。
2. keepsail 生成的 JSON pointer：位置以 `acceptance/obligation_changes/<序号>/path` 结尾
   （由 `src/keepsail/core/policy_obligations.py` 的 `_pointer` 生成）。同一元素中的 `before`、`after` 不例外。

其他位置的同名数组（例如评审证据中一个也叫 `artifacts` 的数组）不例外。IMPORT 没有任何例外。

偏离 issue 的地方：issue 要求用已有文件的摘要清单做豁免。现有规则已经只允许新增 attestation，
修改、删除、重命名都会被阻断（`verify_attestations` 中 status 不为 `A` 的分支）。
因此已有文件既不会被本检查读取，也无法被编辑后通过，摘要清单不增加任何保护。本 Change 不加摘要清单，
改为在文档中披露已有文件的情况（见 DOC）。

### RUNNER 验证事件使用相对路径

`make_verification_event` 写入 `failed_checks[].output_path` 时，使用与 `--json` 数据块相同的
`_repo_relative` 转换。`CheckResult.output_path` 本身和终端输出不变。

影响范围：v2、v3 attestation 复制的是推导出的 `verification` 对象，不复制原始 `failed_checks`
（`src/keepsail/core/attestation_format.py`、`src/keepsail/core/reducer.py`）；原始事件会被 v1 与 v1-bootstrap
attestation 原样复制。所以这项修改是事件本身的卫生和对 v1 格式的必要修正，文档按格式写明。

同一事件中的 `failed_checks[].command` 是 `verification.yaml` 中配置的命令（插值只替换允许列表中的变量），不做转换。
负责人若在检查命令中配置了绝对路径，它会出现在 v1 格式的失败事件中，也会出现在 v3 policy acceptance 的
`obligation_changes[].before`、`after` 中，从而让新 attestation 被 ATTEST 阻断。文档写明这一点，修正方式是使用
经 PATH 解析的命令名。

实现顺序：先完成 RUNNER，再运行任何 `keepsail verify`。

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

- `tests/unit/core/test_evidence_references.py`：
  - 命中：每个类别各一例；全角冒号后、中文字符后的 POSIX 绝对路径；命令行选项后紧跟的绝对路径；
    任意根目录下的 POSIX 绝对路径；单段斜杠命令；Markdown 链接、反引号、括号、引号中越出仓库的相对路径；
    中文字符后越出仓库的相对路径；多级返回越出仓库的相对路径；键名中的路径。
  - 不命中：普通 URL；只提到 file 协议名的文字；空设备路径；仓库相对路径；先进入子目录再返回、仍在仓库内的写法；
    Git 范围写法；省略号；提交 OID；反引号标识符之间的斜杠；单词之间的斜杠。
  - 正斜杠 UNC 写法命中，URL 不命中；
  - 值中的发现不含原字符串；键中的发现只报告所在对象的 pointer 和键标记，不含键的文字；
  - SHAPE 的合法形式、多出键、缺键、`retained_in_repo` 为真、摘要格式错误。
- `review import` 的 CLI 测试（`tests/integration/cli/test_review_import_local_paths.py`）：含路径的证据被拒绝且不写事件；
  按模型第 3 项记录外部原件的证据被接受；形式不合法的外部原件被拒绝。
- `tests/unit/engineering/test_attestation.py`：
  - 新增的含路径 attestation 被阻断；同一 diff 中其他已有 attestation 不被读取；
  - 一条记录中 plan subject 的 `artifacts` 正文、`commitments` 文字和 `acceptance/obligation_changes` 的 `path`
    含命中写法时不阻断；
    同一记录中 `obligation_changes` 的 `after`、以及一个不属于 plan subject 的同名 `artifacts` 数组中的同样写法仍阻断。
- `tests/unit/sensors/test_verification_runner.py`：失败事件的 `output_path` 是仓库相对路径。

测试夹具中的路径使用明显虚构的值，不使用本机路径或用户名。

### IDENTITY 本 Change 的事件身份

负责人要求提交内容中不出现邮箱。keepsail 默认以 git 配置的邮箱作为事件 actor（`src/keepsail/core/identity.py`
的 `resolve_identity`），而 attestation 会复制 actor。本 Change 的所有生命周期命令都在 `KEEPSAIL_ACTOR` 设为
非邮箱值的环境下运行；为此，最初以默认身份创建的同一任务的 change 已放弃，本 Change 从头以非邮箱身份开始。
`attest write` 之前检查本 Change 的全部事件和生成的 attestation 不含邮箱形式的字符串和 DETECT 的发现。
这是本 Change 的执行步骤，不改变产品行为；默认身份写入提交证据这一产品问题不在本 Change 内（见 OUT）。

### OUT 不在本 Change 内

- 改写已有 attestation 或其他已提交文件；
- 计划文档内容和 `docs/evidence/**` 的仓库级检查（ATTEST 不判定 attestation 中复制的计划正文）；
- knowledge 证据和回执（`knowledge import`、`callbacks[].tool_response`）；
- B37；
- 开放决策 1 的 (b)（脱敏文本加原文摘要）；
- 不改变认可策略、必需检查或 `verification.yaml`，因此不需要 RISK-BOUNDARY；
- 默认 actor 为 git 邮箱、并被复制进提交证据的产品行为（与 #158 相关）。

## 生效方式与风险

- 合并门禁使用从基线安装的校验器，ATTEST 从本 Change 合并之后的下一个 Change 起生效；本 Change 自身的
  attestation 仍由旧校验器检查。本 Change 仍会让自己的证据满足新规则：评审提示词只用相对路径，
  评审会话日志按模型第 3 项记录；`attest write` 之前用新的 DETECT 扫描本 Change 的全部事件，有发现就先处理。
- 误报会让导入或合并失败（fail-closed）。缓解：规则在文档中写明，错误信息给出 JSON pointer。
  人写的文字可以改措辞。keepsail 自己生成且不能改写的字段只有 ATTEST 的两处精确例外，并有回归测试；
  以后新增的生成字段如果含有这类写法，需要在同一处登记。
- 已知误报类别：评审原文中的斜杠命令、Codex 风格的子代理名、对 shell 路径的文字说明、指向上级目录的相对链接；
  负责人配置的绝对路径检查命令（见 RUNNER）。导入被拒绝时按开放决策 1 的 (a) 重新评审。
- 已知漏报类别：见 DETECT 的局限；计划正文中的绝对路径仍会随 attestation 提交，直到后续 Change 加入计划文档检查。

## 验证

- 上述测试；
- `keepsail decision check --changed`、`keepsail doc check`；
- 完整 `keepsail verify`（运行前先向负责人确认没有其他 verify 在跑）。
