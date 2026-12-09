"""Source-bound AR36912 analysis. Local, read-only inputs; no Feishu writes."""
import collections, hashlib, json, pathlib, re, sqlite3, tempfile
from datetime import datetime

ROOT=pathlib.Path(__file__).resolve().parent
WORK=ROOT.parent
VAULT=ROOT/'vault'
JOB='8000248526043087223'
DEST=VAULT/'AR36912分析试点'
MANIFEST=ROOT/'AR36912-pilot-manifest.json'

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def load(p): return json.loads(p.read_text(encoding='utf8'))
def link(p): return '[['+p+']]'
def check_generated_unchanged(directory, names, old):
    for name in names:
        p=directory/name
        if p.exists() and (name not in old or sha(p)!=old[name]):
            raise RuntimeError('报告有人工修改或非生成文件，停止覆盖：'+str(p))
def stage_metrics(events):
    """Count only observed entries and unambiguous actual business decisions."""
    grouped=collections.defaultdict(lambda:collections.defaultdict(set))
    for app,stage,kind in events:
        if kind in ('进入','通过','业务不通过','候选人退出','岗位取消','退回','跳过'):
            grouped[stage][app].add(kind)
    result={}
    for stage,people in grouped.items():
        counts=collections.Counter()
        for kinds in people.values():
            if '进入' not in kinds: continue
            counts['进入']+=1
            decisions=kinds & {'通过','业务不通过','候选人退出','岗位取消'}
            if len(decisions)>1: counts['冲突待核查']+=1
            elif not decisions: counts['待决定']+=1
            else:
                decision=next(iter(decisions));counts[decision]+=1
                if decision in ('通过','业务不通过'):counts['业务已决定']+=1
        result[stage]=dict(counts)
    return result
def main():
    source=sqlite3.connect(f'file:{(ROOT/"analytics.sqlite").as_posix()}?mode=ro',uri=True)
    source.row_factory=sqlite3.Row
    apps=source.execute('SELECT a.*, f.raw_status, f.stage AS flow_stage, f.observed_at AS flow_at, f.source AS flow_source FROM applications a LEFT JOIN flow_observations f USING(application_id) WHERE a.job_id=? ORDER BY a.application_id',(JOB,)).fetchall()
    exps=source.execute('SELECT e.* FROM experiences e JOIN applications a USING(application_id) WHERE a.job_id=?',(JOB,)).fetchall()
    byapp={a['application_id']:a for a in apps}; assert len(byapp)==len(apps)
    notes={}
    for p in (VAULT/'生成_应聘').glob('*.md'):
        m=re.search(r'^应聘ID: "([^"]+)"',p.read_text(encoding='utf8'),re.M)
        if m: notes[m.group(1)]=p.stem
    assert all(a in notes for a in byapp)
    sources=[ROOT/'job-snapshots'/'TH8322-archive-v1.0-20261106.md',WORK/'archive'/'AR36912_示例岗位d845227'/'人员c230853_20260806'/'inputs'/'AR36912_示例岗位d845227_岗位招聘手册_V1.2.md']
    for p in sources: assert p.is_file()
    groups=load(ROOT/'company-groups.json'); gmap={m:g['name'] for g in groups for m in g['members']}
    snapshots={}; descriptions=[]; audits=[]; missing_sources=[]
    for a in apps:
        aid=a['application_id'];p=ROOT/'resume-snapshots'/(aid+'.json')
        if not p.exists(): continue
        d=load(p)
        if str(d.get('applicationId'))!=aid or str(d.get('talentId'))!=str(a['talent_id']):
            missing_sources.append((aid,'简历与应聘身份不一致'));continue
        snapshots[aid]=(p,d)
        for x in d.get('careerList') or []:
            descriptions.append((aid,str(x.get('id') or ''),x.get('company'),x.get('title'),x.get('start_time'),x.get('end_time'),x.get('desc'),str(p),sha(p)))
        existing=[e for e in exps if e['application_id']==aid and e['source']==str(p)]
        checked=0;bad=0
        for e in existing:
            key='educationList' if e['kind']=='教育' else 'careerList';org='school' if e['kind']=='教育' else 'company';title='field_of_study' if e['kind']=='教育' else 'title'
            found=any((x.get(org),x.get(title),x.get('start_time'),x.get('end_time'))==(e['organization'],e['title'],e['start'],e['end']) for x in d.get(key) or [])
            checked+=1;bad+=not found
        audits.append((aid,checked,bad))
    for e in exps:
        if not e['source'] or not pathlib.Path(e['source']).is_file(): missing_sources.append((e['application_id'],'经历来源不存在'))
    stages=collections.Counter((a['raw_status'] or '未知',a['flow_stage'] or '未知') for a in apps)
    orgs=collections.defaultdict(set); positions=collections.defaultdict(set)
    for e in exps:
        if e['kind']!='工作':continue
        if e['organization']:orgs[e['organization']].add(e['application_id'])
        if e['title']:positions[e['title']].add(e['application_id'])
    grouped=collections.defaultdict(set)
    for org,ids in orgs.items(): grouped[gmap.get(org,org)].update(ids)
    descids={x[0] for x in descriptions if x[6] and str(x[6]).strip()}
    checks=[x for x in audits if x[1]][:30]
    case_names=['人员3ad3a39','人员684875e','人员541006d']
    cases=[]
    for name in case_names:
        matched=[a for a in apps if a['name']==name]
        if len(matched)!=1:continue
        a=matched[0]; ds=[x for x in descriptions if x[0]==a['application_id'] and x[6]]
        if ds: cases.append((a,ds[0]))
    statuslabel={'1':'流程中','2':'已终止',None:'待核查'}
    ref='归档标题 TH8322 V1.0；附件正文 AR36912。历史本地 V1.2；均未建立逐次应聘的适用版本，不能直接认定当时要求。'
    base=f'本次计算基于 2026-11-04 本地快照，{len(apps)} 条应聘、{len({a["talent_id"] for a in apps})} 位人才；状态不代表当前实时状态。'
    def adlink(a):return link(notes[a])
    def names(ids):return '、'.join(adlink(x) for x in sorted(ids))
    flow=['# 招聘流程与流失分析','',base,'','## 当前或终止时阶段快照','','| 状态 | 阶段 | 应聘数 | 回查 |','|---|---|---:|---|']
    for (status,stage),n in sorted(stages.items(),key=lambda x:(x[0][0],-x[1])):
        ids=[a['application_id'] for a in apps if (a['raw_status'] or '未知',a['flow_stage'] or '未知')==(status,stage)]
        flow.append(f'| {statuslabel.get(status,"待核查")} | {stage} | {n} | {names(ids)} |')
    dbpath=ROOT/'AR36912-pilot.sqlite'
    validated_events=[]
    if dbpath.exists():
        evdb=sqlite3.connect(dbpath)
        has=evdb.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stage_events'").fetchone()
        if has:
            validated_events=evdb.execute("SELECT application_id,stage,kind FROM stage_events WHERE review_status='已核实' AND source IS NOT NULL AND source<>''").fetchall()
            validated_events=[e for e in validated_events if e[0] in byapp]
        evdb.close()
    metrics=stage_metrics(validated_events)
    if metrics:
        flow+=['','## 已核实事件统计','','| 阶段 | 实际进入 | 业务已决定 | 通过 | 待决定 | 候选人退出 | 岗位取消 | 冲突待核查 | 通过率 |','|---|---:|---:|---:|---:|---:|---:|---:|---|']
        for st,m in sorted(metrics.items()):
            den=m.get('业务已决定',0);num=m.get('通过',0)
            flow.append('| '+str(st)+' | '+' | '.join(str(m.get(k,0)) for k in ('进入','业务已决定','通过','待决定','候选人退出','岗位取消','冲突待核查'))+' | '+(f'{num}/{den} = {num/den:.1%}' if den else '未知（无业务决定）')+' |')
        flow.append('事件统计仅覆盖来源已核实的记录；跳过不会自动补造进入，互相冲突的决定不进入分母。')
    else: flow+=['','未取得可核实的逐阶段事件及决定，因此进入人数、已决定、通过、待决定、退出、岗位取消和业务通过率均为未知，不以当前阶段推导。']
    flow.append('已终止不等于业务淘汰；终止阶段不等于终止原因。')
    profile=['# 岗位画像复盘','',base,'',ref,'','## 岗位任务（历史 V1.2 参考）','','- 业务场景拆解与人工确认；Agent 工作流及知识、工具和系统接入。','- 运行日志、异常接管、权限、变更与回滚；根据反馈和失败案例改进。','','来源：`'+str(sources[1])+'`；飞书归档附件：`'+str(sources[0])+'`。两份材料是岗位来源，不代表对候选人的评价。','','## 有来源的案例线索','','案例按材料可得性抽取，不代表业务通过或淘汰；本人贡献以简历表述为线索，须回查。']
    for a,d in cases:
        state=statuslabel.get(a['raw_status'],'待核查'); raw=re.sub(r'\s+',' ',str(d[6])).strip()
        profile+=['','### '+a['name']+'：'+str(d[2] or '公司未知')+' / '+str(d[3] or '岗位未知'),'',f'- 应聘：{adlink(a["application_id"])}；快照：{state}，阶段 {a["flow_stage"] or "未知"}；终止原因与适用版本未核实。',f'- 简历原文摘录（待核验）：{raw[:240]}'+('…' if len(raw)>240 else ''),'- 对照方向：回查其具体任务、个人动作、结果及生产环境边界；仅提及技术或参与项目不能证明独立落地。','- 来源：`'+d[7]+'`；SHA-256：`'+d[8]+'`。']
    profile+=['','## 假设与限制','','- 可优先核验真实业务流程与 AI 应用工程的结合经验，但当前样本不支持推断该背景与通过率有关。','- 版本适用、最终原因及行为证据尚不完整；不从历史结果倒推筛选门槛。']
    sourcing=['# 寻访地图','',base,'','按原始履历名称和已核实的集团聚合；同一人可出现在多个组。公司背景不等于招聘渠道，派遣或驻场未自动并入。','','| 已核实集团或原始公司 | 人数 | 应聘入口 |','|---|---:|---|']
    for org,ids in sorted(grouped.items(),key=lambda x:(-len(x[1]),x[0])):
        if len(ids)<2:continue
        sourcing.append('| '+str(org).replace('|','｜')+' | '+str(len(ids))+' | '+names(ids)+' |')
    sourcing+=['','## 已记录职位线索','','以下职位是履历原文，可能对应不同职责；每组样本小，仅供搜索。','','| 职位原文 | 人数 | 应聘入口 |','|---|---:|---|']
    for title,ids in sorted(positions.items(),key=lambda x:(-len(x[1]),x[0]))[:12]:
        sourcing.append('| '+str(title).replace('|','｜').replace('\n',' ')+' | '+str(len(ids))+' | '+names(ids)+' |')
    sourcing+=['','招聘来源渠道：当前数据未建立可靠字段与来源绑定，未知，不统计渠道效果。','', '探索建议：围绕 AI 应用开发、企业系统集成及业务自动化职位回查职责；优先验证候选人的实际工作任务和接触结果，不以公司名判定能力。']
    strategy=['# 面试重点与招聘策略建议','',ref,'','本页为复盘讨论，不是正式面试卡或正式面评。','', '## 初面：先确认事实与条件','','- 选一个本人参与的业务应用：任务是什么、个人负责哪一段、实际交付及结果是什么？','- 对涉及 Agent、RAG 或工具调用的经历，核实具体职责、数据与工具接入，区分方案、原型和正式运行。','- 根据当时真实岗位条件沟通职责、地点和薪资期望；未披露时记录未知，不视为能力问题。','','## 业务面：验证岗位任务','','- 请候选人描述一个真实流程如何拆解为可执行步骤、权限与人工确认点。','- 针对其项目追问异常处理、日志、发布与回滚，以及本人实际完成和团队承担的边界。','- 当候选人只提供概念或设计时，记录目前证据范围，再围绕实际经历追问，不据缺失直接作负向判断。','','## 招聘策略','','- 寻访先从职责相近的岗位开展，使用 [[寻访地图]] 回查具体履历；避免将学校或公司标签直接转为能力结论。','- 将退出原因与阶段事件补齐后再评估流程改进效果；正式问题由受控 Runner 面试卡承接。']
    auditn=sum(x[1] for x in checks);auditbad=sum(x[2] for x in checks)
    gap=['# 数据覆盖与缺口','',base,'',f'- 已有教育经历的人数：{len({e["application_id"] for e in exps if e["kind"]=="教育"})}；已有工作经历的人数：{len({e["application_id"] for e in exps if e["kind"]=="工作"})}。','- 不代表完整简历；附件正文与 OCR 未全面取得。',f'- 有身份匹配的结构化简历快照：{len(snapshots)} 条；其中工作经历含职责描述：{len(descids)} 人。2026-11-06 对原先缺快照的 33 条尝试只读采集：31 条成功，2 条接口未返回人才 ID。31 份原始响应中有 40 个附件：8 个文本提取成功、31 个格式不支持、1 个解析失败；尚未对附件正文完成事实抽取。',f'- 流程快照未匹配：{sum(a["raw_status"] is None for a in apps)} 条；历史事件、终止原因、来源渠道、适用岗位版本尚未完成来源绑定。',f'- 来源文件不存在或身份异常：{len(missing_sources)} 条。',f'- 程序对 {len(checks)} 位有快照人员的 {auditn} 条经历进行四字段源值一致性核对，发现 {auditbad} 条不一致；这不是人工核对，也不是抽取准确率。','- 计划要求的至少 30 人人工语义核对与高影响字段逐项复核尚未完成；准确率未知，不能宣布验收通过。','- 岗位正式归档材料与本地历史版本的生效及应聘绑定待核对；逐字稿、原因和条件不因未取得被认定不存在。']
    overview=['# AR36912 招聘分析试点','',base,'','## 四项分析','','- [[岗位画像复盘]]','- [[招聘流程与流失分析]]','- [[寻访地图]]','- [[面试重点与招聘策略建议]]','- [[数据覆盖与缺口]]','','报告为本地初版，不更新飞书或候选人状态。流程历史与来源缺口见数据覆盖页；所有统计入口可回查。']
    docs={'试点总览.md':overview,'岗位画像复盘.md':profile,'招聘流程与流失分析.md':flow,'寻访地图.md':sourcing,'面试重点与招聘策略建议.md':strategy,'数据覆盖与缺口.md':gap}
    # Refuse to overwrite user modifications to generated artifacts.
    old=load(MANIFEST) if MANIFEST.exists() else {}
    check_generated_unchanged(DEST,docs,old)
    DEST.mkdir(parents=True,exist_ok=True)
    # Pilot database is derived; corrections and curated events are kept separately.
    db=sqlite3.connect(dbpath)
    db.executescript('''CREATE TABLE IF NOT EXISTS source_version_history(path TEXT,sha256 TEXT,kind TEXT,observed_at TEXT,PRIMARY KEY(path,sha256)); CREATE TABLE IF NOT EXISTS career_observations_v2(application_id TEXT,source_item_id TEXT,company TEXT,title TEXT,start TEXT,end TEXT,description TEXT,source TEXT,sha256 TEXT,PRIMARY KEY(application_id,source_item_id,source,sha256)); CREATE TABLE IF NOT EXISTS stage_events(event_id TEXT PRIMARY KEY,application_id TEXT,kind TEXT,stage TEXT,event_time TEXT,source TEXT,review_status TEXT); CREATE TABLE IF NOT EXISTS outcome_conditions(observation_id TEXT PRIMARY KEY,application_id TEXT,kind TEXT,raw_value TEXT,normalized_value TEXT,source TEXT,review_status TEXT); CREATE TABLE IF NOT EXISTS manual_corrections(correction_id TEXT PRIMARY KEY,application_id TEXT,field TEXT,value TEXT,source TEXT,created_at TEXT);''')
    with db:
        for p in sources:db.execute('INSERT OR IGNORE INTO source_version_history VALUES (?,?,?,?)',(str(p),sha(p),'岗位历史资料',datetime.now().isoformat()))
        for aid,i,org,title,start,end,desc,p,h in descriptions:
            stable=i or hashlib.sha256(json.dumps([org,title,start,end],ensure_ascii=False).encode()).hexdigest()
            db.execute('INSERT OR IGNORE INTO career_observations_v2 VALUES (?,?,?,?,?,?,?,?,?)',(aid,stable,org,title,start,end,desc,p,h))
    db.close()
    for name,content in docs.items():
        path=DEST/name;tmp=DEST/(name+'.tmp');tmp.write_text('\n'.join(content)+'\n',encoding='utf8');tmp.replace(path)
    MANIFEST.write_text(json.dumps({n:sha(DEST/n) for n in docs},ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({'applications':len(apps),'resumes':len(snapshots),'descriptions':len(descids),'cases':len(cases),'mechanical_audit_people':len(checks),'mechanical_fields':auditn,'inconsistencies':auditbad,'missing_sources':len(missing_sources),'reports':len(docs)},ensure_ascii=False))

if __name__=='__main__':main()
