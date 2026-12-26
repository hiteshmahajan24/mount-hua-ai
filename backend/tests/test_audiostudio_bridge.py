"""Private studio integration unit checks; no model inference, network or chapter data."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from services import audiostudio_bridge as bridge

JOB = 'a' * 32
PAYLOAD = {'title':'Original scene','script':'Narrator: An original lantern tale.',
           'characters':{'Narrator':'calm'},'scene':'winter','auto_music':False,
           'authorized_original_or_licensed':True,'noncommercial':True}
MP3 = b'test-fixture-mp3'
TIMELINE = [{'index':1,'speaker':'Narrator','text':'An original lantern tale.','start':0.4,'end':2.2}]
SRT = '1\n00:00:00,400 --> 00:00:02,200\nNarrator: An original lantern tale.\n'
def response(path, method='GET', payload=None, limit=None):
    if path == '/plan': return {'plan':{'cues':[]}}
    if path == '/jobs/auto':
        assert method == 'POST'
        return {'id':JOB,'plan':{'cues':[{'speaker':'Narrator','text':'An original lantern tale.'}]},'reasons':[]}
    if path == '/jobs/'+JOB: return {'state':'complete','chunks':['chunk-0001']}
    if path == '/jobs/'+JOB+'/outputs':
        return [{'chunk':'chunk-0001','files':['sample.mp3','manifest.json','captions.json','captions.srt','quality-report.json']}]
    if path.endswith('/manifest.json'):
        return json.dumps({'duration':2.5,'timeline':TIMELINE,'metrics':{'peak':.7,'clipped_samples':0},
                           'files':{'sample.mp3':{'bytes':len(MP3),'sha256':hashlib.sha256(MP3).hexdigest()}}}).encode()
    if path.endswith('/quality-report.json'): return json.dumps({'schema':'audiostudio-objective-quality-v1','status':'PASS_TECHNICAL','issues':[],'metrics':{'duration':2.5}}).encode()
    if path.endswith('/captions.json'): return json.dumps(TIMELINE).encode()
    if path.endswith('/captions.srt'): return SRT.encode()
    if path.endswith('/sample.mp3'): return MP3
    raise AssertionError(path)

class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.fetch=Mock(side_effect=response)
        self.b=bridge.AudioStudioBridge(root=self.root,fetch=self.fetch,probe=lambda p:2.5)
    def test_authorization_required_before_network(self):
        with self.assertRaises(bridge.BridgeError): self.b.submit(99,{**PAYLOAD,'authorized_original_or_licensed':False})
        self.fetch.assert_not_called()
    def test_noncommercial_required(self):
        with self.assertRaises(bridge.BridgeError): self.b.submit(99,{**PAYLOAD,'noncommercial':False})
        self.fetch.assert_not_called()
    def test_cloud_director_requires_explicit_text_consent_and_free_tier(self):
        with self.assertRaises(bridge.BridgeError): self.b.submit(99,{**PAYLOAD,'director_mode':'groq'})
        self.fetch.assert_not_called()

    def test_submission_deduplicated(self):
        first=self.b.submit(99,PAYLOAD); second=self.b.submit(99,PAYLOAD)
        self.assertEqual(first['id'],second['id'])
        self.assertEqual(self.fetch.call_count,1)
    def test_import_versions_existing_result(self):
        self.b.submit(99,PAYLOAD)
        ret=self.b.import_complete(99,JOB)
        self.assertEqual(ret['private'],True)
        self.assertEqual(ret['duration'],2.5)
        version=ret['version']
        p=self.b.resolve(99,version,'audio.mp3')
        self.assertEqual(p.read_bytes(),MP3)
        self.assertFalse((p.parent/"source-0001.mp3").exists())
        self.assertEqual(self.b.resolve(99,version,'captions.srt').read_text(), SRT)
        self.assertFalse((self.root/'99'/'audio.wav').exists())
    def test_bad_hash_does_not_publish(self):
        self.b.submit(99,PAYLOAD)
        self.fetch.side_effect=lambda path,**kw: b'wrong' if path.endswith('/sample.mp3') else response(path,**kw)
        with self.assertRaises(bridge.BridgeError): self.b.import_complete(99,JOB)
        self.assertFalse((self.root/'99'/'current.json').exists())
    def test_waiting_job_cannot_import(self):
        self.b.submit(99,PAYLOAD)
        self.fetch.side_effect=lambda path,**kw: {'state':'waiting_external'} if path=='/jobs/'+JOB else response(path,**kw)
        with self.assertRaises(bridge.BridgeError): self.b.import_complete(99,JOB)
        self.assertFalse((self.root/'99'/'current.json').exists())
    def test_ready_private_version_can_play_when_studio_offline(self):
        self.b.submit(99,PAYLOAD)
        self.b.import_complete(99,JOB)
        self.fetch.side_effect=RuntimeError("offline")
        self.assertEqual(self.b.poll(99)['state'],'ready')

    def test_needs_review_never_starts_import(self):
        self.b.submit(99,PAYLOAD)
        self.fetch.side_effect=lambda path,**kw: {'state':'needs_review'} if path=='/jobs/'+JOB else response(path,**kw)
        ret=self.b.poll(99)
        self.assertEqual(ret['state'],'needs_review')
        self.assertFalse((self.root/'99'/'current.json').exists())

    def test_waiting_status_does_not_falsely_claim_existing_legacy_media(self):
        self.b.submit(99,PAYLOAD)
        self.fetch.side_effect=lambda path,**kw: {'state':'waiting_external'} if path=='/jobs/'+JOB else response(path,**kw)
        self.assertNotIn('legacy_available',self.b.poll(99))

    def test_bad_path_is_rejected(self):
        with self.assertRaises(bridge.BridgeError): self.b.resolve(99,'../../escape','audio.mp3')
        with self.assertRaises(bridge.BridgeError): self.b.resolve(99,'a'*32,'../../escape')
    def test_unregistered_job_requires_explicit_adoption(self):
        with self.assertRaises(bridge.BridgeError): self.b.import_complete(99,JOB)
        self.fetch.assert_not_called()
    def test_clip_metrics_fail_gate(self):
        self.b.submit(99,PAYLOAD)
        def bad(path,**kwargs):
            ret=response(path,**kwargs)
            if path.endswith('/manifest.json'):
                data=json.loads(ret); data['metrics']['clipped_samples']=9; return json.dumps(data).encode()
            return ret
        self.fetch.side_effect=bad
        with self.assertRaises(bridge.BridgeError): self.b.import_complete(99,JOB)
        self.assertFalse((self.root/'99'/'current.json').exists())
    def test_shared_qa_not_passed_is_rejected(self):
        self.b.submit(99,PAYLOAD)
        self.fetch.side_effect=lambda path,**kw: json.dumps({'status':'FAIL_TECHNICAL'}).encode() if path.endswith('/quality-report.json') else response(path,**kw)
        with self.assertRaises(bridge.BridgeError): self.b.import_complete(99,JOB)
        self.assertFalse((self.root/'99'/'current.json').exists())
    def test_http_cannot_redirect_off_loopback(self):
        with self.assertRaises(bridge.BridgeError): bridge.HttpClient('https://example.org')
    def test_adopt_existing_requires_rights(self):
        with self.assertRaises(bridge.BridgeError): self.b.adopt(99,JOB,False,True)
        self.fetch.assert_not_called()

    def test_title_only_deduplicates_and_defaults_are_normalized(self):
        first=self.b.submit(99,PAYLOAD)
        second=self.b.submit(99,{**PAYLOAD,'title':'Relabeled','director_mode':'offline','video_direction':False})
        self.assertEqual(first['id'],second['id'])
        self.assertTrue(second['deduplicated'])
        self.assertEqual(self.fetch.call_count,1)

    def test_independent_provider_consent(self):
        with self.assertRaises(bridge.BridgeError):
            self.b.plan({**PAYLOAD,'director_mode':'gemini','free_tier_confirmed':True,'cloud_text_consent':True})
        self.fetch.assert_not_called()
        self.b.plan({**PAYLOAD,'director_mode':'gemini','gemini_free_tier_confirmed':True,'gemini_text_consent':True})
        self.assertEqual(self.fetch.call_args.kwargs['payload']['director_mode'],'gemini')

    def test_colab_auto_requires_consent_and_strips_bridge_only_flag(self):
        with self.assertRaises(bridge.BridgeError): self.b.plan({**PAYLOAD,'colab_auto':True})
        self.fetch.assert_not_called()
        self.b.plan({**PAYLOAD,'colab_auto':True,'colab_text_consent':True})
        forwarded=self.fetch.call_args.kwargs['payload']
        self.assertTrue(forwarded['colab_auto'])
        self.assertNotIn('colab_text_consent',forwarded)

    def test_bridge_never_accepts_credentials_or_unknown_options(self):
        with self.assertRaises(bridge.BridgeError): self.b.submit(99,{**PAYLOAD,'api_key':'never-forward-me'})
        self.fetch.assert_not_called()

    def test_changed_settings_allow_new_revision_after_terminal_state(self):
        first=self.b.submit(99,PAYLOAD)
        new_job='b'*32
        def revised(path,**kw):
            if path=='/jobs/auto':return {'id':new_job,'plan':{'cues':[]}}
            return response(path,**kw)
        self.fetch.side_effect=revised
        second=self.b.submit(99,{**PAYLOAD,'acting_mode':'expressive'})
        self.assertNotEqual(first['id'],second['id'])
        self.assertEqual(second['id'],new_job)

    def test_changed_settings_cannot_duplicate_active_revision(self):
        self.b.submit(99,PAYLOAD)
        self.fetch.side_effect=lambda path,**kw: {'state':'rendering'} if path=='/jobs/'+JOB else response(path,**kw)
        with self.assertRaises(bridge.BridgeError): self.b.submit(99,{**PAYLOAD,'acting_mode':'expressive'})
        self.assertEqual(self.fetch.call_count,2)

    def test_rejected_request_allows_retry(self):
        self.fetch.side_effect=bridge.BridgeError('limit',http_code=429)
        with self.assertRaises(bridge.BridgeError): self.b.submit(99,PAYLOAD)
        self.fetch.side_effect=response
        self.assertEqual(self.b.submit(99,PAYLOAD)['id'],JOB)

    def test_ambiguous_failure_cannot_repeat_submission(self):
        self.fetch.side_effect=bridge.BridgeError('timeout')
        with self.assertRaises(bridge.BridgeError): self.b.submit(99,PAYLOAD)
        self.fetch.side_effect=response
        with self.assertRaises(bridge.BridgeError): self.b.submit(99,PAYLOAD)
        self.assertEqual(self.fetch.call_count,1)

    def test_colab_retry_requires_consent(self):
        self.b.submit(99,PAYLOAD)
        self.fetch.reset_mock()
        with self.assertRaises(bridge.BridgeError): self.b.colab_auto(99,False)
        self.fetch.assert_not_called()
        self.fetch.return_value={'state':'queued'}
        self.fetch.side_effect=None
        self.b.colab_auto(99,True)
        self.fetch.assert_called_once_with('/jobs/'+JOB+'/colab-auto',method='POST',payload={})

    def test_direction_is_bound_to_final_part_hash_and_speaker(self):
        self.b.submit(99,PAYLOAD); ptr=self.b.import_complete(99,JOB)
        def directed(path,**kw):
            if path=='/jobs/'+JOB: return {'state':'complete','video_state':'ready'}
            if path.endswith('/video-direction'):
                return {'audio_parts':[{'part':'chunk-0001','file':'sample.mp3','duration':2.5,'sha256':hashlib.sha256(MP3).hexdigest()}],
                        'shots':[{'type':'speech','speaker':'Narrator','dialogue':'An original lantern tale.','start':.4,'end':2.2}]}
            return response(path,**kw)
        self.fetch.side_effect=directed
        self.assertEqual(len(self.b.direction(99,ptr['version'])['shots']),1)
        def stale(path,**kw):
            result=directed(path,**kw)
            if path.endswith('/video-direction'): result['audio_parts'][0]['sha256']='000'
            return result
        self.fetch.side_effect=stale
        with self.assertRaises(bridge.BridgeError): self.b.direction(99,ptr['version'])

    def test_explicit_original_source_is_private_artifact_not_forwarded_option(self):
        req={**PAYLOAD,'archive_source_text':True};self.b.submit(99,req)
        self.assertNotIn('archive_source_text',self.fetch.call_args.kwargs['payload'])
        ptr=self.b.import_complete(99,JOB)
        self.assertTrue(ptr['source_text_authorized'])
        self.assertEqual(self.b.resolve(99,ptr['version'],'source.txt').read_bytes(),PAYLOAD['script'].encode('utf-8'))
        self.b.resolve(99,ptr['version'],'source.txt').write_bytes(b'tampered')
        with self.assertRaises(bridge.BridgeError):self.b.resolve(99,ptr['version'],'source.txt')
    def test_source_omitted_without_consent(self):
        self.b.submit(99,PAYLOAD);ptr=self.b.import_complete(99,JOB)
        self.assertFalse(ptr.get('source_text_authorized',False))
        with self.assertRaises(bridge.BridgeError):self.b.resolve(99,ptr['version'],'source.txt')

if __name__=='__main__': unittest.main()
