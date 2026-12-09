import csv, hashlib, json, pathlib, sqlite3
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent
WORK = ROOT.parent
STORE = WORK / 'runner-data' / 'context-store'
JOB = '8000248526043087223'

def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def main():
    if (ROOT/'flow-scope.json').exists():
        raise RuntimeError('人才库已切换为招聘流程范围，请使用 import_flow.py，避免旧快照覆盖当前状态。')
    db = sqlite3.connect(ROOT / 'analytics.sqlite')
    db.executescript('''CREATE TABLE IF NOT EXISTS applications (application_id TEXT PRIMARY KEY, talent_id TEXT, job_id TEXT, name TEXT, stage TEXT, status TEXT, observed_at TEXT, source TEXT); CREATE TABLE IF NOT EXISTS experiences (experience_id TEXT PRIMARY KEY, application_id TEXT, kind TEXT, organization TEXT, title TEXT, start TEXT, end TEXT, source TEXT);''')
    catalog = sqlite3.connect(f'file:{(STORE / "context-catalog.sqlite").as_posix()}?mode=ro', uri=True)
    rows = catalog.execute('SELECT application_id,talent_id,candidate_name,updated_at FROM applications WHERE job_id=?',(JOB,)).fetchall()
    for app, talent, name, updated in rows:
        path = STORE / 'applications' / app / 'current.json'
        if not path.exists(): continue
        manifest = read(path); section = manifest.get('sections',{}).get('resume',{}); blob = STORE / section.get('relativePath','missing')
        data = read(blob) if blob.is_file() else {}; candidate = data.get('candidate') or {}; resume = data.get('standardResume') or {}
        source = str(blob) if blob.is_file() else str(path)
        db.execute('INSERT OR REPLACE INTO applications VALUES (?,?,?,?,?,?,?,?)',(app,talent,JOB,name,candidate.get('stage'),str(candidate.get('activeStatus','')),manifest.get('snapshotCreatedAt',updated),source))
        for kind,key,org,title in [('教育','educationList','school','field_of_study'),('工作','careerList','company','title')]:
            for i,e in enumerate(resume.get(key) or []):
                if not isinstance(e,dict): continue
                eid=hashlib.sha256((app+kind+str(e.get('id',i))).encode()).hexdigest()[:20]
                db.execute('INSERT OR REPLACE INTO experiences VALUES (?,?,?,?,?,?,?,?)',(eid,app,kind,e.get(org),e.get(title),e.get('start_time'),e.get('end_time'),source))
    for path in sorted(ROOT.glob('snapshot-*.json')):
        observed=datetime.fromtimestamp(path.stat().st_mtime,timezone.utc).isoformat()
        for item in read(path):
            app=item.get('applicationId'); talent=item.get('talentId')
            if not app or not talent: continue
            existing=db.execute('SELECT talent_id FROM applications WHERE application_id=?',(app,)).fetchone()
            if existing and existing[0] != talent:
                print('身份冲突，跳过:',app); continue
            db.execute('INSERT OR REPLACE INTO applications VALUES (?,?,?,?,?,?,?,?)',(app,talent,JOB,item.get('candidateName'),item.get('stage'),str(item.get('activeStatus','')),observed,str(path)))
    db.commit()
    from render_graph import render
    render(db, ROOT)
    db.close()
    return
    vault=ROOT/'vault'; vault.mkdir(exist_ok=True)
    generated=vault/'生成_应聘'; generated.mkdir(exist_ok=True)
    entities=vault/'生成_机构'; entities.mkdir(exist_ok=True)
    experiences=vault/'生成_经历'; experiences.mkdir(exist_ok=True)
    for app,talent,job,name,stage,status,observed,source in db.execute('SELECT * FROM applications'):
        content='---\n类型: 应聘记录\n岗位: AR36912\n应聘ID: '+json.dumps(app,ensure_ascii=False)+'\n人才ID: '+json.dumps(talent,ensure_ascii=False)+'\n阶段: '+json.dumps(stage,ensure_ascii=False)+'\n来源时间: '+json.dumps(observed,ensure_ascii=False)+'\ntags: ["对象/应聘记录"]\n---\n\n# '+(name or "姓名未知")+'\n\n状态来自所标注时间的快照；经历来自历史缓存，需回查。\n\n来源：`'+source+'`\n\n## 经历\n'
        for eid,kind,org,title,start,end,exp_source in db.execute('SELECT experience_id,kind,organization,title,start,end,source FROM experiences WHERE application_id=?',(app,)):
            content+=f'\n- [[{eid}|{kind}：{org or "未知"}]]'
            link=''
            if org:
                oid=hashlib.sha256((kind+org).encode()).hexdigest()[:20]
                (entities/(oid+'.md')).write_text(f'# {org}\n\n类型：{kind}机构；名称来自原始履历，尚未进行别名合并。\n',encoding='utf-8')
                link=f'[[{oid}|{org}]]'
            exptext=f'---\n类型: {kind}经历\n机构: {json.dumps(org,ensure_ascii=False)}\n职位或专业: {json.dumps(title,ensure_ascii=False)}\n开始: {json.dumps(start,ensure_ascii=False)}\n结束: {json.dumps(end,ensure_ascii=False)}\n---\n\n# {kind}经历\n\n应聘：[[{app}]]\n\n机构：{link or "未知"}\n\n来源：`{exp_source}`\n'
            (experiences/(eid+'.md')).write_text(exptext,encoding='utf-8')
        (generated/(app+'.md')).write_text(content+'\n',encoding='utf-8')
    with (ROOT/'应聘记录.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['应聘ID','人才ID','岗位ID','姓名','阶段','状态原值','观察时间','来源']);w.writerows(db.execute('SELECT * FROM applications'))
    count=db.execute('SELECT count(*) FROM applications').fetchone()[0]; exp=db.execute('SELECT count(*) FROM experiences').fetchone()[0]
    (vault/'首页.md').write_text(f'# AR36912 招聘画像：初步视图\n\n当前展示 {count} 条应聘记录、{exp} 条结构化经历。应聘记录来自岗位快照及本地缓存，经历来源时间不一，尚未完成完整性和准确性复核。\n\n请打开 `生成_应聘` 查看；尚未完成完整标签、阶段分析与验收。\n',encoding='utf-8')
    print(json.dumps({'cached_applications':count,'experiences':exp},ensure_ascii=False))

if __name__=='__main__': main()
