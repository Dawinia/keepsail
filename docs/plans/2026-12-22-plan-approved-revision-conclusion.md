---
change: 2026-12-22-plan-approved-revision-conclusion
stage: plan
---

# 在 PLAN_APPROVED 提交的计划修订，可以在这个状态下得到结论（#195）

关联 #195，基线 main a1f77a5。

## 目的

计划获批之后、开始实施之前，可以用 `plan redeclare --plan` 提交修订。修订在哪个状态提交，就应当能在哪个状态导入它的评审结论，
不必先运行 `implementation start`。

## 问题与复现

基线 a1f77a5，临时仓库（真实 Git，安装后的命令行程序）：Change 到 `PLAN_APPROVED`，不开始实施，提交修订，修订为 `pending`。

- 导入批准：退出码 2，`event 'plan_approved' illegal from state 'PLAN_APPROVED'`，没有写入事件。
- 导入拒绝：退出码 2，`event 'plan_rejected' illegal from state 'PLAN_APPROVED'`，没有写入事件。
- 对照：开始实施之后提交同样的修订，两种结论都能导入，状态不变。

原因：`core/transitions.py` 为实施开始之后的四个状态写了计划结论的转换，漏了 `PLAN_APPROVED`。

## 承诺

### IMPORT 待审修订的结论可以导入

`PLAN_APPROVED` 状态下有待审修订时，`review import` 接受它的结论：

| 结论 | 生效的批准 | 修订 | 状态 |
|---|---|---|---|
| 批准 | 换成这份修订的批准 | 不再待审 | 仍是 `PLAN_APPROVED` |
| 拒绝 | 不变 | 标为已拒绝 | 仍是 `PLAN_APPROVED` |

写入的事件与实施期间导入同类结论时相同。以 `supersedes` 替换已有结论、不带 `supersedes` 的第二个结论被拒绝、已撤回的修订只留档、
另一个对象的迟到结论只留档：这些规则也与实施期间相同。

### NO-PENDING 没有修订时仍不接受新的计划结论

`PLAN_APPROVED` 状态下没有提交过修订，或者上一份修订已经获批，新的计划结论一律拒绝，不写入任何事件，带不带 `supersedes` 都一样。

转换表只看状态，看不到有没有修订，所以这一条由写入前的校验保证。校验对没有计划对象的旧格式 Change 目前会提前放行，
本 Change 让它在 `PLAN_APPROVED` 下同样拒绝。

### UNCHANGED 其他行为不变

- 其他状态的转换不变；`PLAN_APPROVED` 的其他转换不变。
- 不改事件格式、评审认可策略和 `knowledge export` 的行为。
- 已有记录的解读不变：对本机现有的 Change 记录和仓库中的 attestation，改动前后折叠出的状态相同。

## 限制

- 拒绝后的修订仍算未了结，和其他状态一样：先撤回才能提交下一份。本 Change 不改。
- `store/_legacy_log.py` 是旧版读取器的冻结副本，不改。

## 文件范围（估计）

- `src/keepsail/core/transitions.py`、`src/keepsail/core/emit_validation.py`
- `tests/unit/core/test_transitions.py`、`tests/unit/core/test_emit_validation.py`
- `tests/integration/lifecycle/test_knowledge_use.py`
- `docs/state-machine.md`（由脚本生成）
- `docs/plans/2026-12-22-plan-approved-revision-conclusion.md`

## 验收

1. 批准：在 `PLAN_APPROVED` 导入修订的批准，退出码 0，写入 `review_evidence_imported` 与 `plan_approved`；生效的批准是这份修订，
   没有待审修订，状态仍是 `PLAN_APPROVED`。
2. 批准之后能继续走完：开始实施、`done`、代码评审通过，`attest write` 与 `attest verify` 通过，记录中的计划批准是这份修订的批准。
3. 拒绝：退出码 0，写入 `review_evidence_imported` 与 `plan_rejected`；生效的批准与导入前完全相同，修订为已拒绝，状态仍是 `PLAN_APPROVED`。
   同一个测试在 `IMPLEMENTATION_IN_PROGRESS` 下也跑一遍，两边结果一致。撤回被拒的修订后，可以再提交一份并获批。
4. 没有修订：从未提交过、上一份修订已获批，两种情形下批准与拒绝、带与不带 `supersedes` 都是退出码 2，没有写入事件。
5. 旧格式的 Change 在 `PLAN_APPROVED` 下直接写入 `plan_approved` 或 `plan_rejected` 被拒绝；在其他状态下的结果与基线相同。
6. IMPORT 中其余四条规则（替换、缺少 `supersedes`、已撤回、迟到结论）在 `PLAN_APPROVED` 下各有一例。
7. 转换表除新增 `PLAN_APPROVED` 的 `plan_approved`、`plan_rejected` 两行外没有变化，由 `docs/state-machine.md` 的 diff 证明。
8. 原来断言 `PLAN_APPROVED` 下导入被拒的那段测试，改为断言可以导入；其余现有测试不改动并通过。
9. 用同一个脚本比较改动前后对现有 Change 记录与 attestation 的折叠结果，没有差异。
10. 复现脚本在本 Change 上重跑：两种结论都能导入，没有修订时仍被拒绝。
11. 全量 pytest、ruff、mypy、`keepsail knowledge check`、`keepsail doc check` 通过。
12. 计划与代码按当前认可流程评审。本计划不授权推送与合并。
