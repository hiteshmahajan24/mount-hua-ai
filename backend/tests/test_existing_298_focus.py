
"""Pure regression tests for 298's readback after the owner advances reading focus."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

BACKEND=Path(__file__).resolve().parents[1]


class ArtError(ValueError):
    pass


def canonical(x):
    return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()


def digest(x):
    return hashlib.sha256(x).hexdigest()


class TestExisting298Focus(unittest.TestCase):
    def setUp(self):
        # Exercise exact pure deployed functions without constructing a reader,
        # provider clients, ledger writers or downloading any private source.
        forward=types.ModuleType('hosted_forward_owner_plan')
        forward.__dict__.update(hashlib=hashlib,json=json,ArtError=ArtError)
        tree=ast.parse((BACKEND/'hosted_forward_owner_plan.py').read_text())
        nodes=[x for x in tree.body if isinstance(x,ast.Assign) or isinstance(x,ast.FunctionDef) and x.name in ('valid_scope','verify_text_array')]
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'forward','exec'),forward.__dict__)
        self.forward=forward
        self.addCleanup(patch.stopall)
        patch.dict(sys.modules,{'hosted_forward_owner_plan':forward}).start()
        tree=ast.parse((BACKEND/'hosted_alt_candidate.py').read_text())
        helper=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='verify_forward_readback')
        env={'ArtError':ArtError,'canonical':canonical,'digest':digest,'MODE':'owner_alternate_generation_v1'}
        exec(compile(ast.Module(body=[helper],type_ignores=[]),'alt','exec'),env)
        self.check=env['verify_forward_readback']
        self.version=forward.FORWARD[298][0]
        texts=[f'synthetic cue {n}' for n in range(163)]
        self.expected=digest(json.dumps(texts,ensure_ascii=False,separators=(',',':')).encode())
        forward.FORWARD[298]=(self.version,len(texts),self.expected)
        self.blob=canonical([{'text':x} for x in texts])
        self.index={'schema':1,'refs':{'fixture':{'approved':True}}}
        self.plan={'approved':True,'chapter':298,'version':self.version,'art_revision':'a'*32,'cue_hash':digest(self.blob)}
        self.row={'chapter':298,'version':self.version,'semantic_bound':True,'done':42,'total':42,'candidate_batches':[{} for _ in range(42)],'state':'review_required','job':'b'*32,'art_revision':self.plan['art_revision'],'cue_hash':digest(self.blob),'candidate_plan_hash':'c'*64,'alternate_intake':{'source':env['MODE'],'plan_hash':'c'*64},'owner_plan_import':{'mode':forward.INDEPENDENT_298_MODE,'state':'complete','center':295,'scene_review_policy':forward.POLICY,'plan_sha256':digest(canonical(self.plan)),'historical_planner_receipt':{'outcome':'historical_opaque_not_reclassified'}}}
        self.doc={'cloudflare_image_usage':{'scene_epoch_298':{'mode':'cf_independent_298_epoch_v1','state':'complete','chapter':298,'version':self.version,'total':42,'job':self.row['job'],'art_revision':self.row['art_revision'],'cue_hash':self.row['cue_hash'],'plan_hash':self.row['candidate_plan_hash'],'registry_sha256':digest(canonical(self.index))}}}

    def attempt(self,center,*,success=False,**overrides):
        args=dict(ch=298,v=self.version,center=center,blob=self.blob,count=163,row=self.row,doc=self.doc,index=self.index,plan=self.plan)
        args.update(overrides)
        before=copy.deepcopy(args)
        if success:
            self.assertEqual(self.check(**args),self.expected)
        else:
            with self.assertRaises(ArtError):self.check(**args)
        self.assertEqual(args,before)

    def test_existing_298_read_window(self):
        for center in (295,296,297,298):self.attempt(center,success=True)
        self.attempt(296,success=True,row=dict(self.row,state='queued'))
        for center in (294,299,False,296.0):self.attempt(center)

    def test_historic_admission_still_strict(self):
        self.assertTrue(self.forward.valid_scope(298,self.version,295))
        self.assertFalse(self.forward.valid_scope(298,self.version,296))
        with self.assertRaisesRegex(ArtError,'Forward exact audio scope mismatch'):
            self.forward.verify_text_array(298,self.version,296,self.blob,163)
        self.attempt(296,ch=297)
        self.attempt(296,v='f'*32)

    def test_no_unstarted_or_stale_row(self):
        variants=[('done',41),('total',41),('candidate_batches',[]),('semantic_bound',False),('state','failed'),('chapter',297),('version','a'*32),('candidate_plan_hash','f'*64),('cue_hash','f'*64),('art_revision','f'*32)]
        for key,value in variants:
            with self.subTest(field=key):self.attempt(296,row=dict(self.row,**{key:value}))

    def test_no_changed_historical_import(self):
        for key,value in [('mode',self.forward.MODE),('state','reserved'),('center',296),('scene_review_policy','other'),('plan_sha256','f'*64),('historical_planner_receipt',{})]:
            with self.subTest(field=key):
                row=dict(self.row,owner_plan_import=dict(self.row['owner_plan_import'],**{key:value}))
                self.attempt(296,row=row)

    def test_no_changed_provider_epoch(self):
        variants=[('mode','other'),('state','running'),('hold',{'code':'fixture'}),('chapter',297),('version','f'*32),('total',41),('job','f'*32),('art_revision','f'*32),('cue_hash','f'*64),('plan_hash','f'*64),('registry_sha256','f'*64)]
        epoch=self.doc['cloudflare_image_usage']['scene_epoch_298']
        for key,value in variants:
            with self.subTest(field=key):
                doc={'cloudflare_image_usage':{'scene_epoch_298':dict(epoch,**{key:value})}}
                self.attempt(296,doc=doc)

    def test_no_changed_source_or_refs(self):
        self.attempt(296,plan=dict(self.plan,changed=True))
        self.attempt(296,index=dict(self.index,changed=True))
        self.attempt(296,count=162)
        altered=canonical([{'text':'changed'}]+[{'text':f'synthetic cue {n}'} for n in range(1,163)])
        # Even if a new cue blob's live hash is consistent, immutable original
        # audio text edition still must match the historic import.
        row=dict(self.row,cue_hash=digest(altered))
        doc={'cloudflare_image_usage':{'scene_epoch_298':dict(self.doc['cloudflare_image_usage']['scene_epoch_298'],cue_hash=digest(altered))}}
        self.attempt(296,row=row,doc=doc,blob=altered)


if __name__=='__main__':
    unittest.main()
