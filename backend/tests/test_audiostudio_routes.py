"""Opt-in current Mount Hua prepare route; no TTS/download/player use."""
import os
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from api import routes


PAYLOAD={'script':'Narrator: Original tale.', 'title':'Original','characters':{},
         'scene':'snow','authorized_original_or_licensed':True,'noncommercial':True,'auto_music':False}

class RouteTests(unittest.TestCase):
    def setUp(self):
        app=FastAPI(); app.include_router(routes.router)
        self.client=TestClient(app,base_url='http://127.0.0.1:8000',client=('127.0.0.1',50000))
    def test_legacy_prepare_default_unchanged(self):
        with patch.object(routes,'ensure_rendered',return_value=True) as original:
            response=self.client.post('/prepare/92')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json(),{'audio_url':'/audio/92','timestamps_url':'/timestamps/92'})
        original.assert_called_once_with(92)
    def test_studio_prepare_disabled_by_default(self):
        with patch.dict(os.environ,{'MOUNT_HUA_ENABLE_AUDIOSTUDIO':'0'}), patch.object(routes,'ensure_rendered') as original:
            response=self.client.post('/prepare/92?variant=studio',json=PAYLOAD)
        self.assertEqual(response.status_code,404)
        original.assert_not_called()
    def test_opt_in_prepare_uses_existing_async_entrypoint(self):
        with patch.dict(os.environ,{'MOUNT_HUA_ENABLE_AUDIOSTUDIO':'1'}), patch.object(routes,'local_bridge') as bridge, patch.object(routes,'ensure_rendered') as original:
            bridge.return_value.submit.return_value={'id':'a'*32}
            response=self.client.post('/prepare/92?variant=studio',json=PAYLOAD)
        self.assertEqual(response.status_code,202)
        self.assertEqual(response.json()['status_url'],'/render-status/92?variant=studio')
        bridge.return_value.submit.assert_called_once_with(92,PAYLOAD)
        original.assert_not_called()
    def test_studio_rejects_remote_client(self):
        app=FastAPI(); app.include_router(routes.router)
        remote=TestClient(app,base_url='http://127.0.0.1:8000',client=('192.0.2.20',50000))
        with patch.dict(os.environ,{'MOUNT_HUA_ENABLE_AUDIOSTUDIO':'1'}), patch.object(routes,'ensure_rendered') as original:
            response=remote.post('/prepare/92?variant=studio',json=PAYLOAD)
        self.assertEqual(response.status_code,403)
        original.assert_not_called()
    def test_ready_status_returns_pinned_private_urls(self):
        with patch.dict(os.environ,{'MOUNT_HUA_ENABLE_AUDIOSTUDIO':'1'}), patch.object(routes,'local_bridge') as bridge:
            bridge.return_value.poll.return_value={'state':'ready','version':'b'*32,'private':True}
            response=self.client.get('/render-status/92?variant=studio')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['audio_url'],'/private/audio-studio/92/versions/'+'b'*32+'/audio.mp3')
        self.assertEqual(response.json()['timestamps_url'],'/private/audio-studio/92/versions/'+'b'*32+'/timestamps.json')

if __name__=='__main__': unittest.main()
