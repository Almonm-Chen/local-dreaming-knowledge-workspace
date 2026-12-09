# Dreaming 知识整理

- [[09_Dreaming试点/Dreaming试点入口|浏览当前已发布的知识]]
- [[09_Dreaming试点/使用说明|整理文档与导入指定对话摘要]]

这是正式知识库的**默认入口**。这里的内容是派生参考，不替代现行岗位手册、正式节点规则或真实业务记录。没有结果、来源已变更或入口不可用时，继续现有工作流程。

从 HRDEMO 工作区根目录按需调用：

```powershell
.\scripts\knowledge-dreaming.ps1 lookup interview-card
.\scripts\knowledge-dreaming.ps1 lookup interview-retro
.\scripts\knowledge-dreaming.ps1 plan
```

同样支持预筛（prescreen）和岗位口径（role-scope）。只读取指定主题，不自动加载到新会话，不写飞书，不启动新的定时任务。原有工作日 17:30 任务只用 Dreaming 做通用知识增量整理，另保留岗位总结与变更备份。人工认可、旧通用整理、批量复用回查及周五图谱不再另跑；历史记录和按需查询仍在。
