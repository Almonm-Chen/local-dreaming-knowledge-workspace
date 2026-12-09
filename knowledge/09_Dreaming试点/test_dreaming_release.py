import contextlib
import copy
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dreaming_incremental as d

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pilot = self.root / "knowledge" / "09_Dreaming"
        self.releases = self.pilot / "releases"
        self.entry = self.pilot / "entry.md"
        self.config = self.pilot / "sources.json"
        p = patch.multiple(d, ROOT=self.root, PILOT=self.pilot, RELEASES=self.releases, ENTRY=self.entry, CONFIG=self.config)
        p.start()
        self.addCleanup(p.stop)
        self.baseline = "20261209T000000Z-000001"
        old = self.releases / self.baseline
        old.mkdir(parents=True)
        srcs = self.root / "templates"
        srcs.mkdir()
        self.src = srcs / "method.md"
        self.src.write_text("version one", encoding="utf-8")
        self.item = {"id":"test-doc", "path":"templates/method.md", "label":"Method","kind":"reference","topics":["hr-match"]}
        self.write_sources()
        self.initial_items = {t: {"id":t, "entries":[]} for t in d.NAMES}
        self.initial_items["hr-match"] = self.proposal()["topics"][0]
        for t,title in d.NAMES.items():
            (old / (title+".md")).write_text(d.render(self.initial_items[t],d.snapshot()),encoding="utf-8")
        d.write_json(old/"release.json", {"release":self.baseline,"items":self.initial_items,"sources":d.snapshot()})
        self.entry.write_text("版本："+self.baseline+"\n",encoding="utf-8")
        self.receipt = self.pilot / "batch.json"
        self.draft = self.pilot / "draft.json"

    def write_sources(self):
        d.write_json(self.config, {"sources":[self.item]})

    def proposal(self, sid="test-doc"):
        return {"topics":[{"id":"hr-match","entries":[{"title":"Test method","summary":"Synthetic only","scope":"Test","source_ids":[sid]}]}]}

    def commit(self, proposal=None, refresh=True):
        if refresh:
            d.write_json(self.receipt,d.plan())
            d.write_json(self.draft,proposal if proposal is not None else self.proposal())
        with contextlib.redirect_stdout(io.StringIO()):
            d.publish(self.receipt,self.draft)

    def lookup(self):
        import json
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            d.lookup("interview-card")
        return json.loads(out.getvalue())

    def test_01_no_changes(self):
        self.assertEqual(d.plan()["changes"],{})
        self.assertEqual(self.lookup()["status"],"available")

    def test_02_changed_only_related_and_retry(self):
        old,_=d.current()
        self.src.write_text("revision 2",encoding="utf-8")
        self.assertEqual(d.plan()["affected"],["hr-match"])
        self.commit()
        current, manifest=d.current()
        self.assertEqual(manifest["regenerated"],["hr-match"])
        for t in ("prescreen","role-scope"):
            f=d.NAMES[t]+".md"
            self.assertEqual((old/f).read_bytes(),(current/f).read_bytes())
        with self.assertRaises(ValueError):
            self.commit(refresh=False)
        self.assertEqual(d.current()[0],current)

    def test_03_withdrawal_blocks_lookup_and_old_citation(self):
        self.src.unlink()
        self.assertEqual(d.plan()["changes"],{"test-doc":"withdrawn"})
        ans=self.lookup()
        self.assertEqual(ans["status"],"source_changed")
        self.assertNotIn("content",ans)
        with self.assertRaises(ValueError):
            self.commit()
        self.commit({"topics":[{"id":"hr-match","entries":[]}]})
        self.assertEqual(self.lookup()["status"],"empty")

    def test_04_failure_before_switch_keeps_release_and_retries(self):
        self.src.write_text("revision",encoding="utf-8")
        try:
            with patch.object(d.os,"replace",side_effect=OSError("simulated commit interruption")):
                self.commit()
        except OSError:
            pass
        else:
            self.fail("failure did not occur")
        self.assertEqual(d.current()[1]["release"],self.baseline)
        self.assertEqual(d.plan()["changes"],{"test-doc":"changed"})
        self.commit(refresh=False)
        self.assertNotEqual(d.current()[1]["release"],self.baseline)

    def test_05_source_changes_during_publish(self):
        self.src.write_text("prepared",encoding="utf-8")
        count=[0]
        original=d.plan
        def drift():
            count[0]+=1
            if count[0]==3:
                self.src.write_text("changed in flight",encoding="utf-8")
            return original()
        with patch.object(d,"plan",side_effect=drift):
            with self.assertRaisesRegex(ValueError,"发布前"):
                self.commit()
        self.assertEqual(d.current()[1]["release"],self.baseline)
        self.commit()

    def test_06_delayed_completion_and_conversation_dedup(self):
        f=self.pilot/"input.json"
        x={"session_id":"synthetic","revision":"v1","status":"running","scope":"method-only",
           "reference":"codex://threads/synthetic","topics":["hr-match"],"summary":"Synthetic method"}
        d.write_json(f,x)
        with self.assertRaises(ValueError):
            d.intake(f)
        self.assertEqual(d.plan()["changes"],{})
        x["status"]="completed"
        d.write_json(f,x)
        with contextlib.redirect_stdout(io.StringIO()):
            d.intake(f)
            d.intake(f)
        self.assertEqual(d.plan()["changes"],{"conversation-synthetic":"added"})
        self.commit(self.proposal("conversation-synthetic"))
        self.assertEqual(d.plan()["changes"],{})

    def test_07_source_rename_uses_same_id(self):
        target=self.src.with_name("renamed.md")
        self.src.rename(target)
        self.item["path"]="templates/renamed.md"
        self.write_sources()
        self.assertEqual(d.plan()["changes"],{"test-doc":"changed"})
        self.commit()

    def test_08_legacy_publisher_cannot_repoint(self):
        import dreaming
        with patch.object(dreaming,"PILOT",self.pilot):
            (self.pilot/"Dreaming试点入口.md").write_text("active",encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"Existing release"):
                dreaming.publish(self.receipt,self.draft)

if __name__ == "__main__":
    unittest.main(verbosity=2)
