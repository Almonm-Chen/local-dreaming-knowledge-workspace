"""Import ID-bound local Runner context for operated jobs; never change Feishu."""
import hashlib,json,pathlib,shutil,sqlite3
from datetime import datetime
from render_graph import render

ROOT=pathlib.Path(__file__).resolve().parent
WORK=ROOT.parent
STORE=WORK/'runner-data'/'context-store'
INDEX=WORK/'runner-data'/'indexes'/'candidate-index-v2.json'
def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))

def main():
    if (ROOT/'flow-scope.json').exists():
        raise RuntimeError('人才库已切换为招聘流程全量范围；请使用 import_flow.py，避免旧范围删减记录。')
    index=read(INDEX); catalog=sqlite3.connect(f'file:{(STORE/"context-catalog.sqlite").as_posix()}?mode=ro',uri=True)
    rows=catalog.execute('select application_id,job_id,talent_id,job_keyword,candidate_name,updated_at from applications').fetchall()
    ids={row[1] for row in rows}; known={}
    for alias,item in index['jobs'].items():
        jid=item.get('jobId')
        if jid in ids and alias.startswith('AR'):
            current=known.get(jid)
            if current is None or len(alias)>len(current[1]):known[jid]=(jid,alias,item.get('jobTitle') or alias,str(INDEX))
    extra_path=ROOT/'verified-operated-jobs.json'
    if extra_path.is_file():
        for item in read(extra_path):
            known.setdefault(item['jobId'],(item['jobId'],item['jobCode'],item['title'],str(extra_path)))
    unresolved=ids-set(known)
    if unresolved: raise RuntimeError('岗位编码缺失：'+','.join(sorted(unresolved)))
    backup=ROOT/'backups'/('before-all-jobs-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.sqlite')
    backup.parent.mkdir(parents=True,exist_ok=True)
    target=sqlite3.connect(ROOT/'analytics.sqlite'); saved=sqlite3.connect(backup); target.backup(saved);saved.close()
    target.execute('create table if not exists jobs (job_id TEXT PRIMARY KEY,job_code TEXT NOT NULL,title TEXT NOT NULL,source TEXT NOT NULL)')
    target.executemany('insert or replace into jobs values (?,?,?,?)',list(known.values()))
    formal_path=WORK/'runner-data'/'formal-state.json'
    formal=read(formal_path)
    handled={str(i.get('applicationId')) for v in formal.get('contexts',{}).values() if (i:=v.get('identity',{})).get('applicationId')}
    handled.update(x[0] for x in catalog.execute('select distinct application_id from archive_artifacts'))
    # Exact ID-to-person links were independently checked against the local catalog;
    # each chat records user-requested work on that specific candidate.
    chats={'8000089620965174334':'00000000-0000-4000-8000-e3f1441d637b','8000072836625379033':'00000000-0000-4000-8000-ce8371c09d30','8000076654742330269':'00000000-0000-4000-8000-8b56cad75244'}
    handled.update(chats)
    bindings_path=WORK/'output'/'预筛选'/'AR26348_20261103'/'source-bindings.json'
    bindings=read(bindings_path).get('candidates',[]) if bindings_path.exists() else []
    handled.update(x['identifiers']['applicationId'] for x in bindings)
    for path in (STORE/'prescreen-batches'/'batches').glob('*.json'):
        for item in read(path).get('items',[]):
            if item.get('status')=='generated' and item.get('applicationId'): handled.add(str(item['applicationId']))
    baseline_path=ROOT/'backups'/'before-all-jobs-20261104-143944-142755.sqlite'
    baseline=sqlite3.connect(f'file:{baseline_path.as_posix()}?mode=ro',uri=True)
    keep_existing={x[0] for x in baseline.execute('select application_id from applications')};baseline.close()
    removed=[]
    for (app,) in target.execute('select application_id from applications').fetchall():
        if app not in keep_existing and app not in handled:
            target.execute('delete from experiences where application_id=?',(app,))
            target.execute('delete from applications where application_id=?',(app,));removed.append(app)
    conflicts=[];added=0;experiences=0
    for app,job,talent,keyword,name,updated in rows:
        if app not in handled and app not in keep_existing:continue
        path=STORE/'applications'/app/'current.json'
        if not path.is_file():continue
        manifest=read(path);ident=manifest.get('identifiers',{})
        if str(ident.get('jobId'))!=str(job) or str(ident.get('applicationId'))!=str(app) or str(ident.get('talentId'))!=str(talent):conflicts.append(app);continue
        existing=target.execute('select talent_id,job_id from applications where application_id=?',(app,)).fetchone()
        if existing and existing!=(talent,job):conflicts.append(app);continue
        section=manifest.get('sections',{}).get('resume',{});blob=STORE/section.get('relativePath','missing');data=read(blob) if blob.is_file() else {};candidate=data.get('candidate') or {};resume=data.get('standardResume') or {}
        if not existing:
            target.execute('insert into applications values (?,?,?,?,?,?,?,?)',(app,talent,job,name,candidate.get('stage'),str(candidate.get('activeStatus','')),manifest.get('snapshotCreatedAt',updated),str(path)));added+=1
        for kind,key,org,title in [('教育','educationList','school','field_of_study'),('工作','careerList','company','title')]:
            for i,e in enumerate(resume.get(key) or []):
                if not isinstance(e,dict):continue
                eid=hashlib.sha256((app+kind+str(e.get('id',i))).encode()).hexdigest()[:20]
                if target.execute('select 1 from experiences where experience_id=?',(eid,)).fetchone():continue
                target.execute('insert into experiences values (?,?,?,?,?,?,?,?)',(eid,app,kind,e.get(org),e.get(title),e.get('start_time'),e.get('end_time'),str(blob)));experiences+=1
    for entry in bindings:
        i=entry['identifiers'];app=i['applicationId'];job=i['jobId'];talent=i['talentId']
        if job not in known: conflicts.append(app);continue
        existing=target.execute('select talent_id,job_id from applications where application_id=?',(app,)).fetchone()
        if existing and existing!=(talent,job):conflicts.append(app);continue
        if not existing:
            state=entry.get('currentState',{})
            target.execute('insert into applications values (?,?,?,?,?,?,?,?)',(app,talent,job,i.get('candidateName'),state.get('stage'),state.get('activeStatus'),read(bindings_path).get('sourceReadDate'),str(bindings_path)));added+=1
        for kind,key,org,title in [('教育','education','school','fieldOfStudy'),('工作','career','company','title')]:
            for e in entry.get(key,[]):
                name=e.get(org);role=e.get(title);start=e.get('startTime');end=e.get('endTime')
                if target.execute('select 1 from experiences where application_id=? and kind=? and organization is ? and title is ? and start is ? and end is ?',(app,kind,name,role,start,end)).fetchone():continue
                eid=hashlib.sha256(json.dumps([app,kind,name,role,start,end],ensure_ascii=False).encode()).hexdigest()[:20]
                target.execute('insert or ignore into experiences values (?,?,?,?,?,?,?,?)',(eid,app,kind,name,role,start,end,str(bindings_path)));experiences+=1
    target.commit()
    report={'sources':'仅保留原 AR36912 试点及正式上下文、已归档产物、已生成筛选结果或有用户指令的历史聊天关联候选人；缓存不等于已处理','chatEvidence':chats,'sourceBindings':str(bindings_path),'jobs':len(known),'new_applications':added,'new_experiences':experiences,'removed_unproven_new_records':len(removed),'identity_conflicts':conflicts,'backup':str(backup),'scope':'原试点保留；新增仅实际处理且有来源依据'}
    (ROOT/'已操作岗位-来源盘点.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    render(target,ROOT);target.close();print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':main()
