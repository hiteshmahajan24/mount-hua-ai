import unittest,io,copy
from unittest.mock import Mock,patch
from PIL import Image
from hosted_alt_candidate import AlternateContextCache,context,upload
from hosted_visual_worker import digest,canonical
from hosted_story_art import ArtError
from test_alt_candidate import AlternateTests,C,V

class CacheTests(unittest.TestCase):
 def setUp(self):
  self.fixture=AlternateTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups);self.reader=self.fixture.reader
  inputs=self.fixture.worker.inputs;self.index=copy.deepcopy(inputs.read('visual-inputs-v1','x'));self.plan=copy.deepcopy(inputs.read('visual-plan-v1','x'));self.refs={}
  for name,color in [('char_a','red'),('char_b','blue')]:
   b=io.BytesIO();Image.new('RGB',(160,160),color).save(b,format='PNG');self.refs[name]=b.getvalue();self.index['refs'][name]={'approved':True,'original':True,'revision':'a'*32,'sha256':digest(b.getvalue()),'id':'object_'+name}
  for beat in self.plan['beats'][2:]:beat['cast']=['char_b'];beat['characters'][0]['id']='char_b'
  inputs.read=Mock(side_effect=lambda kind,oid:self.index if kind=='visual-inputs-v1' else self.plan)
  inputs._reference=Mock(side_effect=lambda name,record:self.refs[name])
  self.inputs=inputs
  self.fixture.q.ledger.mutate(lambda d:(d['art_jobs'][f'{C}:{V}']['owner_plan_import'].update(plan_sha256=digest(canonical(self.plan))) is None,None))
 def test_exact_manual_equivalence_selected_only_reads_and_fresh_metadata(self):
  a=context(self.reader,C,V,'scene-001')[-1];b=context(self.reader,C,V,'scene-002')[-1]
  self.assertEqual(self.inputs._reference.call_count,4)
  self.inputs._reference.reset_mock();self.inputs.read.reset_mock()
  cache=AlternateContextCache()
  with patch.object(self.reader.archive,'lease',wraps=self.reader.archive.lease) as lease:
   ca=context(self.reader,C,V,'scene-001',cache=cache)[-1];self.assertEqual(self.inputs._reference.call_count,1);self.assertEqual(self.inputs._reference.call_args.args[0],'char_a')
   self.assertEqual(ca,a);self.assertEqual(context(self.reader,C,V,'scene-001',cache=cache)[-1],a);self.assertEqual(self.inputs._reference.call_count,1)
   cb=context(self.reader,C,V,'scene-002',cache=cache)[-1];self.assertEqual(cb,b);self.assertEqual(self.inputs._reference.call_count,2);self.assertEqual(self.inputs._reference.call_args.args[0],'char_b');self.assertEqual(lease.call_count,1)
  self.assertEqual(self.inputs.read.call_count,6) # fresh index + plan every time
  # Does not change manual upload semantics or exact plan hash.
  result=upload(self.reader,C,V,'scene-001',self.fixture.payload(1,ca),context_cache=cache)
  self.assertEqual(result['done'],1);self.assertEqual(self.inputs._reference.call_count,2)
 def test_metadata_drift_and_corrupt_required_reference_fail_closed(self):
  cache=AlternateContextCache();context(self.reader,C,V,'scene-001',cache=cache)
  self.index['refs']['char_b']['revision']='b'*32
  with self.assertRaises(ArtError):context(self.reader,C,V,'scene-002',cache=cache)
  self.index['refs']['char_b']['revision']='a'*32;self.refs['char_b']=self.refs['char_a']
  with self.assertRaises(ArtError):context(self.reader,C,V,'scene-002',cache=cache)
 def test_cache_size_bound_no_cross_scope(self):
  tiny=AlternateContextCache(max_reference_bytes=0)
  context(self.reader,C,V,'scene-001',cache=tiny);context(self.reader,C,V,'scene-001',cache=tiny)
  self.assertEqual(tiny.size,0);self.assertEqual(tiny.refs,{})
  self.reader.archive.focus=294
  # Fresh focus changes fence the entire cache scope, even if 296 is still eligible.
  with self.assertRaises(ArtError):context(self.reader,C,V,'scene-001',cache=tiny)
if __name__=='__main__':unittest.main()
