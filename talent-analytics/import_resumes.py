"""Merge read-only structured education/career snapshots into the local graph."""
import hashlib,json,pathlib,sqlite3
from datetime import datetime,timezone
from render_graph import render
import build_school_reference

ROOT=pathlib.Path(__file__).resolve().parent
def main():
    db=sqlite3.connect(ROOT/'analytics.sqlite');backup=ROOT/'backups'/('before-resumes-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.sqlite'); backup.parent.mkdir(exist_ok=True)
    b=sqlite3.connect(backup);db.backup(b);b.close()
    db.execute('create table if not exists resume_observations (application_id TEXT PRIMARY KEY,observed_at TEXT,education_count INTEGER,career_count INTEGER,source TEXT,sha256 TEXT)')
    conflicts=[];added=0;success=0
    with db:
        for path in sorted((ROOT/'resume-snapshots').glob('*.json')):
            data=json.loads(path.read_text(encoding='utf8'));app=str(data.get('applicationId') or '');talent=str(data.get('talentId') or '')
            row=db.execute('select talent_id from applications where application_id=?',(app,)).fetchone()
            if not row or row[0]!=talent or path.stem!=app:
                conflicts.append({'applicationId':app,'reason':'应聘与人才 ID 不一致','source':str(path)});continue
            edu=data.get('educationList');career=data.get('careerList')
            if not isinstance(edu,list) or not isinstance(career,list):
                conflicts.append({'applicationId':app,'reason':'简历字段不是列表','source':str(path)});continue
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            db.execute('insert or replace into resume_observations values (?,?,?,?,?,?)',(app,data.get('observedAt'),len(edu),len(career),str(path),sha));success+=1
            for kind,items,org_key,title_key in [('教育',edu,'school','field_of_study'),('工作',career,'company','title')]:
                for item in items:
                    if not isinstance(item,dict):continue
                    org=item.get(org_key); title=item.get(title_key);start=item.get('start_time');end=item.get('end_time')
                    if not any((org,title,start,end)):continue
                    if db.execute('select 1 from experiences where application_id=? and kind=? and organization is ? and title is ? and start is ? and end is ?',(app,kind,org,title,start,end)).fetchone():continue
                    source_id=item.get('id')
                    identity=str(source_id) if source_id else hashlib.sha256(json.dumps([org,title,start,end],ensure_ascii=False).encode()).hexdigest()
                    eid=hashlib.sha256((app+kind+identity).encode()).hexdigest()[:20]
                    if db.execute('select 1 from experiences where experience_id=?',(eid,)).fetchone():
                        conflicts.append({'applicationId':app,'experienceId':eid,'reason':'同一经历 ID 的字段有变化，保留旧记录待核查','source':str(path)});continue
                    db.execute('insert into experiences values (?,?,?,?,?,?,?,?)',(eid,app,kind,org,title,start,end,str(path)));added+=1
    ref_error=None
    try:build_school_reference.main()
    except Exception as exc:ref_error=str(exc)
    render(db,ROOT)
    report={'observedSnapshots':success,'newExperiences':added,'conflicts':conflicts,'referenceRefreshError':ref_error,'note':'结构化列表为空不代表经历不存在；未读取附件正文和 OCR；变化冲突未自动覆盖。','backup':str(backup),'createdAt':datetime.now(timezone.utc).isoformat()}
    (ROOT/'结构化简历覆盖报告.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    db.close();print(json.dumps({'snapshots':success,'added':added,'conflicts':len(conflicts),'referenceRefreshError':ref_error},ensure_ascii=False))

if __name__=='__main__':main()
