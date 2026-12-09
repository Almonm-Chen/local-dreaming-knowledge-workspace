"""Create a source-linked descriptive report from the local AR36912 snapshot."""
import json, re, sqlite3
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VAULT = ROOT / 'vault'
JOB = '8000248526043087223'

def main():
    db = sqlite3.connect(f'file:{(ROOT / "analytics.sqlite").as_posix()}?mode=ro', uri=True)
    rows = db.execute('''SELECT a.application_id,a.talent_id,a.name,f.raw_status,f.stage,f.observed_at
        FROM applications a LEFT JOIN flow_observations f USING(application_id)
        WHERE a.job_id=? ORDER BY a.application_id''', (JOB,)).fetchall()
    exps = db.execute('''SELECT e.application_id,e.kind,e.organization,e.title,e.source
        FROM experiences e JOIN applications a USING(application_id) WHERE a.job_id=?''', (JOB,)).fetchall()
    observations = db.execute('''SELECT count(*) FROM resume_observations r JOIN applications a USING(application_id)
        WHERE a.job_id=?''', (JOB,)).fetchone()[0]
    notes = {}
    for file in (VAULT/'生成_应聘').glob('*.md'):
        content=file.read_text(encoding='utf8')
        m=re.search(r'^应聘ID: (.+)$',content,re.M)
        if m:
            try: notes[str(json.loads(m.group(1)))]=file.stem
            except json.JSONDecodeError: pass
    assert len(rows)==len({r[0] for r in rows}) and all(r[0] in notes for r in rows)
    a_ids={r[0] for r in rows}; people=len({r[1] for r in rows if r[1]})
    stage=Counter((r[3] or '待核查',r[4] or '未知') for r in rows)
    bg=defaultdict(set); covered=defaultdict(set); n_exp=Counter(); source_kind=Counter()
    for app,kind,org,title,source in exps:
        assert app in a_ids
        n_exp[kind]+=1; covered[kind].add(app)
        source_kind['结构化简历快照' if 'resume-snapshots' in (source or '') else '历史缓存或其他']+=1
        if org and org.strip() and org.strip()!='未知': bg[kind,org.strip()].add(app)
    def personlinks(ids):
        return '、'.join('[['+notes[i]+']]' for i in sorted(ids))
    def top(kind, minimum, limit):
        values=sorted(((name, ids) for (k,name),ids in bg.items() if k==kind and len(ids)>=minimum),key=lambda x:(-len(x[1]),x[0]))[:limit]
        return '\n'.join(f'| {name.replace("|","｜")} | {len(ids)} | {personlinks(ids)} |' for name,ids in values)
    d=VAULT/'报告';d.mkdir(exist_ok=True)
    out=d/'AR36912人才背景与流程现状_20261106.md'
    if out.exists(): out=d/('AR36912人才背景与流程现状_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'.md')
    s=[]
    s.append('# AR36912 人才背景与流程现状报告\n\n报告日期：2026-11-06；岗位：AR36912 示例岗位d845227；数据为 2026-11-04 前后本地快照，并非实时数据。\n')
    s.append('## 一、核心发现\n')
    s.append(f'- 本地共有 **{len(rows)} 条应聘、{people} 位不同人才 ID**；其中流程中 {sum(v for (st,_),v in stage.items() if st=="1")} 条、已终止 {sum(v for (st,_),v in stage.items() if st=="2")} 条、状态待核查 {sum(v for (st,_),v in stage.items() if st not in ("1","2"))} 条。两个未匹配项为本地历史记录，不能推定当前状态。')
    s.append(f'- 已记录教育经历 {n_exp["教育"]} 条，涉及 {len(covered["教育"])} 人；工作经历 {n_exp["工作"]} 条，涉及 {len(covered["工作"])} 人。记录数不是完整履历数；结构化简历快照覆盖 {observations} 条应聘，其余经历可能来自历史缓存。')
    s.append('- 已记录学校中，机构61934c1出现 9 人，机构f3ee465 6 人；精确公司原名中机构fb6a604出现 3 人，其余公司原名最多出现 2 人。背景可多选，且名称未经集团、品牌及子公司归并，不能相加或当作来源渠道。')
    s.append('- 已终止记录中，最后记录阶段为初面的有 22 条、简历初筛 14 条；阶段不代表原因，也不能推断阶段通过率。')
    s.append('\n## 二、范围与数据质量\n')
    s.append(f'- 岗位 ID `{JOB}`；应聘以 applicationId 去重，人才以 talentId 去重。每人多段经历按该人去重统计；一人可出现在多个学校或公司。')
    s.append(f'- 经历来源：结构化简历快照 {source_kind["结构化简历快照"]} 条、历史缓存或其他 {source_kind["历史缓存或其他"]} 条；数据来自不同时间点，未全面人工复核。')
    s.append('- 本地岗位接口读取到 141 条，另保留 2 条未匹配的历史缓存；接口未披露逐条读取失败，不能断言完整历史。未读取完整附件及 OCR，缺少记录不等于没有该经历。')
    s.append('- 学历层次、地域、薪资、终止原因、阶段流转历史及当时适用的岗位要求版本没有完成可靠结构化覆盖，本报告不强行输出相关统计或结论。')
    s.append('\n## 三、流程快照\n\n| 状态 | 当前或终止时记录阶段 | 应聘数 |\n|---|---|---:|')
    for (status,st),n in sorted(stage.items(),key=lambda x:(x[0][0],-x[1],x[0][1])):
        s.append(f'| {{"1":"流程中","2":"已终止"}}.get(status,status) | {st} | {n} |'.replace('{"1":"流程中","2":"已终止"}.get(status,status)',{'1':'流程中','2':'已终止'}.get(status,status)))
    s.append('\n上表是各状态下最新一次可用的阶段快照，不是完整漏斗；在流程候选人尚未决定，不能算失败。查看明细：[[招聘流程筛选]]。')
    s.append('\n## 四、已记录的学校与公司\n\n统计口径：机构名称原值完全一致时归为一组，同一人在同一机构的多段经历只计一次；不同名称未经核实不归并。每组小于 10 人，仅作描述。链接可进入应聘记录，再查看独立经历及其来源。')
    s.append('\n### 学校：出现次数前十\n\n| 学校原名 | 人数 | 应聘记录及证据入口 |\n|---|---:|---|\n'+top('教育',1,10))
    s.append('\n### 公司：出现至少两人的原始名称\n\n| 公司原名 | 人数 | 应聘记录及证据入口 |\n|---|---:|---|\n'+top('工作',2,30))
    s.append('\n上述工作经历表示曾任职，不代表当前雇主、获客渠道、相同部门或相同职责。公司及学校未归一化，所有分组均不能直接相加。')
    s.append('\n## 五、可执行的 HR 建议\n\n1. **先清理流程底数**：核对 2 条未匹配的历史记录，以及初面终止的 22 条与初筛终止的 14 条的真实原因；按业务、候选人、岗位等有来源的原因分别记录，未知保留未知。\n2. **补足岗位画像对照**：找到每个时期适用的正式岗位要求和版本，回看候选人的本人职责、项目阶段与贡献，再比较实际进入面试人群；当前没有足够版本依据，不能判断画像是否偏离。\n3. **建立可回查的重访池**：先从已终止且经历与当前岗位任务相关的人中人工挑选，核对终止原因、时间及现状后再决定是否联系；本报告不自动推荐或联系候选人。\n4. **优先完善高影响字段**：补充完整简历、阶段变化时间、终止原因、薪资及地点接受度。985／211／QS 标签仅表示至少一段已记录教育经历匹配，应打开原经历核验学历阶段及数据源。')
    s.append('\n## 六、暂不能回答的问题\n\n- 各阶段通过率和停留时间：缺完整阶段进入、决定与时间记录。\n- 哪类公司、学校的人更适合或更容易通过：缺充分来源、统一岗位版本及足够样本；统计关联不能直接变成招聘门槛。\n- 因薪资、地点或业务原因流失的人数：缺可靠的终止原因与条件记录。\n- 正式岗位要求和实际人群是否一致：缺逐条绑定当时生效的正式 JD／手册。')
    s.append('\n## 七、回查与复算\n\n- 点开上表应聘记录，可继续进入候选人个人档案、每段经历和对应原始来源。\n- 总体流程及读取时间：[[招聘流程覆盖概况]]；图谱使用：[[图谱使用指南]]。\n- 数据计算来源：库外 `analytics.sqlite` 的 applications、flow_observations、experiences、resume_observations；本报告生成脚本为库外 `report_AR36912.py`。\n- 后续重新生成前应先刷新并核验来源；本报告留存当次快照，不自动更新或覆盖。\n')
    out.write_text('\n'.join(s),encoding='utf8')
    print(out)

if __name__=='__main__': main()
