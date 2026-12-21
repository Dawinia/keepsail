---
change: 2026-12-21-record-lines-lf-only
stage: plan
---

# 写入时是一行的记录，读出来也是一行（#184）

关联 #184，基线 main 7c12a0f。

## 目的

写入时是一行的记录，读出来也必须是一行。

按行存放的机器记录以 `\n` 结束一行，写入方只用这一个分隔符。读取方也只能用它。
`str.splitlines()` 还会在 U+2028、U+2029、U+0085 处断行，而这三个字符可以原样出现在 JSON 字符串和文件名里，不需要转义。

## 问题与复现

不需要代码评审时，`keepsail done` 把完成写成一行完成事务，其中非 ASCII 字符原样保留。
基线 7c12a0f 上用临时仓库（真实 Git，`done` 为安装后的命令行程序，策略 `code_review: off`）运行完整流程，改动文件名分别含上述三个字符：
`done` 退出码 0 并报告 `implementation_complete emitted`，日志最后一行是完整的完成事务；但 Change 停在 `IMPLEMENTATION_IN_PROGRESS`，
`state verify` 退出码 2，`attest write` 拒绝。对照组（文件名为 ASCII）为 `READY_TO_MERGE`。

## 范围的界线

**在范围内**：程序写出、一行表示一条记录、以 `\n` 分隔的内容。检查 `src/` 中所有按行读取处后，用 `str.splitlines()` 读这类内容的有：

| 内容 | 位置 |
|---|---|
| Change 日志 | `core/change_log.py` |
| 旧的共享日志，及其中恢复记录保留的原始日志 | `store/_legacy_log.py` |
| gate 拦截记录 | `store/gate_blocks.py` |
| PR 描述中 keepsail 写的元数据块 | `engineering/pr_metadata.py` |
| Git 按行输出的路径或 ref | `core/check_runner.py`、`core/scope_match.py`、`core/approval.py`、`sensors/verification_runner.py`、`engineering/attestation.py` |
| Codex 补丁 | `store/context.py` |

**已经正确、不改**：知识账本按字节切分（字节的 `splitlines` 不认这三个字符）、交付记录和日志写入方检查 `b"\n"`、Git 的 `-z` 输出。

**不在范围内**：人写的文档与源码（Markdown、frontmatter、规格、代码锚点与引用的行号）、供人看的 diff 与命令输出的首行。它们没有"一行一条记录"的约定。

## 承诺

### LINES 一行读成一行

上表各处只在 `\n` 处断行。含这三个字符中任何一个的记录，读出来是一条，内容与写入时相同。
因此上面的复现场景中 `done` 之后的状态是 `READY_TO_MERGE`，并能继续走完 `verify`、`attest write` 与 `attest verify`。

### BYTES 写入与已有内容不变

写入的字节不变，不迁移。以前这样写下的完成事务直接可读。
以 `\r\n` 结尾的已有事件日志照常能读，结果与现在相同。

### GUARD 防止再次出现

有一项测试列出 `src/` 中允许使用 `splitlines()` 的位置及理由；新增一处而没有登记时测试失败。

### KNOWLEDGE 认可候选记录

owner 可以在本 Change 中认可候选记录 `p-record-only-repo-content-and-assigned-ids`（#186 提出）。认可由 owner 在 `done` 之前执行，
只改变该记录文件中认可流程写入的字段。owner 不认可时，本 Change 照常交付，不改该文件。

## 限制

- 残缺的完成记录应当报错还是跳过，不在本 Change 内决定，行为不变。
- 完成事务必须以单个 `\n` 结尾；以 `\r\n` 结尾的完成事务现在被拒绝，继续被拒绝。写入方从不写出它。
- 状态折叠、日志格式、事务的校验规则不变。
- 不改变 Git 对路径的引号转义，也不改变向 Git 查询的命令。
- `store/_legacy_log.py` 是旧版读取器的副本，本 Change 只改它的断行，其他行为不变。恢复记录中"不得含其他行分隔符"的检查随之去掉：
  它只为迁就旧的断行方式，单行要求由它前面对 `\n` 的计数保证。

## 文件范围（估计）

- 上表列出的源文件；断行函数放在 `src/keepsail/core/record_lines.py`（新增）
- `tests/unit/core/test_record_lines.py`（新增），以及上述各模块已有的测试文件
- `tests/integration/lifecycle/test_attestation_v4_gate.py`
- `docs/knowledge/p-record-only-repo-content-and-assigned-ids.md`（仅由 owner 的认可改动）
- `docs/plans/2026-12-21-record-lines-lf-only.md`

## 验收

- 三个字符各一例，走完整流程：不需要代码评审的策略下，改动文件名含该字符，`done` 之后状态为 `READY_TO_MERGE`，`attest verify` 通过。
- 表中每一处，三个字符各一例，证明一条记录读成一条。旧日志一例证明以前因此无法切换的工作区现在可以切换。
- `\r\n` 结尾的事件日志、旧日志、gate 拦截记录和 PR 元数据的读取结果与 `\n` 结尾时相同；`\r\n` 结尾的完成事务仍被拒绝。
- 残缺完成记录的现有测试不改动并通过。
- 复现脚本在本 Change 上重跑，三个字符都得到 `READY_TO_MERGE`。
- 全量 pytest、ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
- 计划与代码按当前认可流程评审。本计划不授权推送与合并。
