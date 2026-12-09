---
id: "bounded-native-collection"
title: "招聘原生收藏：任务边界、可见状态与异常停止"
status: "待核实"
category: "方法"
topics: ["招聘采集", "原生收藏", "任务边界", "来源留存"]
updated: "2026-11-14"
authority: "参考，不覆盖现行规则"
feishu_status: "未发布"
source_hashes: ["0bab3a37b8c139c09817488e066765887ee426dccfee2ce5a23d72192e489288", "1c0c1facc3538dbe0b2559183447b6026b51ed5e34bd864ed13ba420d7464712", "66dc4cc02b658413faa47a48f77b352819902dd99502d8e85cfacac03fe97987", "f439fd1de3619e7af89554f121e73984c5fcb184197c773f4b18a5d783459824", "33c22212b6d423cff5407f152e310635803c01bb8d31e6eb0e62fffd72804b7b", "853f15688b996585bd93f49a22e079dff2ab24d658359fbe70446c992e069552"]
aliases: ["采集桥", "BOSS收藏"]
scenarios: ["recruiting_collection_design"]
stages: ["task_start", "before_draft"]
---

# 招聘原生收藏：任务边界、可见状态与异常停止

历史BOSS招聘代理说明给出一种有边界的采集组织方式：先固定手册来源和已确认画像版本、候选人处理上限及目标数量，将候选人快照和证据评价保存后，再请求原生收藏。dry-run与真实账号动作分开；真实测试先校准当前页面控件及可观察的已收藏状态，仅执行一个已知测试对象。登录失效、验证码、风险提示、控件失配或结果不明时立即停止并留待人工处理，不盲目重试。阅读桥与收藏桥分工，正文读取限校准区域、去重和停止条件；不把工具返回成功等同于页面已收藏。

## 适用条件

仅供回查本地boss-recruiting-agent文档及设计招聘采集任务时讨论；本次来源为6份历史说明，先按实际服务、浏览器、授权与当前工具验证，不直接启动线上操作。

## 例外与限制

本次完整读取6份白名单文档并核对哈希，未读取实现源码、未运行测试、未核实当前扩展或服务状态，也未操作BOSS账号。README与实现说明记录dry-run基线，后续桥接说明描述真实适配路径，不能据文档同时存在认定已部署、已授权或当前可用。Hunter参考中的签名及架构记载未独立复验；不复制规避平台检测逻辑，不读取会话令牌或非公开数据。该方法为AI归纳，未获方法认可或效果验证，不更改HRDEMO正式流程、岗位要求或飞书状态。

## 来源

- [BOSS Recruiting Agent](file:///example/b6e2f2fcbc17)；SHA256：`0bab3a37b8c139c09817488e066765887ee426dccfee2ce5a23d72192e489288`
- [Edge 原生收藏冒烟测试](file:///example/06b34ebe6c9b)；SHA256：`1c0c1facc3538dbe0b2559183447b6026b51ed5e34bd864ed13ba420d7464712`
- [Hunter RPA 扩展参考边界](file:///example/348637fdb214)；SHA256：`66dc4cc02b658413faa47a48f77b352819902dd99502d8e85cfacac03fe97987`
- [Implementation status](file:///example/20e13664a937)；SHA256：`f439fd1de3619e7af89554f121e73984c5fcb184197c773f4b18a5d783459824`
- [Local BOSS collection bridge](file:///example/6f02ac50ca3b)；SHA256：`33c22212b6d423cff5407f152e310635803c01bb8d31e6eb0e62fffd72804b7b`
- [Archive-backed screening pipeline](file:///example/4aa7bede2266)；SHA256：`853f15688b996585bd93f49a22e079dff2ab24d658359fbe70446c992e069552`


<!-- KNOWLEDGE-SEMANTIC-START -->
## 语义关联


关系只描述引用方式，不改变知识认可状态。
<!-- KNOWLEDGE-SEMANTIC-END -->

<!-- KNOWLEDGE-ASSESSMENT-START -->
## 自动可靠性摘要

实际应用：0；效果：尚不足以评价。来源未变不证明正确；认可不代表所有场景适用。
<!-- KNOWLEDGE-ASSESSMENT-END -->
