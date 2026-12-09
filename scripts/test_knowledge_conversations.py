import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from knowledge_manager import Knowledge


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.root = self.base/'primary'
        self.root.mkdir()
        self.k = Knowledge(self.root)
        self.k.runtime.mkdir(parents=True)
        self.k.config = {'backupRoot': str(self.base/'backups'), 'sourceWorkspaces': []}

    def tearDown(self):
        self.temp.cleanup()

    def session(self, tid, cwd=None, archived=False):
        base = self.base/'codex-home'
        folder = base/('archived_sessions' if archived else 'sessions')/'2026'/'10'/'21'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder/f'rollout-2026-10-21T10-00-00-{tid}.jsonl'
        header = {'type': 'session_meta', 'payload': {'id': tid, 'cwd': str(cwd or self.root)}}
        user = {'type':'event_msg','payload':{'type':'item_completed','turn_id':'turn-1','item':{
            'id':'user-1','type':'UserMessage','content':[{'type':'text','text':'这个限制来自旧稿，请按现行手册回查。'}]}}}
        answer = {'type':'event_msg','payload':{'type':'item_completed','turn_id':'turn-1','item':{
            'id':'answer-1','type':'AgentMessage','phase':'final_answer','content':[{'type':'text','text':'已回查现行来源。'}]}}}
        path.write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in (header,{'type':'event_msg','payload':{'secret':'must not be copied'}},user,answer))+'\n', encoding='utf-8')
        self.k.config['conversationSessionRoots'] = [str(base)]
        return path

    def test_metadata_only_discovery_and_archived(self):
        a = '00000000-0000-4000-8000-8f0b32e410da'
        b = '00000000-0000-4000-8000-bc632c4bc193'
        self.session(a)
        self.session(b, self.base/'unrelated', archived=True)
        result = self.k.conversation_discover(30)
        self.assertEqual(result['discovered'], 2)
        self.assertEqual(result['eligible'], 1)
        self.assertEqual(self.k.conversation_queue()['items'][0]['threadId'], a)
        content = (self.k.runtime/'conversations.json').read_text(encoding='utf-8')
        self.assertNotIn('must not be copied', content)
        self.assertEqual(self.k.conversation_status()['sourceCandidates'], 0)

    def test_review_requires_original_user_message_and_is_idempotent(self):
        tid = '00000000-0000-4000-8000-8f0b32e410da'
        self.session(tid)
        self.k.conversation_discover(30)
        record = {'threadId':tid, 'verificationMethod':'codex_read_thread', 'status':'reviewed', 'readThreadHasMore':False,
                  'reviewedTurnIds':['turn-1'], 'candidates':[{'kind':'explicit_correction',
                  'turnId':'turn-1', 'userMessageId':'user-1', 'userQuote':'这个限制来自旧稿，请按现行手册回查。',
                  'finalAnswerMessageId':'answer-1', 'finalAnswerQuote':'已回查现行来源。',
                  'explicitBasis':'用户明确要求回查现行手册', 'topic':'旧稿口径'}]}
        self.assertEqual(self.k.conversation_review(record)['newCandidates'], 1)
        self.assertEqual(self.k.conversation_review(record)['newCandidates'], 0)
        self.assertEqual(self.k.conversation_status()['sourceCandidates'], 1)
        note = next((self.root/'runner-data'/'knowledge-task-records'/'conversations').glob('*.md'))
        self.assertIn('user-1', note.read_text(encoding='utf-8'))
        self.assertNotIn('可复用', note.read_text(encoding='utf-8'))

    def test_ai_inference_cannot_be_approved_and_sensitive_excerpt_rejected(self):
        tid = '00000000-0000-4000-8000-8f0b32e410da'
        self.session(tid)
        self.k.conversation_discover(30)
        base = {'threadId':tid, 'verificationMethod':'codex_read_thread', 'status':'partial',
                'reviewedTurnIds':['turn-1'], 'candidates':[{'kind':'ai_inference',
                'turnId':'turn-1', 'userMessageId':'user-1', 'userQuote':'整理这个方法', 'status':'可复用'}]}
        with self.assertRaises(ValueError): self.k.conversation_review(base)
        base['candidates'][0]['status']='待核实'
        base['candidates'][0]['userQuote']='邮箱 demo@example.invalid'
        with self.assertRaises(ValueError): self.k.conversation_review(base)
        self.assertEqual(self.k.conversation_status()['sourceCandidates'], 0)

    def test_compressed_rollout_preserves_message_validation(self):
        from compression import zstd
        tid = '00000000-0000-4000-8000-8f0b32e410da'
        path = self.session(tid)
        self.k.conversation_discover(30)
        compressed = Path(str(path) + '.zst')
        compressed.write_bytes(zstd.compress(path.read_bytes()))
        path.unlink()
        thread = self.k._conversation_state()['threads'][tid]
        self.assertEqual(self.k._check_conversation_message(
            thread, 'turn-1', 'user-1', '请按现行手册回查。',
            'answer-1', '已回查现行来源。'), 'local_message_match')
        with self.assertRaisesRegex(ValueError, '原消息或最终答复不一致'):
            self.k._check_conversation_message(
                thread, 'turn-1', 'user-1', '原文中没有的纠正', None, '')
        with self.assertRaisesRegex(ValueError, '原消息或最终答复不一致'):
            self.k._check_conversation_message(
                thread, 'another-turn', 'user-1', '请按现行手册回查。', None, '')
        self.assertFalse(path.exists())
        self.assertFalse((self.root/'runner-data'/'knowledge-task-records').exists())

    def test_compressed_rollout_rejects_wrong_identity_and_outside_root(self):
        from compression import zstd
        tid = '00000000-0000-4000-8000-8f0b32e410da'
        path = self.session(tid)
        self.k.conversation_discover(30)
        thread = self.k._conversation_state()['threads'][tid]
        data = path.read_text(encoding='utf-8').replace(tid, '00000000-0000-4000-8000-bc632c4bc193')
        Path(str(path) + '.zst').write_bytes(zstd.compress(data.encode('utf-8')))
        path.unlink()
        with self.assertRaisesRegex(ValueError, '压缩会话身份不一致'):
            self.k._check_conversation_message(thread, 'turn-1', 'user-1', '请按现行手册回查。', None, '')
        outside = self.base/'outside.jsonl'
        Path(str(outside) + '.zst').write_bytes(zstd.compress(data.encode('utf-8')))
        with self.assertRaisesRegex(ValueError, '来源失效'):
            self.k._check_conversation_message({**thread, 'sessionPath':str(outside)},
                'turn-1', 'user-1', '请按现行手册回查。', None, '')

    def test_acknowledgment_requires_explicit_basis_and_does_not_promote_knowledge(self):
        tid = '00000000-0000-4000-8000-8f0b32e410da'
        self.session(tid)
        self.k.conversation_discover(30)
        data = {'threadId':tid,'verificationMethod':'codex_read_thread','status':'partial',
                'reviewedTurnIds':['turn-1'],'candidates':[{'kind':'explicit_acknowledgment',
                'turnId':'turn-1','userMessageId':'user-1','userQuote':'请按现行手册回查。',
                'finalAnswerMessageId':'answer-1','finalAnswerQuote':'已回查现行来源。'}]}
        with self.assertRaises(ValueError): self.k.conversation_review(data)
        data['candidates'][0]['explicitBasis']='用户明确要求回查现行手册'
        self.assertEqual(self.k.conversation_review(data)['newCandidates'],1)
        self.assertEqual(self.k.conversation_status()['sourceCandidates'],1)
        self.assertEqual(self.k._records(), {})

    def test_reviewed_requires_complete_page_boundary(self):
        tid = '00000000-0000-4000-8000-8f0b32e410da'
        self.session(tid)
        self.k.conversation_discover(30)
        data = {'threadId':tid,'verificationMethod':'codex_read_thread','status':'reviewed',
                'reviewedTurnIds':['turn-1'],'candidates':[]}
        with self.assertRaises(ValueError): self.k.conversation_review(data)
        data['readThreadHasMore']=False
        self.assertEqual(self.k.conversation_review(data)['status'],'reviewed')

    def test_backup_restores_candidate_state_and_note(self):
        tid = '00000000-0000-4000-8000-8f0b32e410da'
        self.session(tid)
        self.k.conversation_discover(30)
        self.k.conversation_review({'threadId':tid,'verificationMethod':'codex_read_thread','status':'partial',
            'reviewedTurnIds':['turn-1'],'candidates':[{'kind':'explicit_correction','turnId':'turn-1',
            'userMessageId':'user-1','userQuote':'请按现行手册回查。','explicitBasis':'用户明确纠正'}]})
        archive = self.k.backup()['path']
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            self.assertIn('runtime/conversations.json', names)
            self.assertIn('scripts/knowledge_conversations.py', names)
            self.assertEqual(len([x for x in names if x.startswith('task-records/conversations/')]), 1)
            self.assertIn('user-1', z.read('runtime/conversations.json').decode('utf-8'))

    def test_same_excerpt_in_two_threads_is_not_independent_support(self):
        first = '00000000-0000-4000-8000-8f0b32e410da'
        second = '00000000-0000-4000-8000-bc632c4bc193'
        self.session(first)
        self.session(second)
        self.k.conversation_discover(30)
        for tid in (first,second):
            self.k.conversation_review({'threadId':tid,'verificationMethod':'codex_read_thread',
                'status':'partial','reviewedTurnIds':['turn-1'], 'candidates':[{'kind':'explicit_correction',
                'turnId':'turn-1','userMessageId':'user-1','userQuote':'请按现行手册回查。',
                'explicitBasis':'用户明确纠正'}]})
        status = self.k.conversation_status()
        self.assertEqual(status['sourceCandidates'], 2)
        self.assertEqual(status['distinctExcerptGroups'], 1)
        candidates = list(self.k._conversation_state()['candidates'].values())
        self.assertEqual(candidates[1]['duplicateOf'], candidates[0]['id'])

    def test_scope_overlap_and_inaccessible_gap(self):
        tid = '00000000-0000-4000-8000-8f0b32e410da'
        self.session(tid)
        self.k.conversation_discover(30)
        with self.assertRaises(ValueError):
            self.k.conversation_review({'threadId':tid,'verificationMethod':'codex_read_thread','status':'inaccessible'})
        self.k.conversation_review({'threadId':tid,'verificationMethod':'codex_read_thread',
                                    'status':'inaccessible','gap':'Codex接口无法读取原消息'})
        self.assertEqual(self.k.conversation_status()['inaccessibleThreads'], 1)
        self.k.config['sourceWorkspaces'].append({'id':'parent','root':r'X:/demo'})
        parent = self.k._conversation_scope({'cwd':r'X:/demo','title':'排查邮箱登录'})
        self.assertEqual(parent, 'needs_scope')
        self.assertEqual(self.k._conversation_scope({'cwd':r'X:/demo','title':'AR80371招聘手册'}), 'eligible')


if __name__ == '__main__':
    unittest.main()
