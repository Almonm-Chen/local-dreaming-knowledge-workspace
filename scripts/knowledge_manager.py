"""Local HRDEMO knowledge inventory; stdlib only. No network or business-state writes."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
import zipfile
from datetime import datetime, timezone, timedelta
from contextlib import contextmanager

TZ = timezone(timedelta(hours=8))
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
DEFAULT_ROOT = Path(r'X:/demo\HRDEMO-Feishu-HR-Workspace')

def now():
    return datetime.now(TZ).isoformat(timespec='seconds')

def digest(data):
    return hashlib.sha256(data).hexdigest()

def read_json(path, default=None):
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else default

def atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + str(os.getpid()) + '.tmp')
    tmp.write_text(content, encoding='utf-8', newline='\n')
    try:
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 5:raise
                time.sleep(0.05 * (2 ** attempt))
    finally:
        tmp.unlink(missing_ok=True)

def put_json(path, obj):
    atomic(path, json.dumps(obj, ensure_ascii=False, indent=2) + '\n')

def properties(text):
    """Read our flat property subset, including Obsidian's unquoted YAML/list rewrites."""
    if not text.startswith('---\n'):
        raise ValueError('知识条目缺少属性区')
    front=text.split('---',2)[1];out={};current=None
    def scalar(value):
        try:return json.loads(value)
        except (json.JSONDecodeError,TypeError):return value.strip().strip("'\"")
    for line in front.splitlines():
        match=re.match(r'^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$',line)
        if match:
            current,value=match.groups();out[current]=scalar(value) if value else []
        elif current and re.match(r'^\s*-\s+',line):
            if not isinstance(out[current],list):raise ValueError('非法多值属性')
            out[current].append(scalar(re.sub(r'^\s*-\s+','',line)))
    return out

class Knowledge:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.vault = self.root / 'knowledge'
        self.runtime = self.root / 'runner-data' / 'knowledge-runtime'
        self.state_path = self.runtime / 'state.json'
        self.config = read_json(self.runtime / 'config.json', {})

    @contextmanager
    def lock(self):
        self.runtime.mkdir(parents=True, exist_ok=True)
        p = self.runtime / 'operation.lock'
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise RuntimeError('知识整理正在运行，或上次异常退出留下锁；核实进程后再清理 operation.lock')
        try:
            os.write(fd, json.dumps({'pid': os.getpid(), 'startedAt': now()}).encode())
            os.close(fd)
            yield
        finally:
            p.unlink(missing_ok=True)

    def sources(self):
        """Explicit allowlist. Never traverse credentials, caches, receipts or sessions."""
        result = []
        for rel in ['AGENTS.md', 'templates', 'legacy-jd', 'archive',
                    'runner-data/auxiliary', 'runner-data/hr-initial-records',
                    'runner-data/drafts', 'runner-data/finalized', 'runner-data/approved-cards',
                    'runner-data/cloud-exports', 'runner-data/regression',
                    'runner-data/knowledge-task-records', 'knowledge/01_待整理/每日笔记']:
            base = self.root / rel
            files = [base] if base.is_file() else base.rglob('*') if base.exists() else []
            for p in files:
                if not p.is_file() or p.is_symlink() or p.suffix.lower() not in ('.md', '.txt'):
                    continue
                if not p.resolve().is_relative_to(self.root):
                    continue
                parts = p.relative_to(self.root).parts
                if any(x in parts for x in ('logs', 'backups', '__pycache__')):
                    continue
                if parts[0] == 'archive' and not any(x in parts for x in ('inputs', 'outputs')):
                    continue
                result.append(p)
        for value in self.config.get('referenceFiles', []):
            p = Path(value)
            if p.is_file() and not p.is_symlink() and p.suffix.lower() == '.md':
                result.append(p)
        return sorted(set(result), key=str)

    def state(self):
        return read_json(self.state_path, {'schemaVersion': 1, 'sources': {}, 'queue': {}, 'cursor': 0})

    def checkpoint(self, state):
        put_json(self.state_path, state)

    def scan(self, seconds=480):
        started = time.monotonic()
        with self.lock():
            state = self.state()
            paths = self.sources()
            keys = {str(p) for p in paths}
            changed = []; errors = []
            for key, old in state['sources'].items():
                old['missing'] = key not in keys
            cursor = state.get('cursor', 0) % max(len(paths), 1)
            ordered = paths[cursor:] + paths[:cursor]
            processed = 0
            for p in ordered:
                if time.monotonic() - started >= seconds:
                    break
                key = str(p)
                try:
                    st = p.stat()
                    old = state['sources'].get(key)
                    # Hash each allowed file so restored mtime does not hide edits.
                    if st.st_size > 8_000_000:
                        errors.append({'path': key, 'reason': '超过8MB，留待按需分段读取'})
                        processed += 1
                        continue
                    data = p.read_bytes(); sha = digest(data)
                    after = p.stat()
                    if (st.st_mtime_ns, st.st_size) != (after.st_mtime_ns, after.st_size):
                        errors.append({'path': key, 'reason': '扫描时发生修改，下次重试'})
                        processed += 1
                        continue
                    if old and old['sha256'] == sha:
                        old['missing'] = False
                    else:
                        text = data.decode('utf-8-sig', errors='replace')
                        match = re.search(r'^#\s+(.+)$', text, re.M)
                        rel = str(p.relative_to(self.root)) if p.is_relative_to(self.root) else str(p)
                        kind = ('模板与流程' if 'templates' in p.parts else
                                '岗位材料' if 'legacy-jd' in p.parts or '_jobs' in p.parts or '_requests' in p.parts else
                                '任务沉淀记录' if 'knowledge-task-records' in p.parts else
                                '规则来源' if p.name == 'AGENTS.md' or not p.is_relative_to(self.root) else
                                '复盘研究' if 'regression' in p.parts else '业务案例')
                        item = {'path': key, 'relativePath': rel, 'title': (match.group(1).strip() if match else p.stem),
                                'sha256': sha, 'bytes': st.st_size, 'modifiedAt': datetime.fromtimestamp(st.st_mtime, TZ).isoformat(),
                                'indexedAt': now(), 'kind': kind, 'missing': False}
                        state['sources'][key] = item
                        q = state['queue'].setdefault(sha, {'id': sha, 'status': 'pending', 'paths': [], 'firstSeenAt': now()})
                        if key not in q['paths']:
                            q['paths'].append(key)
                        # Same content at a new location does not require resynthesis.
                        changed.append(key)
                    processed += 1
                    state['cursor'] = (cursor + processed) % max(len(paths), 1)
                    self.checkpoint(state)
                except (OSError, UnicodeError) as exc:
                    errors.append({'path': key, 'reason': str(exc)})
                    processed += 1
            state['cursor'] = (cursor + processed) % max(len(paths), 1)
            complete = processed >= len(paths)
            if complete:
                state['lastCompleteScanAt'] = now()
            state['lastScanAt'] = now()
            self.checkpoint(state)
            self.catalogue(state)
            summary = {'status': 'complete' if complete else 'partial', 'changedFiles': len(changed),
                       'indexedSources': len(state['sources']), 'distinctContents': len(set(x['sha256'] for x in state['sources'].values() if not x['missing'])),
                       'pendingContents': sum(x['status'] == 'pending' for x in state['queue'].values()),
                       'seconds': round(time.monotonic()-started, 3), 'errors': errors,
                       'runAt': now(), 'changedPaths': changed}
            put_json(self.runtime/'last-scan.json', summary)
            if changed or errors:
                stamp = datetime.now(TZ).strftime('%Y%m%d-%H%M%S-%f')
                put_json(self.runtime/'runs'/f'{stamp}.json', summary)
            return summary

    def catalogue(self, state):
        lines = ['# 材料来源目录', '', '> 自动生成的来源索引，不代表材料已获认可或仍然适用。调用前读取原文并核对当前规则。', '']
        groups = {}
        for x in state['sources'].values():
            if not x['missing']:
                groups.setdefault(x['sha256'], []).append(x)
        for kind in ['规则来源', '模板与流程', '岗位材料', '业务案例', '复盘研究', '任务沉淀记录']:
            subset = [xs for xs in groups.values() if xs[0]['kind'] == kind]
            if not subset:
                continue
            lines += [f'## {kind}（{len(subset)}组不同内容）', '']
            for xs in sorted(subset, key=lambda a:a[0]['modifiedAt'], reverse=True):
                a = xs[0]; title = a['title'].replace('[', '').replace(']', '')
                lines.append(f"- [{title}]({Path(a['path']).as_uri()}) · {a['modifiedAt'][:10]} · `{a['sha256'][:12]}`" + (f' · {len(xs)}个相同内容位置' if len(xs)>1 else ''))
            lines.append('')
        atomic(self.vault/'03_模板索引'/'材料来源目录.md', '\n'.join(lines)+'\n')

    def queue(self, limit=20):
        state = self.state(); out = []
        for q in state['queue'].values():
            if q['status'] != 'pending':continue
            current = [state['sources'][p] for p in q['paths'] if p in state['sources'] and not state['sources'][p]['missing'] and state['sources'][p]['sha256']==q['id']]
            if current:
                out.append({'id':q['id'], 'kind':current[0]['kind'], 'title':current[0]['title'], 'paths':[x['path'] for x in current]})
        # Templates and rules first; dates remain provenance, not authority.
        rank = {'任务沉淀记录':0, '模板与流程':1, '规则来源':2, '复盘研究':3, '岗位材料':4, '业务案例':5}
        out.sort(key=lambda x:rank.get(x['kind'],9))
        return {'totalPendingCurrent': len(out), 'items':out[:limit]}

    def record(self, data):
        required = ('title','summary','scope','exceptions','sources','status','category')
        if any(k not in data for k in required):raise ValueError('知识条目缺少必要字段')
        if data['status'] not in ('待核实','可复用','历史'):raise ValueError('非法状态')
        folders={'方法':'02_工作方法','模板':'03_模板索引','案例':'04_案例经验','问题':'05_问题解决','规则建议':'01_待整理'}
        if data['category'] not in folders:raise ValueError('非法类别')
        if data['category']=='规则建议' and data['status']=='可复用':raise ValueError('规则建议不能直接启用')
        if not data['sources']:raise ValueError('必须绑定实际来源')
        state=self.state(); source_entries=[]
        for src in data['sources']:
            p=str(Path(src['path']).resolve()); entry=state['sources'].get(p)
            if not entry or entry['missing']:raise ValueError('来源不在有效白名单索引中')
            actual=digest(Path(p).read_bytes())
            if actual != src['sha256'] or actual != entry['sha256']:raise ValueError('来源已变化，先重新扫描和回查')
            source_entries.append(entry)
        conf=data.get('confirmation')
        if data['status']=='可复用':
            if not isinstance(conf,dict) or not all(conf.get(k) for k in ('path','quote','reference')):
                raise ValueError('可复用需已有明确认可的真实引用，不以保存回执替代')
            cp=Path(conf['path']).resolve()
            if str(cp) not in state['sources'] or conf['quote'] not in cp.read_text(encoding='utf-8-sig'):
                raise ValueError('认可引用无法在已索引来源中定位')
        identity=data.get('id') or digest((data['category']+'\n'+data['title']).encode())[:16]
        if not re.fullmatch(r'[a-zA-Z0-9_-]{4,64}',identity):raise ValueError('非法知识ID')
        existing=list(self.vault.glob(f'*/{identity}_*.md'))
        title=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',data['title'])[:95]
        target=existing[0] if existing else self.vault/folders[data['category']]/f'{identity}_{title}.md'
        properties={'id':identity,'title':data['title'],'status':data['status'],'category':data['category'],
                    'topics':data.get('topics',[]),'updated':now()[:10],'authority':'参考，不覆盖现行规则',
                    'feishu_status':'未发布','source_hashes':[x['sha256'] for x in source_entries]}
        front='---\n'+'\n'.join(f'{k}: {json.dumps(v,ensure_ascii=False)}' for k,v in properties.items())+'\n---\n'
        body=f"\n# {data['title']}\n\n{data['summary']}\n\n## 适用条件\n\n{data['scope']}\n\n## 例外与限制\n\n{data['exceptions']}\n\n## 来源\n\n"
        for src in source_entries:body+=f"- [{src['title']}]({Path(src['path']).as_uri()})；SHA256：`{src['sha256']}`\n"
        if conf:body+=f"\n## 已有认可依据\n\n引用：{conf['reference']}\n\n> {conf['quote']}\n"
        if data.get('related'):body+='\n## 相关知识\n\n'+'\n'.join(f'- [[{x}]]' for x in data['related'])+'\n'
        value=front+body
        if target.exists() and target.read_text(encoding='utf-8')==value:return {'status':'unchanged','path':str(target)}
        with self.lock():
            if target.exists():
                dest=self.vault/'06_历史版本'/f'{identity}_{datetime.now(TZ).strftime("%Y%m%d-%H%M%S-%f")}.md'
                shutil.copy2(target,dest)
            atomic(target,value)
            records=read_json(self.runtime/'records.json',{})
            records[identity]={'path':str(target),'status':data['status'],'sourceHashes':properties['source_hashes'],'updatedAt':now()}
            put_json(self.runtime/'records.json',records)
        return {'status':'recorded','path':str(target),'id':identity}

    def finish(self, ids, disposition, note):
        if disposition not in ('indexed_only','synthesized'):raise ValueError('非法处理类型')
        if not note.strip():raise ValueError('必须记录处理依据')
        with self.lock():
            state=self.state()
            for key in ids:
                if key not in state['queue']:raise ValueError('未知队列ID')
            if disposition=='synthesized':
                records=read_json(self.runtime/'records.json',{})
                covered={h for x in records.values() if Path(x['path']).exists() for h in x['sourceHashes']}
                if any(x not in covered for x in ids):raise ValueError('先保存覆盖该来源的知识条目，再标记已提炼')
            for key in ids:state['queue'][key].update(status=disposition,processedAt=now(),dispositionNote=note)
            self.checkpoint(state)
        return {'processed':len(ids),'disposition':disposition}

    def search(self, query, include_pending=False):
        terms=[x for x in re.split(r'\s+',query.strip()) if x]
        results=[]
        records=read_json(self.runtime/'records.json',{})
        for identity,rec in records.items():
            p=Path(rec['path'])
            if not p.exists() or rec['status']=='历史' or (rec['status']=='待核实' and not include_pending):continue
            text=p.read_text(encoding='utf-8');score=sum(text.lower().count(t.lower()) for t in terms)
            if not score:continue
            props=properties(text)
            actual_status=props.get('status','待核实')
            if actual_status=='历史':continue
            hashes=props.get('source_hashes',[])
            state=self.state();current={x['sha256'] for x in state['sources'].values() if not x['missing']}
            stale=any(h not in current for h in hashes)
            # Rehash bound paths before reuse even if a scan has not run yet.
            bound=re.findall(r'\]\((file:[^)]+)\)',text)
            from urllib.parse import unquote,urlparse
            for uri in bound:
                path=unquote(urlparse(uri).path)
                if os.name=='nt' and re.match(r'^/[A-Za-z]:',path):path=path[1:]
                source=Path(path)
                if not source.is_file() or digest(source.read_bytes()) not in hashes:stale=True
            results.append({'id':identity,'path':str(p),'status':rec['status'],'sourceChanged':stale,
                            'usableAsReference':rec['status']=='可复用' and actual_status==rec['status'] and not stale,'score':score})
        results.sort(key=lambda x:(x['usableAsReference'],x['score']),reverse=True)
        source_hits=[]
        for x in self.state()['sources'].values():
            if not x['missing'] and any(t.lower() in (x['title']+' '+x['relativePath']).lower() for t in terms):
                source_hits.append({'path':x['path'],'kind':x['kind'],'title':x['title'],'authority':'原始来源索引，非成熟知识'})
        return {'query':query,'results':results[:12], 'sourceHits':source_hits[:12], 'note':'知识仅供参考；现行规则、确认节点和业务来源仍从原入口读取。'}

    def backup(self):
        backup_root=Path(self.config['backupRoot']).resolve()
        if backup_root.is_relative_to(self.vault):raise ValueError('备份不能存放在知识库内部')
        backup_root.mkdir(parents=True,exist_ok=True)
        stamp=datetime.now(TZ).strftime('%Y%m%d-%H%M%S-%f')
        base=backup_root/stamp
        archive=base.with_suffix('.zip')
        with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as z:
            for p in self.vault.rglob('*'):
                if p.is_file() and not p.is_symlink():z.write(p,'knowledge/'+p.relative_to(self.vault).as_posix())
            for name in ['state.json','records.json','config.json','weekly-state.json','dreaming-routing.json']:
                p=self.runtime/name
                if p.exists():z.write(p,'runtime/'+name)
            for name in ['knowledge_manager.py','knowledge_gateway.py','knowledge-dreaming.ps1']:
                script=self.root/'scripts'/name
                if script.exists():z.write(script,'scripts/'+name)
        result={'path':str(archive),'sha256':digest(archive.read_bytes()),'createdAt':now()}
        put_json(self.runtime/'last-backup.json',result)
        return result

    def verify(self):
        state=self.state();records=read_json(self.runtime/'records.json',{});failures=[]
        for identity,rec in records.items():
            p=Path(rec['path'])
            if not p.exists():failures.append(f'知识正文缺失:{identity}');continue
            text=p.read_text(encoding='utf-8')
            try:
                props=properties(text)
                if props.get('status')!=rec['status']:failures.append(f'{identity}:状态与保存记录不一致，需回查来源后重新record')
                if props.get('source_hashes')!=rec['sourceHashes']:failures.append(f'{identity}:来源哈希与保存记录不一致')
            except ValueError as exc:failures.append(f'{identity}:属性无法读取:{exc}')
            for key in ['status:','source_hashes:','## 适用条件','## 例外与限制','## 来源']:
                if key not in text:failures.append(f'{identity}:缺少{key}')
            if rec['status']=='可复用' and '## 已有认可依据' not in text:failures.append(f'{identity}:缺少认可依据')
        for name in ['app.json','core-plugins.json','templates.json','types.json','file-recovery.json']:
            try:read_json(self.vault/'.obsidian'/name)
            except Exception:failures.append('Obsidian配置非法:'+name)
        return {'valid':not failures,'failures':failures,'indexedSources':len(state['sources']),
                'knowledgeRecords':len(records),'reusable':sum(x['status']=='可复用' for x in records.values()),
                'pending':sum(x['status']=='待核实' for x in records.values())}

from knowledge_extensions import extend
Knowledge = extend(Knowledge)
from knowledge_reliability import extend_reliability
Knowledge = extend_reliability(Knowledge)
from knowledge_closure import extend_closure
Knowledge = extend_closure(Knowledge)
from knowledge_conversations import extend_conversations
Knowledge = extend_conversations(Knowledge)

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',default=str(DEFAULT_ROOT));s=p.add_subparsers(dest='command',required=True)
    a=s.add_parser('scan');a.add_argument('--seconds',type=float,default=480)
    a=s.add_parser('queue');a.add_argument('--limit',type=int,default=20)
    a=s.add_parser('record');a.add_argument('--input',required=True)
    a=s.add_parser('finish');a.add_argument('--ids',nargs='+',required=True);a.add_argument('--disposition',required=True);a.add_argument('--note',required=True)
    a=s.add_parser('search');a.add_argument('--query',required=True);a.add_argument('--include-pending',action='store_true')
    for command in ('capture','feedback','task-finalize','issue'):
        a=s.add_parser(command);a.add_argument('--input',required=True)
    a=s.add_parser('context');a.add_argument('--input');a.add_argument('--task');a.add_argument('--intent');a.add_argument('--stage',default='task_start');a.add_argument('--business-workspace');a.add_argument('--scenario');a.add_argument('--job-code');a.add_argument('--business-node');a.add_argument('--task-type');a.add_argument('--read-only',action='store_true')
    a=s.add_parser('weekly-prepare');a.add_argument('--rehearsal',action='store_true');a.add_argument('--refresh',action='store_true')
    a=s.add_parser('weekly-apply');a.add_argument('--input',required=True)
    a=s.add_parser('assess');a.add_argument('--save',action='store_true')
    a=s.add_parser('evaluate');a.add_argument('--seconds',type=float,default=120);a.add_argument('--full',action='store_true');a.add_argument('--suite')
    a=s.add_parser('run-status');a.add_argument('--input');a.add_argument('--save',action='store_true');a.add_argument('--automation-id',default='hrdemo');a.add_argument('--expected-time',default='17:30')
    a=s.add_parser('conversation-discover');a.add_argument('--days',type=int,default=30);a.add_argument('--input')
    a=s.add_parser('conversation-queue');a.add_argument('--limit',type=int,default=12);a.add_argument('--include-needs-scope',action='store_true')
    a=s.add_parser('conversation-review');a.add_argument('--input',required=True)
    s.add_parser('conversation-status')
    for command in ('chat-prepare','chat-verify','chat-gap','approval-review'):
        a=s.add_parser(command);a.add_argument('--input',required=True)
    s.add_parser('chat-status')
    s.add_parser('backup');s.add_parser('verify')
    args=p.parse_args();k=Knowledge(args.root)
    if args.command=='scan':result=k.scan(args.seconds)
    elif args.command=='queue':result=k.queue(args.limit)
    elif args.command=='record':result=k.record(read_json(Path(args.input)))
    elif args.command=='finish':result=k.finish(args.ids,args.disposition,args.note)
    elif args.command=='search':result=k.search(args.query,args.include_pending)
    elif args.command in ('capture','feedback'):result=getattr(k,args.command)(read_json(Path(args.input)))
    elif args.command=='task-finalize':result=k.task_finalize(read_json(Path(args.input)))
    elif args.command=='issue':result=k.issue(read_json(Path(args.input)))
    elif args.command=='context':
        data=read_json(Path(args.input)) if args.input else {'taskId':args.task,'intent':args.intent,'stage':args.stage,'businessWorkspace':args.business_workspace or str(Path.cwd()),'scenario':args.scenario,'jobCode':args.job_code,'businessNode':args.business_node,'taskType':args.task_type}
        from knowledge_gateway import context as default_context
        result=default_context(args.root,data,lambda: k.context(data,args.read_only))
    elif args.command=='weekly-prepare':result=k.weekly_prepare(args.rehearsal,refresh=args.refresh)
    elif args.command=='weekly-apply':result=k.weekly_apply(read_json(Path(args.input)))
    elif args.command=='assess':result=k.assess(save=args.save)
    elif args.command=='evaluate':result=k.evaluate(seconds=args.seconds,full=args.full,suite_path=args.suite)
    elif args.command=='run-status':result=k.run_status(read_json(Path(args.input)) if args.input else None,save=args.save,automation_id=args.automation_id,expected_time=args.expected_time)
    elif args.command=='conversation-discover':result=k.conversation_discover(days=args.days,metadata=read_json(Path(args.input)) if args.input else None)
    elif args.command=='conversation-queue':result=k.conversation_queue(args.limit,args.include_needs_scope)
    elif args.command=='conversation-review':result=k.conversation_review(read_json(Path(args.input)))
    elif args.command=='conversation-status':result=k.conversation_status()
    elif args.command in ('chat-prepare','chat-verify','chat-gap','approval-review'):
        result=getattr(k,args.command.replace('-','_'))(read_json(Path(args.input)))
    elif args.command=='chat-status':result=k.chat_status()
    elif args.command=='backup':result=k.backup()
    else:result=k.verify()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if args.command=='verify' and not result['valid']:raise SystemExit(1)

if __name__=='__main__':main()
