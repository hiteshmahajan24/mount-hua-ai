"""No real network; actual alternate route and encrypted JobLedger CAS."""
import copy,datetime,json,unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import FastAPI,Request
from fastapi.responses import Response
from fastapi.testclient import TestClient
from hosted_alt_candidate import install
from hosted_render_jobs import JobLedger
from hosted_catalog import encode
from hosted_visual_worker import digest
import hosted_cloudflare_image as cf
from test_manual_scene_repair import Objects

ACCOUNT='a'*32;TOKEN='fixture-synthetic-token-not-real';PATH='/api/recovery/cloudflare-runtime-preflight'
class FixtureResponse:
    def __init__(self,status,data=None,headers=None):self.status_code=status;self.data=data;self.headers=headers or {}
    def iter_bytes(self,size):yield json.dumps(self.data).encode()
class RuntimePreflightTests(unittest.TestCase):
    def setUp(self):
        self.day=cf.day(cf.time.time());self.objects=Objects();self.key=b'k'*32;self.doc={'schema':1,'jobs':{},'art_jobs':{},'gpu_hold':{'code':'existing-hold'},'cloudflare_image_usage':{'account':digest(ACCOUNT.encode()),'attempts':{'yesterday':{'status':'failed','code':'cf_provider_denied','day':'2001-01-01'}},'days':{'2001-01-01':776},'batch':{'status':'paused'},'hold':{'code':'cf_provider_denied'},'credential_diagnostic':{'status':'complete','http_status':401,'category':'cf_credential_unauthenticated_unverified'}}};self.objects.place('ledger',encode('jobs',self.doc,self.key));self.ledger=JobLedger(self.objects,self.key,'ledger');self.reader=SimpleNamespace(broker=SimpleNamespace(art_queue=SimpleNamespace(ledger=self.ledger)));self.env=patch.dict('os.environ',{'MOUNT_HUA_CF_ACCOUNT_ID':ACCOUNT,'MOUNT_HUA_CF_TOKEN':TOKEN,'MOUNT_HUA_CF_FREE_CONFIRMED':'0','MOUNT_HUA_CF_SOURCE_CONSENT':'0'});self.env.start();self.addCleanup(self.env.stop)
        self.calls=[];self.catalog=FixtureResponse(200,{'success':True,'errors':[],'result':[{'name':cf.MODEL}]});self.analytics=FixtureResponse(200,{'data':{'viewer':{'accounts':[{'aiInferenceAdaptiveGroups':[]}]}},'errors':None})
        @contextmanager
        def stream(method,url,**kw):
            self.calls.append((method,url));self.assertEqual(kw['headers']['Authorization'],'Bearer '+TOKEN);self.assertFalse(kw['follow_redirects']);self.assertFalse(kw['trust_env'])
            if method=='GET':self.assertTrue(url.endswith('/ai/models/search'));yield self.catalog
            elif method=='POST':self.assertEqual(url,'https://api.cloudflare.com/client/v4/graphql');self.assertIn(self.day,kw['json']['query']);self.assertIn(ACCOUNT,kw['json']['query']);yield self.analytics
            else:self.fail('unexpected provider operation')
        self.http=patch.object(cf.httpx,'stream',side_effect=stream);self.http.start();self.addCleanup(self.http.stop)
        app=FastAPI()
        @app.middleware('http')
        async def owner(request:Request,call_next):
            if request.headers.get('X-Fixture-Owner')!='owner':return Response(status_code=401)
            if request.method not in ('GET','HEAD') and (request.headers.get('X-CSRF-Token')!='fixture' or request.headers.get('Origin')!='https://testserver'):return Response(status_code=403)
            request.state.session={'csrf':'fixture'};return await call_next(request)
        install(app,self.reader);self.client=TestClient(app);self.h={'X-Fixture-Owner':'owner','X-CSRF-Token':'fixture','Origin':'https://testserver'};self.body={'confirm':True,'utc_day':self.day}
    def run_once(self):return self.client.post(PATH,json=self.body,headers=self.h)
    def unchanged(self):
        d=copy.deepcopy(self.ledger.read()[0]);d['cloudflare_image_usage'].pop('runtime_preflights',None);self.assertEqual(d,self.doc)
    def test_actual_route_auth_csrf_confirmation_and_exact_meter(self):
        self.assertEqual(self.client.get('/recovery/cloudflare-runtime-preflight').status_code,401);self.assertEqual(self.client.post(PATH,json=self.body,headers={'X-Fixture-Owner':'owner'}).status_code,403)
        page=self.client.get('/recovery/cloudflare-runtime-preflight',headers=self.h);self.assertEqual(page.status_code,200);self.assertIn('Check current credential and meter',page.text);self.assertNotIn(TOKEN,page.text)
        self.assertEqual(self.client.post(PATH,json={**self.body,'confirm':False},headers=self.h).status_code,409);self.assertEqual(self.calls,[])
        response=self.run_once();self.assertEqual(response.status_code,200,response.text);data=response.json();self.assertEqual(data['catalog_http_status'],200);self.assertEqual(data['analytics_http_status'],200);self.assertEqual(data['recorded_count'],0);self.assertEqual(data['recorded_neurons_decimal'],'0');self.assertFalse(data['generation_authorized']);self.assertFalse(data['inference_permission_verified']);self.assertEqual(len(self.calls),2);self.assertNotIn(TOKEN,response.text);self.assertEqual(self.client.get(PATH,headers=self.h).json(),data);self.assertEqual(self.run_once().status_code,409);self.assertEqual(len(self.calls),2);self.unchanged()
    def test_catalog_denied_never_reads_meter(self):
        self.catalog=FixtureResponse(403,{'secret':'do not print'});r=self.run_once();self.assertEqual(r.status_code,200);self.assertEqual(r.json()['catalog_category'],'cf_credential_permission_denied');self.assertIsNone(r.json()['recorded_count']);self.assertEqual(len(self.calls),1);self.assertNotIn('do not print',r.text);self.unchanged()
    def test_bare401_does_not_claim_authenticated(self):
        self.catalog=FixtureResponse(401,{});r=self.run_once();self.assertEqual(r.status_code,200);self.assertEqual(r.json()['catalog_category'],'cf_credential_unauthenticated_unverified');self.assertEqual(len(self.calls),1);self.unchanged()
    def test_empty_account_is_not_zero(self):
        self.analytics=FixtureResponse(200,{'data':{'viewer':{'accounts':[]}},'errors':None});r=self.run_once();self.assertEqual(r.status_code,200);self.assertEqual(r.json()['analytics_category'],'cf_analytics_unverified');self.assertIsNone(r.json()['recorded_count']);self.assertEqual(len(self.calls),2);self.unchanged()
    def test_analytics403_typed_and_no_num(self):
        self.analytics=FixtureResponse(403,{});r=self.run_once();self.assertEqual(r.status_code,200);self.assertEqual(r.json()['analytics_http_status'],403);self.assertIsNone(r.json()['recorded_neurons_decimal']);self.unchanged()
    def test_active_or_unknown_or_wrong_day_no_requests(self):
        self.assertEqual(self.client.post(PATH,json={**self.body,'utc_day':'2001-01-01'},headers=self.h).status_code,409)
        self.ledger.mutate(lambda d:(d['cloudflare_image_usage']['attempts']['yesterday'].update(status='unknown') is None,None));self.assertEqual(self.run_once().status_code,409);self.assertEqual(self.calls,[])
    def test_wrong_account_or_oauth_no_requests(self):
        with patch.dict('os.environ',{'MOUNT_HUA_CF_ACCOUNT_ID':'b'*32}):self.assertEqual(self.run_once().status_code,409)
        with patch.dict('os.environ',{'MOUNT_HUA_CF_TOKEN':'cfoat_fixture-old-not-a-new-token'}):self.assertEqual(self.run_once().status_code,409)
        self.assertEqual(self.calls,[])
    def test_ambiguous_reservation_no_provider_request(self):
        self.objects.uncertain=True;r=self.run_once();self.assertEqual(r.status_code,409);self.assertEqual(self.calls,[]);self.assertEqual(self.client.get(PATH,headers=self.h).json()['state'],'reserved');self.assertEqual(self.run_once().status_code,409);self.assertEqual(self.calls,[])
if __name__=='__main__':unittest.main(verbosity=2)
