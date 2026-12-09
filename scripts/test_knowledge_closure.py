import hashlib
import json
import sqlite3
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_knowledge_extensions import ExtensionTests


class ClosureTests(unittest.TestCase):
    setUp = ExtensionTests.setUp
    tearDown = ExtensionTests.tearDown
    write_json = ExtensionTests.write_json
    item = ExtensionTests.item
    reference = ExtensionTests.reference
    context = ExtensionTests.context

    def seed(self):
        self.k.record(self.item())
        rec = self.k._records()['test-active']
        return {'knowledgeId': 'test-active', 'knowledgeVersion': rec['knowledgeVersion']}

    def test_finalization_is_linked_idempotent_and_resumable(self):
        ref = self.seed()
        call = self.context()['contextCallId']
        output = self.other/'artifact.md'
        entry = {'status': 'applied', **ref, 'scenario': 'hr_record', 'applicationStep': 'draft',
                 'purpose': '按已确认结构组织草稿', 'contextCallId': call,
                 'sourceRef': self.reference('assistant_message'),
                 'outputs': [{'path': str(output)}], 'artifactLocation': '正文第一部分'}
        data = {'taskId': 'task-1', 'businessWorkspace': str(self.other), 'entries': [entry]}
        self.assertEqual(self.k.task_finalize(data)['status'], 'trace_pending')
        output.write_text('仅测试产物', encoding='utf-8')
        completed = self.k.task_finalize(data)
        self.assertEqual(completed['status'], 'complete')
        self.assertEqual(len(completed['appliedDisclosures']), 1)
        self.assertIn('本次已登记复用', completed['deliveryLine'])
        self.assertEqual(self.k.task_finalize(data)['recorded'], 1)
        self.assertEqual(self.k.assess()['items'][0]['actualApplications'], 1)
        self.assertEqual(self.k.assess()['items'][0]['effectConclusion'], '尚不足以评价')

    def _chat_session(self, user_quote):
        tid = '00000000-0000-4000-8000-8f0b32e410da'
        home = self.base/'codex-home'; folder = home/'sessions'/'2026'/'10'/'23'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder/f'rollout-2026-10-23T10-00-00-{tid}.jsonl'
        header = {'type':'session_meta','payload':{'id':tid,'cwd':str(self.other)}}
        user = {'type':'event_msg','payload':{'type':'item_completed','turn_id':'turn-1','item':{
            'id':'user-1','type':'UserMessage','content':[{'type':'text','text':user_quote}]}}}
        path.write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in (header,user))+'\n',encoding='utf-8')
        self.k.config['conversationSessionRoots']=[str(home)]
        self.k.conversation_discover(30)
        return tid,path

    def test_chat_answer_requires_later_final_answer_readback(self):
        ref=self.seed(); tid,path=self._chat_session('请整理这个方法。')
        prepared=self.k.chat_prepare({'taskId':'task-1','businessWorkspace':str(self.other),'threadId':tid,
            **ref,'scenario':'hr_record','applicationStep':'聊天回答','purpose':'参考沟通记录方法'})
        self.assertEqual(prepared['status'],'pending')
        self.assertIn('答复留痕待回读',prepared['deliveryLine'])
        self.assertEqual(self.k.assess()['items'][0]['actualApplications'],0)
        bad={'disclosureId':prepared['disclosureId'],'threadId':tid,'turnId':'turn-1',
             'assistantMessageId':'answer-1','assistantQuote':'〔KR:'+prepared['disclosureId']+'〕',
             'verificationMethod':'codex_read_thread'}
        with self.assertRaises(ValueError):self.k.chat_verify(bad)
        answer={'type':'event_msg','payload':{'type':'item_completed','turn_id':'turn-1','item':{
            'id':'answer-1','type':'AgentMessage','phase':'final_answer',
            'content':[{'type':'text','text':'已完成。'+prepared['deliveryLine']}]}}}
        with path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(answer,ensure_ascii=False)+'\n')
        self.assertEqual(self.k.chat_verify(bad)['status'],'verified')
        self.assertEqual(self.k.chat_verify(bad)['status'],'unchanged')
        self.assertEqual(self.k.assess()['items'][0]['actualApplications'],1)
        self.assertEqual(self.k.assess()['items'][0]['effectConclusion'],'尚不足以评价')
        self.assertEqual(self.k.chat_status()['verified'],1)
        state=self.k._reuse_state();state['items'][prepared['disclosureId']]['status']='verified_pending_event'
        self.write_json(self.k._reuse_path(),state)
        self.assertTrue(self.k.verify()['valid'])
        self.assertEqual(self.k.chat_verify(bad)['status'],'verified')

    def test_chat_gap_and_unverified_claim_do_not_count(self):
        ref=self.seed();tid,path=self._chat_session('请整理这个方法。')
        prepared=self.k.chat_prepare({'taskId':'task-1','businessWorkspace':str(self.other),'threadId':tid,
            **ref,'scenario':'hr_record','applicationStep':'聊天回答','purpose':'参考沟通记录方法'})
        self.assertEqual(self.k.chat_gap({'disclosureId':prepared['disclosureId'],'reason':'对话无法回读'})['countedAsApplied'],False)
        self.assertEqual(self.k.assess()['items'][0]['actualApplications'],0)
        with self.assertRaises(ValueError):
            self.k.capture({'eventId':'fake','taskId':'task-1','businessWorkspace':str(self.other),
                'stage':'task_end','kind':'knowledge_applied','summary':'伪造','scenario':'hr_record',
                'applicationStep':'聊天回答','knowledgeRefs':[ref],
                'sourceRef':self.reference('assistant_message'),
                'chatOutput':{'disclosureId':prepared['disclosureId'],'threadId':tid,'turnId':'turn-1',
                              'assistantMessageId':'answer-1','contentSha256':'fake','verificationMethod':'codex_read_thread'}})

    def test_chat_pending_state_survives_backup_restore(self):
        ref=self.seed();tid,_=self._chat_session('请整理这个方法。')
        prepared=self.k.chat_prepare({'taskId':'task-1','businessWorkspace':str(self.other),'threadId':tid,
            **ref,'scenario':'hr_record','applicationStep':'聊天回答','purpose':'参考沟通记录方法'})
        archive=self.k.backup()['path']
        with zipfile.ZipFile(archive) as z:
            self.assertIsNone(z.testzip())
            self.assertIn('runtime/chat-reuse.json',z.namelist())
            restored=json.loads(z.read('runtime/chat-reuse.json').decode('utf-8'))
        self.assertEqual(restored['items'][prepared['disclosureId']]['status'],'pending')
        self.assertEqual(self.k.assess()['items'][0]['actualApplications'],0)

    def test_task_acceptance_cannot_promote_method(self):
        ref=self.seed();tid,_=self._chat_session('这份可以。')
        base={'taskId':'task-1','businessWorkspace':str(self.other),'threadId':tid,'turnId':'turn-1',
              'userMessageId':'user-1','userQuote':'这份可以。',**ref,'verificationMethod':'codex_read_thread'}
        with self.assertRaises(ValueError):
            self.k.approval_review({**base,'kind':'method_endorsement','basisQuote':'这份可以。',
                                    'principle':'记录本人动作和实际结果。','scope':'沟通记录'})
        review=self.k.approval_review({**base,'kind':'task_acceptance'})
        self.assertEqual(review['kind'],'task_acceptance')
        self.assertTrue(self.k._records()['test-active']['status']=='可复用')
        self.assertEqual(self.k.chat_status()['taskAcceptances'],1)
        pending=self.item('test-pending','待核实');self.k.record(pending);self.k.scan()
        pending['status']='可复用';pending['sources'].append({'path':review['sourcePath'],
            'sha256':hashlib.sha256(Path(review['sourcePath']).read_bytes()).hexdigest()})
        pending['confirmation']={'path':review['sourcePath'],'quote':'这份可以。','reference':'用户原消息'}
        with self.assertRaises(ValueError):self.k.record(pending)
        self.assertEqual(self.k._records()['test-pending']['status'],'待核实')

    def test_explicit_method_endorsement_stays_candidate_until_record(self):
        item=self.item('test-pending','待核实');self.k.record(item)
        rec=self.k._records()['test-pending'];ref={'knowledgeId':'test-pending','knowledgeVersion':rec['knowledgeVersion']}
        quote='以后同类沟通记录按三段结构写，仍要保留本人贡献。'
        tid,_=self._chat_session(quote)
        review=self.k.approval_review({'taskId':'task-1','businessWorkspace':str(self.other),
            'threadId':tid,'turnId':'turn-1','userMessageId':'user-1','userQuote':quote,
            **ref,'kind':'method_endorsement','basisQuote':quote,'principle':item['summary'],
            'scope':item['scope'],'verificationMethod':'codex_read_thread'})
        self.assertEqual(self.k._records()['test-pending']['status'],'待核实')
        self.k.scan()
        item['status']='可复用';item['sources'].append({'path':review['sourcePath'],
            'sha256':hashlib.sha256(Path(review['sourcePath']).read_bytes()).hexdigest()})
        item['confirmation']={'path':review['sourcePath'],'quote':quote,'reference':'用户原消息'}
        self.assertEqual(self.k.record(item)['knowledgeStatus'],'可复用')

    def test_missing_application_stays_missing(self):
        self.seed(); self.context()
        self.assertEqual(self.k.assess()['items'][0]['actualApplications'], 0)
        self.assertEqual(self.k.task_finalize({'taskId':'task-1','businessWorkspace':str(self.other),
            'entries':[],'reason':'尚未完成应用核对','complete':False})['status'],'trace_pending')

    def test_node_b_excludes_post_interview_navigation_and_unknown_is_visible(self):
        item=self.item('hr-record-template','待核实'); self.k.record(item)
        base={'taskId':'task-1','intent':'电话面评','stage':'task_start','businessWorkspace':str(self.other)}
        unknown=self.k.context(base,read_only=True)
        self.assertIn('hr-record-template',[x['id'] for x in unknown['uncertainKnowledge']])
        blocked=self.k.context({**base,'businessNode':'B','taskType':'interview_card'},read_only=True)
        self.assertNotIn('hr-record-template',[x['id'] for x in blocked['advisoryKnowledge']])
        self.assertIn('hr-record-template',[x['id'] for x in blocked['excludedKnowledge']])
        allowed=self.k.context({**base,'taskType':'hr_record'},read_only=True)
        self.assertIn('hr-record-template',[x['id'] for x in allowed['navigationKnowledge']])

    def test_unchecked_application_can_be_resolved_without_counting_it(self):
        ref=self.seed(); entry={**ref,'status':'application_unchecked','applicationStep':'draft','reason':'尚未核对'}
        data={'taskId':'task-1','businessWorkspace':str(self.other),'entries':[entry]}
        self.assertEqual(self.k.task_finalize(data)['applicationReviewStatus'],'unchecked')
        entry.update(status='not_used',reason='确认未采用')
        result=self.k.task_finalize(data)
        self.assertEqual(result['status'],'complete')
        self.assertEqual(result['applicationSummary']['notUsed'],1)
        self.assertEqual(result['applicationSummary']['applied'],0)

    def test_approved_handbook_directory_is_navigation_not_method(self):
        directory=self.k.vault/'03_模板索引'/'HRDEMO业务资料目录导航.md'
        directory.write_text('目录仅为导航，需核验版本。',encoding='utf-8')
        request={'taskId':'task-1','intent':'岗位模型','stage':'task_start',
                 'businessWorkspace':str(self.other),'taskType':'competency_model'}
        result=self.k.context(request,read_only=True)
        self.assertIn('hrdemo-business-directory',[x['id'] for x in result['navigationKnowledge']])
        self.assertNotIn('hrdemo-business-directory',[x['id'] for x in result['reusableKnowledge']])

    def test_completed_run_output_requires_exact_checkpoint_hash(self):
        ref = self.seed()
        output = self.k.runtime/'runs'/'daily-1-result.json'
        self.write_json(output, {'runId': 'daily-1'})
        evidence = {'path': str(output), 'sha256': hashlib.sha256(output.read_bytes()).hexdigest()}
        event = {'eventId': 'run-output', 'taskId': 'daily-1', 'businessWorkspace': str(self.root),
                 'stage': 'task_end', 'kind': 'knowledge_applied', 'summary': '核对运行结果',
                 'knowledgeRefs': [ref], 'scenario': 'knowledge_maintenance',
                 'applicationStep': 'review', 'outputs': [evidence],
                 'sourceRef': self.reference('assistant_message')}
        with self.assertRaises(ValueError):
            self.k.capture(event)
        self.write_json(self.k.runtime/'run-checkpoints.json', {'daily-1': {
            'status': 'completed', 'completionEvidence': evidence}})
        self.assertEqual(self.k.capture(event)['status'], 'captured')
        self.assertFalse(self.k._readable_source(output))
        for filename in ('unbound-result.json', 'audit.json'):
            denied = output.with_name(filename)
            self.write_json(denied, {'test': True})
            with self.assertRaises(ValueError):
                self.k.capture({**event, 'eventId': filename, 'outputs': [{'path': str(denied)}]})
        self.write_json(output, {'runId': 'daily-1', 'changed': True})
        with self.assertRaises(ValueError):
            self.k.capture({**event, 'eventId': 'changed'})

    def test_empty_finalization_can_be_repaired_without_claiming_application(self):
        ref = self.seed()
        data = {'taskId': 'task-1', 'businessWorkspace': str(self.other), 'entries': []}
        self.assertEqual(self.k.task_finalize(data)['status'], 'trace_pending')
        with self.assertRaises(ValueError):
            self.k.task_finalize({**data, 'reason': ' '})
        reason = '只有检索记录，无法核实历史应用；不认定未使用。'
        repaired = {**data, 'reason': reason, 'entries': [
            {**ref, 'status': 'application_unchecked', 'reason': reason}]}
        self.assertEqual(self.k.task_finalize(repaired)['status'], 'complete')
        self.assertEqual(self.k.task_finalize(repaired)['status'], 'complete')
        saved = next(iter(json.loads((self.k.runtime/'task-finalizations.json').read_text(encoding='utf-8')).values()))
        self.assertEqual(saved['reason'], reason)
        self.assertEqual(len(saved['resolvedFailures']), 1)
        self.assertEqual(saved['failures'], [])
        self.assertEqual(self.k.assess()['items'][0]['actualApplications'], 0)

    def test_empty_reason_repair_does_not_clear_other_failures(self):
        ref = self.seed()
        data = {'taskId': 'task-1', 'businessWorkspace': str(self.other), 'entries': [
            {**ref, 'status': 'applied'}]}
        self.assertEqual(self.k.task_finalize(data)['status'], 'trace_pending')
        self.assertEqual(self.k.task_finalize({**data, 'entries': [], 'reason': '补充说明'})['status'], 'trace_pending')

    def test_issue_scoped_to_job_or_exact_source(self):
        self.seed()
        source = {'path':str(self.source),'sha256':hashlib.sha256(self.source.read_bytes()).hexdigest()}
        self.k.issue({'id':'AR80371-school','type':'source_conflict','status':'open','jobCode':'AR80371',
                      'scenario':'handbook_conditions','description':'条件口径冲突','action':'回读原文','sources':[source]})
        base={'taskId':'task-x','intent':'电话面评','stage':'materials_read','businessWorkspace':str(self.other),
              'scenario':'handbook_conditions'}
        self.assertEqual(self.k.context({**base,'jobCode':'AR31562'},read_only=True)['relatedIssues'],[])
        self.assertEqual(len(self.k.context({**base,'jobCode':'AR80371'},read_only=True)['relatedIssues']),1)
        self.assertEqual(len(self.k.context({**base,'jobCode':'AR31562','currentSources':[source]},read_only=True)['relatedIssues']),1)

    def test_external_reference_can_be_reviewed_but_not_output(self):
        external = self.base/'external.md'; external.write_text('# 外部参考\n真实短引文。',encoding='utf-8')
        self.k.config['referenceFiles']=[str(external)]
        self.write_json(self.k.runtime/'config.json',self.k.config)
        self.k.scan()
        item=self.item('external-pending','待核实');item['sources']=[{'path':str(external),'sha256':hashlib.sha256(external.read_bytes()).hexdigest()}]
        self.k.record(item);rec=self.k._records()['external-pending']
        event={'eventId':'review-external','taskId':'task-x','businessWorkspace':str(self.other),'stage':'task_end',
               'kind':'knowledge_review','summary':'回读了配置的参考文件','scenario':'review',
               'knowledgeRefs':[{'knowledgeId':'external-pending','knowledgeVersion':rec['knowledgeVersion']}],
               'sourceRef':{'path':str(external),'kind':'artifact','reference':'外部文件','quote':'真实短引文'},
               'sources':item['sources']}
        self.assertEqual(self.k.capture(event)['status'],'captured')
        event['eventId']='bad-output'; event['kind']='knowledge_applied';event['applicationStep']='draft';event['outputs']=item['sources']
        with self.assertRaises(ValueError):self.k.capture(event)

    def test_correction_survives_semantic_revision(self):
        ref=self.seed();scope={'businessWorkspace':str(self.other),'scenario':'hr_record'}
        self.k.capture({'eventId':'correct-1','taskId':'task-1','businessWorkspace':str(self.other),
          'stage':'user_feedback','kind':'result_observed','summary':'明确范围纠正','knowledgeRefs':[ref],
          'scenario':'hr_record','sourceRef':self.reference(),'observationType':'explicit_correction',
          'correctionType':'scope_error','correctionScope':scope})
        changed=self.item();changed['summary']='修订后的新版本';self.k.record(changed)
        self.assertFalse(self.k._applicability('test-active',scope)['eligible'])
        self.assertEqual(self.k.assess()['items'][0]['actualApplications'],0)

    def test_scheduler_uses_computed_nominal_not_rule_text(self):
        db=self.base/'scheduler.db'
        c=sqlite3.connect(db)
        try:
            c.execute('CREATE TABLE automations(id TEXT,name TEXT,status TEXT,next_run_at INTEGER,next_run_nominal_at INTEGER,last_run_at INTEGER)')
            c.execute('CREATE TABLE automation_runs(status TEXT,created_at INTEGER,updated_at INTEGER,thread_id TEXT,automation_id TEXT)')
            c.execute('INSERT INTO automations VALUES(?,?,?,?,?,?)',('sample','sample','ACTIVE',1792229400000,1792229400000,None))
            c.commit()
        finally:
            c.close()
        result=self.k.run_status({'schedulerDb':str(db),'automationId':'sample','expectedTime':'09:30'})
        self.assertEqual(result['scheduleConclusion'],'mismatch')
        self.assertFalse((self.k.runtime/'run-checkpoints.json').exists())


if __name__=='__main__': unittest.main()
