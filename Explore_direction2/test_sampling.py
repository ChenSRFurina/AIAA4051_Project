"""Regression checks for Option B's selection boundary and exact B fallback."""
import json
from pathlib import Path
import tempfile
import unittest

from run import DisagreementFeedback
from baseline.budget import ByteCounter
from baseline.feedback import BaselineFeedback


class SamplingTests(unittest.TestCase):
    def setUp(self):
        self.ids=[str(i) for i in range(8)]
        self.items=[{"id":q,"question":"Question "+q,"answers":["value "+q]} for q in self.ids]
        self.parent=[{"id":q,"dataset":"searchqa","split":"train","condition":"D","cached":False,"round":1,
                      "visible_context_hash":"context-"+q,"hard":0,"em":0,"error":"","provider_refusal":False}
                     for q in self.ids]
        self.sibling=[dict(r) for r in self.parent]
        self.method=DisagreementFeedback(self.ids)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder=Path(tmp.name)
        for q in self.ids:
            out=folder/"predictions"/q
            out.mkdir(parents=True)
            (out/"conversation.json").write_text(json.dumps([{"role":"assistant","content":"Original parent answer "+q}]))
        self.args=self.items,folder,42,{"failure_k":3,"feedback_max_tokens":2048},ByteCounter()

    def test_matching_context_and_round_required(self):
        self.sibling[4].update(hard=1,em=1)
        self.sibling[5].update(hard=1,em=1)
        self.sibling[6].update(hard=1,em=1,visible_context_hash="different")
        self.method.observe(self.parent+self.sibling)
        text,audit=self.method.build(self.parent,*self.args)
        self.assertEqual(set(audit["priority_ids"]),{"4","5"})
        self.assertEqual(set(audit["eligible_ids"]),{"4","5"})
        self.assertEqual(len(set(audit["selected_failure_ids"])),3)
        selected=set(audit["selected_failure_ids"])
        pool=self.parent if selected==set(audit["random_B_ids"]) else [r for r in self.parent if r["id"] in selected]
        self.assertEqual(text,BaselineFeedback().build(pool,*self.args)[0])
        for r in self.parent+self.sibling:
            r.update(em=0,hard=0,round=2)
        self.method.observe(self.parent+self.sibling)
        text,audit=self.method.build(self.parent,*self.args)
        original,base_report=BaselineFeedback().build(self.parent,*self.args)
        self.assertEqual(text,original)
        self.assertEqual(audit["selected_failure_ids"],base_report["selected_failure_ids"])
        self.assertFalse(audit["eligible_ids"])

    def test_dev_cannot_enter_selection(self):
        self.sibling[0]["split"]="dev"
        with self.assertRaises(ValueError):
            self.method.observe(self.parent+self.sibling)

    def test_short_failure_pool(self):
        for r in self.parent[1:]+self.sibling:
            r.update(hard=1,em=1)
        self.method.observe(self.parent+self.sibling)
        _,audit=self.method.build(self.parent,*self.args)
        self.assertEqual(audit["selected_failure_ids"],["0"])


if __name__=="__main__":
    unittest.main()
