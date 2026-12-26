---
change: 2026-12-25-one-authority-rule
stage: plan
---

# 合并门禁与写入用同一套批准规则

## 目的

一个 Change 的每一步是否成立，现在由两处代码判断：写入日志时一处，合并门禁重放交付记录时另一处。两处不一致，有两个后果：

- **`done` 放行了交付不了的 Change。** 计划重新批准后没有重新记录实施评估，`done`、代码评审和 `verify` 都通过，到 `attest write` 才失败，提示只有 “lifecycle snapshot does not restore current authority and coverage”，没有说该做什么。
- **门禁比写入宽。** 写入时会被拒绝的步骤，出现在交付记录里时门禁接受。

本 Change 让门禁用写入时的规则判断交付记录的每一步，并让写入时也检查评估是否属于当前批准。
它是重构的第 3 步，由负责重构的协调者在 owner 设定的目标（架构合理、性能高）下提出。

## 依据

- 写入时，`core/emit_validation.py` 的 `validate_authority_context` 按“之前的状态 + 新事件”判断；门禁在 `core/attestation_replay.py` 用另外两个函数检查评估和评审引用，只看其中一部分。
- 缺陷的原因：写入时只查“有没有评估”，生成交付记录时（`core/attestation_format.py`）只取属于当前批准的评估。
- 基线是 main 7b17629，第 1、2 步与 #146 都已合并。
- 产品依据：`docs/product-architecture.md` 的 F1（未满足的义务不能当作完成）；`docs/product-foundations.md` 的基础 3 和 O1–O4、O6。

## 承诺

### DONE 缺少属于当前批准的评估时，done 拒绝

- 计划重新批准后没有重新记录评估，`done` 以 2 退出，不写入事件，并提示执行 `keepsail implementation record`；记录后再运行 `done` 即可继续。
- 已经按旧行为越过 `done` 的 Change，`attest write` 拒绝时给出同样的提示。代码没有变时，补一次 `implementation record` 即可写出交付记录，不需要新的代码评审。

### GATE 合并门禁拒绝下表的记录

合并门禁从接受改为拒绝，理由与写入时相同。可信基线启用了 v1 策略或没有策略时都一样。

| | 新增拒绝的记录 | 产品依据 |
|---|---|---|
| 1 | 评估引用了批准的计划里没有的承诺 | 基础 3、O3：实现要能追溯到获批的承诺 |
| 2 | 评估属于另一次批准，或属于另一个 Change | O3：旧批准不覆盖变化的部分 |
| 3 | 评估没有内容（例如缺少理由） | O2：边界内的调整要留下判断依据 |
| 4 | 计划批准依据的结论，已被后来的结论取代 | F1：被取代的结论不再有效 |
| 5 | 代码评审结论早于实施完成 | O4：不能把旧代码的证据当作新代码的证据 |
| 6 | 计划批准没有指明依据的结论 | O1、O6：批准要有明确结论和来源 |
| 7 | 步骤缺少必需的内容：计划 subject、代码 subject、检查结论 | F1 |
| 8 | 顺序不对：评估或其他实施步骤早于批准；实施完成时评估或覆盖清单还不齐；没有新的候选计划却再次批准 | F1 |
| 9 | 同一份评审结论导入两次 | O6 |
| 10 | 评审结论不针对当时的计划或代码 | O4 |
| 11 | 计划的拒绝或撤回与候选计划不符 | O1 |

原来被拒绝的记录，在验收第 2 条的用例和随机改写的样本中仍然被拒绝。

### REFERENCE 写入时也拒绝多余的评审引用

- 只有四种步骤说明自己依据哪一份评审结论：批准计划、拒绝计划、代码评审通过、代码评审失败。其他步骤带有评审引用版本（`review_reference_version`）时，写入时也拒绝，理由与门禁给出的相同。
- 门禁原来就拒绝这样的记录，现在仍然拒绝。

### KEEP 已有的记录和常用流程仍然通过

- 交付记录的格式不变；已提交的 v4 记录重新写出，字节相同。
- 已提交的 v4 记录和验收第 4 条列出的流程，在新规则下都通过。

## 限制

- **门禁只检查 PR 中新增的交付记录。** 已经合并的记录不会重新检查。
- **上表的记录预计只来自改写，或写入规则不同的其他版本。** 证据是样本，不是穷举：基线上 18 份已提交的 v4 记录在新规则下都通过；20 份真实日志（4,390 个事件）中，没有一次已完成的 `done` 会被新规则拒绝，也没有多余的评审引用版本。
- 已提交的记录都是 v1 策略；v2 策略和没有策略的情形只有临时仓库中的流程作证据。
- 代码评审通过之后，依据的结论是否又被取代，写入和门禁都不检查，本 Change 不加。
- 规则只检查引用和完整性，不判断评估的理由是否正确。
- 门禁仍单独检查写入规则之外的事：把标记为“仅供历史”的结论当作依据、最终生效的结论由可信基线的策略认可、代码 subject 与 PR 一致、必需检查、风险边界、知识义务和绕过的披露。
- `store/_legacy_log.py` 保留不改。它按前一个版本的规则读取旧的单一日志，是有意冻结的副本。
- 不防止有人伪造记录（`p-owner-env-not-adversary`）；不加签名，也不逐条重放命令。
- 部分拒绝的文字会变。不承诺性能提升。

## GATE-CHANGE 门禁变化声明

合并门禁会多拒绝 GATE 表中的记录，没有要放宽的拒绝。第 1–6 行 owner 于 2026-12-24 同意，其余 owner 于 2026-12-25 同意；范围是写入时已经拒绝的记录。第 2 行的“另一个 Change”和第 8 行的后两种情形，写入时同样已经拒绝，但两次同意的清单没有逐一写出，在此补明。
写入时多拒绝的只有两种内容：DONE 的“没有属于当前批准的评估”，原来到 `attest write` 才拒绝；REFERENCE 的“多余的评审引用”，原来由门禁拒绝，owner 于 2026-12-26 同意写入时也拒绝。

本 Change 不修改 `.harness/review-recognition.yaml`、`.harness/verification.yaml`、`.github/workflows/lint.yml` 和 `.github/workflows/test.yml`，认可策略与必需检查没有差异，所以不是 keepsail 定义的风险边界：不使用 `RISK-BOUNDARY`，也没有可供 `policy accept` 记录的内容。
做法与 `2026-12-01-git-resident-knowledge`、`2026-12-03-knowledge-use` 和 `2026-12-04-knowledge-capture-and-decay` 相同：在计划中声明，由 owner 授权。实施中若需要改动这四个文件，先停下来修订计划。

## 文件范围（估计）

- `src/keepsail/core/`：`approval.py`、`emit_validation.py`、`attestation_format.py`、`attestation_replay.py`、`attestation_v4.py`、`reducer.py`
- `src/keepsail/cli/done.py`
- `tests/integration/lifecycle/test_one_authority_rule.py`（新增）、`tests/unit/core/test_attestation_v4.py`、`tests/unit/core/test_knowledge.py`
- `docs/implementation-architecture.md`（交付记录一节说明门禁用写入时的规则）
- 第 2 步代码评审留下的两处小修正，与上面的承诺无关：`tests/unit/core/test_ledger_expansion.py` 的可变全局变量检查补上 `keepsail.core.effective_events`；`.importlinter` 的说明不再称每条约束都是已批准的决策

## 顺序

`2026-12-24-split-core-approval`（第 2 步）已合并。本 Change 自己的 PR 由可信基线上的旧门禁验证。

## 验收

下面的“基线”指实施时所在的 main。

1. **DONE**（`test_one_authority_rule.py`）
   - v1、v2 需要代码评审、v2 不需要代码评审三种策略下：实施评估记录之后增加一条承诺并重新批准，`done` 以 2 退出，输出含 `implementation record`，日志字节不变；重新记录后，走到 `attest verify` 以 0 退出。
   - 让一个 Change 按旧的行为越过 `done`、代码评审和 `verify`：`attest write` 以 1 退出，输出含 `implementation record`；只补一次记录，`attest write` 与 `attest verify` 即以 0 退出。
2. **GATE**（同一文件，另加一次性的随机改写）
   - 以一份通过的记录为底，对表中每一行至少改出一份（共 18 份），v1 策略和没有策略的可信基线各做一遍：基线版本的 `attest verify` 都以 0 退出，新版本都以 2 退出。
   - v1 策略下，把同样的步骤交给写入时的检查：基线版本和新版本都拒绝，新版本的理由与门禁给出的相同。
   - 门禁原来就拒绝的两种情况仍以 2 退出：不需要评审引用的步骤带有评审引用版本；计划批准或代码评审依据的结论标记为“仅供历史”。
   - 以第 4 条流程写出的记录为底，用固定的种子随机改写 6,000 份，基线与新版本分别判断：没有一份从拒绝变为通过。这是样本，不是穷举。
3. **REFERENCE**（同一文件）
   - 以一份通过的 v1 记录为底，其中不属于那四种的步骤，逐个交给写入时的检查：不带评审引用版本时接受；带上时拒绝，理由与门禁相同。基线版本带上时也接受。
   - 门禁一侧由第 2 条的“门禁原来就拒绝”一项验证。
4. **KEEP**
   - 实施时已提交的每份 v4 记录，按它自己的可信基线和提交做完整的门禁验证：基线与新版本都通过；重新写出的字节与原文件相同。
   - 下列流程经命令行走到交付，由基线版本写出的记录新版本验证通过，由新版本写出的记录基线版本验证也通过：v1；v2 需要评审；v2 不需要评审；v2 按范围评审（命中与未命中各一）；可信基线已去掉策略；计划先被拒绝再批准；两次计划结论之间认可策略变了；代码被拒绝后修改；代码被拒绝后对同一份代码改为批准；修订计划后重新记录；提交修订后撤回；重新批准后补记录。
5. **现有测试**：基线收集到的每一项测试仍被收集，没有新增跳过或预期失败。修改过的断言只有 `test_knowledge.py` 中直接调用被删除函数的两行，改为用新的规则检查同一件事；另有 `test_attestation_v4.py` 的两个测试改了被替换函数的名称。
6. 完整套件、`ruff check src tests scripts`、`mypy`、`lint-imports`、`keepsail knowledge check` 与 `keepsail doc check` 通过。
7. 计划与代码按当前认可流程评审。评审前不 push；本计划不授权推送与合并。
