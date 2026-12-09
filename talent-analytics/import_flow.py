"""Import validated read-only job snapshots; preserve historical data and edits."""
import csv, hashlib, json, pathlib, sqlite3, tempfile, os
from datetime import datetime, timezone
from render_graph import render

ROOT=pathlib.Path(__file__).resolve().parent
def read(p): return json.loads(p.read_text(encoding='utf-8-sig'))

def main():
    db=sqlite3.connect(ROOT/'analytics.sqlite'); jobs={x[0]:x[1] for x in db.execute('select job_id,job_code from jobs')}
    selected={}
    for path in (ROOT/'flow-snapshots').glob('*-manifest.json'):
        m=read(path); jid=str((m.get('job') or {}).get('id') or '')
        if jid not in jobs or m.get('complete') is not True: continue
        if jid not in selected or m['acquiredAt']>selected[jid][1]['acquiredAt']: selected[jid]=(path,m)
    if not selected: raise RuntimeError('没有已完成的岗位快照')
    batches={};problems=[]
    for jid,(path,m) in selected.items():
        values=[]
        for name in m['files']:
            p=path.parent/name
            if not p.is_file() or p.parent.resolve()!=path.parent.resolve():raise RuntimeError('快照分片缺失或路径异常')
            values.extend(read(p))
        if len(values)!=m['matched']: raise RuntimeError('快照条数不一致：'+jobs[jid])
        ids=[x.get('applicationId') for x in values]
        if len(set(ids))!=len(ids):raise RuntimeError('快照包含重复应聘 ID：'+jobs[jid])
        batches[jid]=(path,m,values)
    backup=ROOT/'backups'/('before-flow-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.sqlite');backup.parent.mkdir(exist_ok=True)
    b=sqlite3.connect(backup);db.backup(b);b.close()
    db.execute('create table if not exists flow_observations (application_id TEXT PRIMARY KEY,raw_status TEXT,stage TEXT,observed_at TEXT,source TEXT)')
    inserted=updated=0
    with db:
        for jid,(manifest,m,items) in batches.items():
            current=set()
            for item in items:
                app=str(item.get('applicationId') or ''); talent=str(item.get('talentId') or '')
                if not app or not talent:
                    problems.append({'jobId':jid,'reason':'缺少应聘或人才 ID','source':str(manifest)});continue
                old=db.execute('select talent_id,job_id from applications where application_id=?',(app,)).fetchone()
                if old and old!=(talent,jid):
                    problems.append({'applicationId':app,'jobId':jid,'reason':'身份冲突','source':str(manifest)});continue
                current.add(app);raw=item.get('activeStatus');raw=str(raw) if raw is not None else None
                name=item.get('candidateName'); stage=item.get('stage')
                if old:
                    db.execute('update applications set name=coalesce(?,name),stage=?,status=?,observed_at=?,source=? where application_id=?',(name,stage,raw,m['acquiredAt'],str(manifest),app));updated+=1
                else:
                    db.execute('insert into applications values (?,?,?,?,?,?,?,?)',(app,talent,jid,name,stage,raw,m['acquiredAt'],str(manifest)));inserted+=1
                db.execute('insert or replace into flow_observations values (?,?,?,?,?)',(app,raw,stage,m['acquiredAt'],str(manifest)))
            # Absence from a complete snapshot is not a termination. Retain the
            # person but clear the last observation so the UI shows unknown.
            for (app,) in db.execute('select application_id from applications where job_id=?',(jid,)).fetchall():
                if app not in current: db.execute('delete from flow_observations where application_id=?',(app,))
    marker={'scope':'岗位接口返回的应聘记录及保留的历史记录；明细接口不披露逐条读取失败，不能证明覆盖完整','updatedAt':datetime.now(timezone.utc).isoformat(),'coveredJobs':[jobs[x] for x in batches]}
    (ROOT/'flow-scope.json').write_text(json.dumps(marker,ensure_ascii=False,indent=2),encoding='utf8')
    render(db,ROOT)
    stats=[]
    for jid,code in sorted(jobs.items(),key=lambda p:p[1]):
        all_count=db.execute('select count(*) from applications where job_id=?',(jid,)).fetchone()[0]
        by=dict(db.execute('select raw_status,count(*) from flow_observations o join applications a on o.application_id=a.application_id where a.job_id=? group by raw_status',(jid,)).fetchall())
        stats.append({'岗位':code,'全部历史记录':all_count,'本次覆盖':jid in batches,'流程中':by.get('1',0),'已终止':by.get('2',0),'状态待核查':all_count-by.get('1',0)-by.get('2',0),'快照时间':batches[jid][1]['acquiredAt'] if jid in batches else None})
    report={'snapshotJobs':len(batches),'totalJobs':len(jobs),'inserted':inserted,'updated':updated,'problems':problems,'jobs':stats,'backup':str(backup),'note':'阶段为飞书应聘记录返回的阶段；非终止原因，不推断历史经过。接口未披露逐条详情读取失败，返回条数不证明覆盖完整；未覆盖和未匹配记录保留但状态待核查。'}
    (ROOT/'招聘流程覆盖报告.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    lines=['# 招聘流程覆盖概况','','由本地流程导入工具生成；读取时间为北京时间。阶段来自飞书返回的阶段字段，不代表终止原因。','', '| 岗位 | 在流程 | 已终止 | 状态待核查 | 读取时间（北京时间） |','|---|---:|---:|---:|---|']
    for j in stats:
        stamp=j['快照时间']
        if stamp:
            from datetime import timedelta
            stamp=datetime.fromisoformat(stamp.replace('Z','+00:00')).astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M')
        lines.append(f"| {j['岗位']} | {j['流程中']} | {j['已终止']} | {j['状态待核查']} | {stamp or '本轮未读取'} |")
    lines += ['', '以上为各岗位应聘记录数，同一候选人跨岗位会重复计数。接口未披露逐条详情读取失败，返回结果不证明完整；状态和材料可能随时间变化。', '', '点击 [[招聘流程筛选]] 查看候选人的流程状态、终止阶段及读取时间。','']
    summary=ROOT/'vault'/'招聘流程覆盖概况.md'; hashfile=ROOT/'flow-summary-hash.txt'
    previous=hashfile.read_text(encoding='ascii').strip() if hashfile.exists() else None
    current=hashlib.sha256(summary.read_bytes()).hexdigest() if summary.exists() else None
    if summary.exists() and current!=previous:
        summary=ROOT/'vault'/('招聘流程覆盖概况_更新预览_'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.md')
        summary.write_text('\n'.join(lines),encoding='utf8')
        print('保留人工修改的覆盖概况，已另存更新预览：'+str(summary))
    else:
        summary.write_text('\n'.join(lines),encoding='utf8')
        hashfile.write_text(hashlib.sha256(summary.read_bytes()).hexdigest(),encoding='ascii')
    output=ROOT/'招聘流程筛选.csv'
    with output.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['岗位','姓名','应聘ID','人才ID','流程状态','当前或终止时阶段','读取时间','来源'])
        for row in db.execute('select j.job_code,a.name,a.application_id,a.talent_id,o.raw_status,o.stage,o.observed_at,o.source from applications a join jobs j on j.job_id=a.job_id left join flow_observations o on o.application_id=a.application_id order by j.job_code,a.name'):
            code,name,app,talent,status,stage,when,source=row;w.writerow([code,name,app,talent,{'1':'流程中','2':'已终止'}.get(status,'待核查'),stage,when,source])
    db.close();print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__': main()
