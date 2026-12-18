---
change: 2026-12-18-review-cleanup
stage: plan
---

# #188 后续清理

基线为合并 #188 后的 main 4e87621。本地与 origin/main 一致。

## 承诺

### CUT

删除经 CodeGraph 和入口核查无外部产品调用的旧评审编排及专用辅助函数，同步清理专用测试、失效例外和说明。保留 review import、退役命令报错、历史读取、共享能力和 init。

### RISK-BOUNDARY

仅改 .github/workflows/test.yml 的 delivery-policy-wheel 注释，保留全部执行语义和旧交付义务，由 owner 本人执行 policy accept。

### README

README.md 说明单文件默认单进程，显式 -n 仍生效。

## 删除依据和范围

- CodeGraph 对每个文件的跨文件入边显示，engineering/review_contract.py、review_budget.py 和 adapters/reviewer 的 registry、__init__ 没有外部产品调用者。core/review_bundle.py 只供 contract 使用，core/review_checklist.py 只供 contract 和 bundle 使用。两个 CLI 协议实现只由该 registry 引入，base 只在包内使用。删除这九个文件。
- 核对 pyproject 三个脚本、CLI 延迟加载表、daemon/hook、adapter 注册和动态导入。review 指向 cli.review，未发现到上述模块的入口。核对同文件引用，保留历史事件、报告和状态使用的预算计数、用量计算和 profiles。
- 删除 scope_match 的两种 split、diff 参数、提交摘要和祖先判断（含私有实现），paths.review_checklists_path、review_verdict.derive_open_findings 和 adapters.registry 的 resolve_spec_plan_paths 及其私有路径转换。保留共用的 Git 事实、匹配、历史 verdict 判定和验证器调用的 spec_paths。只移除对应测试及已删路径的扫描例外，保留扫描器检错测试和其他缓存断言。修正过时注释及 change start 的 framework 帮助。
- init_ui 收集函数返回空选择，init_plan 拒绝显式评审配置并保留旧文件。历史 status 仍可读取 profiles。是否继续清理交互残留由 owner 另决。
- wheel 任务实际断言 cryptography 未安装。注释聚焦安装产物的策略接受验证，保留该断言、矩阵、命令和检查定义。

## 验收

检查删除后残余引用与命令入口，比较 workflow 去注释后的内容，核对单文件默认和显式并行。执行针对性测试、PYTHONUTF8=1 CI=1 下直接 pytest 全量、知识及文档检查。按当前识别策略分别评审冻结计划与代码。owner 接受风险边界前不宣称完成交付。
