---
change: 2026-12-21-git-literal-paths
stage: plan
---

# 从 Git 读到的路径就是真实路径

没有对应的 issue（owner 决定）。基线 main d480717。#193 修好了 scope 检查里的同类问题，本 Change 修完其余各处。

## 目的

keepsail 从 Git 读到的路径就是真实路径。文件名和目录名用什么文字，都不影响检查和门禁的结果。

“用什么文字”指中文、带重音的字母等书写文字。空白、反斜杠等特殊字符只保证读取正确；keepsail 对这类名称的现有规则不变（见“限制”）。

## 问题与复现

Git 按行输出路径时，默认给非 ASCII 名称加引号并转义，和真实路径对不上，而且不报错。
在临时仓库（真实 Git、默认 `core.quotepath`、安装后的命令行程序）中复现，每个场景都用 ASCII 名称作对照：

| 场景 | ASCII 名称 | 非 ASCII 名称 |
|---|---|---|
| 已跟踪或已暂存的锚点文件违反了带检查的记录，运行 `knowledge check --changed` | 报告违反 | **通过**（不带 `--changed` 能报出） |
| 同上，`core.quotepath=false`，Windows 代码页 936，未设 `PYTHONUTF8` | 报告违反 | 中文名**通过**；含 `€` 的名称崩溃 |
| 从提交读取 `records_dir` 下的记录和 signal | 全部读到 | **一条也没有**，不报错 |
| 向 Change 交付适用的约束 | 已认可的约束 | **空** |
| 合规的 Change，合并门禁 | 通过 | **拒绝**，理由是无关的“候选在 close-out 之后变了” |
| 删除仅有的一条已认可约束，合并门禁 | 拒绝 | **通过** |

后四行中的“非 ASCII 名称”指 `records_dir: docs/知识`。记录 id 只允许 ASCII，所以默认的 `docs/knowledge` 不受影响。

另外，代码对象的改动清单把文件名里的回车读成了换行（文本模式解码），与门禁读到的同一路径不一致。

## 承诺

### PATHS 路径按原样读取

`src/` 中从 Git 输出读取路径的地方，得到的都是 Git 记录的原名：不受引号转义、`core.quotepath`、系统代码页和换行转换影响。
路径中的回车、换行、制表符、引号和空格（包括首尾的）在读取时同样保持原样。读到之后如何匹配、接受哪些名称，不属于本承诺。

### CHANGED `knowledge check --changed` 不因文件名漏检

已跟踪或已暂存的改动文件，只要带有某条记录的锚点，这条记录的检查就会运行，与文件名用什么文字无关。

### GATE 合并门禁从漏掉约束变为执行约束

这是行为变化。`records_dir` 含非 ASCII 字符的项目，从提交读取记录和 signal 时能读到全部内容，因此：

- 已认可的约束会交付给 Change，缺少交付时按现有规则阻塞；
- 合并门禁按现有规则拒绝删除、擅自修改记录，以及缺少的 reconcile 或 signal 处理；
- 合规的 Change 不再被误拒。

这类项目中正在进行的 Change，升级后要重新运行 `knowledge deliver` 和 `knowledge close-out`，因为旧版本记下的是空的约束集合。
`records_dir` 为 ASCII 的项目，结果不变。PR 说明中同样写明这个变化。

本仓库的合并门禁运行可信基线上的 keepsail，所以本 PR 自己的门禁仍用旧代码；测试证明的是合并之后的行为。

### GUARD 防止再次出现

有一项测试检查 `src/` 的 Python 代码：调用列出路径的 Git 命令而没有使用 NUL 分隔，或对其输出使用文本模式解码，测试就失败，并指出位置。
这项测试自身要被证明能抓到两种写法。

### UNCHANGED 不变的部分

路径匹配规则、知识记录格式、signal 格式、交付记录格式、必需检查和认可策略都不变。不含回车的路径，已记录的摘要和对象标识不变。

## 非 UTF-8 文件名

不支持，但不静默出错：

- 代码对象和合并门禁：改动或提交的文件树中有这种名称时拒绝，错误信息写明原因。现在代码对象这一步是未处理的异常。
- 从提交读取记录和 signal：记录目录内有这种名称的 `.md` 文件时拒绝并指出它；仓库其他位置的不影响读取。
- `knowledge check`：扫描锚点时遇到这种已跟踪文件会失败，与现在相同，不会当作通过。
- scope 检查：以替换字符列出，与 #193 相同。

## 限制

- **特殊字符的名称**：现有规则会改写或拒绝某些名称，owner 已把路径匹配规则划在范围外，本 Change 不改。具体是：交付策略只对部分路径要求代码评审时，门禁拒绝首尾带空白、含反斜杠或不是规范写法的名称，并说明原因；scope 比较会去掉首尾空白，并把反斜杠当作分隔符。这类名称可能仍无法交付。
- **未跟踪的文件**：`--changed` 不检查其中的锚点，ASCII 名称也一样，因为锚点扫描只看 Git 已跟踪的文件。这不是转义问题，本 Change 不改；`git add` 之后即会检查。
- GUARD 按代码写法识别，看不到运行时拼接出来的 Git 命令，也不检查工作流模板中内嵌的脚本。模板中唯一列出路径的命令已人工核对，使用 NUL 分隔。

## 文件范围（估计）

- `src/keepsail/core/check_runner.py`、`src/keepsail/core/scope_match.py`、`src/keepsail/core/approval.py`
- `tests/unit/core/test_check_runner.py`、`tests/unit/core/test_scope_match.py`、`tests/unit/core/test_git_paths_guard.py`
- `tests/integration/lifecycle/test_non_ascii_records_dir.py`
- `docs/plans/2026-12-21-git-literal-paths.md`

## 验收

- PATHS：对每个被改的读取处，用真实 Git 覆盖中文、空格、引号、制表符、回车和换行的名称，包括首尾是空白的名称（平台不能建立的文件，用 Git 对象直接构造提交），并覆盖 `core.quotepath` 的两种取值。
- CHANGED：用真实仓库和命令行，覆盖已跟踪、已暂存两种中文名文件，`--changed` 与完整检查都报告违反；在不启用 UTF-8 模式的 Windows 上同样成立，含 `€` 的名称不崩溃。
- GATE：`records_dir` 为 `docs/知识` 时：约束会交付；合规 Change 的完整交付通过合并门禁；删除约束、擅自降低约束的 Change 都被拒绝，理由与 ASCII 目录相同；signal 能从提交读到，删除未处理的 signal 被拒绝；改了锚点代码而没有 reconcile，在门禁的提交比较中能查出。
- GUARD：当前代码通过；对缺少 NUL 分隔和使用文本模式的样例各失败一次。
- UNCHANGED：合并门禁和代码对象的现有测试不改动并通过。
- 非 UTF-8：上面前三条各有测试。
- 复现脚本重跑，表中每一行的两列结果一致。
- 全量 pytest、ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
- 计划与代码按当前认可流程评审。本计划不授权推送与合并。
