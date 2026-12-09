"""Bounded conversation discovery and source-bound candidate intake.

Discovery reads only session_meta (the first JSONL line). Conversation bodies
must be reviewed through Codex read_thread before calling review().
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import zipfile

from knowledge_extensions import sha

TZ = timezone(timedelta(hours=8))
KINDS = {'explicit_acknowledgment', 'explicit_correction', 'task_fact', 'ai_inference', 'historical_reference'}
APPROVAL_KINDS = {'explicit_acknowledgment', 'explicit_correction'}
RELATED_TITLE = re.compile(r'(?i)(HRDEMO|HR.?Runner|招聘|岗位|面评|初面|胜任力|知识库|手册|候选人|AR\s?\d{2,5}|8(?:3|4|7|8)\d{0,3})')
SENSITIVE = re.compile(r'(?:\b1[3-9]\d{9}\b|[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}|(?:access|refresh|secret|api)[_-]?token\s*[:=])', re.I)


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def _stamp():
    return datetime.now(TZ).isoformat(timespec='seconds')


def _within(path, root):
    p = Path(path).resolve()
    r = Path(root).resolve()
    return p == r or r in p.parents


def extend_conversations(base):
    core = next(sys.modules[c.__module__] for c in base.__mro__ if c.__name__ == 'Knowledge')
    read, put, atomic = core.read_json, core.put_json, core.atomic
    properties = core.properties

    class KnowledgeV5(base):
        def _reuse_path(self):
            return self.runtime / 'chat-reuse.json'

        def _reuse_state(self):
            return read(self._reuse_path(), {'schemaVersion': 1, 'items': {}, 'approvals': {}})

        def _reuse_item(self, data):
            required = ('taskId', 'businessWorkspace', 'threadId', 'knowledgeId', 'knowledgeVersion',
                        'scenario', 'applicationStep', 'purpose')
            if any(not data.get(x) for x in required):
                raise ValueError('聊天复用准备缺少任务、知识版本、场景、环节或用途')
            if not re.fullmatch(r'[0-9a-f-]{36}', str(data['threadId'])) or not self._workspace(data['businessWorkspace']):
                raise ValueError('聊天ID或业务工作区无效')
            if len(data['purpose']) > 120 or len(data['applicationStep']) > 80 or SENSITIVE.search(data['purpose']):
                raise ValueError('用途过长或含敏感内容')
            ref = {'knowledgeId': data['knowledgeId'], 'knowledgeVersion': data['knowledgeVersion']}
            self._known_ref(ref)
            rec = self._records()[data['knowledgeId']]
            note = Path(rec['path'])
            if self._version(rec, note.read_text(encoding='utf-8')) != data['knowledgeVersion']:
                raise ValueError('聊天复用须绑定当前知识版本')
            if rec['status'] == '历史' or self._source_health(rec, note.read_text(encoding='utf-8')):
                raise ValueError('历史知识或来源变化不能准备自动复用')
            if not self._applicability(data['knowledgeId'], data)['eligible']:
                raise ValueError('知识在本次范围内受到适用性限制')
            self._check_context_link({**data, 'knowledgeRefs': [ref]})
            return ref, rec, note

        def chat_prepare(self, data):
            ref, rec, note = self._reuse_item(data)
            business = str(Path(data['businessWorkspace']).resolve())
            identity = _hash([data['taskId'], business, data['threadId'], ref, data['scenario'], data['applicationStep']])[:24]
            marker = '〔KR:' + identity + '〕'
            detail = self._parts(note.read_text(encoding='utf-8'))
            title = properties(note.read_text(encoding='utf-8')).get('title', data['knowledgeId'])
            limitation = detail['exceptions'].split('。')[0].strip()[:90] or '以原条目为准'
            state_label = '待核实、仅供可选参考；' if rec['status'] == '待核实' else ''
            line = (f'本次参考：[{title}](<{note.as_posix()}>)（{state_label}用于{data["applicationStep"]}；'
                    f'限制：{limitation}；答复留痕待回读）{marker}')
            row = {'id': identity, 'marker': marker, 'taskId': data['taskId'], 'businessWorkspace': business,
                   'threadId': data['threadId'], **ref, 'scenario': data['scenario'],
                   'applicationStep': data['applicationStep'], 'purpose': data['purpose'],
                   'contextCallId': data.get('contextCallId'), 'title': title, 'knowledgePath': str(note),
                   'limitation': limitation, 'deliveryLine': line, 'status': 'pending', 'preparedAt': _stamp()}
            with self.lock():
                state = self._reuse_state(); old = state['items'].get(identity)
                if old:
                    comparable = ('taskId','businessWorkspace','threadId','knowledgeId','knowledgeVersion',
                                  'scenario','applicationStep','purpose','contextCallId')
                    if any(old.get(k) != row.get(k) for k in comparable):
                        raise ValueError('同一聊天应用标识已有不同声明')
                    row = old
                else:
                    state['items'][identity] = row; put(self._reuse_path(), state)
            self._render_reuse_navigation()
            return {'status': row['status'], 'disclosureId': identity, 'deliveryLine': row['deliveryLine'],
                    'meaning': '仅准备引用；答复发出并回读前不计实际应用'}

        def _check_final_answer(self, thread, turn_id, message_id, marker, quote, supplied_text):
            if not quote or marker not in quote or len(quote) > 500:
                raise ValueError('答复短摘录必须包含准确引用标识')
            path = thread.get('sessionPath') if thread else None
            if path:
                p = Path(path)
                if not p.is_file() or p.is_symlink() or not any(
                        _within(p, root/folder) for root in self._session_roots()
                        for folder in ('sessions', 'archived_sessions')):
                    raise ValueError('本机会话不可访问，保留待补缺口')
                with p.open('r', encoding='utf-8-sig') as stream:
                    for line in stream:
                        if message_id not in line:
                            continue
                        event = json.loads(line); payload = event.get('payload', {}); item = payload.get('item', {})
                        if (event.get('type') == 'event_msg' and payload.get('type') == 'item_completed'
                                and payload.get('turn_id') == turn_id and item.get('id') == message_id
                                and item.get('type') == 'AgentMessage' and item.get('phase') == 'final_answer'):
                            content = ''.join(x.get('text', '') for x in item.get('content', [])
                                              if str(x.get('type')).lower() == 'text')
                            plain = re.sub(r'[*_`]', '', content)
                            if quote not in plain or marker not in plain:
                                raise ValueError('答复摘录与本机最终消息不符')
                            return sha(content), 'local_message_match'
                raise ValueError('未找到对应最终答复，保留待补缺口')
            if not supplied_text or quote not in re.sub(r'[*_`]', '', supplied_text) or marker not in supplied_text:
                raise ValueError('Codex回读的最终消息缺少引用标识')
            return sha(supplied_text), 'codex_read_thread_app_only'

        def chat_verify(self, data):
            if data.get('verificationMethod') != 'codex_read_thread' or not all(
                    data.get(x) for x in ('disclosureId','threadId','turnId','assistantMessageId','assistantQuote')):
                raise ValueError('聊天应用须以Codex原对话核对最终答复及消息定位')
            state = self._reuse_state(); row = state['items'].get(data['disclosureId'])
            if not row or row['threadId'] != data['threadId']:
                raise ValueError('待核对聊天引用不存在或对话不匹配')
            thread = self._conversation_state()['threads'].get(row['threadId'], {})
            if thread and thread.get('scope') != 'eligible':
                raise ValueError('对话已不在HRDEMO相关范围')
            digest, check = self._check_final_answer(thread, data['turnId'], data['assistantMessageId'],
                                                       row['marker'], data['assistantQuote'], data.get('assistantText'))
            verification = {'turnId': data['turnId'], 'assistantMessageId': data['assistantMessageId'],
                            'contentSha256': digest, 'messageCheck': check}
            if (row['status'] == 'verified' and row.get('verification') == verification
                    and row['id'] in self._events()['captures']):
                return {'status': 'unchanged', 'disclosureId': row['id'], 'eventId': row['id']}
            if row.get('verification') and row['verification'] != verification:
                raise ValueError('同一引用已有不同最终答复，不能覆盖')
            with self.lock():
                state = self._reuse_state(); row = state['items'][row['id']]
                row['verification'] = verification; row['status'] = 'verified_pending_event'
                put(self._reuse_path(), state)
            event = {'eventId': row['id'], 'taskId': row['taskId'], 'businessWorkspace': row['businessWorkspace'],
                     'stage': 'task_end', 'kind': 'knowledge_applied', 'summary': row['purpose'],
                     'purpose': row['purpose'], 'knowledgeRefs': [{'knowledgeId': row['knowledgeId'],
                                                                  'knowledgeVersion': row['knowledgeVersion']}],
                     'scenario': row['scenario'], 'applicationStep': row['applicationStep'],
                     'contextCallId': row.get('contextCallId'),
                     'sourceRef': {'kind': 'assistant_message',
                                   'reference': f'codex:thread:{row["threadId"]}:message:{data["assistantMessageId"]}',
                                   'quote': row['marker']},
                     'chatOutput': {'threadId': row['threadId'], **verification,
                                    'disclosureId': row['id'], 'verificationMethod': 'codex_read_thread'}}
            self.capture(event)
            with self.lock():
                state = self._reuse_state(); state['items'][row['id']].update(status='verified', verifiedAt=_stamp())
                put(self._reuse_path(), state)
            self._render_reuse_navigation()
            return {'status': 'verified', 'disclosureId': row['id'], 'eventId': row['id'],
                    'meaning': '仅核实答复引用及应用声明；不证明帮助或用户认可'}

        def chat_gap(self, data):
            identity = data.get('disclosureId'); reason = str(data.get('reason') or '').strip()
            if not identity or not reason or len(reason) > 300:
                raise ValueError('缺口需引用ID和简短原因')
            with self.lock():
                state = self._reuse_state(); row = state['items'].get(identity)
                if not row or row['status'] == 'verified':
                    raise ValueError('无待补聊天应用')
                row.update(status='gap', gap=reason, updatedAt=_stamp()); put(self._reuse_path(), state)
            self._render_reuse_navigation()
            return {'status': 'gap', 'disclosureId': identity, 'countedAsApplied': False}

        def capture(self, data):
            chat = data.get('chatOutput')
            if chat:
                row = self._reuse_state()['items'].get(chat.get('disclosureId'))
                if (not row or row['status'] not in ('verified_pending_event', 'verified')
                        or row['id'] != data.get('eventId') or row['taskId'] != data.get('taskId')
                        or row['knowledgeId'] != data.get('knowledgeRefs', [{}])[0].get('knowledgeId')
                        or row['knowledgeVersion'] != data.get('knowledgeRefs', [{}])[0].get('knowledgeVersion')
                        or row.get('verification', {}).get('contentSha256') != chat.get('contentSha256')):
                    raise ValueError('聊天实际应用缺少已回读的引用记录')
            return super().capture(data)

        def chat_status(self):
            state = self._reuse_state(); items = list(state['items'].values())
            return {'pending': sum(x['status'] in ('pending','verified_pending_event') for x in items),
                    'gaps': sum(x['status'] == 'gap' for x in items),
                    'verified': sum(x['status'] == 'verified' for x in items),
                    'methodEndorsements': sum(x['kind'] == 'method_endorsement' for x in state['approvals'].values()),
                    'taskAcceptances': sum(x['kind'] == 'task_acceptance' for x in state['approvals'].values()),
                    'queue': [{k:x.get(k) for k in ('id','threadId','taskId','status','gap','preparedAt')}
                              for x in items if x['status'] != 'verified'][:20]}

        def approval_review(self, data):
            required = ('taskId','businessWorkspace','threadId','turnId','userMessageId','userQuote',
                        'knowledgeId','knowledgeVersion','kind','verificationMethod')
            if any(not data.get(x) for x in required) or data['verificationMethod'] != 'codex_read_thread':
                raise ValueError('反馈复核需任务、知识版本和Codex用户原消息定位')
            if data['kind'] not in ('task_acceptance','method_endorsement'):
                raise ValueError('反馈须区分本次产物接受与可复用做法认可')
            if not self._workspace(data['businessWorkspace']) or len(data['userQuote']) > 500 or SENSITIVE.search(data['userQuote']):
                raise ValueError('反馈工作区或最小摘录无效')
            self._known_ref({'knowledgeId': data['knowledgeId'], 'knowledgeVersion': data['knowledgeVersion']})
            thread = self._conversation_state()['threads'].get(data['threadId'])
            if not thread or thread.get('scope') != 'eligible' or str(Path(thread['businessWorkspace']).resolve()) != str(Path(data['businessWorkspace']).resolve()):
                raise ValueError('反馈对话未进入当前业务范围')
            check = self._check_conversation_message(thread, data['turnId'], data['userMessageId'],
                                                      data['userQuote'], None, '')
            if data['kind'] == 'method_endorsement':
                basis = str(data.get('basisQuote') or '').strip()
                principle = str(data.get('principle') or '').strip()
                scope = str(data.get('scope') or '').strip()
                if (len(basis) < 6 or basis not in data['userQuote'] or not principle or not scope
                        or len(principle) > 300 or len(scope) > 300
                        or not re.search(r'以后|后续|今后|同类|这类|默认|统一|每次|常规|沉淀|记住', basis)):
                    raise ValueError('方法认可须有用户原话中的可复用意图及明确原则和范围')
            else:
                basis = principle = scope = None
            identity = _hash([data['threadId'], data['userMessageId'], data['knowledgeId'],
                              data['knowledgeVersion'], data['kind']])[:24]
            note = self.root/'runner-data'/'knowledge-task-records'/'conversations'/f'approval-{identity}.md'
            row = {'id': identity, 'kind': data['kind'], 'taskId': data['taskId'],
                   'businessWorkspace': str(Path(data['businessWorkspace']).resolve()),
                   'threadId': data['threadId'], 'turnId': data['turnId'], 'userMessageId': data['userMessageId'],
                   'knowledgeId': data['knowledgeId'], 'knowledgeVersion': data['knowledgeVersion'],
                   'userQuote': data['userQuote'], 'basisQuote': basis, 'principle': principle, 'scope': scope,
                   'messageCheck': check, 'notePath': str(note), 'reviewedAt': _stamp()}
            with self.lock():
                state = self._reuse_state(); old = state['approvals'].get(identity)
                if old:
                    if any(old.get(k) != row.get(k) for k in row if k != 'reviewedAt'):
                        raise ValueError('同一用户反馈已有不同解释，须人工核查')
                    return {'status':'unchanged','reviewId':identity,'knowledgeStatusUnchanged':True}
                lines = [f'# 用户反馈范围复核 {identity}', '',
                         '本记录不自动改变知识状态或正式业务规则。', '',
                         f'- 对话：`{data["threadId"]}`；轮次：`{data["turnId"]}`；用户消息：`{data["userMessageId"]}`',
                         f'- 分类：{data["kind"]}；知识：`{data["knowledgeId"]}`；版本：`{data["knowledgeVersion"]}`',
                         f'- 原消息核对：{check}', '', '## 用户原话', '', f'> {data["userQuote"]}', '']
                if basis:
                    lines += ['## 可复用范围候选', '', f'- 明确依据：{basis}', f'- 原则：{principle}',
                              f'- 适用范围：{scope}', '', '需再回查原知识、例外和现行规则后才可按record更新状态。', '']
                atomic(note, '\n'.join(lines))
                state['approvals'][identity] = row; put(self._reuse_path(), state)
            self._render_reuse_navigation()
            return {'status':'reviewed','reviewId':identity,'kind':data['kind'],
                    'sourcePath':str(note),'knowledgeStatusUnchanged':True}

        def record(self, data):
            if data.get('status') == '可复用' and isinstance(data.get('confirmation'), dict):
                path = str(Path(data['confirmation'].get('path', '')).resolve())
                quote = str(data['confirmation'].get('quote') or '').strip()
                if quote.lower().strip('。.!！ ') in ('好','好的','可以','这份可以','ok','确认'):
                    raise ValueError('含糊或仅本次产物接受不能作为通用方法认可')
                approval = next((x for x in self._reuse_state()['approvals'].values()
                                 if x['notePath'] == path), None)
                conversation_notes = (self.root/'runner-data'/'knowledge-task-records'/'conversations').resolve()
                if Path(path).is_relative_to(conversation_notes) and not approval:
                    raise ValueError('对话来源升级可复用前须先复核明确原话及范围')
                if approval and (approval['kind'] != 'method_endorsement'
                                 or data['summary'].strip() != approval['principle']
                                 or data['scope'].strip() != approval['scope']
                                 or quote != approval['userQuote']):
                    raise ValueError('本次产物接受不能推广为方法认可；原则与范围须等于已复核内容')
            return super().record(data)
        def _conversation_path(self):
            return self.runtime / 'conversations.json'

        def _conversation_state(self):
            return read(self._conversation_path(), {'schemaVersion': 1, 'threads': {}, 'candidates': {}, 'discovery': {}})

        def _session_roots(self):
            configured = self.config.get('conversationSessionRoots')
            if configured:
                return [Path(x).resolve() for x in configured]
            return [Path(os.environ.get('CODEX_HOME') or (Path.home() / '.codex')).resolve()]

        def _conversation_scope(self, row):
            if row.get('kind') and row['kind'] != 'codex':
                return 'out_of_scope'
            cwd = row.get('cwd')
            business = [self.root.resolve()] + [Path(x['root']).resolve() for x in self.config.get('sourceWorkspaces', [])]
            project_root = self.config.get('conversationProjectRoots', {}).get(row.get('projectId'))
            current = Path(cwd).resolve() if cwd else None
            if current not in business and project_root:
                mapped = Path(project_root).resolve()
                if mapped in business and RELATED_TITLE.search(str(row.get('title') or '')):
                    current = mapped
            if current is None:
                return 'needs_scope'
            # Exact business roots only: a parent root must not absorb its children
            # or unrelated projects that happen to share the same drive directory.
            if current not in business:
                return 'out_of_scope'
            if row.get('automation') or str(row.get('title') or '').startswith('HRDEMO知识沉淀：'):
                return 'out_of_scope'
            parent = Path(r'X:/demo').resolve()
            project = row.get('projectId')
            projects = set(self.config.get('conversationProjectIds', []))
            if current == parent:
                title_related = bool(RELATED_TITLE.search(str(row.get('title') or '')))
                if title_related and (not project or project in projects):
                    return 'eligible'
                return 'needs_scope'
            if project and projects and project not in projects:
                return 'needs_scope'
            return 'eligible'

        def _conversation_business_workspace(self, row):
            cwd = row.get('cwd')
            roots = [self.root.resolve()] + [Path(x['root']).resolve() for x in self.config.get('sourceWorkspaces', [])]
            if cwd and Path(cwd).resolve() in roots:
                return str(Path(cwd).resolve())
            mapped = self.config.get('conversationProjectRoots', {}).get(row.get('projectId'))
            return str(Path(mapped).resolve()) if mapped and Path(mapped).resolve() in roots else None

        def conversation_discover(self, days=30, metadata=None):
            if days < 1 or days > 3650:
                raise ValueError('回查天数无效')
            cutoff = datetime.now(TZ) - timedelta(days=days)
            discovered = {}
            errors = []
            for home in self._session_roots():
                for folder in ('sessions', 'archived_sessions'):
                    root = home / folder
                    if not root.is_dir():
                        continue
                    for p in root.rglob('rollout-*.jsonl'):
                        try:
                            if p.is_symlink() or not _within(p, root):
                                continue
                            stat = p.stat()
                            if datetime.fromtimestamp(stat.st_mtime, TZ) < cutoff:
                                continue
                            with p.open('r', encoding='utf-8-sig') as stream:
                                first = json.loads(stream.readline())
                            if first.get('type') != 'session_meta':
                                continue
                            info = first.get('payload', {})
                            tid = info.get('id') or info.get('session_id')
                            if not tid or not re.fullmatch(r'[0-9a-f-]{36}', str(tid)):
                                continue
                            discovered[tid] = {'threadId': tid, 'cwd': info.get('cwd'),
                                               'updatedAt': datetime.fromtimestamp(stat.st_mtime, TZ).isoformat(timespec='seconds'),
                                               'archived': folder == 'archived_sessions',
                                               'sessionPath': str(p.resolve()),
                                               'indexSource': 'local_session_meta'}
                        except (OSError, ValueError, json.JSONDecodeError) as exc:
                            errors.append({'file': p.name, 'reason': type(exc).__name__})
            for item in metadata or []:
                tid = item.get('threadId') or item.get('id')
                if not tid or not re.fullmatch(r'[0-9a-f-]{36}', str(tid)):
                    continue
                previous = discovered.get(tid, {'threadId': tid})
                for key in ('cwd', 'projectId', 'title', 'updatedAt', 'archived', 'kind'):
                    if item.get(key) is not None:
                        value = item[key]
                        if key == 'updatedAt':
                            try:
                                when = datetime.fromtimestamp(value, TZ) if isinstance(value, (int, float)) else datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(TZ)
                                value = when.isoformat(timespec='seconds')
                                if previous.get(key) and previous[key] > value:
                                    continue
                            except (TypeError, ValueError):
                                continue
                        previous[key] = value
                previous['indexSource'] = 'codex_thread_list' if tid not in discovered else 'local_session_meta+codex_thread_list'
                discovered[tid] = previous
            with self.lock():
                state = self._conversation_state()
                changed = 0
                excluded = 0
                for tid, row in discovered.items():
                    old = state['threads'].get(tid, {})
                    merged = {**old, **row}
                    if old.get('updatedAt') and old['updatedAt'] > (row.get('updatedAt') or ''):
                        merged['updatedAt'] = old['updatedAt']
                    if old.get('indexSource') == 'local_session_meta+codex_thread_list' and row.get('indexSource') == 'local_session_meta':
                        merged['indexSource'] = old['indexSource']
                    scope = self._conversation_scope(merged)
                    if scope == 'out_of_scope':
                        excluded += 1
                        state['threads'].pop(tid, None)
                        continue
                    effective_workspace = self._conversation_business_workspace(merged)
                    if (old.get('scope') == scope and old.get('businessWorkspace') == effective_workspace
                            and all(old.get(key) == value for key, value in merged.items())):
                        continue
                    record = {**merged, 'scope': scope, 'businessWorkspace': effective_workspace,
                              'lastDiscoveredAt': _stamp()}
                    if scope == 'needs_scope':
                        record.pop('title', None)
                    if old.get('status') in ('reviewed', 'inaccessible') and old.get('updatedAt') != record.get('updatedAt'):
                        record['status'] = 'pending'
                    else:
                        record.setdefault('status', 'pending')
                    state['threads'][tid] = record
                    changed += 1
                for tid, old in list(state['threads'].items()):
                    if old.get('scope') == 'out_of_scope':
                        state['threads'].pop(tid, None)
                state['discovery'] = {'at': _stamp(), 'days': days, 'indexedLocalThreads': len(discovered),
                                      'excludedThreads': excluded, 'errors': errors[:20],
                                      'coverage': 'local_metadata_plus_supplied_app_list_only'}
                put(self._conversation_path(), state)
            self._render_conversation_navigation()
            return {'discovered': len(discovered), 'changed': changed, 'excluded': excluded,
                    'eligible': sum(x['scope'] == 'eligible' for x in state['threads'].values()),
                    'needsScope': sum(x['scope'] == 'needs_scope' for x in state['threads'].values()),
                    'errors': errors[:20], 'coverage': state['discovery']['coverage']}

        def conversation_queue(self, limit=12, include_needs_scope=False):
            state = self._conversation_state()
            rows = [x for x in state['threads'].values() if (x.get('scope') == 'eligible' and x.get('status') in ('pending', 'partial', 'inaccessible'))
                    or (include_needs_scope and x.get('scope') == 'needs_scope')]
            rows.sort(key=lambda x: (x.get('status') != 'inaccessible', x.get('updatedAt') or ''), reverse=True)
            return {'totalPending': len(rows), 'items': [{k: x.get(k) for k in ('threadId', 'title', 'cwd', 'projectId', 'scope', 'updatedAt', 'status', 'archived', 'lastProcessedTurnId', 'gap')} for x in rows[:limit]],
                    'needsScope': sum(x.get('scope') == 'needs_scope' for x in state['threads'].values()),
                    'coverage': state.get('discovery', {}).get('coverage', 'not_discovered')}

        def conversation_review(self, data):
            tid = data.get('threadId')
            if not tid or not re.fullmatch(r'[0-9a-f-]{36}', str(tid)):
                raise ValueError('对话ID无效')
            if data.get('verificationMethod') != 'codex_read_thread':
                raise ValueError('必须使用Codex原对话接口核对')
            if data.get('status') not in ('partial', 'reviewed', 'inaccessible'):
                raise ValueError('复核状态无效')
            reviewed = data.get('reviewedTurnIds', [])
            if data['status'] != 'inaccessible' and (not isinstance(reviewed, list) or not reviewed):
                raise ValueError('须列明实际核对的turn ID')
            if data['status'] == 'reviewed' and not (data.get('readThreadHasMore') is False or data.get('reachedLookbackBoundary') is True):
                raise ValueError('未读完对话或到达30天边界，不能标记已复核')
            if data['status'] == 'inaccessible' and not data.get('gap'):
                raise ValueError('不可访问须保留缺口说明')
            candidates = data.get('candidates', [])
            if data['status'] == 'inaccessible' and candidates:
                raise ValueError('不可访问的对话不能提炼候选')
            with self.lock():
                state = self._conversation_state()
                thread = state['threads'].get(tid)
                if not thread or thread.get('scope') != 'eligible':
                    raise ValueError('对话未进入HRDEMO相关队列')
                additions = []
                for item in candidates:
                    kind = item.get('kind')
                    if kind not in KINDS:
                        raise ValueError('候选分类无效')
                    turn = item.get('turnId')
                    user = item.get('userMessageId')
                    quote = (item.get('userQuote') or '').strip()
                    answer = (item.get('finalAnswerQuote') or '').strip()
                    if not turn or turn not in reviewed or not user or not quote or len(quote) > 500 or len(answer) > 500:
                        raise ValueError('需绑定已核对turn及简短用户原话')
                    if kind in APPROVAL_KINDS and not item.get('explicitBasis'):
                        raise ValueError('认可或纠正须注明用户原话中的明确依据')
                    if kind == 'ai_inference' and item.get('status') not in (None, '待核实'):
                        raise ValueError('AI推论只能待核实')
                    if SENSITIVE.search(quote + '\n' + answer):
                        raise ValueError('摘录含联系方式或疑似凭据，请先最小化')
                    local_check = self._check_conversation_message(thread, turn, user, quote,
                                                                   item.get('finalAnswerMessageId'), answer)
                    source_paths = item.get('sourcePaths', [])
                    if not isinstance(source_paths, list) or len(source_paths) > 6:
                        raise ValueError('关联业务来源数量无效')
                    source_refs = []
                    for source_path in source_paths:
                        if not isinstance(source_path, str) or not self._readable_source(source_path):
                            raise ValueError('关联业务来源不在已接入只读范围')
                        source = Path(source_path).resolve()
                        source_refs.append({'path':str(source), 'sha256':hashlib.sha256(source.read_bytes()).hexdigest()})
                    cid = _hash([tid, user, kind, item.get('topic') or ''])[:24]
                    group_id = _hash([kind, re.sub(r'\s+', ' ', quote).strip()])[:24]
                    same_group = next((x['id'] for x in state['candidates'].values()
                                       if x['id'] != cid and x.get('evidenceGroupId', _hash([x['kind'], re.sub(r'\s+', ' ', x['userQuote']).strip()])[:24]) == group_id), None)
                    normalized = {'id': cid, 'threadId': tid, 'turnId': turn, 'userMessageId': user,
                                  'finalAnswerMessageId': item.get('finalAnswerMessageId'), 'kind': kind,
                                  'topic': str(item.get('topic') or '')[:120], 'userQuote': quote,
                                  'finalAnswerQuote': answer, 'explicitBasis': item.get('explicitBasis'),
                                  'businessWorkspace': thread['businessWorkspace'], 'jobCode': item.get('jobCode'),
                                  'sourcePaths': source_refs, 'verifiedBy': 'codex_read_thread',
                                  'localMessageCheck': local_check,
                                  'evidenceGroupId': group_id, 'duplicateOf': same_group,
                                  'status': '待核实' if kind == 'ai_inference' else '待处理'}
                    old = state['candidates'].get(cid)
                    new_fields = {'localMessageCheck', 'evidenceGroupId', 'duplicateOf'}
                    if old and {k:v for k,v in normalized.items() if k not in new_fields} == {k:v for k,v in old.items() if k not in new_fields}:
                        state['candidates'][cid] = normalized
                        old = normalized
                    if old and old != normalized:
                        raise ValueError('同一消息候选已存在不同内容，须人工核查')
                    if not old:
                        additions.append(normalized)
                for item in additions:
                    cid = item['id']
                    state['candidates'][cid] = item
                    lines = [f'# 对话来源候选 {cid}', '', '> 来源定位与必要摘录；未经原始业务来源回查，不代表现行规则或已提炼知识。', '',
                             f'- 对话：`{tid}`', f'- 轮次：`{item["turnId"]}`', f'- 用户消息：`{item["userMessageId"]}`',
                             f'- 最终答复消息：`{item["finalAnswerMessageId"] or "未记录"}`',
                             f'- 分类：{item["kind"]}', f'- 状态：{item["status"]}',
                             f'- 工作区：`{item["businessWorkspace"]}`', f'- 岗位：{item["jobCode"] or "未指定"}', '',
                             f'- 同文摘录组：`{item["evidenceGroupId"]}`；重复来源：`{item["duplicateOf"] or "无"}`（重复不增加独立证据）', '',
                             '## 用户原话摘录', '', f'> {item["userQuote"]}', '', '## 答复摘录', '',
                             f'> {item["finalAnswerQuote"] or "未记录"}', '', '## 关联原始材料', '']
                    lines.extend(f'- `{source["path"]}` · SHA256 `{source["sha256"]}`' for source in item['sourcePaths'])
                    lines += ['', '## 后续核查', '',
                             '核对原始业务来源、适用岗位和版本；若需知识提炼，按现有record与finish流程处理。', '']
                    atomic(self.root/'runner-data'/'knowledge-task-records'/'conversations'/f'{cid}.md', '\n'.join(lines))
                prior = set(thread.get('reviewedTurnIds', []))
                prior.update(reviewed)
                thread.update(status=data['status'], reviewedTurnIds=sorted(prior),
                              lastProcessedTurnId=data.get('lastProcessedTurnId') or (reviewed[-1] if reviewed else thread.get('lastProcessedTurnId')),
                              gap=data.get('gap'), reviewedAt=_stamp(),
                              reviewBoundary=('full_thread' if data.get('readThreadHasMore') is False else
                                              'lookback_cutoff' if data.get('reachedLookbackBoundary') is True else 'partial'))
                put(self._conversation_path(), state)
            self._render_conversation_navigation()
            return {'status': thread['status'], 'newCandidates': len(additions), 'totalCandidates': len(state['candidates']),
                    'reviewedTurns': len(reviewed), 'gap': thread.get('gap')}

        def _check_conversation_message(self, thread, turn, user_id, user_quote, answer_id, answer_quote):
            path = thread.get('sessionPath')
            if not path:
                return 'app_review_only'
            p = Path(path)
            # Codex may compress a reviewed rollout in place. Resolve only its
            # exact sibling; never search or export other conversation bodies.
            compressed = False
            if not p.exists() and not p.is_symlink() and p.suffix == '.jsonl':
                p = Path(str(p) + '.zst')
                compressed = True
            if not p.is_file() or p.is_symlink() or not any(_within(p, root/folder) for root in self._session_roots() for folder in ('sessions', 'archived_sessions')):
                raise ValueError('本机会话来源失效，保留缺口并重新发现')
            user_found = False
            answer_found = not answer_quote
            if compressed:
                try:
                    from compression import zstd
                except ImportError as exc:
                    raise ValueError('本机Python不支持Zstandard会话校验，保留缺口') from exc
                stream_context = zstd.open(p, 'rt', encoding='utf-8-sig')
            else:
                stream_context = p.open('r', encoding='utf-8-sig')
            with stream_context as stream:
                if compressed:
                    header = json.loads(stream.readline())
                    meta = header.get('payload', {})
                    if (header.get('type') != 'session_meta'
                            or (meta.get('id') or meta.get('session_id')) != thread['threadId']):
                        raise ValueError('压缩会话身份不一致，保留缺口')
                for line in stream:
                    if user_id not in line and (not answer_id or answer_id not in line):
                        continue
                    event = json.loads(line)
                    payload = event.get('payload', {})
                    item = payload.get('item', {})
                    if event.get('type') != 'event_msg' or payload.get('type') != 'item_completed' or payload.get('turn_id') != turn:
                        continue
                    content = ''.join(x.get('text', '') for x in item.get('content', []) if str(x.get('type')).lower() == 'text')
                    if item.get('id') == user_id and item.get('type') == 'UserMessage' and user_quote in content:
                        user_found = True
                    plain = re.sub(r'[*_`]', '', content)
                    if (answer_id and item.get('id') == answer_id and item.get('type') == 'AgentMessage'
                            and item.get('phase') == 'final_answer' and answer_quote in plain):
                        answer_found = True
                    if user_found and answer_found:
                        break
            if not user_found or not answer_found:
                raise ValueError('候选摘录与本机原消息或最终答复不一致')
            return 'local_message_match'

        def conversation_status(self):
            state = self._conversation_state()
            threads = list(state['threads'].values())
            note_prefix = self.root/'runner-data'/'knowledge-task-records'/'conversations'
            material_progress = {'pending': 0, 'indexed_only': 0, 'synthesized': 0, 'not_scanned': 0}
            queue = self.state()['queue']
            for candidate in state['candidates'].values():
                note = note_prefix/f'{candidate["id"]}.md'
                if not note.is_file():
                    material_progress['not_scanned'] += 1
                    continue
                row = queue.get(hashlib.sha256(note.read_bytes()).hexdigest())
                key = row.get('status') if row else 'not_scanned'
                material_progress[key if key in material_progress else 'not_scanned'] += 1
            note_hashes = {source['sha256'] for source in self.state()['sources'].values()
                           if _within(source['path'], note_prefix) and not source.get('missing')}
            from_conversations = sum(bool(set(record.get('sourceHashes', [])) & note_hashes)
                                     for record in self._records().values())
            return {'discoveredThreads': len(threads), 'eligibleThreads': sum(x.get('scope') == 'eligible' for x in threads),
                    'reviewedThreads': sum(x.get('scope') == 'eligible' and x.get('status') == 'reviewed' for x in threads),
                    'pendingThreads': sum(x.get('scope') == 'eligible' and x.get('status') in ('pending', 'partial') for x in threads),
                    'inaccessibleThreads': sum(x.get('scope') == 'eligible' and x.get('status') == 'inaccessible' for x in threads),
                    'needsScope': sum(x.get('scope') == 'needs_scope' for x in threads),
                    'verifiedTurns': sum(len(x.get('reviewedTurnIds', [])) for x in threads),
                    'sourceCandidates': len(state['candidates']),
                    'distinctExcerptGroups': len({x.get('evidenceGroupId', _hash([x['kind'], re.sub(r'\s+', ' ', x['userQuote']).strip()])[:24]) for x in state['candidates'].values()}),
                    'candidateMaterialProgress': material_progress,
                    'knowledgeRecordsFromConversations': from_conversations,
                    'coverage': state.get('discovery', {}).get('coverage', 'not_discovered'),
                    'discoveryErrors': state.get('discovery', {}).get('errors', [])}

        def _render_conversation_navigation(self):
            status = self.conversation_status()
            overview = self.vault/'00_入口'/'对话待核查.md'
            sources = self.vault/'00_入口'/'已核实对话来源.md'
            def replace_block(path, start, end, lines):
                if not path.is_file():
                    return
                original = path.read_text(encoding='utf-8')
                if start not in original or end not in original:
                    return
                before, remainder = original.split(start, 1)
                _, after = remainder.split(end, 1)
                updated = before + start + '\n' + '\n'.join(lines) + '\n' + end + after
                if updated != original:
                    atomic(path, updated)
            replace_block(overview, '<!-- CONVERSATION-STATUS-START -->', '<!-- CONVERSATION-STATUS-END -->', [
                f'最近一次发现：{self._conversation_state().get("discovery", {}).get("at", "未运行")}',
                f'相关对话 {status["eligibleThreads"]}；已复核整段 {status["reviewedThreads"]}；待处理／部分处理 {status["pendingThreads"]}；不可访问 {status["inaccessibleThreads"]}；范围待判定 {status["needsScope"]}。',
                f'已核对轮次 {status["verifiedTurns"]}；来源候选 {status["sourceCandidates"]}；不同摘录组 {status["distinctExcerptGroups"]}；按候选来源新建知识 {status["knowledgeRecordsFromConversations"]}。',
                '', '数量仅表示可见范围和处理进度；不表示全部聊天已覆盖或知识已验证。'])
            state = self._conversation_state()
            rows = []
            material_queue = self.state()['queue']
            for candidate in list(state['candidates'].values())[-50:]:
                note = self.root/'runner-data'/'knowledge-task-records'/'conversations'/f'{candidate["id"]}.md'
                label = candidate.get('topic') or candidate['id']
                label = re.sub(r'[\[\]|\r\n]', ' ', label)[:80]
                processing = material_queue.get(hashlib.sha256(note.read_bytes()).hexdigest(), {}).get('status', 'not_scanned') if note.is_file() else 'note_missing'
                rows.append(f'- [{label}]({note.as_uri()}) · `{candidate["kind"]}` · 来源处理 `{processing}` · 用户消息 `{candidate["userMessageId"]}`')
            replace_block(sources, '<!-- CONVERSATION-SOURCES-START -->', '<!-- CONVERSATION-SOURCES-END -->',
                          rows or ['暂无已核对候选；发现数量与缺口见[[对话待核查]]。'])

        def _render_reuse_navigation(self):
            state = self._reuse_state()
            lines = ['# 任务复用与认可', '',
                     '检索命中不等于应用；本次产物接受不等于认可通用方法。聊天应用仅在回读最终答复后计数，效果无真实反馈时保持未知。', '',
                     '## 聊天答复应用', '']
            for row in sorted(state['items'].values(), key=lambda x:x['preparedAt'], reverse=True)[:50]:
                label = re.sub(r'[\[\]|\r\n]', ' ', row['title'])
                lines.append(f'- {row["status"]} · [{label}]({Path(row["knowledgePath"]).as_uri()}) · '
                             f'任务 `{row["taskId"]}` · 引用 `{row["id"]}` · 用于 {row["applicationStep"]}')
            if not state['items']:
                lines.append('- 暂无已登记的纯聊天应用。')
            lines += ['', '## 用户反馈范围', '']
            for row in sorted(state['approvals'].values(), key=lambda x:x['reviewedAt'], reverse=True)[:50]:
                kind = '方法认可候选' if row['kind'] == 'method_endorsement' else '仅本次产物接受'
                lines.append(f'- {kind} · [来源定位]({Path(row["notePath"]).as_uri()}) · '
                             f'知识 `{row["knowledgeId"]}` · 版本 `{row["knowledgeVersion"][:12]}`'
                             + (f' · 范围：{row["scope"]}' if row.get('scope') else ''))
            if not state['approvals']:
                lines.append('- 暂无已复核的用户反馈范围。')
            atomic(self.vault/'00_入口'/'任务复用与认可.md', '\n'.join(lines)+'\n')

        def verify(self):
            out = super().verify()
            state = self._conversation_state()
            for cid, item in state['candidates'].items():
                p = self.root/'runner-data'/'knowledge-task-records'/'conversations'/f'{cid}.md'
                if not p.is_file() or item['userMessageId'] not in p.read_text(encoding='utf-8'):
                    out['failures'].append('对话候选来源缺失:' + cid)
            reuse = self._reuse_state(); captures = self._events()['captures']
            for identity, row in reuse['items'].items():
                if row['status'] == 'verified' and identity not in captures:
                    out['failures'].append('已核实聊天应用缺少事件:' + identity)
                if row['status'] in ('pending','gap') and identity in captures:
                    out['failures'].append('未完成聊天核对却存在应用事件:' + identity)
            for identity, row in reuse['approvals'].items():
                p = Path(row['notePath'])
                if not p.is_file() or row['userMessageId'] not in p.read_text(encoding='utf-8'):
                    out['failures'].append('反馈来源缺失:' + identity)
            out['valid'] = not out['failures']
            out['conversationIntakeSchema'] = 1
            out['reuseDisclosureSchema'] = 1
            return out

        def backup(self):
            result = super().backup()
            import zipfile
            with zipfile.ZipFile(result['path'], 'a', compression=zipfile.ZIP_DEFLATED) as archive:
                p = self._conversation_path()
                if p.is_file():
                    archive.write(p, 'runtime/conversations.json')
                reuse = self._reuse_path()
                if reuse.is_file():
                    archive.write(reuse, 'runtime/chat-reuse.json')
                notes = self.root/'runner-data'/'knowledge-task-records'/'conversations'
                if notes.is_dir():
                    for note in notes.glob('*.md'):
                        if note.is_file() and not note.is_symlink():
                            archive.write(note, 'task-records/conversations/'+note.name)
                archive.write(Path(__file__), 'scripts/knowledge_conversations.py')
            result['sha256'] = hashlib.sha256(Path(result['path']).read_bytes()).hexdigest()
            put(self.runtime/'last-backup.json', result)
            return result

    return KnowledgeV5
