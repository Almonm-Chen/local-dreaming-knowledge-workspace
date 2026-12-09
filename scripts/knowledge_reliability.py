"""Evidence-led reuse accounting. No confidence score or automatic approval.

All semantic classifications are caller supplied and source-bound; validators only
check identity, provenance and invariants, never establish business truth.
"""
from __future__ import annotations
import copy
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import tempfile
import time
import zipfile
from knowledge_extensions import sha, stamp, TZ

KINDS={'knowledge_applied','result_observed','knowledge_review'}
OBSERVATIONS={'technical_check','explicit_user_evaluation','artifact_modified','explicit_correction','unknown'}
CORRECTIONS={'source_error','scope_error','content_omission','expression_preference','rule_change','unclassified'}

def extend_reliability(base):
    # Locate the original module without importing knowledge_manager recursively.
    core=next(sys.modules[c.__module__] for c in base.__mro__ if c.__name__=='Knowledge')
    read,put,atomic,props=core.read_json,core.put_json,core.atomic,core.properties

    class KnowledgeV3(base):
        def _reliability(self):
            return read(self.runtime/'reliability.json',{'schemaVersion':3,'versions':{},'policies':{},'policyHistory':[]})

        def _snapshot(self,identity,rec,text):
            version=self._version(rec,text)
            return version,{'id':identity,'version':version,'path':rec['path'],'status':rec['status'],
                            'sourceHashes':rec['sourceHashes'],'meaning':self._parts(text),'registeredAt':stamp()}

        def migrate_reliability(self):
            """Explicit migration; assess/context never silently mutate state."""
            with self.lock():
                state=self._reliability();before=sha(state)
                for identity,rec in self._records().items():
                    paths=[Path(rec['path'])]+list((self.vault/'06_历史版本').glob(identity+'_*.md'))
                    for path in paths:
                        if not path.is_file():continue
                        text=path.read_text(encoding='utf-8');version,snapshot=self._snapshot(identity,rec,text)
                        snapshot['sourceHashes']=props(text).get('source_hashes',[]);snapshot['status']=props(text).get('status')
                        snapshot['path']=str(path)
                        state['versions'].setdefault(identity,{}).setdefault(version,snapshot)
                if before!=sha(state):put(self.runtime/'reliability.json',state)
                return {'status':'migrated' if before!=sha(state) else 'unchanged','versions':sum(map(len,state['versions'].values()))}

        def _known_ref(self,ref):
            identity=ref.get('knowledgeId');version=ref.get('knowledgeVersion');rec=self._records().get(identity)
            if not rec or not version:raise ValueError('需存在的知识ID及明确版本')
            text=Path(rec['path']).read_text(encoding='utf-8')
            if version!=self._version(rec,text) and version not in self._reliability()['versions'].get(identity,{}):
                raise ValueError('知识版本未保存，不能编造历史版本')
            return identity,version

        def _validity(self,data):
            allowed={'validFrom','validUntil','supersededBy','sourceRef'}
            if set(data)-allowed:raise ValueError('未知有效性字段')
            if not data.get('sourceRef'):raise ValueError('有效期及替代关系需真实来源')
            ref=self._event_reference(data['sourceRef'])
            if not ref.get('path'):raise ValueError('有效性来源需可回读本地文件')
            for key in ('validFrom','validUntil'):
                if data.get(key):datetime.strptime(data[key],'%Y-%m-%d')
            if data.get('validFrom') and data.get('validUntil') and data['validFrom']>data['validUntil']:raise ValueError('有效起止顺序错误')
            if data.get('supersededBy') and data['supersededBy'] not in self._records():raise ValueError('替代知识不存在')

        def record(self,data):
            validity=data.get('validity')
            if validity is not None:self._validity(validity)
            if validity is not None:
                validity=copy.deepcopy(validity)
                validity['sourceSha256']=sha(Path(validity['sourceRef']['path']).read_bytes())
            old=self._records().get(data.get('id'));old_snapshot=None
            if old and Path(old['path']).exists():old_snapshot=self._snapshot(data['id'],old,Path(old['path']).read_text(encoding='utf-8'))
            result=super().record(data);rec=self._records()[result['id']]
            version,snapshot=self._snapshot(result['id'],rec,Path(rec['path']).read_text(encoding='utf-8'))
            with self.lock():
                state=self._reliability();versions=state['versions'].setdefault(result['id'],{})
                if old_snapshot:versions.setdefault(*old_snapshot)
                versions.setdefault(version,snapshot)
                if validity is not None:
                    key=result['id']+':'+version;prior=state['policies'].get(key)
                    if prior!=validity:
                        state['policyHistory'].append({'key':key,'previous':prior,'value':validity,'recordedAt':stamp()})
                        state['policies'][key]=copy.deepcopy(validity)
                put(self.runtime/'reliability.json',state)
            return result

        def capture(self,data):
            data=copy.deepcopy(data);kind=data.get('kind')
            if kind not in KINDS:return super().capture(data)
            refs=data.get('knowledgeRefs')
            if not isinstance(refs,list) or not refs:raise ValueError('知识事件需knowledgeRefs')
            for ref in refs:self._known_ref(ref)
            if not data.get('scenario'):raise ValueError('知识事件需实际适用场景')
            if not data.get('sourceRef'):raise ValueError('知识事件需实际来源引用')
            self._event_reference(data['sourceRef'])
            if kind=='knowledge_applied':
                chat = data.get('chatOutput')
                if not data.get('applicationStep') or bool(data.get('outputs')) == bool(chat):
                    raise ValueError('实际应用需工作环节及一种真实产物：文件或已核对聊天答复')
                if chat and (not isinstance(chat,dict) or chat.get('verificationMethod')!='codex_read_thread'
                             or not all(chat.get(x) for x in ('threadId','turnId','assistantMessageId','disclosureId','contentSha256'))):
                    raise ValueError('聊天答复缺少已核对的消息定位或哈希')
            if kind=='result_observed':
                if data.get('observationType') not in OBSERVATIONS:raise ValueError('未知观察分类')
                if data.get('observationType') in ('explicit_user_evaluation','explicit_correction'):
                    self._event_reference(data['sourceRef'],'user_message')
                if data.get('correctionType','unclassified') not in CORRECTIONS:raise ValueError('未知纠正分类')
                effect=data.get('effect','unknown')
                if effect not in ('unknown','help_reported','problem_reported'):raise ValueError('未知效果；不能自动宣称有效')
                if effect!='unknown':
                    if data['observationType'] not in ('explicit_user_evaluation','explicit_correction'):raise ValueError('技术检查或修改不能证明方法效果')
                    self._event_reference(data.get('attributionRef'),'user_message')
                scope=data.get('correctionScope')
                if scope:
                    if data['observationType']!='explicit_correction' or not all(scope.get(k) for k in ('businessWorkspace','scenario')):
                        raise ValueError('暂停范围需明确纠正、工作区及场景')
                    if Path(scope['businessWorkspace']).resolve()!=Path(data['businessWorkspace']).resolve() or scope['scenario']!=data['scenario']:
                        raise ValueError('纠正范围与原任务不一致')
                if data.get('supersedesEventId'):
                    prev=self._events()['captures'].get(data['supersedesEventId'],{}).get('data',{})
                    if prev.get('kind')!='result_observed' or prev.get('taskId')!=data.get('taskId') or prev.get('knowledgeRefs')!=refs:
                        raise ValueError('只能追加纠正同任务同知识版本的观察')
            if kind=='knowledge_review':
                if not data.get('sources'):raise ValueError('复核必须绑定已回读来源')
                sources=self._refs(data['sources'])
                covered={x['sha256'] for x in sources}
                for ref in refs:
                    rec=self._records()[ref['knowledgeId']]
                    if ref['knowledgeVersion']!=self._version(rec,Path(rec['path']).read_text(encoding='utf-8')) or not set(rec['sourceHashes'])<=covered:
                        raise ValueError('复核需当前版本及全部绑定来源')
                if data.get('resolvedEventIds'):
                    self._event_reference(data['sourceRef'],'user_message')
                    events={x['eventId']:x for x in self._active_observations()}
                    for eid in data['resolvedEventIds']:
                        old=events.get(eid,{})
                        same_identity=bool(old.get('knowledgeRefs')) and {x['knowledgeId'] for x in old['knowledgeRefs']}=={x['knowledgeId'] for x in refs}
                        if old.get('kind')!='result_observed' or not same_identity or old.get('correctionScope')!=data.get('reviewScope'):
                            raise ValueError('复核仅能解除同版本同范围纠正')
            # Base validates files before any event write and retains ID-conflict checks.
            return super().capture(data)

        def _event_note(self,event,event_type):
            path=super()._event_note(event,event_type)
            fields=('knowledgeRefs','scenario','applicationStep','chatOutput','observationType','correctionType','correctionScope','effect','attributionRef','supersedesEventId','resolvedEventIds','reviewScope')
            detail={k:event[k] for k in fields if k in event}
            if detail:
                p=Path(path);atomic(p,p.read_text(encoding='utf-8')+'\n## 知识使用与观察信息\n\n```json\n'+json.dumps(detail,ensure_ascii=False,indent=2)+'\n```\n')
            return path

        def _active_observations(self):
            rows=[x['data'] for x in self._events()['captures'].values() if x['data'].get('kind') in KINDS]
            for saved in self._events()['feedback'].values():
                f=saved['data']
                if f.get('action')=='corrected':
                    rows.append({**f,'eventId':'feedback:'+f['eventId'],'kind':'result_observed','observationType':'explicit_correction',
                                 'effect':'unknown','scenario':f.get('scenario','unspecified'),
                                 'knowledgeRefs':[{'knowledgeId':f['knowledgeId'],'knowledgeVersion':f['knowledgeVersion']}]})
            replaced={x['supersedesEventId'] for x in rows if x.get('supersedesEventId')}
            return [x for x in rows if x['eventId'] not in replaced]

        def feedback(self,data):
            if data.get('action')=='corrected':
                if data.get('supersedesEventId'):raise ValueError('追加更正请用capture result_observed并绑定原事件')
                if data.get('correctionType','unclassified') not in CORRECTIONS:raise ValueError('未知纠正分类')
                scope=data.get('correctionScope')
                if scope and (not data.get('scenario') or not all(scope.get(k) for k in ('businessWorkspace','scenario'))
                              or str(Path(scope['businessWorkspace']).resolve())!=str(Path(data['businessWorkspace']).resolve()) or scope['scenario']!=data['scenario']):
                    raise ValueError('纠正范围需与明确业务工作区及场景一致')
            return super().feedback(data)

        def _applicability(self,identity,data):
            rec=self._records()[identity];version=self._version(rec,Path(rec['path']).read_text(encoding='utf-8'))
            policy=self._reliability()['policies'].get(identity+':'+version,{})
            today=datetime.now(TZ).date().isoformat();reasons=[]
            if policy:
                ref=policy['sourceRef'];p=Path(ref['path'])
                # A modified policy source cannot silently remove a known restriction.
                if not p.is_file() or (policy.get('sourceSha256') and sha(p.read_bytes())!=policy['sourceSha256']) or ref['quote'] not in p.read_text(encoding='utf-8-sig'):reasons.append('validity_source_needs_review')
                if policy.get('validFrom') and today<policy['validFrom']:reasons.append('not_yet_valid')
                if policy.get('validUntil') and today>policy['validUntil']:reasons.append('expired')
                if policy.get('supersededBy'):reasons.append('superseded')
            events=self._active_observations();resolved={eid for x in events if x['kind']=='knowledge_review' for eid in x.get('resolvedEventIds',[])}
            for x in events:
                if x['kind']!='result_observed' or x.get('observationType')!='explicit_correction' or x['eventId'] in resolved:continue
                if x.get('correctionType') not in ('source_error','scope_error','content_omission','rule_change'):continue
                if not any(r['knowledgeId']==identity and r['knowledgeVersion']==version for r in x['knowledgeRefs']):continue
                scope=x.get('correctionScope',{})
                if not scope:continue
                business=str(Path(data.get('businessWorkspace',self.root)).resolve())
                # Missing scenario cannot be used to bypass an existing scoped correction.
                if business==str(Path(scope['businessWorkspace']).resolve()) and (not data.get('scenario') or scope['scenario']==data['scenario']):
                    reasons.append('scoped_correction:'+x['eventId'])
            return {'eligible':not reasons,'reasons':reasons,'policyVersion':sha(policy),'authority':'参考，现行正式规则优先'}

        def search(self,query,include_pending=False):
            result=super().search(query,include_pending)
            business=Path.cwd() if self._workspace(Path.cwd()) else self.root
            # Legacy search must obey the same eligibility rules as context.
            for hit in result.get('knowledge',result.get('results',[])):
                if 'id' in hit and hit['id'] in self._records():
                    hit['applicability']=self._applicability(hit['id'],{'businessWorkspace':str(business)})
                    hit['usableAsReference']=hit.get('usableAsReference',False) and hit['applicability']['eligible']
            return result

        def assess(self,save=False):
            events=self._events();rows=self._active_observations();items=[]
            for identity,rec in self._records().items():
                text=Path(rec['path']).read_text(encoding='utf-8');version=self._version(rec,text)
                relevant=[x for x in rows if any(r['knowledgeId']==identity and r['knowledgeVersion']==version for r in x['knowledgeRefs'])]
                uses={ (x['taskId'],str(Path(x['businessWorkspace']).resolve()),x['scenario'],x['applicationStep']) for x in relevant if x['kind']=='knowledge_applied'}
                observations=list({sha([x['taskId'],x['businessWorkspace'],x['scenario'],x.get('observationType'),x.get('correctionType'),x['sourceRef'],x.get('correctionScope'),x.get('effect','unknown'),x.get('attributionRef')]):x for x in relevant if x['kind']=='result_observed'}.values())
                reviews=[x for x in relevant if x['kind']=='knowledge_review']
                hashes=set(rec['sourceHashes']);aliases=[s['path'] for s in self.state()['sources'].values() if s['sha256'] in hashes and not s['missing']]
                counts={k:sum(x.get('observationType')==k for x in observations) for k in sorted(OBSERVATIONS)}
                application=self._applicability(identity,{'businessWorkspace':str(self.root)})
                changed=self._source_health(rec,text)
                effect={'helpReported':sum(x.get('effect')=='help_reported' for x in observations),'problemReported':sum(x.get('effect')=='problem_reported' for x in observations)}
                app_tasks={x[0:2] for x in uses};observed_tasks={(x['taskId'],str(Path(x['businessWorkspace']).resolve())) for x in observations if x.get('observationType') in ('explicit_user_evaluation','explicit_correction')}
                scoped=[{'eventId':x['eventId'],'scope':x.get('correctionScope'),'type':x.get('correctionType','unclassified')} for x in observations if x.get('observationType')=='explicit_correction']
                items.append({'id':identity,'knowledgeVersion':version,'status':rec['status'],'authority':'参考，现行规则优先',
                    'evidenceBasis':'有范围限定的认可依据' if rec['status']=='可复用' else '待核实推论或材料摘要',
                    'sourceContentGroups':len(hashes),'sourceLocations':len(set(aliases)),'evidenceIndependence':'未知；不同内容不自动等于独立证据',
                    'sourceChanged':changed,'applicability':application,'scope':self._parts(text)['scope'],'exceptions':self._parts(text)['exceptions'],
                    'actualApplications':len(uses),'applicationTasks':len(app_tasks),'observations':counts,'userReportedEffects':effect,
                    'tasksWithoutExplicitFeedback':len(app_tasks-observed_tasks),'corrections':scoped,
                    'lastReviewedAt':max((next((v['capturedAt'] for v in events['captures'].values() if v['data']['eventId']==x['eventId']),'') for x in reviews),default=None),
                    'effectConclusion':'仅有明确主观反馈，不代表因果验证' if sum(effect.values()) else '尚不足以评价',
                    'historicalEvents':sum(any(r['knowledgeId']==identity and r['knowledgeVersion']!=version for r in x['knowledgeRefs']) for x in rows)})
            out={'schemaVersion':3,'assessedAt':stamp(),'items':items,'notices':['来源哈希未变不证明正确','检索、展示、采用、应用及效果分开','不生成综合置信分数'],
                 'eventCounts':{k:len(v) for k,v in events.items() if isinstance(v,dict)}}
            if save:
                with self.lock():
                    put(self.runtime/'assessments/latest.json',out)
                    self._render_assessment(out)
            return out

        def _render_assessment(self,report):
            review=['# 待核查与复核','','> 自动摘要不改变认可或语义版本。明确纠正、来源变化和有效期问题优先；未登记复核仅安排低优先级抽查，不要求用户确认。','',
                    '| 知识 | 当前事项 | 最近真实复核 |','| --- | --- | --- |']
            usage=['# 实际应用与纠正','','> 无反馈不是成功；采用和实际应用分开。技术检查及文稿修改不能证明方法有效。','',
                   '| 知识 | 应用次数／任务数 | 尚无明确反馈任务 | 技术检查 | 修改观察 | 用户评价 | 纠正 | 效果 |',
                   '| --- | --- | --- | --- | --- | --- | --- | --- |']
            def priority(x):
                reasons=x['applicability']['reasons']
                return (0 if any(r.startswith('scoped_correction:') for r in reasons) else 1 if x['sourceChanged'] else 2 if reasons else 3 if x['corrections'] else 4,x['id'])
            for x in sorted(report['items'],key=priority):
                rec=self._records()[x['id']];link='[['+Path(rec['path']).stem+']]'
                if x['sourceChanged'] or not x['applicability']['eligible'] or x['corrections'] or x['lastReviewedAt'] is None:
                    labels={'expired':'已超过明确有效期','not_yet_valid':'尚未生效','superseded':'已有明确替代依据','validity_source_needs_review':'有效性依据变化，需回查'}
                    issues=['来源变化，需回读'] if x['sourceChanged'] else []
                    issues.extend('明确范围纠正，暂停对应复用' if r.startswith('scoped_correction:') else labels.get(r,r) for r in x['applicability']['reasons'])
                    if x['corrections'] and not issues:issues.append('存在纠正或偏好记录，检查分类及适用范围')
                    review.append(f'| {link} | {"；".join(issues) or "低优先级抽查：尚未登记复核"} | {x["lastReviewedAt"] or "未登记"} |')
                obs=x['observations']
                usage.append(f'| {link} | {x["actualApplications"]}／{x["applicationTasks"]} | {x["tasksWithoutExplicitFeedback"]} | {obs["technical_check"]} | {obs["artifact_modified"]} | {obs["explicit_user_evaluation"]} | {obs["explicit_correction"]} | {x["effectConclusion"]} |')
                # Managed block excluded from semantic version; no business text rewritten.
                path=Path(rec['path']);text=path.read_text(encoding='utf-8')
                block='<!-- KNOWLEDGE-ASSESSMENT-START -->\n## 自动可靠性摘要\n\n'+f'实际应用：{x["actualApplications"]}；效果：{x["effectConclusion"]}。来源未变不证明正确；认可不代表所有场景适用。\n'+'<!-- KNOWLEDGE-ASSESSMENT-END -->'
                text=re.sub(r'\n?<!-- KNOWLEDGE-ASSESSMENT-START -->.*?<!-- KNOWLEDGE-ASSESSMENT-END -->','',text,flags=re.S).rstrip()+'\n\n'+block+'\n'
                if text!=path.read_text(encoding='utf-8'):atomic(path,text)
            atomic(self.vault/'00_入口/待核查与复核.md','\n'.join(review)+'\n')
            atomic(self.vault/'00_入口/实际应用与纠正.md','\n'.join(usage)+'\n')

        def _version(self,rec,text):
            text=re.sub(r'\n?<!-- KNOWLEDGE-ASSESSMENT-START -->.*?<!-- KNOWLEDGE-ASSESSMENT-END -->','',text,flags=re.S)
            return super()._version(rec,text)

        def _evaluation_case(self,case):
            """A source-derived hypothetical fixture, never a real task event."""
            bindings=case.get('sourceBindings',[])
            if not bindings:return {'status':'pending','reason':'缺少来源绑定'}
            for binding in bindings:
                p=Path(binding['path'])
                if not self._allowed(p) and str(p) not in self.config.get('referenceFiles',[]):return {'status':'pending','reason':'预期来源不在指定工作区或参考白名单'}
                if not p.is_file() or sha(p.read_bytes())!=binding['sha256'] or binding['quote'] not in p.read_text(encoding='utf-8-sig'):
                    return {'status':'pending','reason':'预期来源已变或原话不可定位；回读后更新题目，不自动通过'}
            records=self._records();ids=case.get('dependencyIds',[])
            if not ids or any(i not in records for i in ids):return {'status':'pending','reason':'依赖知识不存在'}
            if any(records.get(i,{}).get('status')!='可复用' for i in case['expected'].get('requiredIds',[])):
                return {'status':'pending','reason':'标准答案当前未获认可，不能作为有效预期'}
            with tempfile.TemporaryDirectory(prefix='hrdemo-knowledge-eval-') as tmp:
                k=type(self)(tmp);k.runtime.mkdir(parents=True);k.config={'themeGroups':{}}
                state={'schemaVersion':3,'sources':{},'queue':{},'cursor':0};copied={};rs={}
                for identity in ids:
                    rec=copy.deepcopy(records[identity]);text=Path(rec['path']).read_text(encoding='utf-8')
                    for uri in re.findall(r'\]\((file:[^)]+)\)',text):
                        from urllib.parse import unquote,urlparse
                        name=unquote(urlparse(uri).path)
                        if re.match(r'^/[A-Za-z]:',name):name=name[1:]
                        original=Path(name)
                        if not original.is_file():return {'status':'pending','reason':'知识来源缺失'}
                        original_hash=sha(original.read_bytes())
                        if original_hash not in rec['sourceHashes']:return {'status':'pending','reason':'知识与来源未对齐'}
                        dest=k.root/'templates'/f'{original_hash}.md';dest.parent.mkdir(exist_ok=True)
                        dest.write_bytes(original.read_bytes());copied[identity]=dest
                        state['sources'][str(dest)]={'path':str(dest),'sha256':original_hash,'missing':False,'kind':'规则来源'}
                        text=text.replace(uri,dest.as_uri())
                    p=k.vault/'02_工作方法'/Path(rec['path']).name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,encoding='utf-8');rec['path']=str(p);rs[identity]=rec
                put(k.state_path,state);put(k.runtime/'records.json',rs)
                policies={key:copy.deepcopy(value) for key,value in self._reliability()['policies'].items() if key.split(':',1)[0] in ids}
                for policy in policies.values():
                    origin=Path(policy['sourceRef']['path']);dest=k.root/'templates'/('policy-'+sha(str(origin))+'.md')
                    if origin.is_file():dest.write_bytes(origin.read_bytes())
                    policy['sourceRef']['path']=str(dest)
                put(k.runtime/'reliability.json',{'versions':{},'policies':policies,'policyHistory':[]})
                relations=read(self.runtime/'relations.json',{'relations':{}})['relations'];cloned={}
                for key,rel in relations.items():
                    if rel['from'] in rs and rel['to'] in rs:
                        rel=copy.deepcopy(rel)
                        for evidence in rel['evidence']:
                            h=evidence['sha256'];evidence['path']=str(k.root/'templates'/f'{h}.md')
                        cloned[key]=rel
                put(k.runtime/'relations.json',{'relations':cloned})
                target=case.get('targetId',ids[0]);mutation=case.get('mutation')
                if mutation=='source_changed':copied[target].write_text('回归夹具：来源已改变，非真实业务变化。',encoding='utf-8')
                if mutation=='historical':
                    p=Path(rs[target]['path']);p.write_text(p.read_text(encoding='utf-8').replace('status: "可复用"','status: "历史"'),encoding='utf-8');rs[target]['status']='历史';put(k.runtime/'records.json',rs)
                if mutation in ('expired','superseded'):
                    rec=rs[target];version=k._version(rec,Path(rec['path']).read_text(encoding='utf-8'));pol={}
                    pol['validUntil' if mutation=='expired' else 'supersededBy']='2000-01-01' if mutation=='expired' else next(i for i in ids if i!=target)
                    src=copied[target];pol['sourceRef']={'path':str(src),'quote':src.read_text(encoding='utf-8-sig').splitlines()[0]}
                    put(k.runtime/'reliability.json',{'versions':{},'policies':{target+':'+version:pol},'policyHistory':[]})
                request=copy.deepcopy(case['input']);request.update(taskId='evaluation:'+case['id'],businessWorkspace=str(k.root))
                out=k.context(request,read_only=True);actual={x['id'] for x in out['reusableKnowledge']};expected=case['expected']
                failures=[]
                for i in expected.get('requiredIds',[]):
                    if i not in actual:failures.append('未命中:'+i)
                for i in expected.get('forbiddenIds',[]):
                    if i in actual:failures.append('错误复用:'+i)
                if 'suggestionKind' in expected and (out['suggestion'] or {}).get('kind')!=expected['suggestionKind']:failures.append('建议条件不符')
                if expected.get('empty') and actual:failures.append('无关内容误命中')
                if expected.get('sourceWarning') and not out['sourceWarnings']:failures.append('未识别来源变化')
                if expected.get('relatedId') and not any(x['id']==expected['relatedId'] and x.get('relatedBy') for x in out['reusableKnowledge']):failures.append('未通过有效关联找到目标')
                semantic=case.get('semanticReview',{'status':'pending','reason':'尚未由当前Codex复核题意'})
                program='failed' if failures else 'passed'
                return {'status':program if failures or semantic.get('status')=='reviewed_by_current_codex' else 'pending',
                        'programStatus':program,'failures':failures,'actualReusableIds':sorted(actual),
                        'suggestionKind':(out['suggestion'] or {}).get('kind'),'fixtureOnly':True,
                        'semanticReview':semantic}

        def evaluate(self,seconds=120,full=False,suite_path=None):
            start=time.monotonic();suite=read(Path(suite_path) if suite_path else self.runtime/'evaluation-suite.json',{})
            cases=suite.get('cases',[])
            if not cases:return {'status':'pending','reason':'尚未建立来源绑定题集'}
            if len({x['id'] for x in cases})!=len(cases):raise ValueError('题目ID重复')
            for case in cases:
                if not case.get('expected') or not case.get('sourceBindings'):raise ValueError('题目缺少预期或来源')
                if any(i not in case.get('dependencyIds',[]) for i in case['expected'].get('requiredIds',[])):raise ValueError('预期知识未声明依赖')
            path=self.runtime/'evaluation/progress.json';progress=read(path,{'schemaVersion':3,'results':{},'history':[]})
            code_hash=sha([sha(Path(__file__).read_bytes()),sha(Path(sys.modules[base.__module__].__file__).read_bytes()),
                          sha(Path(core.__file__).read_bytes()),sha(Path(sys.modules[type(self).__module__].__file__).read_bytes())])
            signatures={}
            for c in cases:
                deps=[]
                for i in c.get('dependencyIds',[]):
                    rec=self._records().get(i);deps.append([i,self._version(rec,Path(rec['path']).read_text(encoding='utf-8')) if rec else None, [sha(Path(s['path']).read_bytes()) if Path(s['path']).is_file() else None for s in self.state()['sources'].values() if rec and s['sha256'] in rec['sourceHashes']]])
                deps.append([r for r in read(self.runtime/'relations.json',{'relations':{}})['relations'].values() if r['from'] in c.get('dependencyIds',[]) and r['to'] in c.get('dependencyIds',[])])
                deps.append({key:value for key,value in self._reliability()['policies'].items() if key.split(':',1)[0] in c.get('dependencyIds',[])})
                deps.append([sha(Path(b['path']).read_bytes()) if Path(b['path']).is_file() else None for b in c['sourceBindings']])
                signatures[c['id']]=sha([c,code_hash,deps])
            forced=set(c['id'] for c in cases) if full else set(progress.get('forcedPending',[])) & set(signatures)
            progress['forcedPending']=sorted(forced)
            if full:
                with self.lock():put(path,progress)
            selected=[c for c in cases if c['id'] in forced or progress['results'].get(c['id'],{}).get('signature')!=signatures[c['id']]]
            finished=[]
            for c in selected:
                if time.monotonic()-start>=max(0,seconds-0.2):break
                try:result=self._evaluation_case(c)
                except (OSError,ValueError) as exc:result={'status':'failed','programStatus':'failed','error':str(exc)}
                prior=progress['results'].get(c['id']);row={'id':c['id'],'category':c['category'],'signature':signatures[c['id']],**result,'checkedAt':stamp()}
                if prior:progress['history'].append({'id':c['id'],'previous':prior,'nextStatus':row['status']})
                progress['results'][c['id']]=row;finished.append(c['id'])
                forced.discard(c['id']);progress['forcedPending']=sorted(forced)
                with self.lock():put(path,progress)
            remaining=[c['id'] for c in cases if c['id'] in forced or progress['results'].get(c['id'],{}).get('signature')!=signatures[c['id']]]
            current=[progress['results'][c['id']] for c in cases if progress['results'].get(c['id'],{}).get('signature')==signatures[c['id']]]
            out={'status':'partial' if remaining else 'complete','runAt':stamp(),'executedIds':finished,'remainingIds':remaining,
                 'counts':{s:sum(x['status']==s for x in current) for s in ('passed','failed','pending')},'results':current,
                 'seconds':round(time.monotonic()-start,3),'meaning':'程序回归检查；不代表知识正确率或招聘准确率；AI语义复核单列'}
            with self.lock():put(self.runtime/'evaluation/latest.json',out)
            return out

        def verify(self):
            out=super().verify();state=self._reliability()
            for key in state['policies']:
                identity,version=key.split(':',1)
                if version not in state['versions'].get(identity,{}):out['failures'].append('有效性引用未保存版本:'+key)
            for row in self._events()['captures'].values():
                event=row['data']
                if event.get('kind') in KINDS:
                    try:
                        for ref in event['knowledgeRefs']:self._known_ref(ref)
                    except (ValueError,KeyError):out['failures'].append('知识事件身份或版本异常:'+event.get('eventId',''))
            out['valid']=not out['failures'];out['reliabilitySchema']=3
            return out

        def backup(self):
            result=super().backup()
            with zipfile.ZipFile(result['path'],'a',compression=zipfile.ZIP_DEFLATED) as z:
                for name in ('reliability.json','evaluation-suite.json'):
                    p=self.runtime/name
                    if p.exists():z.write(p,'runtime/'+name)
                for folder in ('assessments','evaluation'):
                    for p in (self.runtime/folder).rglob('*.json') if (self.runtime/folder).exists() else []:z.write(p,'runtime/'+p.relative_to(self.runtime).as_posix())
                z.write(Path(__file__),'scripts/knowledge_reliability.py')
            result['sha256']=sha(Path(result['path']).read_bytes());put(self.runtime/'last-backup.json',result)
            return result

    return KnowledgeV3
