---
id: "candidate-context-identity"
title: "候选人上下文：身份绑定、刷新与重建分别核对"
status: "待核实"
category: "问题"
topics: ["候选人上下文", "身份绑定", "索引刷新", "读取完整性"]
updated: "2026-11-14"
authority: "参考，不覆盖现行规则"
feishu_status: "未发布"
source_hashes: ["6fa78a5d0b8e6c6e54b8b240fb7a6b4bc736d6ecbe857f6c5863ac7f33f68e0c", "d49c7f872dfec2e0d74af689a4e5a9a54c5a0b9f2b51fbc555bd4680aab4c8b5"]
aliases: ["forceRefresh", "rebuildIndex"]
scenarios: ["candidate_context_diagnosis"]
stages: ["task_start", "materials_read"]
---

# 候选人上下文：身份绑定、刷新与重建分别核对

历史1.22/1.24上下文说明区分：applicationId为记录身份，岗位与姓名仅用于查询，存在多投递或歧义不能自行挑选。forceRefresh绕过缓存但保留精确ID定位，rebuildIndex用于定位确需重建；两者目的不同。读取失败、截断扫描和索引已命中均不能证明全局不存在或唯一。上下文快照的哈希验证说明字节完整性，业务事实仍回查飞书；姓名命中的历史归档不能自动续接正式节点，须有回执与投递的精确绑定。

## 适用条件

用于定位并回读MCP 1.22.0/1.24.0的本地说明，辅助讨论身份冲突、旧快照及刷新失败；使用前核对当次工具合同和实际对象。

## 例外与限制

本次只完整读取两份版本化文档并核对哈希，未调用业务MCP、未读写候选人索引、未检验当前会话缓存时效或服务版本。旧三份JSON与新版主索引的迁移描述仅限其版本范围，不直接据此降级或转换当前数据。刷新失败保留旧快照不代表新鲜，catalog可重建不代表归档可重写。文档中的测试计数是历史报告，非本次实测；AI归纳和方法效果均未核实。不改业务、模型、候选人状态或飞书。

## 来源

- [Candidate context store: MCP 1.24.0](file:///example/2ba03fb4991a)；SHA256：`6fa78a5d0b8e6c6e54b8b240fb7a6b4bc736d6ecbe857f6c5863ac7f33f68e0c`
- [候选人上下文与索引修复：MCP 1.22.0](file:///example/eb6ca0211070)；SHA256：`d49c7f872dfec2e0d74af689a4e5a9a54c5a0b9f2b51fbc555bd4680aab4c8b5`


<!-- KNOWLEDGE-SEMANTIC-START -->
## 语义关联


关系只描述引用方式，不改变知识认可状态。
<!-- KNOWLEDGE-SEMANTIC-END -->

<!-- KNOWLEDGE-ASSESSMENT-START -->
## 自动可靠性摘要

实际应用：0；效果：尚不足以评价。来源未变不证明正确；认可不代表所有场景适用。
<!-- KNOWLEDGE-ASSESSMENT-END -->
