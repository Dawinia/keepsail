---
change: 2026-12-30-log-error-hints
stage: plan
---

# 写事件失败时说清楚，提示指向真正的日志

## 目的

用户会直接碰到两类错误提示：写事件失败时抛 traceback；提示和文档让人去看已经不再读取的 `.harness/events.jsonl`。

## 依据

任务由 owner 于 2026-12-30 给出，并确认了范围：所有写事件的命令一起修；`attest write` 先判断能否交付再披露；写事件被拒绝时不留下目录；按架构修，不逐处打补丁。
以下在基线 5073424 上核对过。

**根因**

- 写入失败没有统一的含义。存储层抛出原始的系统错误，各命令自己捕获，多数只捕获“事件被拒绝”；命令行公共层不认识写入失败。
- `attest write` 先写披露事件，之后才检查 Change 能否交付。所以未完成时每重试一次就多一条披露事件。
- 存储层在校验之前就为 Change 建目录并放锁文件，被拒绝后目录留了下来。在不区分大小写的文件系统上，它会让大小写不同的同名 `change start` 被拒绝。
- “怎么查看一个 Change 的事件”手写在各处文字里，改成每个 Change 一份日志时漏改了。

## 承诺

### FAILURE 写入失败的含义由存储层给出

- 写事件时的磁盘或锁错误，由存储层归为两种：没有写入；不确定是否写入。写入已经开始、或完成事务已经留下待恢复的记录之后，一律算不确定。
- 错误自己说明是哪一种、涉及哪个 Change。不确定时，不说成没写进去，并让用户先查看事件再重试，同时说明查看时没看到这个事件也不能证明没有写入；
  有待恢复的完成事务时，指向 `change recover-completion`。
- 恢复一个中断的完成事务时，任何系统错误都算不确定，包括取得或释放锁、读待恢复的记录和读日志：完成可能已经写入，也可能仍待恢复。
  记录或日志的内容对不上不是系统错误，照旧拒绝恢复并说明原因。
- 命令行公共层统一显示：一行错误加一行 Hint，不出现 traceback，退出码是 1，与现在 traceback 的退出码相同。各命令不为此各写一份处理。
  已经自己处理系统错误的命令（`done`、`checks import`、`policy accept`、`knowledge`、不带 `--commit` 的 `on-merge`）保留自己的退出码、Hint 和结果分类，错误内容同样说明是哪一种。
  `change recover-completion` 也保留自己的退出码 2，但显示与公共层相同的 Hint。

### DISCLOSE 先判断能否交付，再写披露事件

- `attest write <slug> --disclose-gate-bypass` 在 Change 不能交付时不写任何事件，报错与不带该选项时相同。Change 不存在、名字不合法也属于这种情况。
- 披露事件只写在判断所依据的那份日志之后；日志在这之间变了就拒绝，不写入。
- 披露事件确认写入后，交付记录却没写成时，错误说明披露已经记录，重试时不必再带该选项。披露事件本身不确定是否写入时，按 FAILURE 报告，不说已经记录。
- 可见的变化：Change 能交付之前，不能再用这个命令提前披露。

### DIRECTORY 只有被接受的事件才建立 Change 的目录

- Change 还没有目录时，被拒绝的事件不留下目录和锁文件，对所有写事件的入口都一样。`change recover-completion` 对没有目录的 Change 照旧回答不需要恢复，也不留下目录。
- 做法是先判断、后建目录，从不在拒绝之后删除目录或锁文件：没有目录的 Change 就是没有日志，先对空日志判断一次，拒绝就到此为止；接受了才建目录、取得锁，再在锁内对当时的日志判断并写入。
- 两次用的是同一套判断，写入与否只由锁内的那次决定。锁的位置、取得和释放方式不变，所以并发的首次写入与现在一样互斥。

### HINT 查看事件的方法只写在一处

- `verify` 没跑完、`pr emit-opened` 的事件被拒绝、PR-decorator 失败，以及写入不确定时，提示给出针对这个 Change 的 `keepsail --json event log <slug>`。
  带 `--json` 是因为普通输出不显示崩溃原因。这些提示用同一个来源。
- 用户运行命令时带了 `--workspace`，提示的命令也带上同一个工作区，在任何目录下照着运行都看到同一个 Change。
- 例外：在 Windows 上，工作区路径含有 cmd、PowerShell 和 Git Bash 读法不一致的字符（如 `$`、反引号、`%`、`!`）时，没有一种引号在三者里都对。
  这时命令中不写路径，而用占位文字表明要填用户刚才给的工作区。不给出会指向别处的命令。
- Change 在这里没有日志时，`pr emit-opened` 直接说没有，不让用户去看不存在的内容。
- 文档中让用户去查看事件的地方，改为现在的日志或同一命令。讲日志切换和历史的文字不变。

### SAME 其余不变

- 成功时的输出和 JSON、所有退出码、日志格式、门禁判断都不变。读不了日志时，`attest write` 带与不带该选项的退出码（2 和 1）也各自保持。

## 限制

- 磁盘或锁错误仍可能留下目录。以前留下的目录不清理。
- 没带 `--workspace` 时，提示的命令要在同一个工作区内运行。sensor 的崩溃事件自己也写不进日志时，查看事件看不到原因，原因只在当时的标准错误里。
- 披露事件写入后，如果用户仍带着选项重试，会再写一条。
- 后台进程和 hook 已有自己的错误处理，行为不变，只是错误文字可能更具体。
- 发现但不在这里修：`verify <不存在的 Change>` 显示通过；名字里有 `/` 时，几个命令读日志抛 traceback。
- 不改旧计划、旧交付记录和已认可记录的正文。认可策略、必需检查和 CI workflow 不变，所以没有 `RISK-BOUNDARY` 承诺。

## 文件范围（估计）

- `src/keepsail/store/`：`_writer.py`、`changes.py`
- `src/keepsail/cli/`：`group_options.py`、`attest.py`、`pr.py`、`verify.py`、`errors.py`、`change.py`
- `src/keepsail/engineering/attestation.py`、`src/keepsail/core/canonical_record.py`
- `docs/getting-started.md`、`docs/adapters/openspec.md`、`docs/cli-reference.md`、`docs/limitations.md`
- `tests/unit/store/test_writer.py`、`tests/unit/cli/` 与 `tests/integration/` 下相关测试
- 本计划；交付时另加交付记录

## 验收

1. **FAILURE**：对每个会写事件的命令，注入“没有写入”“不确定”和锁错误，检查错误内容、退出码、`on-merge` 的结果分类、没有 traceback，且不确定时没有说成没写进去。完成事务在留下待恢复记录前后中断，各有一例。
   恢复时取得锁、释放锁、读待恢复的记录、读日志、写日志各失败一次，都说不确定，给出 Hint，退出码是 2，排除原因后能恢复。
2. **DISCLOSE**：Change 不存在、名字不合法（含 `/`）、未完成、日志读不了、日志中途改变、没有写入、不确定、交付记录写不成，各检查错误内容、退出码和日志里的事件。
   未完成时重试三次，日志不变。把基线代码放回去，这些测试中针对缺陷的部分失败。
3. **DIRECTORY**：每个会被拒绝的写事件命令，对没有目录的 Change 运行后，`.harness/changes` 下没有它的目录。留下过目录的大小写场景现在能正常 `change start`。两个进程同时对没有目录的同一个 Change 首次写入，以及一个被拒绝、一个被接受时，
   结果与逐个写入的某种顺序相同，没有丢失或非法的事件。现有的并发写入测试继续通过。
4. **HINT**：测试从 `verify` 和 `pr emit-opened` 的实际输出中取出命令并运行，能看到这个 Change 的崩溃原因；超时则看到超时事件。其中一例带 `--workspace`，并从另一个有同名 Change 的工作区运行提示的命令。没有日志时，提示不给出查看命令。
   工作区路径带空格、引号、`&` 和括号时，由真实的 shell（POSIX 上是 sh，Windows 上是 cmd、PowerShell 和 Git Bash）读出的参数正确；含上述例外字符时，Windows 上的命令只有占位文字，没有路径。
   另有测试检查 `src` 里只有讲日志切换的模块和 Git 忽略清单才提到 `.harness/events.jsonl`。
5. **SAME**：现有测试不放宽；只改写两条：断言“构造写入器就会建目录”的一条按 DIRECTORY 改写；断言 `attest write` 先写披露再读日志的一条按 DISCLOSE 改为只读一次、然后只写一次。
6. 完整测试、ruff、mypy、`keepsail knowledge check` 和 `keepsail doc check` 在本地通过；替换 `os` 函数的测试在 Python 3.10 和 3.13 上也通过。改到
   `d-events-per-change-append-only-v2` 锚定的代码，重新核对并 reconcile。PR 上的 CI 和合并门禁通过；CI 失败先查明原因。
7. 计划与代码按当前认可流程评审。push 和开 PR 之前先问 owner，合并由 owner 做。
