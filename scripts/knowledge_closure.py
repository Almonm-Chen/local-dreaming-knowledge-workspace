"""Task closure, scoped issue registry and execution evidence for the local vault."""
from __future__ import annotations
import copy
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import re
import sqlite3
import sys
import zipfile

from knowledge_extensions import sha, stamp, KEY_STAGES

TZ = timezone(timedelta(hours=8))
ISSUE_TYPES = {'source_conflict', 'historical_quality', 'user_correction', 'scope_conflict'}
ISSUE_STATES = {'open', 'needs_source', 'resolved'}
RUN_STATES = {'scheduled', 'started', 'running', 'user_paused', 'recoverable_interruption', 'completed', 'failed'}


def extend_closure(base):
    core = next(sys.modules[c.__module__] for c in base.__mro__ if c.__name__ == 'Knowledge')
    read, put, atomic = core.read_json, core.put_json, core.atomic
    properties = core.properties

    class KnowledgeV4(base):
        def _readable_output(self, path):
            original = Path(path)
            if original.is_symlink():
                return False
            p = original.resolve()
            if self._allowed(p):
                return True
            # Runtime remains excluded from sources. Only a completed run's exact,
            # hash-bound result may be referenced as an output; never scan runtime.
            if p.parent != (self.runtime/'runs').resolve() or not p.is_file():
                return False
            for run_id, checkpoint in read(self.runtime/'run-checkpoints.json', {}).items():
                if not re.fullmatch(r'[A-Za-z0-9_-]+', run_id) or p.name != f'{run_id}-result.json':
                    continue
                evidence = checkpoint.get('completionEvidence', {})
                if (checkpoint.get('status') == 'completed'
                        and evidence.get('path')
                        and Path(evidence['path']).resolve() == p
                        and evidence.get('sha256') == sha(p.read_bytes())):
                    return True
            return False

        def _readable_source(self, path):
            original = Path(path)
            if original.is_symlink():
                return False
            p = original.resolve()
            indexed = self.state()['sources'].get(str(p))
            configured = {str(Path(x).resolve()) for x in self.config.get('referenceFiles', [])}
            if str(p) in configured:
                return p.is_file() and p.suffix.lower() in ('.md', '.txt')
            return bool(indexed and not indexed.get('missing') and p.is_file() and self._allowed(p))

        def _refs(self, refs):
            if not refs or any(not self._readable_source(x['path']) for x in refs):
                raise ValueError('来源不在已索引白名单或明确参考文件中')
            return super()._refs(refs)

        def _event_reference(self, ref, kind=None):
            if isinstance(ref, dict) and ref.get('path') and not self._readable_source(ref['path']):
                raise ValueError('本地引用不在只读来源白名单')
            return super()._event_reference(ref, kind)

        def _check_context_link(self, data):
            call = data.get('contextCallId')
            if not call:
                return
            row = self._events()['contexts'].get(call)
            if not row or row['taskId'] != data['taskId'] or Path(row['businessWorkspace']).resolve() != Path(data['businessWorkspace']).resolve():
                raise ValueError('contextCallId与任务或业务工作区不一致')
            for ref in data.get('knowledgeRefs', []):
                if ref['knowledgeId'] not in row.get('reusableIds', []) + row.get('advisoryIds', []):
                    raise ValueError('应用知识未在该次检索中返回')
                versions = row.get('knowledgeVersions', {})
                if versions and versions.get(ref['knowledgeId']) != ref['knowledgeVersion']:
                    raise ValueError('应用版本与该次检索不一致')

        def capture(self, data):
            data = copy.deepcopy(data)
            if data.get('kind') == 'knowledge_applied':
                self._check_context_link(data)
                if data.get('purpose') and len(data['purpose']) > 500:
                    raise ValueError('用途说明过长')
            for item in data.get('sources', []):
                if not self._readable_source(item['path']):
                    raise ValueError('事件来源不在只读来源白名单')
            for item in data.get('outputs', []):
                if Path(item['path']).is_symlink():
                    raise ValueError('产物路径不能是链接')
            return super().capture(data)

        def context(self, data, read_only=False):
            for source in data.get('currentSources', []):
                if not isinstance(source, dict) or not source.get('path') or not source.get('sha256') or not self._readable_source(source['path']):
                    raise ValueError('当前来源引用缺少有效路径或哈希')
                if sha(Path(source['path']).read_bytes()) != source['sha256']:
                    raise ValueError('当前来源引用已经变化')
            out = super().context(data, read_only)
            versions = {x['id']: x['knowledgeVersion'] for x in out['reusableKnowledge'] + out['advisoryKnowledge']}
            out['knowledgeVersions'] = versions
            out['relatedIssues'] = self._related_issues(data)
            if out.get('contextCallId'):
                with self.lock():
                    events = self._events()
                    events['contexts'][out['contextCallId']]['knowledgeVersions'] = versions
                    put(self.runtime/'events.json', events)
            if not out['suggestion'] and data.get('stage') in KEY_STAGES:
                for issue in out['relatedIssues']:
                    if issue['status'] not in ('open', 'needs_source'):
                        continue
                    sid = sha([data['taskId'], str(Path(data['businessWorkspace']).resolve()), issue['id'], issue['version']])[:24]
                    events = self._events()
                    prior = events['suggestions'].get(sid, {})
                    if prior.get('delivery') == 'shown' or prior.get('userAction') in ('irrelevant', 'rejected'):
                        continue
                    out['suggestion'] = {'id': sid, 'kind': 'issue_review', 'issueId': issue['id'], 'taskId': data['taskId'],
                                         'businessWorkspace': str(Path(data['businessWorkspace']).resolve()),
                                         'trigger': issue['description'], 'basis': [x['path'] for x in issue['sources']],
                                         'action': ('来源变化，先回读；' if issue.get('sourceChanged') else '') + issue['action'],
                                         'limitations': '待核查提示；不替代正式业务规则或新增审批', 'delivery': 'proposed'}
                    if not read_only:
                        with self.lock():
                            events = self._events(); events['suggestions'].setdefault(sid, out['suggestion'])
                            if out.get('contextCallId'):
                                events['contexts'][out['contextCallId']]['suggestionId'] = sid
                            put(self.runtime/'events.json', events)
                    break
            return out

        def feedback(self, data):
            if not data.get('issueId'):
                return super().feedback(data)
            data = copy.deepcopy(data)
            if data.get('action') not in ('shown', 'irrelevant', 'rejected'):
                raise ValueError('问题提示仅登记展示、无关或拒绝；纠正需原知识事件')
            issue = read(self.runtime/'issues.json', {}).get(data['issueId'])
            if not issue or not all(data.get(x) for x in ('eventId', 'taskId', 'businessWorkspace', 'suggestionId')):
                raise ValueError('问题提示反馈缺少身份')
            data['businessWorkspace'] = str(Path(data['businessWorkspace']).resolve())
            self._event_reference(data.get('sourceRef'), 'assistant_message' if data['action'] == 'shown' else 'user_message')
            with self.lock():
                events = self._events(); old = events['feedback'].get(data['eventId']); fingerprint = sha(data)
                if old:
                    if old['fingerprint'] != fingerprint: raise ValueError('反馈事件ID冲突')
                    return {'status': 'unchanged', 'eventId': data['eventId']}
                suggestion = events['suggestions'].get(data['suggestionId'])
                if not suggestion or suggestion.get('issueId') != issue['id'] or suggestion['taskId'] != data['taskId'] or suggestion['businessWorkspace'] != data['businessWorkspace']:
                    raise ValueError('问题提示与反馈身份不匹配')
                if data['action'] == 'shown': suggestion.update(delivery='shown', shownAt=stamp())
                else: suggestion.update(userAction=data['action'], feedbackAt=stamp())
                p = self._event_note(data, 'feedback')
                events['feedback'][data['eventId']] = {'fingerprint': fingerprint, 'data': data, 'path': p, 'recordedAt': stamp()}
                put(self.runtime/'events.json', events)
            return {'status': 'recorded', 'eventId': data['eventId'], 'issueStatusUnchanged': True}

        def _related_issues(self, data):
            job = str(data.get('jobCode') or '').upper().strip()
            scenario = data.get('scenario')
            supplied = {str(Path(x['path']).resolve()) for x in data.get('currentSources', []) if isinstance(x, dict) and x.get('path')}
            if not job and not supplied:
                return []
            result = []
            for issue in read(self.runtime/'issues.json', {}).values():
                if issue.get('status') == 'resolved':
                    continue
                source_match = bool(supplied & {x['path'] for x in issue.get('sources', [])})
                scoped = bool(issue.get('matchMode') != 'source_only' and job and issue.get('jobCode') == job and issue.get('scenario') and scenario == issue['scenario'])
                if not (source_match or scoped):
                    continue
                if issue.get('knowledgeId'):
                    rec = self._records().get(issue['knowledgeId'])
                    if not rec:
                        continue
                    version = self._version(rec, Path(rec['path']).read_text(encoding='utf-8'))
                    if issue.get('knowledgeVersion') and issue['knowledgeVersion'] != version and not source_match:
                        continue
                item = copy.deepcopy(issue)
                item['sourceChanged'] = [x['path'] for x in issue.get('sources', [])
                                         if not self._readable_source(x['path']) or sha(Path(x['path']).read_bytes()) != x['sha256']]
                result.append(item)
            return sorted(result, key=lambda x: (x['status'] != 'open', x['id']))[:5]

        def issue(self, data):
            data = copy.deepcopy(data)
            if not re.fullmatch(r'[A-Za-z0-9_-]{4,100}', str(data.get('id', ''))):
                raise ValueError('问题ID无效')
            if data.get('type') not in ISSUE_TYPES or data.get('status', 'open') not in ISSUE_STATES:
                raise ValueError('问题类型或状态无效')
            if not data.get('description') or not data.get('action'):
                raise ValueError('问题需说明及核查动作')
            if data.get('knowledgeId'):
                rec = self._records().get(data['knowledgeId'])
                if not rec:
                    raise ValueError('关联知识不存在')
                if data.get('knowledgeVersion'):
                    self._known_ref({'knowledgeId': data['knowledgeId'], 'knowledgeVersion': data['knowledgeVersion']})
            if data.get('jobCode'):
                data['jobCode'] = data['jobCode'].upper().strip()
            refs = []
            for source in data.get('sources', []):
                p = Path(source['path']).resolve()
                if not self._readable_source(p):
                    raise ValueError('问题来源不在白名单')
                actual = sha(p.read_bytes())
                if source.get('sha256') != actual:
                    raise ValueError('问题来源哈希已变化')
                refs.append({'path': str(p), 'sha256': actual})
            data['sources'] = refs
            if data.get('status') == 'resolved':
                evidence = data.get('resolutionEvidence')
                if not evidence:
                    raise ValueError('解决问题需真实依据')
                self._event_reference(evidence)
            data.setdefault('status', 'open')
            data['version'] = sha({k: v for k, v in data.items() if k != 'version'})
            with self.lock():
                path = self.runtime/'issues.json'; issues = read(path, {})
                prior = issues.get(data['id'])
                if prior and prior['version'] == data['version']:
                    return {'status': 'unchanged', 'id': data['id']}
                if prior and prior['status'] == 'resolved' and data['status'] != 'resolved':
                    raise ValueError('已解决问题不能无依据重新打开')
                if prior:
                    history_path = self.runtime/'issue-history.json'
                    history = read(history_path, [])
                    history.append({'id': data['id'], 'previous': prior, 'changedAt': stamp()})
                    put(history_path, history)
                issues[data['id']] = data; put(path, issues)
            self._render_issues()
            return {'status': 'recorded', 'id': data['id'], 'issueStatus': data['status']}

        def _render_issues(self):
            issues = read(self.runtime/'issues.json', {})
            rows = ['# 来源冲突与历史质量观察', '', '> 待核查仅提示适用范围，不代表用户纠正或现行规则。解决须有真实依据。', '',
                    '| 对象 | 问题 | 来源 | 状态 |', '| --- | --- | --- | --- |']
            for issue in sorted(issues.values(), key=lambda x: (x['status'] == 'resolved', x.get('jobCode') or '', x['id'])):
                links = '、'.join(f'[{Path(x["path"]).name}]({Path(x["path"]).as_uri()})' for x in issue['sources']) or '来源待补'
                rows.append(f'| {issue.get("jobCode") or "仅来源命中"} | {issue["description"].replace("|", "／")} | {links} | {issue["status"]} |')
            atomic(self.vault/'00_入口'/'来源冲突与历史质量观察.md', '\n'.join(rows)+'\n')

        def task_finalize(self, data):
            task = data.get('taskId'); business = data.get('businessWorkspace')
            if not task or not business or not self._workspace(business):
                raise ValueError('最终汇总需任务及已接入业务工作区')
            business = str(Path(business).resolve())
            entries = data.get('entries', [])
            if not isinstance(entries, list):
                raise ValueError('entries必须为列表')
            key = sha([task, business])[:24]
            path = self.runtime/'task-finalizations.json'
            prior = read(path, {}).get(key, {})
            declarations = copy.deepcopy(prior.get('entries', {})); failures = copy.deepcopy(prior.get('failures', []))
            resolved_failures = copy.deepcopy(prior.get('resolvedFailures', []))
            reason = data.get('reason')
            if reason is not None and (not isinstance(reason, str) or not reason.strip()):
                raise ValueError('汇总原因必须为非空文本')
            reason = reason or prior.get('reason')
            if reason:
                repaired = [x for x in failures if x.get('knowledgeId') is None
                            and x.get('reason') == '空汇总需说明未登记原因']
                for failure in repaired:
                    resolved_failures.append({**failure, 'resolution': reason, 'resolvedAt': stamp()})
                failures = [x for x in failures if x not in repaired]
            for entry in entries:
                try:
                    status = entry.get('status')
                    if status not in ('applied', 'not_used', 'application_unchecked'):
                        raise ValueError('汇总状态无效')
                    ref = {'knowledgeId': entry.get('knowledgeId'), 'knowledgeVersion': entry.get('knowledgeVersion')}
                    self._known_ref(ref)
                    step = entry.get('applicationStep') or ''
                    eid = sha([task, business, ref, step])[:24]
                    normalized = {**entry, 'eventId': eid}
                    if eid in declarations:
                        if declarations[eid] == normalized:
                            continue
                        if declarations[eid].get('status') != 'application_unchecked' or status not in ('applied', 'not_used'):
                            raise ValueError('相同任务知识版本与环节声明冲突')
                    if status == 'applied':
                        if not step or not entry.get('outputs') or not entry.get('purpose') or not entry.get('scenario'):
                            raise ValueError('实际应用需场景、环节、用途和真实产物')
                        event = {'eventId': eid, 'taskId': task, 'businessWorkspace': business, 'stage': 'task_end',
                                 'kind': 'knowledge_applied', 'summary': entry['purpose'], 'purpose': entry['purpose'],
                                 'knowledgeRefs': [ref], 'scenario': entry['scenario'], 'applicationStep': step,
                                 'outputs': entry['outputs'], 'sourceRef': entry.get('sourceRef'),
                                 'contextCallId': entry.get('contextCallId'), 'artifactLocation': entry.get('artifactLocation')}
                        self.capture(event)
                    elif not entry.get('reason'):
                        raise ValueError('未采用或未核对需写明原因')
                    declarations[eid] = normalized
                    for failure in failures:
                        if failure.get('knowledgeId') == entry.get('knowledgeId'):
                            resolved_failures.append({**failure, 'resolution': '该条目重新提交并通过校验',
                                                      'resolvedAt': stamp()})
                    failures = [x for x in failures if x.get('knowledgeId') != entry.get('knowledgeId')]
                    with self.lock():
                        state = read(path, {}); state[key] = {'taskId': task, 'businessWorkspace': business,
                             'entries': declarations, 'status': 'partial', 'failures': failures,
                             'reason': reason, 'resolvedFailures': resolved_failures, 'updatedAt': stamp()}; put(path, state)
                except (ValueError, KeyError, OSError) as exc:
                    failed = {'knowledgeId': entry.get('knowledgeId'), 'reason': str(exc)}
                    if failed not in failures: failures.append(failed)
            if not entries and not declarations and not reason:
                failure = {'knowledgeId': None, 'reason': '空汇总需说明未登记原因'}
                if failure not in failures:
                    failures.append(failure)
            unchecked = any(x.get('status') == 'application_unchecked' for x in declarations.values())
            final_status = 'trace_pending' if failures or data.get('complete') is False else 'complete'
            with self.lock():
                state = read(path, {}); state[key] = {'taskId': task, 'businessWorkspace': business, 'entries': declarations,
                       'status': final_status, 'failures': failures, 'reason': reason,
                       'resolvedFailures': resolved_failures, 'updatedAt': stamp()}; put(path, state)
            applied = []
            captures = self._events()['captures']
            for entry in declarations.values():
                if entry['status'] != 'applied' or entry['eventId'] not in captures:
                    continue
                rec = self._records()[entry['knowledgeId']]
                note = Path(rec['path'])
                props = properties(note.read_text(encoding='utf-8'))
                limit = self._parts(note.read_text(encoding='utf-8'))['exceptions'].split('。')[0].strip()[:90]
                applied.append({'knowledgeId': entry['knowledgeId'], 'knowledgeVersion': entry['knowledgeVersion'],
                                'title': props.get('title', entry['knowledgeId']), 'path': str(note),
                                'applicationStep': entry['applicationStep'], 'limitation': limit,
                                'eventId': entry['eventId']})
            applied.sort(key=lambda x: (x['knowledgeId'], x['applicationStep']))
            line = '本次已登记复用：' + '；'.join(
                f'[{x["title"]}](<{Path(x["path"]).as_posix()}>)（用于{x["applicationStep"]}；限制：{x["limitation"] or "以原条目为准"}）'
                for x in applied) if applied else None
            return {'status': final_status, 'taskId': task, 'recorded': len(declarations), 'failures': failures,
                    'appliedDisclosures': applied, 'deliveryLine': line,
                    'applicationSummary': {'applied': len(applied),
                        'notUsed': sum(x.get('status') == 'not_used' for x in declarations.values()),
                        'unchecked': sum(x.get('status') == 'application_unchecked' for x in declarations.values()),
                        'emptySummary': not declarations},
                    'applicationReviewStatus': 'unchecked' if unchecked or not declarations else 'reviewed',
                    'meaning': '仅已核对文件应用出现在交付说明；应用仍是可追溯声明，效果需真实反馈'}

        def _unresolved_corrections(self, identity, data):
            events = self._active_observations()
            resolved = {eid for x in events if x['kind'] == 'knowledge_review' for eid in x.get('resolvedEventIds', [])}
            business = str(Path(data.get('businessWorkspace', self.root)).resolve())
            scenario = data.get('scenario')
            result = []
            for x in events:
                if x['kind'] != 'result_observed' or x.get('observationType') != 'explicit_correction' or x['eventId'] in resolved:
                    continue
                if x.get('correctionType') not in ('source_error', 'scope_error', 'content_omission', 'rule_change'):
                    continue
                if not any(r['knowledgeId'] == identity for r in x['knowledgeRefs']):
                    continue
                scope = x.get('correctionScope')
                if scope and business == str(Path(scope['businessWorkspace']).resolve()) and (not scenario or scenario == scope['scenario']):
                    result.append('scoped_correction:' + x['eventId'])
            return result

        def _applicability(self, identity, data):
            result = super()._applicability(identity, data)
            for reason in self._unresolved_corrections(identity, data):
                if reason not in result['reasons']:
                    result['reasons'].append(reason)
            result['eligible'] = not result['reasons']
            return result

        def assess(self, save=False):
            out = super().assess(save=False)
            issues = read(self.runtime/'issues.json', {})
            finalizations = read(self.runtime/'task-finalizations.json', {})
            for item in out['items']:
                item['relatedOpenIssues'] = [x['id'] for x in issues.values() if x.get('knowledgeId') == item['id'] and x['status'] != 'resolved']
                item['effectConclusion'] = item.get('effectConclusion') or '尚不足以评价'
            out['taskClosure'] = {'registeredTasks': len(finalizations), 'tracePending': sum(x['status'] != 'complete' for x in finalizations.values()),
                                  'historicalLinkage': '旧检索和应用不补造关联'}
            out['issueCounts'] = {s: sum(x['status'] == s for x in issues.values()) for s in ISSUE_STATES}
            if save:
                with self.lock():
                    put(self.runtime/'assessments/latest.json', out)
                    self._render_assessment(out)
                self._render_issues()
            return out

        def run_status(self, data=None, save=False, automation_id='hrdemo', expected_time='17:30'):
            data = data or {}
            automation_id = data.get('automationId', automation_id)
            expected_time = data.get('expectedTime', expected_time)
            if not re.fullmatch(r'\d{2}:\d{2}', expected_time):
                raise ValueError('约定时间需HH:MM')
            result = {'automationId': automation_id, 'expectedTimeAsiaShanghai': expected_time, 'scheduler': 'not_verified'}
            db = Path(data.get('schedulerDb') or Path.home()/'.codex/sqlite/codex-dev.db')
            if db.is_file():
                conn = None
                try:
                    conn = sqlite3.connect(f'file:{db.as_posix()}?mode=ro', uri=True)
                    conn.row_factory = sqlite3.Row
                    row = conn.execute('SELECT id,name,status,next_run_at,next_run_nominal_at,last_run_at FROM automations WHERE id=?', (automation_id,)).fetchone()
                    if row:
                        def local(ms):
                            return datetime.fromtimestamp(ms/1000, TZ).isoformat() if ms else None
                        nominal = local(row['next_run_nominal_at']); next_run = local(row['next_run_at'])
                        result.update(scheduler='local_read_only', automationStatus=row['status'], nextNominalAt=nominal,
                                      nextRunAt=next_run, lastRunAt=local(row['last_run_at']))
                        result['timeMatch'] = nominal[11:16] == expected_time if nominal else None
                        result['scheduleConclusion'] = ('verified' if result['timeMatch'] else 'mismatch') if nominal else 'not_verified'
                        runs = conn.execute('SELECT status,created_at,updated_at,thread_id FROM automation_runs WHERE automation_id=? ORDER BY created_at DESC LIMIT 3', (automation_id,)).fetchall()
                        result['recentRuns'] = [dict(x) for x in runs]
                except (sqlite3.Error, OSError) as exc:
                    result['schedulerError'] = str(exc)
                finally:
                    if conn is not None: conn.close()
            checkpoint = read(self.runtime/'run-checkpoints.json', {}).get(str(data.get('runId') or ''), None)
            if checkpoint:
                result['checkpoint'] = checkpoint
            if save:
                if not data.get('runId') or data.get('status') not in RUN_STATES:
                    raise ValueError('保存运行检查点需runId及合法状态')
                if data['status'] == 'completed':
                    evidence = data.get('completionEvidence')
                    if not data.get('startedAt') or not data.get('endedAt') or not data.get('segments') or not isinstance(evidence, dict) or not evidence.get('path') or not evidence.get('sha256'):
                        raise ValueError('完成状态需实际起止、运行片段和完成产物哈希')
                    p = Path(evidence['path'])
                    if not p.is_file() or sha(p.read_bytes()) != evidence['sha256']:
                        raise ValueError('完成产物无法回读或哈希不符')
                row = {k: data.get(k) for k in ('runId','automationId','status','plannedAt','startedAt','endedAt','segments','pauses','note','completionEvidence') if k in data}
                segments = row.get('segments') or []; pauses = row.get('pauses') or []
                def seconds(pairs):
                    intervals = sorted((datetime.fromisoformat(x['start']), datetime.fromisoformat(x['end'])) for x in pairs)
                    if any(end < start for start,end in intervals) or any(intervals[i][0] < intervals[i-1][1] for i in range(1,len(intervals))):
                        raise ValueError('运行或暂停片段倒序、重叠')
                    return sum((end-start).total_seconds() for start,end in intervals)
                row['activeSeconds'] = seconds(segments); row['pausedSeconds'] = seconds(pauses)
                if row.get('startedAt') and row.get('endedAt'):
                    row['wallSeconds'] = max(0, (datetime.fromisoformat(row['endedAt'])-datetime.fromisoformat(row['startedAt'])).total_seconds())
                    if row['activeSeconds']+row['pausedSeconds'] > row['wallSeconds']+0.001:
                        raise ValueError('片段总时长超过首尾跨度')
                    row['unknownGapSeconds'] = max(0, row['wallSeconds']-row['activeSeconds']-row['pausedSeconds'])
                else:
                    row['wallSeconds'] = None; row['unknownGapSeconds'] = None
                row['updatedAt'] = stamp()
                with self.lock():
                    path = self.runtime/'run-checkpoints.json'; saved = read(path, {}); saved[row['runId']] = row; put(path, saved)
                result['checkpoint'] = row
            return result

        def verify(self):
            out = super().verify()
            for issue in read(self.runtime/'issues.json', {}).values():
                if issue['status'] != 'needs_source':
                    for source in issue['sources']:
                        if not self._readable_source(source['path']) or sha(Path(source['path']).read_bytes()) != source['sha256']:
                            out['failures'].append('问题来源失效:' + issue['id'])
            for task in read(self.runtime/'task-finalizations.json', {}).values():
                for entry in task['entries'].values():
                    if entry['status'] == 'applied' and entry['eventId'] not in self._events()['captures']:
                        out['failures'].append('应用汇总缺少事件:' + entry['eventId'])
            out['valid'] = not out['failures']; out['closureSchema'] = 4
            return out

        def backup(self):
            result = super().backup()
            with zipfile.ZipFile(result['path'], 'a', compression=zipfile.ZIP_DEFLATED) as z:
                for name in ('issues.json', 'issue-history.json', 'task-finalizations.json', 'run-checkpoints.json'):
                    p = self.runtime/name
                    if p.is_file(): z.write(p, 'runtime/'+name)
                for workspace in self._workspaces():
                    p = Path(workspace['root'])/'AGENTS.md'
                    if p.is_file(): z.write(p, 'workspace-entrances/'+workspace['id']+'/AGENTS.md')
                z.write(Path(__file__), 'scripts/knowledge_closure.py')
            result['sha256'] = sha(Path(result['path']).read_bytes())
            put(self.runtime/'last-backup.json', result)
            return result

    return KnowledgeV4
