---
id: "browser-continuous-step-batching"
title: "浏览器操作：合并连续步骤并减少重复启动"
status: "可复用"
category: "方法"
topics: ["浏览器", "执行效率", "用户偏好"]
updated: "2026-11-18"
authority: "参考，不覆盖现行规则"
feishu_status: "未发布"
source_hashes: ["dbb78f9a3cbc9ba0eb84614b34b203cd8ff94555e595d7d12e10fb860d060f0a", "e5240a252368976a6606a85d9154fc9b5357575703bcda877142262c2c84578c"]
aliases: []
scenarios: []
stages: []
---

# 浏览器操作：合并连续步骤并减少重复启动

后续浏览器操作合并可连续完成的步骤，减少反复生成脚本和启动命令。

## 适用条件

HRDEMO相关浏览器操作中可连续完成且无需等待用户接管、授权或新页面信息的步骤。

## 例外与限制

合并不跳过必要的页面和结果核验；遇身份、授权或页面变化时仍按当前技能和任务要求处理。不据此宣称已提速。

## 来源

- [对话来源候选 5a12346600eebbd8a4e7462e](file:///example/1d3a2030982b)；SHA256：`dbb78f9a3cbc9ba0eb84614b34b203cd8ff94555e595d7d12e10fb860d060f0a`
- [用户反馈范围复核 c29dc43dd2a4800426b7fa35](file:///example/d6cf16c61cce)；SHA256：`e5240a252368976a6606a85d9154fc9b5357575703bcda877142262c2c84578c`

## 已有认可依据

引用：Codex read_thread: 00000000-0000-4000-8000-dff7ccd8cc73 / 00000000-0000-4000-8000-f4eaf848e7a6; approval c29dc43dd2a4800426b7fa35

> OK，将这部门记录下来，后续关于浏览器的操作


<!-- KNOWLEDGE-SEMANTIC-START -->
## 语义关联

- 补充：[[02_工作方法/promotion-note-controlled-write_推面备注：授权内合并操作与真实提及回读]] — 连续步骤合并原则具体用于推面备注页面定位、真实人员搜索、正文填写及写后回读；身份歧义和用户接管仍需停止。 适用：仅可连续确定且已授权的浏览器步骤；此关系不证明提速，不省略人员核验或创建额外通知。 2026-11-27日常执行以现行授权和工具已有核验结果为准，不重复确认、不为计时延迟交付。

关系只描述引用方式，不改变知识认可状态。
<!-- KNOWLEDGE-SEMANTIC-END -->

<!-- KNOWLEDGE-ASSESSMENT-START -->
## 自动可靠性摘要

实际应用：2；效果：尚不足以评价。来源未变不证明正确；认可不代表所有场景适用。
<!-- KNOWLEDGE-ASSESSMENT-END -->
