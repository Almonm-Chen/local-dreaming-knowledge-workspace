import sys,json,tempfile,hashlib,os,zipfile,unittest
from pathlib import Path
sys.path.insert(0,r'X:/demo\HRDEMO-Feishu-HR-Workspace\scripts')
from knowledge_manager import Knowledge

class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'workspace';self.root.mkdir()
        self.k=Knowledge(self.root)
        for name in ['01_待整理','02_工作方法','03_模板索引','04_案例经验','05_问题解决','06_历史版本']:
            (self.k.vault/name).mkdir(parents=True,exist_ok=True)
        self.source=self.root/'templates'/'source.md';self.source.parent.mkdir()
        self.source.write_text('# 沟通方法\n用户确认：采用这个表达。\n',encoding='utf-8')
    def tearDown(self):self.tmp.cleanup()
    def item(self,status='待核实'):
        d={'id':'test-note','title':'沟通方法','summary':'仅复用表达方式','scope':'同类记录','exceptions':'不复制事实',
           'sources':[{'path':str(self.source),'sha256':hashlib.sha256(self.source.read_bytes()).hexdigest()}],
           'status':status,'category':'方法'}
        if status=='可复用':d['confirmation']={'path':str(self.source),'quote':'用户确认：采用这个表达。','reference':'测试真实来源'}
        return d
    def test_repeat_and_duplicate_content(self):
        a=self.k.scan();self.assertEqual(a['changedFiles'],1)
        self.assertEqual(self.k.scan()['changedFiles'],0)
        (self.source.parent/'copy.md').write_bytes(self.source.read_bytes())
        b=self.k.scan();self.assertEqual(b['distinctContents'],1);self.assertEqual(self.k.queue()['totalPendingCurrent'],1)
    def test_missing_run_and_restored_mtime(self):
        self.k.scan();st=self.source.stat()
        self.source.write_text('# 新方法\n晚到的修订。\n',encoding='utf-8');os.utime(self.source,ns=(st.st_atime_ns,st.st_mtime_ns))
        self.assertEqual(self.k.scan()['changedFiles'],1)
    def test_pending_never_auto_active(self):
        self.k.scan();self.k.record(self.item())
        self.assertEqual(self.k.search('沟通')['results'],[])
        self.assertFalse(self.k.search('沟通',True)['results'][0]['usableAsReference'])
    def test_confirmation_and_stale_sources(self):
        self.k.scan();bad=self.item('可复用');bad['confirmation']['quote']='不存在的认可'
        with self.assertRaises(ValueError):self.k.record(bad)
        self.k.record(self.item('可复用'));self.assertTrue(self.k.search('沟通')['results'][0]['usableAsReference'])
        self.source.write_text('# 沟通方法\n已修改\n',encoding='utf-8')
        self.assertFalse(self.k.search('沟通')['results'][0]['usableAsReference'])
    def test_checkpoint_and_completion_requires_note(self):
        first=self.k.scan(seconds=0);self.assertEqual(first['status'],'partial')
        self.k.scan();q=self.k.queue()['items'][0]['id']
        with self.assertRaises(ValueError):self.k.finish([q],'synthesized','不能假报提炼')
        self.k.record(self.item());self.k.finish([q],'synthesized','保存真实来源知识')
        self.assertEqual(self.k.queue()['totalPendingCurrent'],0)
    def test_updates_keep_history_and_backup(self):
        self.k.scan();item=self.item();self.k.record(item);item['summary']='修订后的表达';self.k.record(item)
        self.assertEqual(len(list((self.k.vault/'06_历史版本').glob('*.md'))),1)
        self.k.config['backupRoot']=str(Path(self.tmp.name)/'backups')
        result=self.k.backup()
        with zipfile.ZipFile(result['path']) as z:
            self.assertIsNone(z.testzip());self.assertIn('runtime/state.json',z.namelist())
    def test_allowlist_skips_credentials(self):
        secret=self.root/'runner-data'/'feishu-drive-oauth'/'secret.md';secret.parent.mkdir(parents=True);secret.write_text('secret')
        self.k.scan();self.assertNotIn(str(secret),self.k.state()['sources'])
    def test_rule_suggestion_cannot_become_rule(self):
        self.k.scan();item=self.item('可复用');item['category']='规则建议'
        with self.assertRaises(ValueError):self.k.record(item)
    def test_obsidian_yaml_rewrite_remains_searchable(self):
        self.k.scan();result=self.k.record(self.item('可复用'));p=Path(result['path'])
        text=p.read_text(encoding='utf-8');sha=self.item()['sources'][0]['sha256']
        text=text.replace('status: "可复用"','status: 可复用').replace('source_hashes: ["'+sha+'"]','source_hashes:\n  - '+sha)
        p.write_text(text,encoding='utf-8')
        self.assertTrue(self.k.search('沟通')['results'][0]['usableAsReference'])

if __name__=='__main__':unittest.main(verbosity=2)
