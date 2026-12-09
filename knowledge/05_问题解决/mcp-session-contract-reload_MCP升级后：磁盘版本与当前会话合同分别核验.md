---
id: "mcp-session-contract-reload"
title: "MCP升级后：磁盘版本与当前会话合同分别核验"
status: "待核实"
category: "问题"
topics: ["MCP会话", "版本核验", "辅助面评", "v7", "HR v4"]
updated: "2026-10-27"
authority: "参考，不覆盖现行规则"
feishu_status: "未发布"
source_hashes: ["d2e9e7243430b2d6e2e33d6cdb934e942f72dedc906056f1960e80eb48a88c39", "9ad0e530baeb2419a20e70c68468b50978f98348c33b8a56fc2a1410d975d5f8", "fe44efb3a601159c44102613bdb09eb0691520864acc6081396ba04f8b117010", "5de481ab08f57165e125b450c4dcc345d67409fb71103d35ba7670b73cd4275b", "1d61db37a62a202b79557ef181baea9a9863d2455753ef08f327f4409cd1a70f", "8f9e437869912f1adaa81508fe050d97122d0253ab9fc568853482c567d412fd", "07daa5816239d19007a78d0e487806c6ca6c1d58ce0ea81bb32d2c97e8b1d982"]
aliases: []
scenarios: ["initial_assessment_contract_check"]
stages: []
---

# MCP升级后：磁盘版本与当前会话合同分别核验

磁盘升级、标准stdio新进程验证和现有Codex会话已加载合同是三个不同事实。v6与v7共用ta-decision-v5，不能仅凭决策版本、Runner健康或模型Schema判断完整合同。1.31.0发布对应辅助v7/HR v3，1.32.0已将配套默认改为HR v4；执行时核对实际完整组合、独立previewId与prepare/save，不能将旧HR首栏限制延用到v4。1.31.1进一步区分material_gap_hint准备提示与保存失败：生成端先补齐可取得原件、真实完整读取及角色轮次，再重试原工具；sourceReadState机械绑定不代替自然语言证据分析。合同未加载应重载，不以自由Markdown或隐式旧版回退替代。回归与保存仅证明所测结构、来源与一致性，人工语义审阅保持pending。

## 适用条件

辅助面评和HR配套升级后的本地版本排查、材料准备提示衔接；具体业务始终读取当次AGENTS、Schema和实际工具返回。

## 例外与限制

本轮回读原1.31.0三份来源及1.31.1/1.32.0发布、两份模块任务记录；未运行测试、未调用业务MCP验证当前会话合同，不宣称候选人报告通过人工审阅。旧版来源只解释其历史行为，不作为现行HR v4首栏要求。不改业务、历史产物、模型或飞书；新增归纳和效果未获用户验证。

## 来源

- [任务事件：capture](file:///example/f88d5e085186)；SHA256：`d2e9e7243430b2d6e2e33d6cdb934e942f72dedc906056f1960e80eb48a88c39`
- [MCP 1.31.0：新面试表适配](file:///example/5f5b60997d0c)；SHA256：`9ad0e530baeb2419a20e70c68468b50978f98348c33b8a56fc2a1410d975d5f8`
- [v7 适配质量检查](file:///example/0fa56fa4c471)；SHA256：`fe44efb3a601159c44102613bdb09eb0691520864acc6081396ba04f8b117010`
- [MCP 1.31.1：辅助面评材料准备衔接](file:///example/e96a43e5973e)；SHA256：`5de481ab08f57165e125b450c4dcc345d67409fb71103d35ba7670b73cd4275b`
- [MCP 1.32.0：联立 HR 记录 v4](file:///example/0007ca8d04a3)；SHA256：`1d61db37a62a202b79557ef181baea9a9863d2455753ef08f327f4409cd1a70f`
- [任务事件：capture](file:///example/c2018fc9e536)；SHA256：`8f9e437869912f1adaa81508fe050d97122d0253ab9fc568853482c567d412fd`
- [任务事件：capture](file:///example/ead2e02d9ffd)；SHA256：`07daa5816239d19007a78d0e487806c6ca6c1d58ce0ea81bb32d2c97e8b1d982`

<!-- KNOWLEDGE-SEMANTIC-START -->
## 语义关联

- 补充：[[02_工作方法/initial-linked-workflow_初面辅助分析与HR记录：联立入口和失败处理]] — 现行辅助v7说明明确完整版本组合、材料准备续接和独立prepare/save；磁盘升级与当前会话已加载合同分别核验，机械绑定不代替证据分析。 适用：辅助面评及配套升级排查；不改变业务合同、模型或认可状态。

关系只描述引用方式，不改变知识认可状态。
<!-- KNOWLEDGE-SEMANTIC-END -->

<!-- KNOWLEDGE-ASSESSMENT-START -->
## 自动可靠性摘要

实际应用：0；效果：尚不足以评价。来源未变不证明正确；认可不代表所有场景适用。
<!-- KNOWLEDGE-ASSESSMENT-END -->
