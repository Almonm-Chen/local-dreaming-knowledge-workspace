import copy,json,sys,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
import test_knowledge_extensions as fixtures

class ReliabilityTests(unittest.TestCase):
    setUp=fixtures.ExtensionTests.setUp
    tearDown=fixtures.ExtensionTests.tearDown
    write_json=fixtures.ExtensionTests.write_json
    item=fixtures.ExtensionTests.item
    reference=fixtures.ExtensionTests.reference
    context=fixtures.ExtensionTests.context
    relation=fixtures.ExtensionTests.relation

    def seed(self):
        self.k.record(self.item());r=self.k._records()['test-active']
        self.refs=[{'knowledgeId':'test-active','knowledgeVersion':r['knowledgeVersion']}]
        return r
    def event(self,kind='knowledge_applied',event_id='use-1'):
        return {'eventId':event_id,'taskId':'task-1','businessWorkspace':str(self.other),'stage':'task_end','kind':kind,
                'summary':'仅测试夹具，非真实业务反馈','knowledgeRefs':self.refs,'scenario':'hr_record',
                'sourceRef':self.reference('assistant_message'),'applicationStep':'draft','outputs':self.item()['sources']}
    def observation(self,event_id='observe-1',**kwargs):
        d=self.event('result_observed',event_id);d.update(observationType='artifact_modified');d.update(kwargs);return d
    def test_applied_requires_output_and_known_version(self):
        self.seed();d=self.event();d.pop('outputs')
        with self.assertRaises(ValueError):self.k.capture(d)
        d=self.event();d['knowledgeRefs']=[{'knowledgeId':'test-active','knowledgeVersion':'invented'}]
        with self.assertRaises(ValueError):self.k.capture(d)
    def test_duplicate_applications_not_evidence(self):
        self.seed();d=self.event();self.k.capture(d);self.k.capture(d);d['eventId']='use-2';self.k.capture(d)
        a=self.k.assess()['items'][0];self.assertEqual(a['actualApplications'],1);self.assertEqual(a['tasksWithoutExplicitFeedback'],1)
        self.assertEqual(a['effectConclusion'],'尚不足以评价');self.assertEqual(self.k._records()['test-active']['status'],'可复用')
    def test_storage_and_modification_cannot_claim_effect(self):
        self.seed()
        for kind in ('technical_check','artifact_modified','unknown'):
            with self.assertRaises(ValueError):self.k.capture(self.observation(observationType=kind,effect='help_reported'))
        self.k.capture(self.observation());self.assertEqual(self.k.assess()['items'][0]['effectConclusion'],'尚不足以评价')
    def test_explicit_effect_needs_user_attribution(self):
        self.seed();d=self.observation(observationType='explicit_user_evaluation',effect='help_reported',sourceRef=self.reference())
        with self.assertRaises(ValueError):self.k.capture(d)
        d['attributionRef']=self.reference();self.k.capture(d)
        self.assertEqual(self.k.assess()['items'][0]['userReportedEffects']['helpReported'],1)
    def test_historical_event_does_not_transfer(self):
        self.seed();old=self.refs;d=self.item('test-active','待核实');d['summary']='新版本推论';self.k.record(d)
        self.k.capture(self.event());a=self.k.assess()['items'][0]
        self.assertEqual(a['actualApplications'],0);self.assertEqual(a['historicalEvents'],1);self.assertEqual(a['status'],'待核实')
    def test_scope_correction_blocks_only_matching_scope(self):
        self.seed();self.k.capture(self.observation(observationType='explicit_correction',correctionType='scope_error',sourceRef=self.reference(),
          correctionScope={'businessWorkspace':str(self.other),'scenario':'hr_record'}))
        self.assertFalse(self.context(scenario='hr_record')['reusableKnowledge'])
        self.assertTrue(self.context(scenario='other')['reusableKnowledge'])
        self.assertFalse(self.context()['reusableKnowledge']) # no scenario must not bypass correction
    def test_unclassified_and_preference_do_not_block(self):
        self.seed()
        for index,typ in enumerate(('unclassified','expression_preference')):
            self.k.capture(self.observation(str(index),observationType='explicit_correction',correctionType=typ,sourceRef=self.reference()))
        self.assertTrue(self.context()['reusableKnowledge'])
    def test_rejection_not_fact_disproof(self):
        r=self.seed();self.k.feedback({'eventId':'reject','taskId':'task-1','businessWorkspace':str(self.other),'knowledgeId':'test-active',
          'knowledgeVersion':r['knowledgeVersion'],'action':'rejected','sourceRef':self.reference()})
        self.assertTrue(self.context()['reusableKnowledge'])
    def test_existing_feedback_scoped_correction_immediately_blocks(self):
        r=self.seed();self.k.feedback({'eventId':'fix-feedback','taskId':'task-1','businessWorkspace':str(self.other),'knowledgeId':'test-active',
         'knowledgeVersion':r['knowledgeVersion'],'action':'corrected','sourceRef':self.reference(),'scenario':'hr_record','correctionType':'scope_error',
         'correctionScope':{'businessWorkspace':str(self.other),'scenario':'hr_record'}})
        self.assertFalse(self.context(scenario='hr_record')['reusableKnowledge']);self.assertTrue(self.context(scenario='other')['reusableKnowledge'])
        self.assertEqual(self.k.assess()['items'][0]['corrections'][0]['eventId'],'feedback:fix-feedback')
    def test_legacy_unscoped_feedback_visible_without_global_block(self):
        r=self.seed();self.k.feedback({'eventId':'fix-feedback','taskId':'task-1','businessWorkspace':str(self.other),'knowledgeId':'test-active',
         'knowledgeVersion':r['knowledgeVersion'],'action':'corrected','sourceRef':self.reference()})
        self.assertTrue(self.context()['reusableKnowledge']);self.assertEqual(self.k.assess()['items'][0]['corrections'][0]['type'],'unclassified')
    def test_scoped_review_restores_without_approval(self):
        self.seed();scope={'businessWorkspace':str(self.other),'scenario':'hr_record'}
        self.k.capture(self.observation(observationType='explicit_correction',correctionType='scope_error',sourceRef=self.reference(),correctionScope=scope))
        review=self.event('knowledge_review','review-1');review.update(sources=self.item()['sources'],resolvedEventIds=['observe-1'],reviewScope=scope,sourceRef=self.reference())
        self.k.capture(review);self.assertTrue(self.context(scenario='hr_record')['reusableKnowledge'])
        self.assertEqual(self.k._records()['test-active']['status'],'可复用')
    def test_review_requires_all_current_sources(self):
        self.seed();d=self.event('knowledge_review','review-1')
        with self.assertRaises(ValueError):self.k.capture(d)
    def test_expiry_and_supersession_apply_to_context_and_search(self):
        self.seed();d=self.item();d['validity']={'validUntil':'2000-01-01','sourceRef':{'path':str(self.source),'kind':'artifact','reference':'hypothetical fixture','quote':'用户确认：采用三部分记录。'}}
        self.k.record(d);self.assertFalse(self.context()['reusableKnowledge']);self.assertFalse(self.k.search('沟通')['results'][0]['usableAsReference'])
        self.assertEqual(self.k._records()['test-active']['status'],'可复用')
    def test_no_expiry_by_age_or_use(self):
        self.seed();self.assertTrue(self.context()['reusableKnowledge']);self.assertIsNone(self.k.assess()['items'][0]['lastReviewedAt'])
    def test_topic_alone_does_not_suggest(self):
        self.k.record(self.item('test-pending','待核实'))
        self.assertIsNone(self.context(issue=None)['suggestion']);self.assertIsNotNone(self.context()['suggestion'])
    def test_assess_readonly_and_semantic_version_unchanged(self):
        r=self.seed();before={str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.k.assess();self.assertEqual(before,{str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        self.k.assess(save=True);self.assertEqual(r['knowledgeVersion'],self.k._version(r,Path(r['path']).read_text(encoding='utf-8')))
        self.assertIsNone(self.k.assess()['items'][0]['lastReviewedAt'])
    def test_aliases_do_not_add_support(self):
        self.seed();(self.other/'copy.md').write_bytes(self.source.read_bytes());self.k.scan();a=self.k.assess()['items'][0]
        self.assertEqual(a['sourceContentGroups'],1);self.assertEqual(a['sourceLocations'],2);self.assertTrue(a['evidenceIndependence'].startswith('未知'))
    def test_observation_correction_append_only(self):
        self.seed();d=self.observation();self.k.capture(d);d2=self.observation('observe-2',supersedesEventId='observe-1',observationType='unknown');self.k.capture(d2)
        self.assertEqual(len(self.k._events()['captures']),2);self.assertEqual(self.k.assess()['items'][0]['observations']['artifact_modified'],0)
    def test_migration_idempotent_no_false_review(self):
        self.seed();self.k.migrate_reliability();before=(self.k.runtime/'reliability.json').read_bytes();self.k.migrate_reliability()
        self.assertEqual(before,(self.k.runtime/'reliability.json').read_bytes());self.assertIsNone(self.k.assess()['items'][0]['lastReviewedAt'])
    def test_evaluation_resume_skip_and_source_change_pending(self):
        self.seed();binding={'path':str(self.source),'sha256':self.item()['sources'][0]['sha256'],'quote':'用户确认：采用三部分记录。'}
        case={'id':'case-1','category':'correct','dependencyIds':['test-active'],'sourceBindings':[binding],
          'input':{'intent':'电话面评','stage':'before_save'},'expected':{'requiredIds':['test-active'],'suggestionKind':None},'semanticReview':{'status':'reviewed_by_current_codex','basis':'隔离测试，预期来自夹具中的明确认可'}}
        self.write_json(self.k.runtime/'evaluation-suite.json',{'cases':[case]});before=self.k._events()
        self.assertEqual(self.k.evaluate(seconds=0)['status'],'partial');self.assertEqual(self.k.evaluate()['counts']['passed'],1)
        self.assertEqual(self.k.evaluate()['executedIds'],[]);self.assertEqual(self.k._events(),before)
        self.k.assess(save=True);self.assertEqual(self.k.evaluate()['executedIds'],[])
        self.assertEqual(self.k.evaluate(seconds=0,full=True)['status'],'partial')
        self.assertEqual(self.k.evaluate()['executedIds'],['case-1'])
        self.source.write_text('# 已变来源',encoding='utf-8');self.assertEqual(self.k.evaluate()['counts']['pending'],1)
    def test_counterexample_relation_not_used_as_support(self):
        self.seed();pending=self.item('test-pending','待核实');pending.update(title='独特入口',topics=['独特'],aliases=['独特入口']);self.k.record(pending)
        plan=self.k.weekly_prepare(rehearsal=True);rel=self.relation();rel['type']='冲突／反例'
        self.k.weekly_apply({'planId':plan['planId'],'operationId':'counterexample','reviewedKnowledgeIds':['test-active','test-pending'],'relations':[rel],'complete':True})
        c=self.context(intent='独特入口',issue=None);self.assertEqual(c['reusableKnowledge'],[])
    def test_backup_includes_reliability(self):
        self.seed();self.k.assess(save=True);b=self.k.backup()
        with zipfile.ZipFile(b['path']) as z:
            self.assertIn('scripts/knowledge_reliability.py',z.namelist());self.assertIn('runtime/reliability.json',z.namelist());self.assertIsNone(z.testzip())
    def test_duplicate_feedback_evidence_not_multiple_support(self):
        self.seed();d=self.observation(observationType='explicit_user_evaluation',effect='help_reported',sourceRef=self.reference(),attributionRef=self.reference())
        self.k.capture(d);d['eventId']='second-id';self.k.capture(d)
        self.assertEqual(self.k.assess()['items'][0]['userReportedEffects']['helpReported'],1)
    def test_ai_review_cannot_lift_explicit_correction(self):
        self.seed();scope={'businessWorkspace':str(self.other),'scenario':'hr_record'}
        self.k.capture(self.observation(observationType='explicit_correction',correctionType='scope_error',sourceRef=self.reference(),correctionScope=scope))
        d=self.event('knowledge_review','ai-review');d.update(sources=self.item()['sources'],resolvedEventIds=['observe-1'],reviewScope=scope)
        with self.assertRaises(ValueError):self.k.capture(d)
    def test_explicit_replacement_and_changed_validity_source(self):
        self.seed();self.k.record(self.item('new-template','待核实'));d=self.item()
        d['validity']={'supersededBy':'new-template','sourceRef':{'path':str(self.source),'kind':'artifact','reference':'fixture only','quote':'用户确认：采用三部分记录。'}}
        self.k.record(d);self.assertFalse(self.context()['reusableKnowledge'])
        self.source.write_text(self.source.read_text(encoding='utf-8')+'新版本',encoding='utf-8');self.k.scan()
        self.assertIn('validity_source_needs_review',self.k._applicability('test-active',{'businessWorkspace':str(self.other)})['reasons'])
    def test_unclear_semantics_not_automatic_pass(self):
        self.seed();case={'id':'unclear','category':'unknown','dependencyIds':['test-active'],
          'sourceBindings':[{'path':str(self.source),'sha256':self.item()['sources'][0]['sha256'],'quote':'用户确认：采用三部分记录。'}],
          'input':{'intent':'电话面评','stage':'before_draft'},'expected':{'requiredIds':['test-active']}}
        r=self.k._evaluation_case(case);self.assertEqual(r['programStatus'],'passed');self.assertEqual(r['status'],'pending')
    def test_pending_knowledge_cannot_supply_expected_answer(self):
        self.seed();self.k.record(self.item('test-active','待核实'))
        case={'id':'pending','dependencyIds':['test-active'],'sourceBindings':[{'path':str(self.source),'sha256':self.item()['sources'][0]['sha256'],'quote':'用户确认：采用三部分记录。'}],
          'input':{'intent':'电话面评'},'expected':{'requiredIds':['test-active']}}
        self.assertEqual(self.k._evaluation_case(case)['status'],'pending')

if __name__=='__main__':unittest.main(verbosity=2)
