import sys,json,tempfile,hashlib,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parent))
from knowledge_manager import Knowledge

class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name).resolve();self.root=self.base/'primary';self.root.mkdir()
        self.other=self.base/'other';self.other.mkdir();self.k=Knowledge(self.root)
        self.k.runtime.mkdir(parents=True)
        self.k.config={'backupRoot':str(self.base/'backups'),'sourceWorkspaces':[{'id':'other','root':str(self.other),'historical':True,'include':['*.md','archive/**/*.md']}],
                       'themeGroups':{'沟通方法':{'ids':['test-active','test-pending'],'topics':['沟通']}}}
        self.write_json(self.k.runtime/'config.json',self.k.config)
        for n in ['01_待整理','02_工作方法','03_模板索引','04_案例经验','05_问题解决','06_历史版本']: (self.k.vault/n).mkdir(parents=True,exist_ok=True)
        self.source=self.root/'templates/source.md';self.source.parent.mkdir();self.source.write_text('# 沟通记录模板\n用户确认：采用三部分记录。\n',encoding='utf-8')
        self.k.scan()
    def tearDown(self):self.temp.cleanup()
    def write_json(self,p,d):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False),encoding='utf-8')
    def item(self,identity='test-active',status='可复用'):
        item={'id':identity,'title':'沟通记录方法'+identity,'category':'方法','status':status,'topics':['沟通'],'aliases':['电话面评'],'stages':[],
              'summary':'记录本人动作和实际结果。','scope':'沟通记录','exceptions':'不复制他人事实',
              'sources':[{'path':str(self.source),'sha256':hashlib.sha256(self.source.read_bytes()).hexdigest()}]}
        if status=='可复用':item['confirmation']={'path':str(self.source),'quote':'用户确认：采用三部分记录。','reference':'夹具中的真实确认文字'}
        return item
    def context(self,**kwargs):
        data={'taskId':'task-1','intent':'电话面评','stage':'before_save','businessWorkspace':str(self.other),'issue':'记录中需要区分本人动作和项目结果'};data.update(kwargs);return self.k.context(data)
    def reference(self,kind='user_message'):return {'kind':kind,'reference':'synthetic:test-fixture','quote':'测试中的明确反馈，非真实用户业务认可'}
    def relation(self):return {'from':'test-pending','to':'test-active','type':'补充','reason':'待核实方法补充记录模板的使用方式','scope':'沟通记录','evidence':self.item()['sources']}
    def test_cross_workspace_duplicates_are_aliases(self):
        (self.other/'copy.md').write_bytes(self.source.read_bytes());s=self.k.scan()
        self.assertEqual(s['distinctContents'],1);self.assertEqual(self.k.queue()['totalPendingCurrent'],1)
        sources=self.k.state()['sources'];self.assertTrue(sources[str(self.other/'copy.md')]['historicalWorkspace'])
    def test_historical_rules_cannot_supply_current_approval(self):
        p=self.other/'AGENTS.md';p.write_bytes(self.source.read_bytes());self.k.scan();item=self.item();item['sources']=[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}];item['confirmation']['path']=str(p)
        with self.assertRaises(ValueError):self.k.record(item)
    def test_capture_dedup_and_business_root_preserved(self):
        event={'eventId':'capture-1','taskId':'task-1','businessWorkspace':str(self.other),'stage':'task_end','kind':'result','summary':'测试任务完成','sources':self.item()['sources']}
        first=self.k.capture(event);second=self.k.capture(event)
        self.assertEqual(second['status'],'unchanged');self.assertEqual(first['businessWorkspace'],str(self.other))
        self.k.scan();self.assertEqual(self.k.queue()['items'][0]['priority'],'task_record')
    def test_capture_conflicting_event_id_rejected(self):
        event={'eventId':'capture-1','taskId':'task-1','businessWorkspace':str(self.other),'stage':'task_end','kind':'result','summary':'第一次'};self.k.capture(event);event['summary']='不同内容'
        with self.assertRaises(ValueError):self.k.capture(event)
    def test_silent_context_and_unrelated_suppression(self):
        self.k.record(self.item());self.k.record(self.item('test-pending','待核实'))
        c=self.context(stage='task_start');self.assertIsNone(c['suggestion']);self.assertTrue(c['reusableKnowledge'])
        self.assertIsNone(self.context(intent='今天的天气预报')['suggestion'])
    def test_context_stages_and_readonly(self):
        x=self.item();x['stages']=['handoff'];self.k.record(x)
        self.assertEqual(self.context(stage='before_draft')['reusableKnowledge'],[])
        before=(self.k.runtime/'events.json').read_bytes()
        c=self.k.context({'taskId':'ro','intent':'电话面评','stage':'handoff','businessWorkspace':str(self.other)},read_only=True)
        self.assertTrue(c['reusableKnowledge']);self.assertEqual((self.k.runtime/'events.json').read_bytes(),before)
    def test_shown_is_separate_and_suppresses_repeated_advice(self):
        self.k.record(self.item('test-pending','待核实'));c=self.context();s=c['suggestion'];self.assertIsNotNone(s)
        self.assertIsNotNone(self.context()['suggestion']) # proposed != actually shown
        event={'eventId':'shown-1','taskId':'task-1','businessWorkspace':str(self.other),'knowledgeId':s['knowledgeId'],'knowledgeVersion':s['knowledgeVersion'],'suggestionId':s['id'],'action':'shown','sourceRef':self.reference('assistant_message')}
        self.k.feedback(event);self.assertIsNone(self.context(stage='handoff')['suggestion'])
        self.assertEqual(self.k.feedback(event)['status'],'unchanged')
    def test_adoption_does_not_promote_pending(self):
        self.k.record(self.item('test-pending','待核实'));s=self.context()['suggestion']
        event={'eventId':'adopted','taskId':'task-1','businessWorkspace':str(self.other),'knowledgeId':s['knowledgeId'],'knowledgeVersion':s['knowledgeVersion'],'suggestionId':s['id'],'action':'adopted','sourceRef':self.reference()}
        self.k.feedback(event);self.assertEqual(self.k._records()['test-pending']['status'],'待核实')
    def test_source_changed_is_not_reused(self):
        self.k.record(self.item());self.source.write_text('# 已改变的来源\n',encoding='utf-8');c=self.context()
        self.assertEqual(c['reusableKnowledge'],[]);self.assertEqual(c['suggestion']['kind'],'source_changed')
    def test_old_acknowledgment_does_not_approve_new_claim(self):
        x=self.item();self.k.record(x);x['summary']='新推论，不能复用旧认可批准';r=self.k.record(x)
        self.assertEqual(r['knowledgeStatus'],'待核实')
    def test_daily_related_only_creates_candidate(self):
        self.k.record(self.item());x=self.item('test-pending','待核实');x['related']=['test-active'];r=self.k.record(x)
        self.assertNotIn('[[',Path(r['path']).read_text(encoding='utf-8'));self.assertFalse((self.k.runtime/'relations.json').exists())
        self.assertEqual(len(json.loads((self.k.runtime/'relation-candidates.json').read_text(encoding='utf-8'))),1)
    def test_weekly_invalid_target_has_no_graph_writes(self):
        self.k.record(self.item());self.k.record(self.item('test-pending','待核实'));plan=self.k.weekly_prepare(True);rel=self.relation();rel['to']='not-existing'
        before=Path(self.k._records()['test-active']['path']).read_bytes()
        with self.assertRaises(ValueError):self.k.weekly_apply({'planId':plan['planId'],'operationId':'bad','reviewedKnowledgeIds':['test-active','test-pending'],'relations':[rel]})
        self.assertEqual(Path(self.k._records()['test-active']['path']).read_bytes(),before)
    def test_weekly_resume_and_idempotent_completion(self):
        self.k.record(self.item());self.k.record(self.item('test-pending','待核实'));plan=self.k.weekly_prepare(True)
        first={'planId':plan['planId'],'operationId':'part-1','reviewedKnowledgeIds':['test-active'],'relations':[]}
        self.assertEqual(self.k.weekly_apply(first)['weeklyStatus'],'in_progress')
        self.assertEqual(self.k.weekly_apply(first)['status'],'unchanged')
        last={'planId':plan['planId'],'operationId':'part-2','reviewedKnowledgeIds':['test-active','test-pending'],'relations':[self.relation()],'complete':True}
        self.assertEqual(self.k.weekly_apply(last)['weeklyStatus'],'completed');self.assertEqual(self.k.weekly_apply(last)['status'],'unchanged')
        self.assertTrue(self.k.verify()['valid']);self.assertEqual(self.k._records()['test-pending']['status'],'待核实')
        self.assertFalse((self.k.runtime/'weekly-state.json').exists()) # rehearsal does not claim Friday completion
    def test_weekly_partial_render_failure_can_resume(self):
        self.k.record(self.item());self.k.record(self.item('test-pending','待核实'));plan=self.k.weekly_prepare(True)
        data={'planId':plan['planId'],'operationId':'retry','reviewedKnowledgeIds':['test-active','test-pending'],'relations':[self.relation()],'complete':True}
        with patch.object(self.k,'_render_weekly',side_effect=OSError('simulated interruption')):
            with self.assertRaises(OSError):self.k.weekly_apply(data)
        self.assertIsNotNone(json.loads((self.k.runtime/'weekly'/f'{plan["planId"]}.json').read_text(encoding='utf-8'))['inflight'])
        self.assertEqual(self.k.weekly_apply(data)['weeklyStatus'],'completed')
    def test_new_task_records_precede_import_backfill(self):
        (self.other/'old.md').write_text('# 存量\n',encoding='utf-8');self.k.scan()
        self.k.capture({'eventId':'new','taskId':'new-task','businessWorkspace':str(self.other),'stage':'task_end','kind':'result','summary':'新任务'});self.k.scan()
        self.assertEqual(self.k.queue()['items'][0]['priority'],'task_record')
    def test_backup_contains_new_durable_state(self):
        self.k.record(self.item());self.context();self.k.weekly_prepare(True);b=self.k.backup()
        with zipfile.ZipFile(b['path']) as z:
            self.assertIsNone(z.testzip());self.assertIn('runtime/events.json',z.namelist());self.assertIn('scripts/knowledge_extensions.py',z.namelist());self.assertTrue(any(n.startswith('runtime/weekly/') for n in z.namelist()))
    def test_atomic_replace_retries_transient_lock(self):
        import knowledge_manager
        path=self.k.runtime/'retry.json';actual=knowledge_manager.os.replace;calls=[]
        def replace(a,b):
            calls.append(1)
            if len(calls)==1:raise PermissionError('temporary sharing conflict')
            return actual(a,b)
        with patch.object(knowledge_manager.os,'replace',side_effect=replace):knowledge_manager.atomic(path,'{"valid":true}')
        self.assertEqual(len(calls),2);self.assertEqual(json.loads(path.read_text())['valid'],True)
    def test_weekly_refresh_only_unreviews_changed_knowledge(self):
        self.k.record(self.item());self.k.record(self.item('test-pending','待核实'));p=self.k.weekly_prepare(True)
        self.k.weekly_apply({'planId':p['planId'],'operationId':'first','reviewedKnowledgeIds':['test-active','test-pending'],'relations':[]})
        item=self.item('test-pending','待核实');item['summary']='新的归纳';self.k.record(item)
        updated=self.k.weekly_prepare(True,refresh=True)
        self.assertIn('test-active',updated['reviewedKnowledgeIds']);self.assertNotIn('test-pending',updated['reviewedKnowledgeIds']);self.assertEqual(updated['snapshotRevision'],2)
    def test_changed_source_alert_returns_only_for_new_evidence(self):
        self.k.record(self.item());self.source.write_text('# 第一次变化\n',encoding='utf-8');s=self.context()['suggestion']
        self.k.feedback({'eventId':'shown-source','taskId':'task-1','businessWorkspace':str(self.other),'knowledgeId':s['knowledgeId'],'knowledgeVersion':s['knowledgeVersion'],'suggestionId':s['id'],'action':'shown','sourceRef':self.reference('assistant_message')})
        self.assertIsNone(self.context()['suggestion'])
        self.source.write_text('# 第二次变化\n',encoding='utf-8');new=self.context()['suggestion'];self.assertIsNotNone(new);self.assertNotEqual(s['id'],new['id'])
    def test_missed_friday_catchup_keeps_friday_cadence(self):
        self.write_json(self.k.runtime/'weekly-state.json',{'firstDueDate':'2026-10-16','lastCompletedAt':None})
        p=self.k.weekly_prepare(as_of='2026-10-19');self.assertEqual(p['planId'],'2026-W42')
        self.write_json(self.k.runtime/'weekly-state.json',{'firstDueDate':'2026-10-16','lastCompletedAt':'2026-10-19T18:00:00+08:00'})
        p=self.k.weekly_prepare(as_of='2026-10-23');self.assertNotEqual(p['status'],'not_due');self.assertEqual(p['planId'],'2026-W43')
    def test_refresh_collects_new_relations_even_without_meaning_change(self):
        self.k.record(self.item());self.k.record(self.item('test-pending','待核实'));p=self.k.weekly_prepare(True)
        x=self.item('test-pending','待核实');x['related']=['test-active'];self.k.record(x)
        p=self.k.weekly_prepare(True,refresh=True);self.assertEqual(len(p['candidateSnapshot']),1)
    def test_partial_weekly_does_not_process_unhandled_candidates(self):
        self.k.record(self.item());x=self.item('test-pending','待核实');x['related']=['test-active'];self.k.record(x);p=self.k.weekly_prepare(True)
        self.k.weekly_apply({'planId':p['planId'],'operationId':'partial','reviewedKnowledgeIds':['test-active'],'relations':[]})
        candidates=json.loads((self.k.runtime/'relation-candidates.json').read_text(encoding='utf-8'))
        self.assertEqual(next(iter(candidates.values()))['status'],'pending')
    def test_stale_relation_does_not_force_daily_graph_edits(self):
        self.k.record(self.item());self.k.record(self.item('test-pending','待核实'));p=self.k.weekly_prepare(True)
        self.k.weekly_apply({'planId':p['planId'],'operationId':'links','reviewedKnowledgeIds':['test-active','test-pending'],'relations':[self.relation()],'complete':True})
        self.source.write_text('# 来源变化\n',encoding='utf-8');r=self.k.verify()
        self.assertTrue(r['valid']);self.assertTrue(r['relationWarnings']);self.assertEqual(self.context()['reusableKnowledge'],[])

if __name__=='__main__':unittest.main(verbosity=2)
