"""Recreated fake API and verification tests; original v0.4.3 file unavailable."""
import unittest
from urllib.parse import parse_qs,urlparse
from thingspeak_client import ThingSpeakClient,Channel
from home_sync import HomeSync

class FakeAPI:
    def __init__(self):self.feed={};self.entry=0;self.calls=[]
    def __call__(self,req):
        self.calls.append(req)
        if req.get_method()=='POST':
            self.entry+=1;self.feed={'channel_id':102,'entry_id':self.entry,**{k:v[0] for k,v in parse_qs(req.data.decode()).items()}}
        return dict(self.feed)

class SyncTests(unittest.TestCase):
    def setUp(self):
        self.now=0.;self.api=FakeAPI();self.cloud=ThingSpeakClient({'H01':Channel(102,'w','r')},self.api,lambda:self.now);self.sync=HomeSync(lambda:self.now);self.p={**{f'field{i}':float(i) for i in range(1,9)},'status':'test'}
    def test_verify_and_dedup(self):
        self.sync.select(('H01','date',102),self.p,True);self.sync.tick(self.cloud);self.assertEqual(self.sync.phase,'VERIFIED');self.sync.tick(self.cloud);self.assertEqual(len(self.api.calls),2)
    def test_rate_limit_and_mismatch(self):
        self.sync.select(('H01','date',102),self.p,True);self.sync.tick(self.cloud);self.sync.select(('H01','date',102),{**self.p,'field1':9.},True);self.sync.tick(self.cloud);self.assertEqual(self.sync.phase,'QUEUED');self.now=20;self.sync.tick(self.cloud);self.assertEqual(self.sync.phase,'VERIFIED');self.api.feed['field2']='999';self.sync.manual_check(self.cloud);self.assertEqual(self.sync.phase,'VERIFYING')
