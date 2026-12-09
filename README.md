# Local Dreaming · 招聘工作知识库

这个项目记录了招聘工作中的经验怎样被下一次任务用起来。以准备初面为例，HR 可以按任务查到一条具体的提问方法：选一次有代表性的交付，追问本人负责哪一步、交给谁、怎样确认结果。主题页保留了这条经验的适用范围，也能点回提出它的工作笔记。[阅读这条经验和它的来源](knowledge/09_Dreaming试点/releases/20261209T012601Z-173e8b/HR匹配判断.md)

工作区提供两个入口。**Dreaming** 跟踪方法笔记的变化，按主题整理并发布可复用的经验。**Obsidian 人才图谱** 则从一份脱敏归档出发，展示一次应聘与岗位、机构和经历之间的关系。两者可以分别使用。

## 先看什么

| 想了解的问题 | 从这里开始 |
| --- | --- |
| 工作方法、模板和案例如何归档？ | [工作知识库首页](knowledge/首页.md) |
| 一次来源修订会影响哪些主题？ | [Dreaming 使用说明](knowledge/09_Dreaming试点/使用说明.md) · [登记的来源](knowledge/09_Dreaming试点/sources.json) |
| 怎样沿一次应聘找到岗位和经历？ | [一份脱敏候选人笔记](talent-analytics/vault/生成_候选人/候选人_009c3ec1b3f8.md) |

## 在本地查询已发布的经验

Dreaming 命令使用 Python 标准库。下面的命令从公开快照读取当前版本。克隆时保留原始换行，因为脚本按文件字节计算来源哈希。

```sh
git clone -c core.autocrlf=false https://github.com/Almonm-Chen/local-dreaming-knowledge-workspace.git
cd local-dreaming-knowledge-workspace/knowledge/09_Dreaming试点
python dreaming_incremental.py plan
python dreaming_incremental.py lookup interview-card
```

在当前快照中，`plan` 应返回空的 `changes` 和 `affected`；`lookup interview-card` 应返回 `available`，并给出「HR匹配判断」正文。还可以查询 `prescreen`、`interview-retro` 和 `role-scope`。

## 来源变化后，经验怎样更新

1. **发现变化。** 在本地副本修改一篇已登记的方法笔记，再运行 `plan`。脚本根据稳定的来源 ID、内容哈希和主题关联列出需要重整的范围。此时查询依赖旧内容的经验，会得到 `source_changed`。
2. **整理提案。** 运行 `python dreaming_incremental.py prepare`，取得批次凭据和本批可用来源。由当前模型会话或人工阅读这些来源，为受影响的主题整理条目，写明出处、结论和适用范围。[提案格式示例](knowledge/09_Dreaming试点/incremental-first-proposal.json)
3. **发布并复用。** 运行 `python dreaming_incremental.py publish <批次凭据路径> <提案JSON路径>`。校验通过后，受影响的主题生成新版，其余主题沿用上一版。再次执行 `lookup` 即可查看结果；旧版保存在 [releases](knowledge/09_Dreaming试点/releases)。

也可以用 `import-conversation` 导入一段明确选定、已经结束的会话方法摘要，再走同一套增量流程。脚本负责发现变化、批次校验和版本切换，模型调用与定时调度由运行环境提供。[会话摘要格式](knowledge/09_Dreaming试点/conversation-summary.example.json) · [Anthropic 的 Dreaming 动态工作流参考](https://platform.claude.com/cookbook/managed-agents-cma-dreaming-with-a-dynamic-workflow)

## 在 Obsidian 中看关联

在 Obsidian 选择「打开本地仓库」，按用途选择文件夹：

- 打开 [knowledge](knowledge)，从「首页」浏览工作方法和主题。进入「Dreaming 试点入口」，可沿双向链接找到当前发布的主题页。
- 打开 [talent-analytics/vault](talent-analytics/vault)，从「生成_候选人」选一份笔记，再打开局部关系图。先沿「应聘」找到对应岗位，再沿「经历」查看关联机构。公开快照用代号表示实体，并用占位文本替换了敏感正文。

## 目录

| 路径 | 内容 |
| --- | --- |
| [archive](archive) | 按档案分组的脱敏记录及案例索引 |
| [templates](templates) | 预筛、面试提问、交接与面评等工作模板 |
| [knowledge](knowledge) | 方法、案例、历史版本及 Dreaming 增量发布工具 |
| [runner-data](runner-data) | 脱敏后的知识任务与运行记录 |
| [scripts](scripts) | 知识整理、检索、复用及 Obsidian 接入脚本 |
| [talent-analytics](talent-analytics) | 人才分析脚本、脱敏数据库和图谱笔记 |

公开版保留了原项目的目录和记录关联。部分连接配置及机器路径已替换为占位值；上面的本地查询和 Obsidian 浏览可以独立使用。
