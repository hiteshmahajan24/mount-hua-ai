import unittest
from hosted_semantic_art import semantic_scenes
from hosted_story_art import ArtError
class TestSemantic(unittest.TestCase):
 def beat(self,i,loc='hall',cast=('a','b'),action='talk',memory='',emotion='calm'):
  return {'cue':f'cue-{i:04d}','location':loc,'cast':list(cast),'action':action,'memory':memory,'emotion':emotion,'prompt':'a detailed original cinematic scene','negative':'text','characters':[{'id':x,'region':[0,0,1,1]} for x in cast],'seed':i}
 def test_changes_not_dialogue_count(self):
  beats=[self.beat(1),self.beat(2),self.beat(3,action='stand'),self.beat(4,action='stand'),self.beat(5,loc='garden'),self.beat(6,loc='garden',cast=('a',)),self.beat(7,loc='garden',cast=('a',),memory='flashback')]
  out=semantic_scenes([b['cue'] for b in beats],beats)
  self.assertEqual([(s['first_cue'],s['last_cue']) for s in out],[('cue-0001','cue-0002'),('cue-0003','cue-0004'),('cue-0005','cue-0005'),('cue-0006','cue-0006'),('cue-0007','cue-0007')])
  with self.assertRaises(ArtError):semantic_scenes([b['cue'] for b in beats],beats,2)
  with self.assertRaises(ArtError):semantic_scenes([b['cue'] for b in beats],beats[:-1])
 def test_long_scene_no_padding(self):
  beats=[self.beat(i) for i in range(1,201)]
  self.assertEqual(len(semantic_scenes([b['cue'] for b in beats],beats)),1)
if __name__=='__main__':unittest.main()
