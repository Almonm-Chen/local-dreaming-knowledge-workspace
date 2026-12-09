"""HRDEMO knowledge v2: scoped sources, task events, contextual reuse and weekly links.

No external services. Semantic proposals are supplied by the calling Codex agent;
this module validates provenance and state, not the truth of business judgments.
"""
from __future__ import annotations
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlparse

TZ=timezone(timedelta(hours=8))
STAGES={'task_start','materials_read','before_draft','user_feedback','before_save','handoff','task_end'}
KEY_STAGES={'materials_read','before_save','handoff'}
POST_INTERVIEW_IDS={'hr-record-template','initial-linked-workflow'}
NAVIGATION_IDS={'hr-record-template','initial-linked-workflow','handbook-approval-navigation'}
RELATION_TYPES={'使用','补充','修订／替代','冲突／反例'}
DENIED={'logs','backups','updates','tmp','__pycache__','node_modules','context-store',
        'indexes','operation-locks','continuation-authorizations','knowledge-runtime'}

def sha(value):
    if not isinstance(value,bytes):value=json.dumps(value,ensure_ascii=False,sort_keys=True).encode()
    return hashlib.sha256(value).hexdigest()

def stamp():return datetime.now(TZ).isoformat(timespec='seconds')

def clean_title(value):return re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',str(value))[:95]

def units(text):
    out=set()
    for part in re.findall(r'[a-zA-Z0-9_-]+|[\u3400-\u9fff]+',str(text).lower()):
        if re.search(r'[\u3400-\u9fff]',part):
            if len(part)<=3:out.add(part)
            if len(part)>2:out.update(part[i:i+2] for i in range(len(part)-1))
        else:out.add(part)
    return out-{'当前','任务','材料','工作','准备','需要','帮助','生成','整理','完成','本次','今天','一个','相关'}

def extend(base):
    core=sys.modules[base.__module__]
    read_json,put_json,atomic,properties=core.read_json,core.put_json,core.atomic,core.properties

    class KnowledgeV2(base):
        def _workspaces(self):
            result=[{'id':'primary','root':str(self.root),'historical':False}]
            result.extend(self.config.get('sourceWorkspaces',[]))
            return result

        def _workspace(self,path):
            p=Path(path).resolve()
            matches=[w for w in self._workspaces() if p.is_relative_to(Path(w['root']).resolve())]
            return max(matches,key=lambda w:len(w['root'])) if matches else None

        def _allowed(self,path):
            p=Path(path).resolve();w=self._workspace(p)
            if not w:return False
            parts=p.relative_to(Path(w['root']).resolve()).parts
            if any(x.startswith('.') or x in DENIED or any(z in x.lower() for z in ('oauth','credential','secret','token-cache')) for x in parts):return False
            return True

        def sources(self):
            result=set(super().sources())
            for w in self.config.get('sourceWorkspaces',[]):
                root=Path(w['root']).resolve()
                if not root.is_dir():continue
                for spec in w.get('include',[]):
                    # Configured relative glob allowlists only; no root-wide recursive glob.
                    if Path(spec).is_absolute() or '..' in Path(spec).parts:raise ValueError('来源白名单必须为相对路径')
                    for p in root.glob(spec):
                        if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root) and self._allowed(p) and p.suffix.lower() in ('.md','.txt'):
                            result.add(p.resolve())
            return sorted(result,key=str)

        def scan(self,seconds=480):
            start=time.monotonic()
            with self.lock():
                state=self.state();state['schemaVersion']=2
                paths=self.sources();allowed={str(p) for p in paths};changed=[];errors=[]
                for path,old in state['sources'].items():old['missing']=path not in allowed
                cursor=state.get('cursor',0)%max(len(paths),1);ordered=paths[cursor:]+paths[:cursor];processed=0
                for p in ordered:
                    if time.monotonic()-start>=seconds:break
                    key=str(p)
                    try:
                        before=p.stat()
                        if before.st_size>8_000_000:
                            errors.append({'path':key,'reason':'超过8MB，需分段读取'});processed+=1;continue
                        raw=p.read_bytes();after=p.stat()
                        if (before.st_mtime_ns,before.st_size)!=(after.st_mtime_ns,after.st_size):
                            errors.append({'path':key,'reason':'扫描期间变化，下次重试'});processed+=1;continue
                        content=sha(raw);old=state['sources'].get(key);w=self._workspace(p)
                        relative=str(p.relative_to(Path(w['root']).resolve())) if w else str(p)
                        is_history=bool(w and w.get('historical'))
                        text=raw.decode('utf-8-sig',errors='replace');heading=re.search(r'^#\s+(.+)$',text,re.M)
                        kind=('历史规则参考' if is_history and p.name=='AGENTS.md' else
                              '任务沉淀记录' if 'knowledge-task-records' in p.parts or '每日笔记' in p.parts else
                              '模板与流程' if 'templates' in p.parts else
                              '岗位材料' if any(x in p.parts for x in ('legacy-jd','_jobs','_requests')) else
                              '规则来源' if p.name=='AGENTS.md' or not w else
                              '复盘研究' if 'regression' in p.parts else '业务案例')
                        if old and old['sha256']==content:
                            old.update(missing=False,workspaceId=w['id'] if w else 'reference',workspaceRoot=w['root'] if w else None,
                                       historicalWorkspace=is_history,purpose='historical_reference' if is_history else 'local_work',kind=kind)
                        else:
                            initial_import=is_history and not old and not w.get('initialImportCompletedAt')
                            priority=('task_record' if kind=='任务沉淀记录' else 'changed' if old else 'backfill' if initial_import else 'recent')
                            version=re.findall(r'(?:auxiliary-initial-assessment-v\d+|ta-depth-v\d+|ta-decision-v\d+)',text[:16000]) if p.name=='AGENTS.md' else re.findall(r'(?:V|v)\d+(?:\.\d+)+',p.name)
                            item={'path':key,'relativePath':relative,'title':heading.group(1).strip() if heading else p.stem,
                                  'sha256':content,'bytes':before.st_size,'modifiedAt':datetime.fromtimestamp(before.st_mtime,TZ).isoformat(),
                                  'indexedAt':stamp(),'kind':kind,'missing':False,'workspaceId':w['id'] if w else 'reference',
                                  'workspaceRoot':w['root'] if w else None,'historicalWorkspace':is_history,
                                  'purpose':'historical_reference' if is_history else 'local_work','originalVersionHints':sorted(set(version)),
                                  'queuePriority':priority,'previousSha256':old['sha256'] if old else None}
                            state['sources'][key]=item
                            q=state['queue'].setdefault(content,{'id':content,'status':'pending','paths':[],'firstSeenAt':stamp()})
                            if key not in q['paths']:q['paths'].append(key)
                            changed.append(key)
                        processed+=1;state['cursor']=(cursor+processed)%max(len(paths),1);self.checkpoint(state)
                    except (OSError,UnicodeError) as exc:
                        errors.append({'path':key,'reason':str(exc)});processed+=1
                complete=processed>=len(paths);state['lastScanAt']=stamp();state['cursor']=(cursor+processed)%max(len(paths),1)
                if complete:state['lastCompleteScanAt']=stamp()
                self.checkpoint(state);self.catalogue(state)
                if complete:
                    cfg=read_json(self.runtime/'config.json',self.config)
                    for w in cfg.get('sourceWorkspaces',[]):w.setdefault('initialImportCompletedAt',stamp())
                    if (self.runtime/'config.json').exists():put_json(self.runtime/'config.json',cfg)
                    self.config=cfg
                out={'status':'complete' if complete else 'partial','changedFiles':len(changed),'indexedSources':len(state['sources']),
                     'distinctContents':len({x['sha256'] for x in state['sources'].values() if not x['missing']}),
                     'pendingContents':self.queue(0)['totalPendingCurrent'],'seconds':round(time.monotonic()-start,3),'errors':errors,'runAt':stamp(),
                     'changedPaths':changed,'sourceWorkspaces':len(self._workspaces())}
                put_json(self.runtime/'last-scan.json',out)
                if changed or errors:put_json(self.runtime/'runs'/f'{datetime.now(TZ).strftime("%Y%m%d-%H%M%S-%f")}-scan.json',out)
                return out

        def catalogue(self,state):
            lines=['# 材料来源目录','','> 来源索引不代表认可。C盘来源保留原工作区与版本，历史规则不能覆盖现行规则。','']
            grouped={}
            for s in state['sources'].values():
                if not s['missing']:grouped.setdefault(s['sha256'],[]).append(s)
            for kind in sorted({x[0]['kind'] for x in grouped.values()}):
                lines += [f'## {kind}','']
                for rows in sorted((x for x in grouped.values() if x[0]['kind']==kind),key=lambda x:x[0]['modifiedAt'],reverse=True):
                    first=rows[0];title=first['title'].replace('[','').replace(']','')
                    lines.append(f'- [{title}]({Path(first["path"]).as_uri()}) · {first["modifiedAt"][:10]} · `{first["sha256"][:12]}`')
                    for r in rows:
                        hints=', '.join(r.get('originalVersionHints',[])) or '未从文件名取得版本'
                        lines.append(f'  - 工作区：{r.get("workspaceId","primary")}；用途：{r.get("purpose","local_work")}；{hints}；[来源位置]({Path(r["path"]).as_uri()})')
                lines.append('')
            atomic(self.vault/'03_模板索引/材料来源目录.md','\n'.join(lines)+'\n')

        def queue(self,limit=20):
            state=self.state();items=[];rank={'task_record':0,'changed':1,'recent':2,'backfill':3}
            for q in state['queue'].values():
                if q['status']!='pending':continue
                current=[state['sources'][p] for p in q['paths'] if p in state['sources'] and not state['sources'][p]['missing'] and state['sources'][p]['sha256']==q['id']]
                if not current:continue
                p=min(current,key=lambda x:rank.get(x.get('queuePriority','backfill'),3));priority=p.get('queuePriority','backfill')
                items.append({'id':q['id'],'kind':p['kind'],'title':p['title'],'paths':[x['path'] for x in current],
                              'priority':priority,'workspaceIds':sorted({x.get('workspaceId','primary') for x in current}),
                              'modifiedAt':max(x['modifiedAt'] for x in current)})
            items.sort(key=lambda x:(rank.get(x['priority'],3),-datetime.fromisoformat(x['modifiedAt']).timestamp()))
            return {'totalPendingCurrent':len(items),'items':items[:limit]}

        def _records(self):return read_json(self.runtime/'records.json',{})
        def _events(self):return read_json(self.runtime/'events.json',{'schemaVersion':2,'captures':{},'contexts':{},'suggestions':{},'feedback':{}})

        def _refs(self,refs):
            state=self.state();out=[]
            if not refs:raise ValueError('必须绑定实际来源')
            for ref in refs:
                p=Path(ref['path']).resolve();item=state['sources'].get(str(p))
                if not item or item.get('missing') or not p.is_file():raise ValueError('来源不在有效白名单索引中')
                actual=sha(p.read_bytes())
                if actual!=ref['sha256'] or actual!=item['sha256']:raise ValueError('来源已变化，先重新扫描和回查')
                if item not in out:out.append(item)
            return out

        def _parts(self,text):
            def section(name):
                m=re.search(r'\n## '+re.escape(name)+r'\n\n(.*?)(?=\n## |\Z)',text,re.S)
                return m.group(1).strip() if m else ''
            body=text.split('---',2)[2] if text.startswith('---\n') else text
            m=re.search(r'\n# [^\n]+\n\n(.*?)(?=\n## |\Z)',body,re.S)
            return {'summary':m.group(1).strip() if m else '','scope':section('适用条件'),'exceptions':section('例外与限制')}

        def _version(self,rec,text):
            p=properties(text)
            return sha({'meaning':self._parts(text),'sources':p.get('source_hashes',[]),'status':p.get('status'),
                        'aliases':p.get('aliases',[]),'scenarios':p.get('scenarios',[]),'stages':p.get('stages',[])})

        def record(self,data):
            data=copy.deepcopy(data)
            required=('title','summary','scope','exceptions','sources','status','category')
            if any(x not in data for x in required):raise ValueError('知识条目缺少必要字段')
            folders={'方法':'02_工作方法','模板':'03_模板索引','案例':'04_案例经验','问题':'05_问题解决','规则建议':'01_待整理'}
            if data['category'] not in folders or data['status'] not in ('可复用','待核实','历史'):raise ValueError('非法知识类别或状态')
            if data['category']=='规则建议' and data['status']=='可复用':raise ValueError('规则建议不能直接启用')
            for field in ('topics','aliases','scenarios','stages'):
                if field in data and (not isinstance(data[field],list) or any(not isinstance(x,str) for x in data[field])):raise ValueError('知识多值属性必须为字符串列表')
            if any(x not in STAGES for x in data.get('stages',[])):raise ValueError('非法任务节点')
            identity=data.get('id') or sha((data['category']+'\n'+data['title']).encode())[:16]
            if not re.fullmatch(r'[a-zA-Z0-9_-]{4,64}',identity):raise ValueError('非法知识ID')
            with self.lock():
                refs=self._refs(data['sources']);records=self._records();old=records.get(identity);prior=Path(old['path']).read_text(encoding='utf-8') if old and Path(old['path']).exists() else None
                warnings=[];conf=data.get('confirmation')
                if data['status']=='可复用':
                    if not isinstance(conf,dict) or not all(conf.get(x) for x in ('path','quote','reference')):raise ValueError('可复用需真实明确认可引用')
                    cp=Path(conf['path']).resolve()
                    if str(cp) not in self.state()['sources'] or conf['quote'] not in cp.read_text(encoding='utf-8-sig'):raise ValueError('认可引用无法定位')
                    if all(x['kind']=='历史规则参考' for x in refs):raise ValueError('历史入口不能作为现行认可的唯一来源')
                    if prior and self._parts(prior)!={k:data[k].strip() for k in ('summary','scope','exceptions')}:
                        old_quote=re.search(r'\n> (.+)',prior)
                        if old_quote and old_quote.group(1).strip()==conf['quote'].strip():
                            data['status']='待核实';conf=None;warnings.append('新内容超出原认可文本，保持待核实；不要求重复确认旧内容')
                prior_props=properties(prior) if prior else {}
                p={'id':identity,'title':data['title'],'status':data['status'],'category':data['category'],'topics':data.get('topics',prior_props.get('topics',[])),
                   'updated':stamp()[:10],'authority':'参考，不覆盖现行规则','feishu_status':prior_props.get('feishu_status','未发布'),
                   'source_hashes':[x['sha256'] for x in refs]}
                for name in ('aliases','scenarios','stages'):p[name]=data.get(name,prior_props.get(name,[]))
                text='---\n'+'\n'.join(f'{key}: {json.dumps(value,ensure_ascii=False)}' for key,value in p.items())+'\n---\n'
                text+=f"\n# {data['title']}\n\n{data['summary'].strip()}\n\n## 适用条件\n\n{data['scope'].strip()}\n\n## 例外与限制\n\n{data['exceptions'].strip()}\n\n## 来源\n\n"
                for ref in refs:text+=f"- [{ref['title']}]({Path(ref['path']).as_uri()})；SHA256：`{ref['sha256']}`\n"
                if conf:text+=f"\n## 已有认可依据\n\n引用：{conf['reference']}\n\n> {conf['quote']}\n"
                # Preserve existing graph sections; new relations are candidates until weekly apply.
                if prior:
                    match=re.search(r'\n## 相关知识\n.*?(?=\n## |\n<!-- KNOWLEDGE-SEMANTIC-START -->|\Z)',prior,re.S)
                    if match:text+='\n'+match.group(0).strip()+'\n'
                    match=re.search(r'<!-- KNOWLEDGE-SEMANTIC-START -->.*?<!-- KNOWLEDGE-SEMANTIC-END -->',prior,re.S)
                    if match:text+='\n'+match.group(0)+'\n'
                target=Path(old['path']) if old else self.vault/folders[data['category']]/f'{identity}_{clean_title(data["title"])}.md'
                unchanged=prior==text
                if not unchanged:
                    if prior:
                        d=self.vault/'06_历史版本'/f'{identity}_{datetime.now(TZ).strftime("%Y%m%d-%H%M%S-%f")}.md';d.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,d)
                    atomic(target,text)
                records[identity]={'path':str(target),'status':data['status'],'sourceHashes':p['source_hashes'],
                                   'updatedAt':old.get('updatedAt',stamp()) if unchanged and old else stamp(),
                                   'knowledgeVersion':self._version({},text)}
                put_json(self.runtime/'records.json',records)
                if data.get('related'):
                    candidates=read_json(self.runtime/'relation-candidates.json',{})
                    for value in data['related']:
                        candidate={'from':identity,'targetHint':value,'status':'pending','reason':'日常记录提出，待周归纳阅读并说明关系','createdAt':stamp()}
                        key=sha([identity,value]);candidates.setdefault(key,candidate)
                    put_json(self.runtime/'relation-candidates.json',candidates)
                return {'status':'unchanged' if unchanged else 'recorded','path':str(target),'id':identity,'knowledgeStatus':data['status'],'warnings':warnings}

        def _source_health(self,rec,text):
            refs=re.findall(r'\]\((file:[^)]+)\)',text);expected=set(properties(text).get('source_hashes',[]));changed=[]
            indexed=self.state()['sources'];found=set()
            for uri in refs:
                name=unquote(urlparse(uri).path)
                if os.name=='nt' and re.match(r'^/[A-Za-z]:',name):name=name[1:]
                p=Path(name);item=indexed.get(str(p.resolve()))
                actual=sha(p.read_bytes()) if p.is_file() else None
                if not item or item.get('missing') or actual!=item['sha256'] or actual not in expected:changed.append(str(p))
                if actual:found.add(actual)
            if expected-found:changed.append('部分绑定来源未能回读')
            return changed

        def _context_args(self,data):
            if not data.get('taskId') or not data.get('intent'):raise ValueError('context需taskId和intent')
            stage=data.get('stage','task_start')
            if stage not in STAGES:raise ValueError('未知任务节点')
            business=Path(data.get('businessWorkspace',Path.cwd())).resolve()
            if not self._workspace(business):raise ValueError('业务工作区未接入；不能自动替换为主知识目录')
            return stage,business

        def context(self,data,read_only=False):
            stage,business=self._context_args(data);intent=data['intent'];expanded=intent
            for trigger,aliases in self.config.get('intentAliases',{}).items():
                if trigger in intent:expanded+=' '+' '.join(aliases)
            query=units(expanded);records=self._records();events=self._events();hits=[];warnings=[]
            for identity,rec in records.items():
                p=Path(rec['path'])
                if not p.is_file():continue
                text=p.read_text(encoding='utf-8');props=properties(text)
                if props.get('status')=='历史' or props.get('status')!=rec['status']:continue
                if props.get('stages') and stage not in props['stages']:continue
                if data.get('scenario') and props.get('scenarios') and data['scenario'] not in props['scenarios']:continue
                metadata=' '.join([str(props.get('title',''))]+props.get('topics',[])+props.get('aliases',[]))
                meta=query & units(metadata);body=query & units(self._parts(text)['summary'])
                if not meta or not query:continue
                version=self._version(rec,text);broken=self._source_health(rec,text)
                score=6*len(meta)+min(5,len(body));usable=props['status']=='可复用' and not broken
                h={'id':identity,'path':str(p),'status':props['status'],'knowledgeVersion':version,'sourceChanged':bool(broken),
                   'usableAsReference':usable,'score':score,'matchTerms':sorted(meta),'relatedBy':None}
                if broken:
                    observed=[]
                    for bound in self.state()['sources'].values():
                        if bound['sha256'] in rec['sourceHashes']:
                            source=Path(bound['path']);observed.append((str(source),sha(source.read_bytes()) if source.is_file() else None))
                    h['sourceStateVersion']=sha(sorted(observed))
                hits.append(h)
                if broken:warnings.append({'knowledgeId':identity,'paths':broken,'kind':'source_changed'})
            hits.sort(key=lambda x:(x['usableAsReference'],not x['sourceChanged'],x['score']),reverse=True)
            # One-hop expansion never overrides stage/scenario/source checks.
            relations=read_json(self.runtime/'relations.json',{'relations':{}})['relations'];hit_ids={h['id'] for h in hits};seed={h['id'] for h in hits[:3]}
            for rel in relations.values():
                if rel.get('status')!='active' or rel['from'] not in seed or rel['to'] in hit_ids:continue
                if rel['type'] not in ('使用','补充'):continue
                try:self._relation_validate(rel,records)
                except (ValueError,OSError):continue
                target=records.get(rel['to'])
                if not target or not Path(target['path']).exists():continue
                text=Path(target['path']).read_text(encoding='utf-8');pr=properties(text)
                if pr.get('status')=='历史' or pr.get('status')!=target['status'] or (pr.get('stages') and stage not in pr['stages']):continue
                if data.get('scenario') and pr.get('scenarios') and data['scenario'] not in pr['scenarios']:continue
                broken=self._source_health(target,text)
                hits.append({'id':rel['to'],'path':target['path'],'status':pr['status'],'knowledgeVersion':self._version(target,text),
                             'sourceChanged':bool(broken),'usableAsReference':pr['status']=='可复用' and not broken,'score':1,'matchTerms':[],
                             'relatedBy':{'from':rel['from'],'type':rel['type'],'reason':rel['reason']}});hit_ids.add(rel['to'])
            # Only exclude a known incompatible stage; missing context remains visible for review.
            node=str(data.get('businessNode') or '').strip().upper().replace('NODE ','')
            task_type=str(data.get('taskType') or '').strip()
            uncertain=[]; excluded=[]; filtered=[]
            for h in hits:
                h['knowledgePurpose']='navigation' if h['id'] in NAVIGATION_IDS else ('approved_method' if h['status']=='可复用' else 'unverified_experience')
                if h['id'] in POST_INTERVIEW_IDS:
                    if node=='B' or task_type=='interview_card':
                        excluded.append({'id':h['id'],'reason':'初面后记录入口不适用于Node B面试卡'})
                        continue
                    if task_type not in ('hr_record','initial_assessment'):
                        uncertain.append({**h,'missingContext':['businessNode或taskType'],'reason':'需确认是否为初面后辅助面评或HR记录'})
                        continue
                filtered.append(h)
            hits=filtered
            warnings=[w for w in warnings if any(h['id']==w['knowledgeId'] for h in hits)]
            applicability_warnings=[]
            for h in hits:
                if hasattr(self,'_applicability'):
                    h['applicability']=self._applicability(h['id'],data)
                    if not h['applicability']['eligible']:
                        h['usableAsReference']=False
                        applicability_warnings.append({'knowledgeId':h['id'],**h['applicability']})
                h['effectEvidence']='效果未知；命中不代表使用或有效'
            reusable=[h for h in hits if h['usableAsReference']][:5];advisory=[h for h in hits if not h['sourceChanged'] and h['status']=='待核实' and h.get('applicability',{}).get('eligible',True)][:3]
            suggestion=None
            if stage in KEY_STAGES:
                candidates=[]
                for warning in warnings:
                    hit=next(x for x in hits if x['id']==warning['knowledgeId'])
                    candidates.append((hit,'来源发生变化','先回读原始来源，暂不沿用旧知识结论','source_changed'))
                for warning in applicability_warnings:
                    hit=next(x for x in hits if x['id']==warning['knowledgeId'])
                    candidates.append((hit,'存在明确有效性限制：'+','.join(warning['reasons']),'回查有效期、替代依据或对应范围纠正，暂不沿用受限结论','applicability_restricted'))
                for h in advisory:
                    if data.get('issue'):
                        candidates.append((h,data['issue'],'可选参考该条方法的适用条件，再决定是否采用','optional_method'))
                for h,trigger,action,kind in candidates:
                    sid=sha([str(business),data['taskId'],h['id'],h['knowledgeVersion'],kind,data.get('issue',''),h.get('sourceStateVersion'),h.get('applicability')])[:24]
                    dismissed=any(f['data'].get('taskId')==data['taskId'] and f['data'].get('businessWorkspace')==str(business)
                                  and f['data'].get('knowledgeId')==h['id'] and f['data'].get('knowledgeVersion')==h['knowledgeVersion']
                                  and (kind!='source_changed' or f['data'].get('suggestionId')==sid)
                                  and f['data'].get('action') in ('irrelevant','rejected','corrected') for f in events['feedback'].values())
                    if dismissed:continue
                    prior=events['suggestions'].get(sid,{})
                    if prior.get('delivery')=='shown' or prior.get('userAction') in ('irrelevant','rejected','corrected'):continue
                    suggestion={'id':sid,'taskId':data['taskId'],'businessWorkspace':str(business),'knowledgeId':h['id'],
                                'knowledgeVersion':h['knowledgeVersion'],'trigger':trigger,'basis':h['path'],'action':action,
                                'limitations':'待核实经验仅供讨论，不替代现行规则' if kind=='optional_method' else '来源核对不增加原流程之外的门槛',
                                'kind':kind,'delivery':'proposed'};break
            out={'taskId':data['taskId'],'stage':stage,'businessWorkspace':str(business),'knowledgeRoot':str(self.vault),
                 'reusableKnowledge':reusable,'advisoryKnowledge':advisory,'sourceWarnings':warnings,'applicabilityWarnings':applicability_warnings,'suggestion':suggestion,
                 'uncertainKnowledge':uncertain,'excludedKnowledge':excluded,
                 'navigationKnowledge':[h for h in reusable+advisory if h['knowledgePurpose']=='navigation'],
                 'approvedMethods':[h for h in reusable if h['knowledgePurpose']=='approved_method'],
                 'unverifiedExperiences':[h for h in advisory if h['knowledgePurpose']=='unverified_experience'],
                 'routineReuseSilent':True,'usageMeaning':'检索命中不等于采用；展示和用户反馈另行登记'}
            directory=self.vault/'03_模板索引'/'HRDEMO业务资料目录导航.md'
            if task_type in ('competency_model','approved_handbook') and directory.is_file():
                out['navigationKnowledge'].append({'id':'hrdemo-business-directory','path':str(directory),
                    'knowledgePurpose':'source_navigation','status':'目录入口',
                    'limitation':'按当次岗位核验正式来源、审批及版本；目录不替代原文或合同'})
            if not read_only:
                with self.lock():
                    events=self._events();call=sha([data,stamp(),time.time_ns()])[:24]
                    events['contexts'][call]={'taskId':data['taskId'],'businessWorkspace':str(business),'stage':stage,'intent':intent,
                                              'retrievedAt':stamp(),'businessNode':data.get('businessNode'),'taskType':data.get('taskType'),
                                              'uncertainIds':[h['id'] for h in uncertain],'reusableIds':[h['id'] for h in reusable],
                                              'advisoryIds':[h['id'] for h in advisory],'suggestionId':suggestion['id'] if suggestion else None,'adopted':False}
                    if suggestion:events['suggestions'].setdefault(suggestion['id'],suggestion)
                    put_json(self.runtime/'events.json',events);out['contextCallId']=call
            return out

        def _event_reference(self,ref,kind=None):
            if not isinstance(ref,dict) or not all(ref.get(x) for x in ('reference','quote','kind')):raise ValueError('事件需真实引用、原话和来源类型')
            if len(ref['quote'])>4000:raise ValueError('只保存必要短摘录，不保存完整聊天')
            if kind and ref['kind']!=kind:raise ValueError('来源角色不匹配')
            if ref.get('path'):
                p=Path(ref['path']).resolve()
                permitted=self._readable_source(ref['path']) if hasattr(self,'_readable_source') else self._allowed(p)
                if not permitted or not p.is_file() or ref['quote'] not in p.read_text(encoding='utf-8-sig'):raise ValueError('本地引用无法定位')
            return ref

        def _event_note(self,event,event_type):
            identity=sha([event_type,event['eventId']])[:24]
            p=self.root/'runner-data/knowledge-task-records'/f'{identity}_{event_type}.md'
            ref=event.get('sourceRef');lines=[f'# 任务事件：{event_type}','','本记录仅为来源和反馈记录，不自动产生认可或修改规则。','',
              f'- taskId：{event["taskId"]}',f'- businessWorkspace：{event["businessWorkspace"]}',f'- stage：{event.get("stage","user_feedback")}',
              f'- 事件：{event.get("kind",event.get("action",event_type))}',f'- 摘要：{event.get("summary","")}',f'- 来源引用：{ref.get("reference","") if ref else "未提供用户认可引用"}']
            if ref:lines+=['',f'> {ref["quote"]}']
            for field in ('sources','outputs'):
                if event.get(field):lines+=['',f'## {field}']+[f'- [{Path(x["path"]).name}]({Path(x["path"]).as_uri()}) SHA256 `{x["sha256"]}`' for x in event[field]]
            atomic(p,'\n'.join(lines)+'\n');return str(p)

        def capture(self,data):
            data=copy.deepcopy(data)
            if not all(data.get(k) for k in ('eventId','taskId','businessWorkspace','stage','kind','summary')):raise ValueError('任务事件缺少必要字段')
            if data['stage'] not in STAGES or not self._workspace(data['businessWorkspace']):raise ValueError('未知节点或业务工作区')
            data['businessWorkspace']=str(Path(data['businessWorkspace']).resolve())
            if data.get('sourceRef'):self._event_reference(data['sourceRef'],'user_message' if data['kind'] in ('user_correction','user_acknowledgment') else None)
            if data['kind'] in ('user_correction','user_acknowledgment') and not data.get('sourceRef'):raise ValueError('用户纠正或认可必须保留真实来源')
            for field in ('sources','outputs'):
                bound=[]
                for item in data.get(field,[]):
                    p=Path(item['path']).resolve()
                    if field == 'sources' and hasattr(self, '_readable_source'):
                        permitted = self._readable_source(item['path'])
                    elif field == 'outputs' and hasattr(self, '_readable_output'):
                        permitted = self._readable_output(item['path'])
                    else:
                        permitted = self._allowed(p)
                    if not permitted or not p.is_file():raise ValueError('事件文件不在指定业务工作区或不存在')
                    h=sha(p.read_bytes())
                    if item.get('sha256') and item['sha256']!=h:raise ValueError('事件文件哈希不匹配')
                    bound.append({'path':str(p),'sha256':h})
                data[field]=bound
            with self.lock():
                events=self._events();old=events['captures'].get(data['eventId']);fingerprint=sha(data)
                if old:
                    if old['fingerprint']!=fingerprint:raise ValueError('事件ID冲突，不覆盖旧事件')
                    return {'status':'unchanged','eventId':data['eventId'],'path':old['path']}
                p=self._event_note(data,'capture');events['captures'][data['eventId']]={'fingerprint':fingerprint,'data':data,'path':p,'capturedAt':stamp()}
                put_json(self.runtime/'events.json',events)
            return {'status':'captured','eventId':data['eventId'],'path':p,'businessWorkspace':data['businessWorkspace'],'knowledgeRoot':str(self.vault)}

        def feedback(self,data):
            data=copy.deepcopy(data);action=data.get('action')
            if action not in ('shown','adopted','irrelevant','rejected','corrected'):raise ValueError('未知反馈类型')
            if not all(data.get(k) for k in ('eventId','taskId','businessWorkspace','knowledgeId','knowledgeVersion')):raise ValueError('反馈缺少任务或知识版本')
            if not self._workspace(data['businessWorkspace']):raise ValueError('反馈业务工作区未接入')
            data['businessWorkspace']=str(Path(data['businessWorkspace']).resolve());self._event_reference(data.get('sourceRef'),'assistant_message' if action=='shown' else 'user_message')
            records=self._records()
            if data['knowledgeId'] not in records:raise ValueError('反馈知识不存在')
            current=self._version(records[data['knowledgeId']],Path(records[data['knowledgeId']]['path']).read_text(encoding='utf-8'))
            if current!=data['knowledgeVersion']:raise ValueError('反馈知识版本已变化，不绑定到新版本')
            with self.lock():
                events=self._events();old=events['feedback'].get(data['eventId']);fingerprint=sha(data)
                if old:
                    if old['fingerprint']!=fingerprint:raise ValueError('反馈事件ID冲突')
                    return {'status':'unchanged','eventId':data['eventId']}
                suggestion=events['suggestions'].get(data.get('suggestionId'))
                if data.get('suggestionId') and (not suggestion or any(suggestion.get(k)!=data.get(k) for k in ('taskId','businessWorkspace','knowledgeId','knowledgeVersion'))):raise ValueError('建议与反馈身份不匹配')
                if action=='shown' and not suggestion:raise ValueError('展示事件必须绑定已提出的建议')
                if suggestion:
                    if action=='shown':suggestion.update(delivery='shown',shownAt=stamp())
                    else:suggestion.update(userAction=action,feedbackAt=stamp())
                p=self._event_note(data,'feedback');events['feedback'][data['eventId']]={'fingerprint':fingerprint,'data':data,'path':p,'recordedAt':stamp()}
                put_json(self.runtime/'events.json',events)
            return {'status':'recorded','action':action,'eventId':data['eventId'],'knowledgeStatusUnchanged':True}

        def weekly_prepare(self,rehearsal=False,as_of=None,refresh=False):
            today=datetime.fromisoformat(as_of).date() if as_of else datetime.now(TZ).date()
            schedule=read_json(self.runtime/'weekly-state.json',{})
            first=datetime.fromisoformat(schedule.get('firstDueDate','2026-10-16')).date()
            last=schedule.get('lastCompletedAt')
            if last:
                last_date=datetime.fromisoformat(last).date()
                due_date=last_date+timedelta(days=(4-last_date.weekday())%7 or 7)
            else:due_date=first
            if not rehearsal and today<due_date:return {'status':'not_due','nextDueDate':due_date.isoformat()}
            week=(today if rehearsal else due_date).isocalendar();pid=f'{week.year}-W{week.week:02d}'+('-rehearsal' if rehearsal else '')
            path=self.runtime/'weekly'/f'{pid}.json'
            with self.lock():
                plan=read_json(path)
                if plan and refresh:
                    if plan.get('inflight'):raise ValueError('先续做未完成周操作，再刷新知识快照')
                    records=self._records();snap={}
                    for identity,rec in records.items():
                        if Path(rec['path']).is_file() and rec['status']!='历史':snap[identity]={'path':rec['path'],'version':self._version(rec,Path(rec['path']).read_text(encoding='utf-8'))}
                    candidates=read_json(self.runtime/'relation-candidates.json',{})
                    if snap!=plan['knowledgeSnapshot'] or any(k not in plan['candidateSnapshot'] for k in candidates):
                        reviewed=[i for i in plan['reviewedKnowledgeIds'] if i in snap and plan['knowledgeSnapshot'].get(i)==snap[i]]
                        plan.update(knowledgeSnapshot=snap,reviewedKnowledgeIds=reviewed,status='in_progress' if plan['appliedOperations'] else 'prepared',
                                    snapshotRevision=plan.get('snapshotRevision',1)+1,refreshedAt=stamp())
                        plan['candidateSnapshot'].update(candidates);put_json(path,plan)
                if not plan:
                    records=self._records();snap={}
                    for identity,rec in records.items():
                        if Path(rec['path']).is_file() and rec['status']!='历史':snap[identity]={'path':rec['path'],'version':self._version(rec,Path(rec['path']).read_text(encoding='utf-8'))}
                    plan={'schemaVersion':2,'planId':pid,'rehearsal':rehearsal,'status':'prepared','preparedAt':stamp(),'snapshotRevision':1,
                          'knowledgeSnapshot':snap,'reviewedKnowledgeIds':[],'appliedOperations':{},'inflight':None,
                          'candidateSnapshot':read_json(self.runtime/'relation-candidates.json',{}),'dismissedCandidates':[]}
                    put_json(path,plan)
                return plan

        def _relation_validate(self,rel,records):
            if not all(rel.get(k) for k in ('from','to','type','reason','scope','evidence')):raise ValueError('关系缺少说明、适用范围或依据')
            if rel['from']==rel['to'] or rel['from'] not in records or rel['to'] not in records:raise ValueError('关系目标不存在或为自链接')
            if rel['type'] not in RELATION_TYPES:raise ValueError('未知关系类型')
            for identity in (rel['from'],rel['to']):
                rec=records[identity];p=Path(rec['path'])
                if rec['status']=='历史' or not p.is_file() or self._source_health(rec,p.read_text(encoding='utf-8')):raise ValueError('关系端点历史失效或来源变化')
            refs=self._refs(rel['evidence']);expected=set(records[rel['from']]['sourceHashes']+records[rel['to']]['sourceHashes'])
            if any(x['sha256'] not in expected for x in refs):raise ValueError('关系依据不属于端点绑定来源')
            return sha([rel['from'],rel['to'],rel['type']])[:24]

        def _render_weekly(self,relations,records):
            start='<!-- KNOWLEDGE-SEMANTIC-START -->';end='<!-- KNOWLEDGE-SEMANTIC-END -->'
            for identity,rec in records.items():
                p=Path(rec['path'])
                if not p.exists():continue
                text=p.read_text(encoding='utf-8');rows=[x for x in relations.values() if x['from']==identity and x['status']=='active']
                block=start+'\n## 语义关联\n\n'
                for x in sorted(rows,key=lambda r:(r['type'],r['to'])):
                    target=Path(records[x['to']]['path']).relative_to(self.vault).with_suffix('').as_posix()
                    block+=f"- {x['type']}：[[{target}]] — {x['reason']} 适用：{x['scope']}\n"
                block+='\n关系只描述引用方式，不改变知识认可状态。\n'+end
                updated=re.sub(re.escape(start)+r'.*?'+re.escape(end),lambda _:block,text,flags=re.S) if start in text else text.rstrip()+'\n\n'+block+'\n'
                if updated!=text:atomic(p,updated)
            themes=self.config.get('themeGroups',{})
            for name,definition in themes.items():
                ids=[i for i,r in records.items() if r['status']!='历史' and (i in definition.get('ids',[]) or set(properties(Path(r['path']).read_text(encoding='utf-8')).get('topics',[])) & set(definition.get('topics',[])))]
                p=self.vault/'08_主题'/f'{clean_title(name)}.md';text=p.read_text(encoding='utf-8') if p.exists() else f'# {name}\n\n'
                a='<!-- KNOWLEDGE-THEME-START -->';b='<!-- KNOWLEDGE-THEME-END -->'
                block=a+'\n'+'\n'.join(f'- [[{Path(records[i]["path"]).relative_to(self.vault).with_suffix("").as_posix()}]] · {records[i]["status"]}' for i in sorted(ids))+'\n'+b
                if a in text:text=re.sub(re.escape(a)+r'.*?'+re.escape(b),lambda _:block,text,flags=re.S)
                else:
                    # Migrate only old generated membership rows; retain other prose.
                    stems={Path(r['path']).stem for r in records.values()}
                    text='\n'.join(line for line in text.splitlines() if not (line.startswith('- [[') and any(stem in line for stem in stems)))
                    text=text.rstrip()+'\n\n'+block+'\n'
                atomic(p,text)

        def weekly_apply(self,data):
            pid=data.get('planId','')
            if not re.fullmatch(r'\d{4}-W\d{2}(?:-rehearsal)?',pid) or not data.get('operationId'):raise ValueError('非法周计划或操作ID')
            path=self.runtime/'weekly'/f'{pid}.json';fingerprint=sha(data)
            with self.lock():
                plan=read_json(path)
                if not plan:raise ValueError('请先准备周计划')
                old=plan['appliedOperations'].get(data['operationId'])
                if old:
                    if old['fingerprint']!=fingerprint:raise ValueError('周操作ID冲突')
                    return {'status':'unchanged','planId':pid,'operationId':data['operationId'],'weeklyStatus':plan['status']}
                if plan['status']=='completed':raise ValueError('本周计划已完成；不得重复追加')
                if plan.get('inflight') and plan['inflight']['fingerprint']!=fingerprint:raise ValueError('先续做未完成的周操作')
                records=self._records();reviewed=set(plan['reviewedKnowledgeIds'])|set(data.get('reviewedKnowledgeIds',[]))
                if not reviewed.issubset(plan['knowledgeSnapshot']):raise ValueError('复核对象不在周计划中')
                for identity in reviewed:
                    if identity not in records or not Path(records[identity]['path']).exists() or self._version(records[identity],Path(records[identity]['path']).read_text(encoding='utf-8'))!=plan['knowledgeSnapshot'][identity]['version']:raise ValueError('知识版本已变化，请分开准备新的周复核')
                relstore=read_json(self.runtime/'relations.json',{'schemaVersion':2,'relations':{}});relations=copy.deepcopy(relstore['relations']);new_ids=[]
                for rel in data.get('relations',[]):
                    key=self._relation_validate(rel,records)
                    if rel['from'] not in reviewed or rel['to'] not in reviewed:raise ValueError('先声明已阅读关系两端知识')
                    candidate=dict(rel,id=key,status='active',origin='codex_semantic_review',updatedAt=stamp(),planId=pid)
                    if key in relations and any(relations[key].get(x)!=candidate.get(x) for x in ('reason','scope','evidence')):
                        candidate['history']=relations[key].get('history',[])+[{x:y for x,y in relations[key].items() if x!='history'}]
                    relations[key]=candidate;new_ids.append(key)
                # Source invalidation is reflected at the weekly graph update, not silently ignored.
                for key,rel in relations.items():
                    try:self._relation_validate(rel,records)
                    except (ValueError,OSError):rel.update(status='invalidated',invalidatedAt=stamp())
                dismissed=set(plan.get('dismissedCandidates',[]))|set(data.get('dismissedCandidateIds',[]))
                if any(x not in plan['candidateSnapshot'] for x in dismissed):raise ValueError('未知关系候选')
                if any(not data.get('dismissalNotes',{}).get(x) for x in set(data.get('dismissedCandidateIds',[]))-set(plan.get('dismissedCandidates',[]))):raise ValueError('放弃关系候选需说明理由')
                if data.get('complete'):
                    if reviewed!=set(plan['knowledgeSnapshot']):raise ValueError('尚未复核全部计划内知识，保留进度')
                    candidates=read_json(self.runtime/'relation-candidates.json',{})
                    for key,c in plan['candidateSnapshot'].items():
                        if c.get('status')!='pending' or key in dismissed:continue
                        if not any(r['from']==c['from'] and (r['to']==c.get('targetHint') or Path(records[r['to']]['path']).stem==c.get('targetHint')) and r['status']=='active' for r in relations.values()):raise ValueError('关系候选尚未处理，不能宣称周计划完成')
                # Backup precedes graph writes. Journal makes retry repair partial rendering.
                backup=self.backup();plan['inflight']={'operationId':data['operationId'],'fingerprint':fingerprint,'phase':'validated','backup':backup,'startedAt':stamp()};put_json(path,plan)
                put_json(self.runtime/'relations.json',{'schemaVersion':2,'relations':relations})
                plan['inflight']['phase']='relationships_saved';put_json(path,plan)
                self._render_weekly(relations,records)
                candidates=read_json(self.runtime/'relation-candidates.json',{})
                for key,c in plan['candidateSnapshot'].items():
                    if key not in candidates:continue
                    linked=any(r['from']==c['from'] and (r['to']==c.get('targetHint') or Path(records[r['to']]['path']).stem==c.get('targetHint')) and r['status']=='active' for r in relations.values())
                    if key in dismissed:candidates[key].update(status='dismissed',dispositionNote=data.get('dismissalNotes',{}).get(key,candidates[key].get('dispositionNote','')))
                    elif linked:candidates[key].update(status='processed',processedAt=stamp())
                put_json(self.runtime/'relation-candidates.json',candidates)
                plan.update(reviewedKnowledgeIds=sorted(reviewed),dismissedCandidates=sorted(dismissed),inflight=None,status='completed' if data.get('complete') else 'in_progress')
                plan['appliedOperations'][data['operationId']]={'fingerprint':fingerprint,'relationIds':new_ids,'appliedAt':stamp()}
                if data.get('complete'):plan['completedAt']=stamp()
                put_json(path,plan)
                if data.get('complete') and not plan['rehearsal']:
                    schedule=read_json(self.runtime/'weekly-state.json',{});schedule.update(lastCompletedAt=stamp(),reviewedScope=sorted(reviewed),lastPlanId=pid);put_json(self.runtime/'weekly-state.json',schedule)
                return {'status':'applied','planId':pid,'operationId':data['operationId'],'weeklyStatus':plan['status'],
                        'activeRelations':sum(x['status']=='active' for x in relations.values()),'reviewedKnowledge':len(reviewed),'rehearsal':plan['rehearsal'],'backup':backup}

        def verify(self):
            out=super().verify();records=self._records();relations=read_json(self.runtime/'relations.json',{'relations':{}})['relations']
            out['relationWarnings']=[]
            for rel in relations.values():
                if rel.get('status')=='active':
                    try:self._relation_validate(rel,records)
                    except (ValueError,OSError) as exc:
                        if rel.get('from') in records and rel.get('to') in records and ('来源' in str(exc) or isinstance(exc,OSError)):
                            out['relationWarnings'].append({'relationId':rel.get('id'),'warning':'来源变化，检索停止复用；周处理时修订图谱'})
                        else:out['failures'].append('关系失效:'+str(exc))
            files=list(self.vault.rglob('*.md'));paths={p.relative_to(self.vault).with_suffix('').as_posix() for p in files};names={p.stem for p in files}
            for p in files:
                if '06_历史版本' in p.parts or '07_条目模板' in p.parts:continue
                for raw in re.findall(r'\[\[([^\]]+)\]\]',p.read_text(encoding='utf-8')):
                    target=raw.split('|',1)[0].split('#',1)[0].removesuffix('.md')
                    if target and target not in paths and target not in names:out['failures'].append('内部断链:'+str(p)+':'+target)
            out['valid']=not out['failures'];out['activeRelations']=sum(x.get('status')=='active' for x in relations.values());return out

        def backup(self):
            # Include all new durable state and the extension, alongside the existing backup layout.
            result=super().backup()
            import zipfile
            with zipfile.ZipFile(result['path'],'a',compression=zipfile.ZIP_DEFLATED) as z:
                for name in ('events.json','relations.json','relation-candidates.json'):
                    p=self.runtime/name
                    if p.exists():z.write(p,'runtime/'+name)
                for p in (self.runtime/'weekly').glob('*.json') if (self.runtime/'weekly').exists() else []:z.write(p,'runtime/weekly/'+p.name)
                extension=Path(__file__)
                if extension.exists():z.write(extension,'scripts/knowledge_extensions.py')
            result['sha256']=sha(Path(result['path']).read_bytes());put_json(self.runtime/'last-backup.json',result);return result

    return KnowledgeV2
