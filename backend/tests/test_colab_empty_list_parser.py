import unittest
from unittest.mock import Mock,patch
from hosted_colab_client import call,normalize_runtime_list
class EmptyListParser(unittest.TestCase):
 def test_exact_successful_omission_and_explicit_active(self):
  self.assertEqual(normalize_runtime_list({}),{'runtimes':[]});self.assertEqual(normalize_runtime_list({'runtimes':[]}),{'runtimes':[]});self.assertEqual(normalize_runtime_list({'runtimes':[{'name':'synthetic'}]}),{'runtimes':[{'name':'synthetic'}]})
  for bad in (None,[],{'runtimes':None},{'runtimes':'unknown'},{'runtimes':[None]},{'nextPageToken':'synthetic'},{'runtimes':[],'unknown':True}):
   with self.assertRaises(RuntimeError):normalize_runtime_list(bad)
 def rpc(self,http=200,doc=None):
  r=Mock(status_code=http,headers={'content-type':'application/json'});r.json.return_value=doc
  with patch('hosted_colab_client.conn._access',return_value='synthetic'),patch('hosted_colab_client.httpx.Client') as h:
   h.return_value.__enter__.return_value.post.return_value=r
   return call('list_runtimes',{})
 def test_mcp_success_only_normalizes(self):
  self.assertEqual(self.rpc(doc={'id':1,'result':{'structuredContent':{}}}),{'runtimes':[]})
  self.assertEqual(self.rpc(doc={'id':1,'result':{'structuredContent':{'runtimes':[]}}}),{'runtimes':[]})
  for http,doc in (
    (403,{'id':1,'result':{'structuredContent':{}}}),
    (200,{'id':2,'result':{'structuredContent':{}}}),
    (200,{'id':True,'result':{'structuredContent':{}}}),
    (200,{'result':{'structuredContent':{}}}),
    (200,{'id':1,'error':None,'result':{'structuredContent':{}}}),
    (200,{'id':1,'error':{'code':-1},'result':{'structuredContent':{}}}),
    (200,{'id':1,'result':{'isError':True,'structuredContent':{}}}),
    (200,{'id':1,'result':{'isError':None,'structuredContent':{}}}),
    (200,{'id':1}), (200,{'id':1,'result':None}),
    (200,{'id':1,'result':{}}), (200,{'id':1,'result':{'structuredContent':None}}),
    (200,{'id':1,'result':{'structuredContent':{'unknown':1}}})):
   with self.assertRaises(RuntimeError):self.rpc(http,doc)
