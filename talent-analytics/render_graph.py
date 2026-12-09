import hashlib
import json
import pathlib
import re
import shutil
import tempfile
from collections import Counter
from datetime import datetime

DIRS = ('生成_应聘', '生成_经历', '生成_机构', '生成_岗位', '生成_候选人')

def safe(value):
    text = str(value or '未知').strip()
    text = re.sub(r'[\\/:*?"<>|\[\]#^\x00-\x1f]', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip(' .')[:100] or '未知'
    if re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])', text):
        text = '_' + text
    return text

def names(items):
    bases = {key: safe(label) for key, label in items}
    counts = Counter(v.casefold() for v in bases.values())
    result = {k: v + ('｜' + hashlib.sha256(k.encode()).hexdigest()[:10] if counts[v.casefold()] > 1 else '') for k,v in bases.items()}
    if len({x.casefold() for x in result.values()}) != len(result):
        raise ValueError('文件名冲突，请检查名称映射')
    return result

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def entity_tags(entities, existing=None):
    result = {key:value for key,value in (existing or {}).items() if key in entities}
    used={v.casefold() for v in result.values()}
    if len(used)!=len(result): raise ValueError('既有机构标签存在冲突')
    for kind, org in sorted(entities):
        if (kind,org) in result: continue
        category = '学校' if kind == '教育' else '公司'
        raw = org.strip()
        token = ''.join(c if c.isalnum() or c in '_-' else '_' for c in raw)
        if not token or token.isdecimal(): token = '机构_' + token
        if token != raw:
            token += '_' + hashlib.sha256(org.encode('utf-8')).hexdigest()[:10]
        tag=category+'/'+token
        if tag.casefold() in used:
            tag += '_' + hashlib.sha256((kind+'\0'+org).encode('utf-8')).hexdigest()[:12]
        if tag.casefold() in used: raise ValueError('机构标签仍然冲突，拒绝合并')
        result[(kind,org)] = tag; used.add(tag.casefold())
    return result

def tag_yaml(values):
    return json.dumps(list(dict.fromkeys(values)), ensure_ascii=False)

def known(value):
    return bool(value and value.strip() and value.strip() != '未知')

def school_tags(school, reference):
    record = reference.get(school, {})
    result=[]
    if record.get('985')=='yes': result.append('学校类别/985')
    if record.get('211')=='yes': result.append('学校类别/211')
    rank=record.get('qs2027_rank')
    if isinstance(rank,int) and rank<=500: result.append('QS2027/前500')
    if isinstance(rank,int) and rank<=100: result.append('QS2027/前100')
    return result

def render(db, root):
    root = pathlib.Path(root); vault = root / 'vault'
    apps = db.execute('SELECT * FROM applications ORDER BY application_id').fetchall()
    exps = db.execute('SELECT * FROM experiences ORDER BY experience_id').fetchall()
    has_flow=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='flow_observations'").fetchone()
    flow={row[0]:row for row in db.execute('SELECT application_id,raw_status,stage,observed_at,source FROM flow_observations')} if has_flow else {}
    has_jobs=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone()
    jobs={j[0]:j for j in db.execute('SELECT job_id,job_code,title,source FROM jobs')} if has_jobs else {}
    jobs.setdefault('8000248526043087223',('8000248526043087223','AR36912','示例岗位d845227','已有岗位快照'))
    missing={a[2] for a in apps if a[2] not in jobs}
    if missing: raise ValueError('应聘缺少岗位绑定：'+','.join(sorted(missing)))
    app_by_id = {a[0]: a for a in apps}
    if any(e[1] not in app_by_id for e in exps): raise ValueError('经历存在缺失应聘记录')
    people={}
    for row in apps:
        talent=row[1]
        if talent and str(talent).strip(): people.setdefault(str(talent),[]).append(row)
    conflicts={tid:sorted({a[3] for a in rows if a[3] and a[3].strip()}) for tid,rows in people.items() if len({a[3].strip() for a in rows if a[3] and a[3].strip()})>1}
    for tid in conflicts: del people[tid]
    entities = {(e[2],e[3]) for e in exps if known(e[3])}
    mapping_path=root/'机构标签映射.json'
    prior_mapping=json.loads(mapping_path.read_text(encoding='utf-8')) if mapping_path.is_file() else []
    old_tags={(item['类型'],item['原始名称']):item['标签'].lstrip('#') for item in prior_mapping}
    tags = entity_tags(entities,old_tags)
    reference_path=root/'school-reference.json'
    reference_data=json.loads(reference_path.read_text(encoding='utf-8')) if reference_path.is_file() else {'schools':[],'sources':{},'qs':{}}
    reference={x['school']:x for x in reference_data['schools']}
    group_path=root/'company-groups.json'
    groups=json.loads(group_path.read_text(encoding='utf8')) if group_path.exists() else []
    group_for={}
    for g in groups:
        for member in g['members']:
            if member in group_for: raise ValueError('公司名称重复归组: '+member)
            group_for[member]=g
    objects = [('app:'+a[0],(a[3] or '姓名未知')+'｜'+jobs[a[2]][1]) for a in apps]
    objects += [('exp:'+e[0],(app_by_id[e[1]][3] or '姓名未知')+'｜'+(e[3] or '未知')+'｜'+(e[4] or '未知')) for e in exps]
    objects += [('org:'+kind+':'+org,org) for kind,org in entities]
    objects += [('job:'+j[0],j[1]+'｜'+j[2]) for j in jobs.values()]
    objects += [('person:'+tid, (next((a[3] for a in rows if a[3] and a[3].strip()),'姓名未知')+'｜候选人')) for tid,rows in people.items()]
    objects += [('group:'+g['name'],g['name']+'｜集团品牌') for g in groups]
    labels = names(objects)
    def link(key): return '[[' + labels[key] + ']]'
    stage = pathlib.Path(tempfile.mkdtemp(prefix='graph-stage-',dir=root))
    for folder in DIRS: (stage/folder).mkdir()
    def write(folder,key,body): (stage/folder/(labels[key]+'.md')).write_text(body,encoding='utf-8')
    for tid,rows in people.items():
        person='person:'+tid
        ids={a[0] for a in rows}
        history=[e for e in exps if e[1] in ids]
        person_tags=['图谱/候选人']+sorted({tags[(e[2],e[3])] for e in history if known(e[3])})+sorted({'集团/'+group_for[e[3]]['name'] for e in history if e[2]=='工作' and e[3] in group_for})+sorted({t for e in history if e[2]=='教育' and known(e[3]) for t in school_tags(e[3],reference)})
        body='---\n类型: 候选人\n人才ID: '+json.dumps(tid)+'\ntags: '+tag_yaml(person_tags)+'\n---\n\n# '+labels[person]+'\n\n学校类别和 QS 标签代表至少一段已记录教育经历符合，不能代表所有学历或第一学历；请结合对应经历核对。\n\n## 应聘与岗位\n'
        for a in rows:
            app,_,jid,_,stage_name,_,_,_=a
            o=flow.get(app); state=('流程中' if o[1]=='1' else '已终止' if o[1]=='2' else '待核查') if o else '待核查'
            stage_text=('；终止阶段：'+str(o[2] or '未返回')) if o and state=='已终止' else ('；当前阶段：'+str(o[2] or '未返回')) if o and state=='流程中' else '；阶段待核查'
            timestamp=('；读取时间：'+str(o[3])) if o else ''
            body+='\n- '+link('job:'+jid)+'：'+state+stage_text+timestamp+'；'+link('app:'+app)
        body+='\n\n## 教育与工作经历\n\n同一人多次应聘可能重复带入经历，无法确认是否为同一段时分别保留；具体类别标签应回看对应学历。\n'
        for eid,app,kind,org,title,start,end,source in sorted(history,key=lambda e:(str(e[5] or ''),str(e[6] or ''),e[0]),reverse=True):
            org_link=(link('group:'+group_for[org]['name'])+'（原始名称：'+str(org)+'）' if kind=='工作' and org in group_for else link('org:'+kind+':'+org)) if known(org) else '学校或公司未知'
            qualifiers=school_tags(org,reference) if kind=='教育' and known(org) else []
            category=('；学校标签：'+ '、'.join('#'+x for x in qualifiers)) if qualifiers else ''
            body+='\n- **'+kind+'**：'+org_link+'；职位或专业：'+str(title or '未知')+'；时间：'+str(start or '未知')+' 至 '+str(end or '未知')+category+'；明细：'+link('exp:'+eid)+'；来源应聘：'+link('app:'+app)+'；来源：`'+str(source)+'`'
        write(DIRS[4],person,body+'\n')
    for jid,code,title,job_source in jobs.values():
        key='job:'+jid
        body='---\n类型: 岗位\n岗位ID: '+json.dumps(jid)+'\n岗位编码: '+json.dumps(code,ensure_ascii=False)+'\ntags: ["图谱/岗位"]\n---\n\n# '+labels[key]+'\n\n来源：`'+str(job_source)+'`\n\n本地索引记录，状态需实时核验。\n\n## 应聘记录\n'+''.join('\n- '+link('app:'+a[0]) for a in apps if a[2]==jid)+'\n'
        write(DIRS[3],key,body)
    for g in groups:
        members=[x for x in g['members'] if ('工作',x) in entities]
        body='---\ntags: '+tag_yaml(['图谱/公司','集团/'+g['name']])+'\n---\n\n# '+g['name']+'｜集团品牌\n\n用于聚合查询，不代表所有主体为同一雇主；候选人经历原名保持不变，雇佣关系及当时归属须核验。\n\n依据：'+g['source']+'\n\n范围：'+g['scope']+'\n\n## 已收录原始名称\n'+''.join('\n- '+link('org:工作:'+m) for m in members)+'\n'
        write(DIRS[2],'group:'+g['name'],body)
    for kind,org in sorted(entities):
        key='org:'+kind+':'+org; tag='学校' if kind=='教育' else '公司'
        classtags=school_tags(org,reference) if kind=='教育' else []
        detail=''
        if kind=='教育':
            info=reference.get(org,{})
            detail='\n## 学校标签依据\n\n985：'+('名单中' if info.get('985')=='yes' else '未核实')+'；211：'+('名单中' if info.get('211')=='yes' else '未核实')+'。\n\nQS 2027 世界大学综合排名：'+(str(info['qs2027_rank'])+'（含并列）' if info.get('qs2027_rank') else '未核实')+'。未核实不代表不符合。\n\n依据：'+str(reference_path)+'\n'
        group_note=('\n\n集团或品牌：'+link('group:'+group_for[org]['name'])+'；保留原始主体，归属以来源时间为准。\n') if kind=='工作' and org in group_for else ''
        node_tag='图谱/公司主体' if kind=='工作' and org in group_for else '图谱/'+tag
        write(DIRS[2],key,'---\ntags: '+tag_yaml([node_tag]+classtags)+'\n---\n\n# '+org+'\n\n来源于历史履历，原始名称待核验。\n'+detail+group_note)
    for eid,app,kind,org,title,start,end,source in exps:
        key='exp:'+eid; tag='教育经历' if kind=='教育' else '工作经历'
        entity=link('org:'+kind+':'+org) if known(org) else '未知'
        exp_tags=['图谱/'+tag]+([tags[(kind,org)]] if known(org) else [])+(['集团/'+group_for[org]['name']] if kind=='工作' and org in group_for else [])+(school_tags(org,reference) if kind=='教育' and known(org) else [])
        body='---\n类型: '+json.dumps(kind+'经历',ensure_ascii=False)+'\n经历ID: '+json.dumps(eid)+'\n机构: '+json.dumps(org,ensure_ascii=False)+'\n职位或专业: '+json.dumps(title,ensure_ascii=False)+'\n开始: '+json.dumps(start,ensure_ascii=False)+'\n结束: '+json.dumps(end,ensure_ascii=False)+'\ntags: '+tag_yaml(exp_tags)+'\n---\n\n# '+labels[key]+'\n\n应聘：'+link('app:'+app)+'\n\n机构：'+entity+'\n\n来源：`'+str(source)+'`\n\n历史缓存，待核查。\n'
        write(DIRS[1],key,body)
    for app,talent,job,name,stage_name,status,observed,source in apps:
        key='app:'+app
        app_tags=['图谱/候选人']+sorted({tags[(e[2],e[3])] for e in exps if e[1]==app and known(e[3])})+sorted({'集团/'+group_for[e[3]]['name'] for e in exps if e[1]==app and e[2]=='工作' and e[3] in group_for})+sorted({t for e in exps if e[1]==app and e[2]=='教育' and known(e[3]) for t in school_tags(e[3],reference)})
        observation=flow.get(app)
        raw=observation[1] if observation else None
        state='流程中' if raw=='1' else '已终止' if raw=='2' else '待核查'
        stage_at_end=(observation[2] or '未返回') if state=='已终止' else None
        if state!='待核查': app_tags.append('流程/'+state)
        flowtime=observation[3] if observation else None
        flowsource=observation[4] if observation else None
        person_link='\n\n候选人：'+link('person:'+str(talent)) if str(talent) in people else '\n\n候选人身份待核对。'
        body='---\n类型: 应聘记录\n岗位: '+json.dumps(jobs[job][1],ensure_ascii=False)+'\n岗位ID: '+json.dumps(job)+'\n应聘ID: '+json.dumps(app)+'\n人才ID: '+json.dumps(talent)+'\n流程状态: '+json.dumps(state,ensure_ascii=False)+'\n当前或终止时阶段: '+json.dumps(observation[2] if observation else stage_name,ensure_ascii=False)+'\n终止阶段: '+json.dumps(stage_at_end,ensure_ascii=False)+'\n状态读取时间: '+json.dumps(flowtime,ensure_ascii=False)+'\n来源时间: '+json.dumps(observed,ensure_ascii=False)+'\ntags: '+tag_yaml(app_tags)+'\n---\n\n# '+labels[key]+'\n\n岗位：'+link('job:'+job)+person_link+'\n\n流程状态：'+state+'；'+('终止时阶段：'+stage_at_end if stage_at_end else '当前或最后已知阶段：'+str(observation[2] if observation else stage_name or '未知'))+'。'+('状态来源：`'+str(flowsource)+'`；读取时间：'+str(flowtime)+'。' if observation else '尚未取得本轮状态快照，原有阶段仅供回查。')+'\n\n学校类别与QS标签表示至少一段已记录教育经历符合；不代表本科、最高学历或全部经历均符合，需回查具体经历。经历来自历史缓存，需回查。\n\n候选人资料来源：`'+str(source)+'`\n\n## 经历\n'
        body+=''.join('\n- '+link('exp:'+e[0]) for e in exps if e[1]==app)+'\n'
        write(DIRS[0],key,body)
    manifest_path=root/'graph-manifest.json'
    old=json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else None
    overrides_path=root/'graph-user-preserved.json'
    overrides=set(json.loads(overrides_path.read_text(encoding='utf-8'))) if overrides_path.exists() else set()
    if old:
        for relative,sha in old.items():
            p=vault/relative
            if not p.is_file(): raise RuntimeError('检测到生成文件缺失，请人工处理：'+relative)
            if digest(p)!=sha:
                rel=pathlib.Path(relative)
                baselines=(candidate for folder in (root/'backups').glob('graph-*') if folder.is_dir() for candidate in (folder/rel,folder/(rel.parts[0]+'-original')/pathlib.Path(*rel.parts[1:])))
                same_newlines=any(q.is_file() and digest(q)==sha and q.read_bytes().replace(b'\r\n',b'\n')==p.read_bytes().replace(b'\r\n',b'\n') for q in baselines)
                if not same_newlines: overrides.add(relative)
        for relative in sorted(overrides):
            source=vault/relative; dest=stage/relative
            if not source.is_file() or not dest.is_file():raise RuntimeError('人工修改的笔记无法自动迁移：'+relative)
            shutil.copy2(source,dest)
    files=list(stage.rglob('*.md')); stems={p.stem for p in files}
    links=[x for p in files for x in re.findall(r'\[\[([^\]|#]+)',p.read_text(encoding='utf-8'))]
    if set(links)-stems: raise ValueError('存在未解析链接')
    backup=root/'backups'/('graph-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')); backup.mkdir(parents=True)
    for folder in DIRS:
        existing=vault/folder
        if existing.exists(): shutil.copytree(existing,backup/folder)
    # Unknown files are preserved in the replacement, unless a generated path collides.
    for folder in DIRS:
        existing=vault/folder
        if existing.exists():
            for p in existing.rglob('*'):
                if p.is_file():
                    rel=p.relative_to(vault); target=stage/rel
                    legacy=(old is None and re.fullmatch(r'[0-9a-f]{20}|\d{19}',p.stem) and p.suffix=='.md')
                    if not legacy and (old is None or str(rel).replace('\\','/') not in old):
                        if target.exists(): raise RuntimeError('人工文件与生成文件冲突：'+str(rel))
                        target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(p,target)
    generated={str(p.relative_to(stage)).replace('\\','/'):digest(p) for p in files}
    moved=[]
    try:
        for folder in DIRS:
            current=vault/folder; retired=backup/(folder+'-original')
            if current.exists(): current.rename(retired)
            moved.append((current,retired)); (stage/folder).rename(current)
    except Exception:
        for current,retired in reversed(moved):
            if current.exists(): current.rename(stage/(current.name+'-failed'))
            if retired.exists(): retired.rename(current)
        raise
    manifest_path.write_text(json.dumps(generated,ensure_ascii=False,indent=2),encoding='utf-8')
    overrides_path.write_text(json.dumps(sorted(overrides),ensure_ascii=False,indent=2),encoding='utf-8')
    (root/'候选人身份待核对.json').write_text(json.dumps({'nameConflicts':conflicts,'missingTalentApplications':[a[0] for a in apps if not a[1] or not str(a[1]).strip()]},ensure_ascii=False,indent=2),encoding='utf-8')
    mapping = [{'类型': kind, '原始名称': org, '标签': '#'+tag, '机构笔记': labels['org:'+kind+':'+org]} for (kind,org),tag in sorted(tags.items())]
    (root/'机构标签映射.json').write_text(json.dumps(mapping,ensure_ascii=False,indent=2),encoding='utf-8')
    shutil.rmtree(stage)
    print(json.dumps({'people':len(people),'applications':len(apps),'experiences':len(exps),'entities':len(entities),'identityConflicts':len(conflicts),'links':len(links),'backup':str(backup)},ensure_ascii=False))
