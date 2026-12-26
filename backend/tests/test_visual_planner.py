import unittest
from hosted_visual_planner import validate_decisions
from hosted_story_art import ArtError
class TestPlanner(unittest.TestCase):
 def test_unknown_cast_and_evidence(self):
  cue={'id':'cue-0001','text':'He raises his hand.'};item={'cue':'cue-0001','location':'hall','cast':['a'],'action':'raises hand','memory':'','emotion':'calm','prompt':'Original cinematic calm gesture in a hall','negative':'text','characters':[{'id':'a','region':[0,0,1,1]}],'seed':1,'evidence':'raises his hand'}
  self.assertEqual(validate_decisions([item],[cue],['a'])[0]['action'],'raises hand')
  with self.assertRaises(ArtError):validate_decisions([{**item,'evidence':'draws sword'}],[cue],['a'])
  with self.assertRaises(ArtError):validate_decisions([item],[cue],[])
if __name__=='__main__':unittest.main()
