---
change: 2026-11-29-issue-155-event-staging
stage: plan
---

# 在内存中校验待追加事件

关联 [GitHub Issue #155](https://github.com/Dawinia/keepsail/issues/155)。

Windows 上对 45,000,000 字节的合成日志执行单事件校验，五次 `_validate_batch` 的中位数为
543.03 ms，预展开有效行后为 368.77 ms，空批次的临时文件复制与删除为 30.50 ms。
在校验阶段终止 Git hook 触发的写入进程，两次都留下与原始日志逐字节相同的 `.events-*.tmp`，
原始日志未改变。Windows 共享冲突持续时，`_remove_staged` 重试后仍抛出错误 32；及时释放句柄后删除成功。
复现数据位于本 worktree 的 `.harness/scratch/2026-11-29-issue-155-event-staging/`。

## 承诺

### MEMORY 在内存中校验事件前缀

常规追加和历史恢复通过内存传递校验所需的原始前缀字节与有效事件视图，停止创建 `.events-*.tmp`。
按顺序验证批次，每条候选事件能看到该批次已经通过的事件。保留 JSONL 的有效事件展开、Git subject 的
knowledge basis 来源以及其他权限前置条件。正式日志在整批校验通过后才追加。保留面向真实日志的 dry-run 行为。

### APPEND 保留追加和恢复保证

保留写入锁、完整性检查、`O_APPEND` 和 `fsync`。完成事务保留现有 journal 的持久化、校验和与缺失后缀补写，
使用 journal 绑定的原始前缀做恢复校验。已经持久化的事件字节保持原样，状态继续从事件日志派生。
保留 completion journal 暂存清理的 Windows 重试及持久共享冲突报错语义。

### SCOPE 本次移除校验文件复制

复用调用方已有的原始前缀和有效事件行。全历史读取、解析与重放仍随日志增长；增量索引、事件载荷缩减、
旧残留文件清扫以及 completion journal 协议变更留在本次范围之外。

### EVIDENCE 回归与复测

覆盖批次内依赖、后续候选校验失败时前缀不变，以及正常写入、完成恢复和历史恢复的现有行为。
针对批次或恢复读取原始前缀的地方检查权限依据与既有行为一致。用同一份约 45 MB 的合成前缀复测校验耗时，
在隔离日志上再次终止校验中的 hook 写入进程，检查日志前缀和 `.events-*.tmp`。确认 append-only 约束后记录
`keepsail decision reconcile d-events-append-only`。团队确认没有并行 verify 后再启动正式验证。

## 文件范围（估计）

- `docs/plans/2026-11-29-issue-155-event-staging.md`
- `src/keepsail/core/writer.py`
- `src/keepsail/core/emit_validation.py`
- `src/keepsail/core/recovery.py`
- 对应的 writer、completion、emit validation、ledger expansion 与历史恢复测试
