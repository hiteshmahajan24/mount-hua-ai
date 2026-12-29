import unittest
from unittest.mock import patch
from hosted_catalog import MetadataDrive,MetadataPreconditionConflict,MetadataReadChanged
from services.private_archive import ArchiveError
class Response:
 def __init__(self,status,body=b'x'):self.status_code=status;self.body=body
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def iter_content(self,n):yield self.body
class Backend:
 def __init__(self,status):self.status=status
 def verify_folder(self):pass
 def verify_object(self,oid):pass
 def _request(self,*args,**kwargs):return Response(self.status)
class MetadataConflictTests(unittest.TestCase):
 def test_only_formal_412_labeled_definite_no_write(self):
  with self.assertRaises(MetadataPreconditionConflict):MetadataDrive(Backend(412)).replace('fixture-id',b'fixture','"revision"')
  try:MetadataDrive(Backend(503)).replace('fixture-id',b'fixture','"revision"')
  except ArchiveError as exc:self.assertNotIsInstance(exc,MetadataPreconditionConflict)
  else:self.fail('503 must remain uncertain')
 def test_read_revision_change_typed_before_mutation(self):
  d=MetadataDrive(Backend(200))
  with patch.object(d,'_revision',side_effect=['"older"','"newer"']):
   with self.assertRaises(MetadataReadChanged):d.read('fixture-id')
