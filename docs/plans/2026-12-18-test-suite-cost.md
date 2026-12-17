---
change: 2026-12-18-test-suite-cost
stage: plan
---

# 测试套件：删掉无用的测试，让全量运行从约 50 分钟降到约 10 分钟

基线 main 7b034db。owner 于 2026-12-18 的要求（原文）："根据产品架构，扫一下目前 test 相关是否有问题，每次 pytest 都得 50min 左右，
效率很低。无用的 test 和面子工程的 test 直接删除，有用的优化"。

## 现状（在 owner 的 Windows 机器上实测）

- 串行全量：3373 通过、50 跳过，51 分 11 秒。
- 约四分之三的时间花在启动 git 子进程上，每次约 75 毫秒，全量两万多次。最慢的 9 个文件占三分之二。
- 仓库已带 pytest-xdist，但直接运行 `pytest` 是串行的。同样的测试用 6 个进程并按空闲分配（`--dist worksteal`）为 14 分 8 秒，
  结果相同；默认的分配方式会把最重的一串测试压在一个进程上，为 28 分 29 秒（含覆盖率采集）。10 个进程为 13 分 24 秒，机器已饱和。
- `2026-11-29-restore-serial-pytest` 收回的是必需检查命令里临时放宽的 `-n 2`，并写明 xdist 仍可手动使用。现在必需检查的结论来自
  GitHub CI，本 Change 不改它的命令，也不让它并行，所以两者不冲突。
- 一部分测试不保护产品的任何承诺：它们测的是没有调用者的代码、已经完成的一次性切换、常量和 dataclass 的默认值、终端画面的排版，
  或把另一条测试重写一遍。

## 承诺

### CUT 只删不保护产品承诺的测试

`docs/product-architecture.md` 规定的行为是判断依据。只有符合下面一条的测试才删：

1. **被测代码没有调用者。** 产品不启动、不管理评审者，评审编排留下的 `engineering/review_budget.py`、`engineering/review_contract.py`、
   `core/review_bundle.py`、`core/review_checklist.py`、`adapters/reviewer/` 只剩测试在用。删它们的测试；这些源码本身不在本 Change 内处理。
2. **已经完成的一次性切换的验收。** `test_policy_migration.py`（从已停用的 Ed25519 版本迁移）和 `test_plan_authority.py` 中的
   `test_a17_candidate_import_path_cannot_replace_trusted_verifier`。后者的结论仍由 `test_trusted_verifier_workspace.py`、
   `test_attestation_v4_gate.py` 的旧格式用例和 `test_keepsail_workflow.py` 保护。随前者删去只有它使用的开发依赖 `cryptography`。
3. **只重述实现。** 常量表、默认值、frozen、抽象类不能实例化、子类关系、重新导出、路径拼接。
4. **只固定外观或措辞。** 终端的字形、颜色、空行、换行和折叠方式；帮助文本和 AGENTS.md 片段的遣词。
5. **重复。** 另一条保留的测试已经以相同或更强的方式断言同一行为。

不删的：批准与计划授权、编辑门的判定与失败即拦、日志只追加与状态折叠、存储并发与原子性、知识的识别、交付与一致性、attestation/v4 与合并关口、
检查结论、评审结论导入、策略接受、CLI 的退出码与 JSON、adapter 安装不破坏用户设置、`init` 实际写出的内容及取消与中断、
终端能力不足时的降级、路径不被截断、AGENTS.md 不教 agent 关闭门。

### COVER 删除不得让在用的产品代码失去覆盖

以基线的逐测试分支覆盖为准。删改后，基线覆盖过的分支若不再被任何测试执行，它必须属于 CUT 第 1 条的模块、`cli/init_ui.py` 的画面渲染，
或者子类声明检查、空实现这类第 3 条的代码；否则恢复或补上测试。对照结果随代码评审一起给出。

### FAST 本地默认并行

在本机运行目录范围的 pytest（包括不带参数的 `pytest`）时，默认用 CPU 数一半的进程、按空闲分配。下列情形保持串行：只指定了测试文件或单条用例、
自己给了 `-n` 或 `--dist`、使用 `--pdb`、没有安装 xdist、在 GitHub Actions 上。CI 的命令和必需检查都不变。

### REUSE 有用的重测试不重复建库

- 同一进程里，多条测试共用的前置状态（已交付的仓库、编辑门的几处工作树）只用真实操作建一次，之后每条测试得到自己的副本，互不影响。
- 参数组合只保留能区分行为的；同一个收尾流程不在每个变体里重复。每一种被测情形（每种事实、每个缺陷、每个入口）仍至少在它所针对的执行点断言一次。
- 测试仍使用真实 git 和真实 CLI，不伪造 git 结果，也不在命令之间共用产品的缓存。

### BOUND 不碰的东西

不改 `src/`、`.github/workflows/`、`.harness/verification.yaml` 和知识记录的正文。workflow 按路径点名的测试文件全部保留。

## 验收

| 要求 | 检查 |
|---|---|
| 结果 | 全量 `pytest` 通过，没有新增的跳过；串行与并行的通过数相同 |
| 时间 | 同一台机器、没有其他负载时，不带参数的 `pytest` 不超过 12 分钟 |
| COVER | 基线与改后的分支覆盖对照，逐条说明失去的部分 |
| FAST | 测试覆盖：目录范围并行；单文件、显式 `-n`、`--pdb`、GitHub Actions、没有 xdist 时不变 |
| BOUND | `git diff --stat` 中没有上述路径；`test_ci_workflow_test_paths.py` 通过 |
| 其他 | ruff、mypy、`knowledge check`、`doc check` 与 CI 通过 |

## 不在本 Change 内

删除第 1 条所列的源码模块；更正 `test.yml` 里提到旧依赖的注释（改 workflow 需要 owner 接受风险边界）。两项作为后续事项报告给 owner。

## 范围（估计）

- `docs/plans/2026-12-18-test-suite-cost.md`
- `tests/`
- `pyproject.toml`
- `uv.lock`
- `README.md`
