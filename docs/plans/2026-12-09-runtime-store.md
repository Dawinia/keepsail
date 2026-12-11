---
change: 2026-12-09-runtime-store
stage: plan
---

# 运行时存储收口：每一份运行时数据只有一个负责模块

来源：owner 在本会话中的决定（2026-12-09）。背景：#179（分支 `2026-12-08-gate-source-of-truth`，CODE_REVIEW_REJECTED，暂停）。

## 修订历史

修订 5：PR #182 开出后，main 合入了 #181（`a01b22c`，从 PR 解析 Change slug），与本分支在 `cli/pr.py`、`sensors/pr_decorator.py` 冲突。
本分支合并 main：#181 新增的代码按本计划接入（`pr emit-opened --bootstrap-metadata` 在一次读取的视图上判断该 Change 有无日志，并用同一视图
生成元数据；`decorate_pr` 接收调用方的视图），基线随之由 `4c9ac32` 改为合并基点 `a01b22c`，#181 测试中一条针对被删除路径接口的断言列入
附录第 51 项。同时按 owner 决定（2026-12-11）处理代码评审第 11 轮（`codex-code-2f35257a6daa-9a7975e-20261211`）的三条 non-blocking 意见：
(a) 守卫候选记录如实写出扫描实际识别的调用名（代码，不改计划）；(b) 附录第 3、27 项的说明改准确；(c) 空索引比较原记为继承项，owner 决定
在本 Change 内修复，为此"继承项不在本 Change 内修复"与"不改变用户可见的行为"各加一处例外（见主线与判定标准、限制）。其余承诺、限制与验收不变。

修订 4：代码评审第 10 轮（`codex-code-432f6b77a0ad-76541e3-20261211`）拒绝：限制"测试的断言不变"与实现中改写的断言冲突
（`tests/unit/store/test_writer.py` 的批次校验、`tests/unit/core/test_ledger_expansion.py` 中传与不传 lines 的对照）。计划同时禁止为旧接口
保留兼容层，针对被删除接口的断言只能改写，这是计划本身的缺口。owner 随后要求先逐条自查再修；自查对照了全部条款与相对 main 改了断言的
全部测试，另发现三处计划条文与事实不符。本修订只改四处：(a) "测试的断言不变"增加例外——断言针对被删除的路径接口或"一个日志记多个
Change"的写法时，改用替代接口检查同一事实，逐项列在附录中；(b) 写明删除 `pending-reviews` 读取的完整后果（有旧 packet 时 `status`
的评审进度计数会变，JSON 中的 `packet` 恒为 null），而不只是"不再显示"；(c) 删除对 `d-state-pure-fold` 的引用，该记录已于 2026-12-04
退役（Change `2026-12-04-first-knowledge-recognition`）；(d) owner 选定：不可变值上的惰性计算不算"新缓存"，代码不改。验收中与 (a)(c)
对应的两句随之改写。其余承诺、限制与验收不变。自查发现的测试场景变化（批次校验测试的前缀、一个不生效的 patch、导入扫描多出的跳过项）
是代码问题，按现有限制修代码，不改计划。

修订 3：代码评审第 1 轮（`codex-code-257b598fe769-85b0124-20261210`）拒绝；其后第 2–4 轮评审未完成、未给决定；第 5 轮（不在认可合同内的模型，未导入）拒绝。
owner 与作者复盘后认定，评审不收敛的原因在计划本身：附带约束与主线写成了同等的无条件承诺，其中几条彼此冲突（无条件的读取上限、
门在并发时沿用基线的重读、owner 2026-12-10 对索引修复的决定、记录中"读写一个 Change 只读它自己的日志"一句），完整的评审只能拒绝；
守卫候选记录声称的识别能力也超出了计划所需。本修订只改四处：增加"主线与判定标准"；COST 的上限限定在常态，列出沿用基线的例外；
以 owner 对索引修复的决定替换"单个 Change 的命令不读其他 Change 的日志"，并为该记录提出后继记录；GUARD 写明扫描是只看字面量的
粗粒度黑名单。其余承诺、限制与验收不变。修订 3 的第一次提交（评审 `codex-plan-e69554a4b10f-2d3cbab-20261210` 拒绝）未在计划中列出
后继记录对旧单一日志读取的第二处修改，现已在"依据"与"限制"中列出。修订 3 的第二次提交（评审 `codex-plan-ad1feffdd9a5-f82d9d5-20261210`
批准）提交时未带承诺条目（`plan redeclare --plan` 未要求，批准对象的承诺为空，实现评估因此无法引用承诺）；本次以同一份计划文本补交
承诺条目，计划正文不变，只增加这一句。

修订 2：修订 1 的计划评审（`codex-plan-5ab76adcaa9b-b6b19bd-20261209`）拒绝，3 个阻塞问题经核对属实：守卫只写了"扫描位置字符串 +
一个反例"，分段拼接等旁路不在其内，也没写上限；daemon 的 pid 文件并非只由 `daemon.server` 使用（`daemon.supervisor` 读取并探测锁），
且负责模块放在 store 外与验收矛盾；"不持路径"与验证结果对外给出的路径文本（`verify --json`、`summary.json`）未划界。两个非阻塞项
（`pending-reviews` 有读取者、读取次数缺少可判定的基准）一并处理。按"修一类而不是修一处"，作者对 src 中全部文件写入点重新清点
（`write_text`/`write_bytes`/`os.open`/`open(..., w|a)`/`os.replace`/`mkdir`/`unlink`/临时文件/`touch`），清单据此重写，
新发现：`init` 创建旧单一日志与运行时目录、agent 配置合并的锁文件、attest 为派生状态写临时回放文件。

## 要解决的问题

#179 让已结束的 Change 的目录可以移动之后，代码评审第 5–9 轮反复报出同一类缺陷：代码先拿到某个 Change 的日志路径，
用之前该 Change 已被另一个 keepsail 进程移走。每轮只修被点名的地方，下一轮又在别处出现同类问题。根源在 main 的架构：

- **路径是公开的值。** src 中 93 处直接调用 `change_events_path` / `change_log_paths`（31 个文件），`EventWriter(<路径>)`
  在 21 处由调用方构造；CLI、daemon、sensors、engineering、adapters 各层自己拿路径、自己读写文件。
- **派生与校验函数的输入是路径，不是内容。** `derive_state`、`read_change_events`、`load_ledger`、`read_inputs` 被调用 82 处，
  `emit_validation`、`review_basis`、`transition_guard`、`delivery_policy`、`pr_metadata` 的函数接收 `events_file`，在内部再读，
  并用 `workspace_of_log(path)` 由路径反推工作区。
- **一条命令多次定位并完整读同一个日志**（例如 `plan ready`：派生状态、写入前缀、校验、写后派生、刷新各读一次）。
- **同样的写法也出现在其他运行时数据上**：context 会话记录由 `core/context.py` 与两个 daemon hook 各自拼路径、各自加锁；
  验证结果目录、操作日志、门拦截记录同样由各处自行拼路径。另有两份遗留数据：`.harness/sensor-results/`（只有 `init`
  创建，无人读写）与 `.harness/pending-reviews/`（src 中已无写入者，只剩 `status` 读取其中旧的 `draft.packet.json`）。

文档 `docs/implementation-architecture.md` §10 写的是"纯逻辑留在 core/、不做 I/O，I/O 放在专门模块"，但只有 import-linter
的 `core-is-base` 合同被执行，它只管层间导入方向，不管谁持有运行时文件路径、谁做 I/O，于是偏离逐处累积。

## 主线与判定标准

本 Change 的目的：#179 重做归档时，定位、列出、移动与追加之间的交错只需在负责模块内部处理，调用方不变。评审以此为主线判定：

1. 负责模块以外的代码不决定运行时数据的位置（目录名、文件名及其拼接），不对运行时数据做文件读写、不对其加锁；它们按标识调用负责模块，
   拿到值。
2. core 中的派生与校验函数只接收值；一条命令据以作决定的同一 Change 的事实来自同一个视图（写入时锁内的校验读取、并发冲突后的重试除外）。

以下各项承诺、限制与验收按各自写明的条件判定。行为与基线（main `4c9ac32`；合并 #181 后为合并基点 `a01b22c`）相同之处不因本 Change 成为缺陷；评审发现基线本身的问题时，
记为继承项，不在本 Change 内修复。唯一例外是代码评审第 11 轮指出的空索引比较，owner 决定（2026-12-11）在本 Change 内修复（见限制）。

## 依据

- **d-events-per-change-append-only**：每个 Change 自己的日志是该 Change 的事实源，只追加，状态是确定性折叠；读写一个 Change
  只读写它自己的日志。最后一句与基线已有、本 Change 原样保留的索引修复行为不一致（见 COST）；本 Change 提出后继记录
  `d-events-per-change-append-only-v2`，由 owner 认可。它只改两处，都与 main 的行为相同：为该句加上索引修复的例外；旧单一日志
  除用于切换决定外，还由 `init` 读取以显示既有工作区的文件（main 的 `init` 预检即读取其内容）。其余义务逐字不变。本 Change 不改变其他义务，
  只改变实现它的代码位置。
- **d-keepsail-core-is-base**：core 是基础层，不导入 cli/gates/sensors/engineering。
- **p-reuse-settled-results-v2**：命令成本不随过去的 Change 数增长；已确立的结果不重算。
- **p-delete-axiom-violations**（guidance）与 owner 决定：同一原则一次覆盖全部适用范围，不保留旁路。
- **p-design-for-open-source-users**：worktree、多 agent 并发等使用方式不以本仓库习惯为准（见"限制"中的 worktree 一条）。

## 已确认的 owner 决定（2026-12-09）

1. 架构不合理，先在单独的 Change 里解决；#179 之后在新基础上重做归档。
2. 原则：**keepsail 自己写的每一份运行时数据只有一个负责模块**；该模块独自决定位置、加锁与读取一致性，其他代码调用它，
   拿到的是值，不持有运行时文件路径。一次覆盖全部运行时数据，而不只是 Change 日志。
3. 不在原则内：owner 编辑的配置（`.harness/*.yaml` 等输入）与放在 Git 中的记录（知识记录、attestation）。
4. 门的判定（是否以事实源为准）不在本 Change 内，仍归 #179；门只改为经负责模块取得它今天读取的同一份数据。
5. 守卫：import-linter 合同加测试；以一般原则的措辞提出一条知识记录候选，可执行检查覆盖整份清单，由 owner 认可。
6. 一个 Change 完成，不拆分。
7. worktree：运行时数据按 checkout 存放（被 gitignore），新 worktree 中没有 Change，门因此放行——这是产品问题，不在本 Change 内，
   另行记录（开 issue 前先问 owner）。

## 承诺

### PRINCIPLE 原则写入架构文档

- `docs/implementation-architecture.md` §10 增加一条设计原则：keepsail 自己写的每一份运行时数据只有一个负责模块；该模块独自
  决定位置、加锁与读取一致性；其他代码按标识（Change id、会话等）调用它，拿到的是值（不可变的快照），不持有运行时文件路径、
  不自行读写这些文件。同时更新 §10 的模块表与文中仍写着 `.harness/events.jsonl` 为日志位置的描述，使之与实现一致。

### LAYERS 分层

- 新增顶层包 `keepsail.store`，位于 `keepsail.core` 与上层（cli、daemon、gates、sensors、engineering、adapters）之间：
  - `keepsail.core` 是对值的领域逻辑（解析、折叠、校验、投影），不导入 `keepsail.store`，不读写任何运行时数据。core 读取 Git
    对象与 owner 配置的现状不在本 Change 内（见"限制"）。
  - 上层只经 `keepsail.store` 的公开接口接触运行时数据。
  - 存储位置、文件锁、原子写入、旧单一日志读取器等是 `keepsail.store` 的私有部分，只有 `keepsail.store` 内部可以导入。

### INVENTORY 运行时数据清单与负责模块

| 运行时数据 | 位置 | 负责模块 |
|---|---|---|
| Change 记录：日志、派生摘要、Change 锁、completion 日志；派生索引 `state.yaml` 与其锁；旧单一日志（含 `init` 创建空文件）与一次性切换及其锁 | `.harness/changes/<id>/`、`.harness/state.yaml`、`.harness/.state.lock`、`.harness/events.jsonl`、切换锁 | `keepsail.store` 的 Change 部分 |
| context 会话记录（会话指针、启动、条目、清单、陈述、回执、轮次）及其锁 | `.harness/operation-logs/context/` | `keepsail.store` 的 context 部分 |
| 尽力而为的操作日志 | `.harness/operation-logs/<子目录>/` | `keepsail.store` 的操作日志部分 |
| 门拦截记录 | `.harness/gate-blocks.jsonl` | `keepsail.store` 的门拦截部分 |
| 验证运行归档（各检查输出、`summary.json`） | `.harness/verification-results/` | `keepsail.store` 的验证结果部分 |
| 观察进程文件：pid 文件（写入、持锁、存活探测）与进程日志 | `.harness/daemon.pid`、`.harness/daemon.log` | `keepsail.store` 的观察进程部分（`daemon.server` 与 `daemon.supervisor` 经它访问） |
| agent 宿主配置、其备份与合并锁 | `.claude/settings.local.json`、`.codex/hooks.json`、备份及合并锁 | `keepsail.adapters.agent`（合并逻辑与各 adapter 给出的相对位置；`init` 的展示路径改由 adapter 提供） |

- `init` 创建运行时区域（目录与空的旧单一日志）改为调用各负责模块完成，结果不变。
- 删除两项遗留数据（用户可见的例外，见"限制"）：`.harness/sensor-results/` 只有 `init` 创建、src 中无人读写，`init` 不再创建；
  `.harness/pending-reviews/` 在 src 中已无写入者，只有 `status` 读取其中旧的 `draft.packet.json` 显示评审进度——移除这一遗留读取，
  `core.paths.pending_reviews_dir` 删除。完整后果：已存在的本地旧 packet 不再参与评审进度的计算——其内容不再显示；原先与该 packet
  的目标相符而计为已导入的来源改列为 stale 并计入 remaining，`status` 的评审进度计数随之改变（例如 "1/2 imported" 变为 "0/2"）；
  `status --json` 中评审进度的 `packet` 恒为 null。gitignore 块的内容不变。
- 不属于运行时数据（各自的写入方式不变）：系统临时目录中的临时文件（bite-test 沙箱、`gh` 正文、同步检查副本）；Git 中的产品与记录
  （知识记录与信号、决定记录、派生文档、`.harness/attestations/`、AGENTS.md、.gitignore、CI 工作流）；owner 配置的写入（`init`、
  `policy`、`adapter` 写的 `.harness/*.yaml`）。另外：`.harness/scratch/`（agent 自己的工作笔记，keepsail 只在门中按路径规则判断）、`.harness/gate-disabled`
  （owner 的开关，hook 只读其存在）、`.harness/review-profiles.local.yaml` 与其他 owner 配置。这些 owner 输入的位置只由 `keepsail.core.paths` 给出（见 GUARD）。
- 实施中若发现清单外的运行时数据，加入清单并按同一原则处理，在实现记录中列出。

### CHANGE-ACCESS Change 记录的访问

- 调用方按 Change id 访问。读取得到一个**视图**：一次读取该 Change 日志所得的不可变值；状态、该 Change 的事件、knowledge
  ledger 与知识输入、报告事实、检查结论都由这个值派生。公开接口不返回运行时文件路径。
- 写入按 id：负责模块在该 Change 的锁内读取日志并以读到的内容校验，然后追加，返回追加后的视图；completion 事务与其恢复在
  负责模块内完成。列出全部 Change、派生摘要与 `state.yaml` 的维护也在负责模块内。
- "由 Change id 找到它的存储位置"只在负责模块的一处实现。#179 重做归档时，定位、列出、移动与追加之间的交错只需在负责模块内部
  处理，调用方不变；本 Change 不声称归档因此无竞态，那些窗口仍由 #179 验收。
- 派生与校验函数（reducer、事件读取、ledger 折叠、知识输入、写入前校验、评审依据、风险边界、交付义务、PR 元数据、
  attestation 构建等）只接收视图或其值，不接收日志路径，不由路径反推工作区。attest 回放副本与 attestation 中的生命周期快照由其字节构造视图，
  不再为派生状态写临时回放文件。
- 一致性与 main 相同：不加锁的读取看到某一时刻的完整前缀，末尾不完整行的处理不变；写入的锁内"校验 → 追加"不变；锁顺序不变
  （Change 锁先于状态锁，从不嵌套）。

### OTHER-STORES 其余运行时数据

- 清单中其余各项同样只经负责模块访问：调用方按标识读写，拿到值；锁（例如 context 会话锁、pid 文件锁）只由负责模块持有，daemon
  hook 与 supervisor 不再自己加锁或拼路径。
- **路径文本与访问能力分开。** 负责模块返回的值可以包含供人查看或作为既有证据记录的路径文本（例如验证结果中仓库相对的
  `summary_path`、`output_path`，它们照旧出现在 `verify --json`、`summary.json` 与事件中，内容不变）。这类文本只用于显示与记录：
  keepsail 代码不以它去定位、读取或写入运行时文件；需要其内容时（例如检查输出的摘要值）经负责模块按标识取得。

### GUARD 守卫

守卫让新出现的同类写法在本地失败；它能识别的形式与上限如下：

- **导入边界**（`.importlinter` 新合同）：`keepsail.core` 不导入 `keepsail.store`；`keepsail.store` 的私有部分（存储位置、文件锁、
  原子写入、旧单一日志读取器）只被 `keepsail.store` 导入——负责模块以外的代码因此无法取得运行时位置函数，也无法对运行时文件加锁。
  现有 `core-is-base` 合同与其知识记录不改。
- **位置构造扫描**（对 src 的静态语法扫描测试）：在负责模块以外，以下形式都使测试失败：
  1. 构造路径时使用 `.harness` 或以 `.harness/` 开头的字符串（作为 `/` 的操作数，或 `Path()`、`joinpath`、`os.path.join`、`open` 的参数），
     owner 输入的位置除外——它们只经 `keepsail.core.paths` 的位置函数给出（本 Change 把各处对 owner 输入位置的拼接集中到这些函数，
     读取方式不变；这一集中由代码评审对照检查，扫描不追踪值的流向，例如 `harness_dir(...)` 的返回值经绑定或传递后再拼接）；门在 `gates.decisions` 中以字符串比较的硬编码白名单不属于路径构造，保持原样（`d-gate-governs-git-product`）；
  2. 构造路径时使用运行时位置的段名（如 `changes`、`events.jsonl`、`state.yaml`、`operation-logs`、`gate-blocks.jsonl`、
     `verification-results`、`daemon.pid`、锁文件名），无论拼在什么值上（例如 `harness / "operation-logs"`）；与运行时数据无关的
     同名用法（例如 openspec 的 `openspec/changes`）列入测试中的明确例外并写明理由。
- **接口形态**：`keepsail.store` 的公开函数不以 `Path` 返回运行时文件位置（按类型注解检查）；core 中的派生与校验函数不接收日志路径。
- **反例**：守卫测试对每种形式各带一个最小反例并断言其失败——完整位置字面量、分段拼接、在变量上拼接段名、`os.path.join`、
  `Path(".harness/…")`、导入 store 私有模块、在 store 外调用文件锁。
- **上限**（如实写入知识记录）：扫描是只看字面量的粗粒度黑名单，只识别上面列出的形式，其余写法一概不识别；例如运行时才算出的字符串（来自配置、变量拼接或外部输入）不能被静态识别；把显示用的路径文本拿去访问
  文件也不能被静态识别。这两类由知识记录的评审条款覆盖，代码评审对照它检查。
- 以 `keepsail knowledge new` 提出一条约束候选，措辞为一般原则（每一份运行时数据只有一个负责模块，其余代码拿值、不持有其路径），
  写明上述上限；可执行检查运行上述合同与扫描（只读、可重入，不写缓存或临时文件到工作区），并经 `keepsail knowledge bite-test`
  确认会拦截。认可由 owner 进行；认可之前不附加 `@knowledge:` 锚点。

### COST 读取次数

- 派生不重读：同一视图上的所有派生不再读日志；写入返回追加后的视图，写后状态与派生摘要的刷新由它得出，不为此再读日志。
- 可判定的上限，在常态下成立：没有其他进程并发追加该 Change，`state.yaml` 可读，该 Change 的派生摘要是当前的（读取计数测试，
  计"读取该 Change 日志文件内容"的次数）：
  - `status <id>`：至多 1 次；
  - `plan ready`、`implementation record`（各含一次追加）：写入前的视图 1 次 + 锁内校验 1 次，共至多 2 次；
  - 一次 PreToolUse hook 调用：普通路径不读 Change 日志（与 main 一样读 `state.yaml`）；`--context` 路径对会话绑定的 Change 至多 1 次。
- 与过去 Change 数量的关系不变（`p-reuse-settled-results-v2`）：列表命令照旧读各 Change 的派生摘要、只重折叠缺失或落后的。
- 常态以外沿用基线，不受上述上限约束：门在决定的计算期间发现日志变化时重读一次、再变化则拒绝；其他进程追加后摘要落后时，刷新
  重新读取该 Change 的日志以折叠摘要；`state.yaml` 缺失或不可读时的修复见下一条。
- 索引修复（owner 2026-12-10 的决定，与基线相同）：单个 Change 的命令遇到缺失或不可读的 `state.yaml` 时，修复它属于工作区级缓存修复，
  与列表命令相同——其他 Change 的摘要缺失或落后时从它自己的日志重新折叠，重建的索引不漏掉任何未结束的 Change；本 Change 已持有的
  视图仍是当前的时，不为此重读。除此之外，单个 Change 的命令不读其他 Change 的日志。

## 限制

- 不改变用户可见的行为：事件格式、日志位置、`state.yaml` 与 `summary.json` 的内容、门的决定、CLI 输出与退出码不变；唯一例外是上面
  列出的两项遗留数据的删除（有旧的 `pending-reviews` packet 时，`status` 不再显示它，评审进度计数随之改变，JSON 中的 `packet` 恒为 null，
  见 INVENTORY）。另一例外是空索引比较的修复（owner 2026-12-11 决定）：已存在但读不出条目的 `state.yaml` 即使应有的条目为空，
  也重写为可读的索引（main 在这种情况下保留原文件不重写）。不实施归档，不改门的判定。
- `d-events-per-change-append-only` 的义务除上述两处例外（索引修复；`init` 为显示读取旧单一日志）外不变；锚点随代码移动。合并前后继记录须经
  owner 认可，锚点改指后继记录，复核后 reconcile。
- core 中读取 Git 对象与 owner 配置的现状不在本 Change 内（属于更大的纯逻辑/I/O 分离问题，未出现本类缺陷）。
- 运行时数据按 checkout 存放的现状不变（worktree 问题另行记录）。
- 测试的断言不变；测试中直接构造日志位置的准备代码改为使用测试辅助函数或公开接口（tests 不受上述合同约束）。例外：断言针对的是
  被删除的路径接口（包括接收路径或 lines 的旧签名），或是一个日志记多个 Change 的写法时，改用替代接口检查同一个事实；旧断言比较的对象
  随接口删除而不复存在时，改为在替代接口上检查对应的事实。这些断言与两项删除对应的断言逐项列在附录中，附录以外的断言不变。
- 门的放行规则（`gates.decisions` 中硬编码的路径白名单）不变（`d-gate-governs-git-product`）。
- 不引入新的锁、缓存或后台进程；不为旧接口保留兼容层（`p-design-for-open-source-users`：目前没有其他用户）。不可变值上的惰性计算
  （例如视图 `ChangeLog` 以 `functools.cached_property` 按需计算并保留的 `lines`、`effective_lines`）不算新缓存：结果随这个值存在，
  由同一份内容算出，不会落后于事实源（owner 2026-12-11 选定）。
- hook 直接加载工作区源码：每一步的中间状态都必须可运行；hook 导入的文件整体写入并先做导入与 `load_state_snapshot` 冒烟检查。

## 验收

- `lint-imports`（全部合同）、守卫测试（含反例失败）、`ruff`、`mypy` 通过。
- 全量测试通过，且除测试准备代码与附录中列出的断言外，断言不变。
- 读取计数测试（COST）通过。
- 守卫（合同、位置构造扫描、接口形态）通过，且每个反例都使其失败；清单中每个位置只出现在表中所列的负责模块。
- 知识约束候选已提出并 bite-test 为"bites"；`keepsail knowledge check --changed`、`keepsail doc check` 与 `keepsail verify` 通过；
  后继记录 `d-events-per-change-append-only-v2` 经 owner 认可，锚点改指它并复核后 reconcile。
- `docs/implementation-architecture.md` 按 PRINCIPLE 更新。

## 范围（估计）

- `docs/implementation-architecture.md`、`docs/knowledge/`（新候选记录）、`.importlinter`
- 新增 `src/keepsail/store/`；由 `src/keepsail/core/` 移入其中或改为接收值：`paths.py`、`writer.py`、`post_emit.py`、`state_yaml.py`、
  `state_snapshot.py`、`active_change.py`、`log_switch.py`、`_legacy_log.py`、`file_lock.py`、`gate_blocks.py`、`context.py`、
  `knowledge.py`、`reducer.py`、`review_verdict.py`、`emit_validation.py`、`review_basis.py`、`transition_guard.py`、`review_bundle.py`
- `src/keepsail/cli/`、`src/keepsail/daemon/`、`src/keepsail/sensors/verification_runner.py`、`src/keepsail/engineering/`
  （`attestation.py`、`delivery_policy.py`、`pr_metadata.py`、`operation_log.py`、`value_report.py`）、`src/keepsail/adapters/`
  （`framework/openspec.py`、`framework/superpowers.py`）、`src/keepsail/gates/` 中使用上述接口的文件
- 相应的单元、集成与端到端测试，及 `tests/` 中的测试辅助函数

## 附录：相对 main 改了断言的测试（修订 5）

对照方法：逐个测试函数比较 main 与本分支中的断言语句（测试路径相对 `tests/`）：修订 4 为 `4c9ac32` 对 `76541e3`（第 1–50 项）；
修订 5 合并 #181 后为 `a01b22c` 对合并后的分支，多出第 51 项，其余 50 项不变。类别：
M 为被删除的路径接口改为替代接口（例如 `change_events_path` → `changes.read`/`log()`、`derive_state(<路径>)` → `derive_state(<视图>)`、
`gate_blocks_path` → `read_blocks`），检查的事实不变；+ 为只增加断言；D 为删除 `pending-reviews` 读取的后果；
I 为接口改为值或"一个日志只记一个 Change"之后，旧断言比较的对象不复存在，改为在替代接口上检查对应的事实（各行写明）。
合计 51 项：M 37、+ 2、D 6、I 6。

| # | 测试 | 删/增 | 类别 | 说明 |
|---|---|---|---|---|
| 1 | `integration/cli/test_init.py::test_init_creates_all_subdirs` | -0/+1 | + | 只增加断言 |
| 2 | `integration/cli/test_pr_emit_opened.py::test_invalid_slug_exits_1_before_emit` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 3 | `integration/cli/test_status.py::test_status_current_imported_source_is_not_also_stale_and_exhaustion_is_actionable` | 改名为 `test_status_ignores_retired_packet_and_exhaustion_is_actionable`，断言改写 | D | 删除 `pending-reviews` 读取的后果（见 INVENTORY）：旧 packet 不再参与，原先计为已导入的来源改为过期/剩余；测试未删除 |
| 4 | `integration/cli/test_status.py::test_status_invalidates_retained_receipts_when_packet_target_is_not_current_head` | -4/+2 | D | 删除 `pending-reviews` 读取的后果（见 INVENTORY） |
| 5 | `integration/cli/test_status.py::test_status_json_carries_independent_review_progress` | -1/+3 | D | 删除 `pending-reviews` 读取的后果（见 INVENTORY） |
| 6 | `integration/cli/test_status.py::test_status_shows_independent_review_progress` | -3/+5 | D | 删除 `pending-reviews` 读取的后果（见 INVENTORY） |
| 7 | `integration/cli/test_status.py::test_status_shows_profile_even_without_source_instructions` | -1/+1 | D | 删除 `pending-reviews` 读取的后果（见 INVENTORY） |
| 8 | `integration/daemon/test_hook_entry.py::test_allow_records_nothing` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 9 | `integration/lifecycle/test_knowledge_capture.py::test_a_doubt_is_traced_then_filed_and_is_never_a_record` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 10 | `integration/lifecycle/test_knowledge_capture.py::test_close_out_states_none_with_a_reason_or_lists_the_candidates` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 11 | `integration/lifecycle/test_knowledge_policy_bootstrap.py::test_first_candidate_completes_normal_delivery_without_authority` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 12 | `integration/lifecycle/test_plan_authority.py::test_added_fixture_completes_real_verification_under_same_approval` | -2/+2 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 13 | `integration/lifecycle/test_plan_authority.py::test_external_failure_and_empty_output_emit_no_core_review_events` | -2/+2 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 14 | `integration/lifecycle/test_trusted_check_execution.py::test_candidate_check_removal_runs_old_check_and_blocks_done` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 15 | `integration/store/test_writer_concurrency.py::test_process_race_single_slot_stays_ordered` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 16 | `integration/store/test_writer_concurrency.py::test_thread_race_single_slot_stays_ordered` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 17 | `unit/adapters/framework/test_openspec.py::test_observe_does_not_write_events` | -2/+2 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 18 | `unit/cli/test_implementation.py::test_reopen_returns_rejected_code_to_editing` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 19 | `unit/core/test_completion_transaction.py::test_process_exit_recovers_only_the_missing_suffix` | -2/+2 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 20 | `unit/core/test_completion_transaction.py::test_short_writes_and_interrupted_recovery_are_resumable` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 21 | `unit/core/test_emit_validation.py::test_emit_implementation_complete_needs_no_prior_verification` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 22 | `unit/core/test_emit_validation.py::test_emit_valid_path_succeeds` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 23 | `unit/core/test_emit_validation.py::test_find_ordering_violations_missing_file_is_empty` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 24 | `unit/core/test_emit_validation.py::test_find_ordering_violations_tolerates_malformed_line` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 25 | `unit/core/test_ledger_expansion.py::delivered` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 26 | `unit/core/test_ledger_expansion.py::test_ledger_prefix_hash_revision_and_snapshot_isolation` | -1/+3 | I | 接口改为值以后增加了断言（快照隔离） |
| 27 | `unit/core/test_ledger_expansion.py::test_passing_lines_or_not_gives_identical_states_and_events` | -7/+8 | I | `ledger_snapshot`、`derive_state`、`_current_state`、`_change_event_types`、`_tail_events_for_change` 的旧签名接收路径（后三者另收 lines=），改为只收视图或行之后，"传路径与传 lines 结果相同"的对照对象不复存在，改为检查同一视图上的派生结果一致；`read_change_events` 仍收 lines=，保留"默认与显式 lines 结果相同"的对照 |
| 28 | `unit/core/test_paths.py::test_gate_blocks_path_is_under_harness` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 29 | `unit/core/test_paths.py::test_path_helpers` | -4/+4 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 30 | `unit/core/test_paths.py::test_pending_reviews_dir` | 删除 | D | 删除 `pending-reviews` 读取的后果（见 INVENTORY） |
| 31 | `unit/core/test_paths.py::test_verification_path_helpers` | -1/+2 | M | 目录名 00:00:00Z→00-00-00Z：main 的调用方都先做 replace(":", "-")，new_run 也是如此，磁盘上的名字不变 |
| 32 | `unit/core/test_reducer.py::test_reducer_prefix_consistency` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 33 | `unit/core/test_review_verdict.py::test_read_change_events_missing_file_returns_empty` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 34 | `unit/daemon/test_codex_context_hook.py::test_cli_finalization_requires_actual_returns_and_prompt_reminds_pending_acquisition` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 35 | `unit/daemon/test_codex_context_hook.py::test_codex_complete_cli_returns_require_observed_root_turn` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 36 | `unit/sensors/test_dispatcher.py::test_dispatcher_refreshes_state_after_emit` | -1/+1 | M | 只改断言附带的消息文本 |
| 37 | `unit/sensors/test_dispatcher.py::test_dispatcher_runs_matching` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 38 | `unit/sensors/test_dispatcher.py::test_dispatcher_skips_non_matching_sensors` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 39 | `unit/sensors/test_dispatcher.py::test_dispatcher_with_empty_sensors_list` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 40 | `unit/store/test_context.py::test_cleanup_keeps_legacy_raw_and_cleanup_failure_cannot_keep_old_epoch` | -5/+5 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 41 | `unit/store/test_gate_blocks.py::test_read_blocks_missing_file_is_empty` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 42 | `unit/store/test_gate_blocks.py::test_record_block_appends_not_overwrites` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 43 | `unit/store/test_gate_blocks.py::test_record_block_never_raises_when_dir_missing` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 44 | `unit/store/test_switch.py::test_former_log_with_only_finished_changes_switches_and_is_not_read_again` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 45 | `unit/store/test_writer.py::test_ordinary_batch_git_subject_keeps_the_live_knowledge_basis` | -3/+3 | I | 一个 writer 只对应一个 Change，场景由三个 Change 改为同一 Change；main 中第二个事件传 None，表示"从磁盘读未追加的 ledger"（读到的正是 prefix），head 传入 prefix 视图的值：知识基础相同，但不再读磁盘 |
| 46 | `unit/store/test_writer.py::test_writer_appends_multiple_events` | -1/+1 | I | 一个 writer 只对应一个 Change，区分事件的方式由 change_id 改为 event_id |
| 47 | `unit/store/test_writer.py::test_writer_appends_one_event` | -0/+1 | + | 只增加断言 |
| 48 | `unit/store/test_writer.py::test_writer_lock_path_is_events_lock_sibling` | -1/+1 | M | 被删除的路径接口改为替代接口，检查的事实不变 |
| 49 | `unit/store/test_writer.py::test_writer_multi_process_append_no_loss` | -1/+1 | I | 一个 writer 只对应一个 Change，区分事件的方式由 change_id 改为 event_id |
| 50 | `unit/store/test_writer.py::test_writer_threaded_concurrent_append_no_loss` | -1/+1 | I | 一个 writer 只对应一个 Change，区分事件的方式由 change_id 改为 event_id |
| 51 | `integration/cli/test_pr_resolve_slug.py::test_clean_ci_checkout_can_decorate_without_a_local_change_log` | -1/+1 | M | 来自 main #181（修订 5）：`change_events_path(root, SLUG).exists()` 改为 `changes.has_log(root, SLUG)`，检查的事实（元数据引导不创建该 Change 的日志）不变 |
