import copy,json,unittest
from pathlib import Path
from hosted_semantic_art import semantic_scenes
from hosted_visual_worker import canonical,digest
import hosted_cloudflare_image as cf
import hosted_cf_simple_view as v3

class ExactPrototype(unittest.TestCase):
    def setUp(self):
        base=Path('/workspace/scratch/cfebfa9b4d7f')
        plan=json.loads((base/'ch298-draft-private/owner-plan-298-ribbons-v2-live-bound.json').read_text())['decisions']
        self.plan=plan
        self.specs={s['id']:s for s in semantic_scenes([d['cue'] for d in plan],[{k:v for k,v in d.items() if k!='evidence'} for d in plan])}
        self.refs={'lee_song_baek':(base/'ch298-native-fallback-001/lee-approved-original.png').read_bytes(),'chung_myung':(base/'chung-myung-approved-original.png').read_bytes()}
    def inputs(self,n):
        spec=self.specs[n];t=v3.TARGETS[n]
        ev=[{'cue':{'id':d['cue']},'text':'Private actual prose not sent','speaker':'private','semantic':{k:d[k] for k in ('location','cast','action','memory','emotion')}} for d in self.plan[t['first']-1:t['last']]]
        refs={k:self.refs[k] for k in t['cast']}
        return spec,ev,refs
    def test_actual_exact_single_view_derivations_and_prompt(self):
        for n in ('scene-006','scene-012'):
            spec,ev,refs=self.inputs(n)
            parts=v3.single_views(spec,refs);out=v3.fields(spec,parts,ev)
            self.assertEqual(len(parts),len(refs));self.assertEqual([p['kind'] for p in parts],['single_neutral_identity_view']*len(refs))
            self.assertEqual(set(out),{'prompt','width','height','seed'})
            self.assertEqual((out['width'],out['height']),('1344','768'))
            self.assertEqual(out['seed'],str(spec['seed']))
            self.assertTrue(out['prompt'].startswith('One finished cinematic'))
            self.assertIn('timber tournament platform',out['prompt'])
            self.assertIn('No contact sheet',out['prompt'])
            self.assertNotIn('Private actual prose',out['prompt'])
            self.assertNotIn(cf.V2_EXACT_DRAFT_PREFIX,out['prompt'])
            self.assertIn(spec['prompt'].removeprefix(cf.V2_EXACT_DRAFT_PREFIX),out['prompt'])
            self.assertIn(spec['negative'],out['prompt'])
            if n=='scene-006':
                self.assertIn('screen-left',out['prompt'].lower());self.assertIn('screen-right',out['prompt'].lower());self.assertIn('two flat white hair ribbons',out['prompt'])
            else:self.assertIn('visible ear opening',out['prompt'])
            for p in parts:
                self.assertEqual(p['sha256'],digest(p['bytes']))
                self.assertEqual(p['size'],v3.CROPS[p['id']]['size'])
                self.assertEqual(p['crop_box'],v3.CROPS[p['id']]['box'])
    def test_drift_missing_duplicate_cue_or_nonpilot_fails_closed(self):
        spec,ev,refs=self.inputs('scene-006');parts=v3.single_views(spec,refs)
        with self.assertRaises(cf.Held):v3.single_views(self.specs['scene-005'],{'lee_song_baek':refs['lee_song_baek']})
        altered=copy.deepcopy(spec);altered['prompt']+=' invented action'
        with self.assertRaises(cf.Held):v3.single_views(altered,refs)
        wrong=copy.deepcopy(refs);wrong['lee_song_baek']=wrong['chung_myung']
        with self.assertRaises(cf.Held):v3.single_views(spec,wrong)
        for bad in (parts[1:],parts+[parts[0]],list(reversed(parts))):
            with self.assertRaises(cf.Held):v3.fields(spec,bad,ev)
        wrong=copy.deepcopy(parts);wrong[0]['crop_box'][0]+=1
        with self.assertRaises(cf.Held):v3.fields(spec,wrong,ev)
        wrong=copy.deepcopy(ev);wrong[0]['cue']['id']='cue-0022'
        with self.assertRaises(cf.Held):v3.fields(spec,parts,wrong)
        wrong=copy.deepcopy(ev);wrong[0]['semantic']['action']='invented action'
        with self.assertRaises(cf.Held):v3.fields(spec,parts,wrong)
if __name__=='__main__':unittest.main()
