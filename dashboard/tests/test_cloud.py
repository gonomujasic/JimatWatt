import sys, unittest, json, tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from thingspeak_client import *
from dashboard_core import Replay

class FakeAPI:
    def __init__(self): self.calls=[];self.entry=0;self.feeds={};self.reply=None
    def __call__(self,req):
        self.calls.append(req)
        if isinstance(self.reply,Exception):raise self.reply
        if self.reply is not None:return self.reply
        if req.get_method()=='POST':
            values={k:v[0] for k,v in parse_qs(req.data.decode()).items()}
            keys={'write-community':101,'write-home':102}
            cid=keys[req.get_header('Thingspeakapikey')];self.entry+=1
            self.feeds[cid]={'channel_id':cid,'entry_id':self.entry,'created_at':'2026-12-07T00:00:00Z',**values}
            return self.feeds[cid]
        cid=int(urlparse(req.full_url).path.split('/')[2]);return self.feeds.get(cid,-1)

class CloudTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.replay=Replay.create()
    def setUp(self):
        self.now=0.;self.fake=FakeAPI();self.c=ThingSpeakClient({'Community':Channel(101,'write-community','read-community'),'H01':Channel(102,'write-home','read-home')},self.fake,lambda:self.now)
        self.replay.reset();self.payload=community_payload(self.replay.rows[-1])
    def test_actual_community_payload(self):
        row=self.replay.rows[-1];self.assertAlmostEqual(self.payload['field4'],row['combined_kw'],places=6);self.assertEqual(self.payload['field6'],0);self.assertEqual(self.payload['field8'],0);self.assertIn(row['available_at_kst'],self.payload['status']);self.assertEqual(len(self.payload),9)
        while not self.replay.finished:
            row=self.replay.advance()
            if row['community']['status']=='PEAK ALERT':
                p=community_payload(row);self.assertEqual(p['field6'],3);self.assertEqual(p['field8'],1);self.assertIsNone(p['field5']);break
        else:self.fail('Expected actual peak in demo window')
    def test_actual_home_payload(self):
        h=self.replay.engine.home.evaluate('H01','2017-01-21',380.);p=home_payload(h,'2017-01-21');self.assertAlmostEqual(p['field3'],405.978108,places=4);self.assertEqual(p['field6'],1);self.assertAlmostEqual(p['field5'],10.492255,places=4);self.assertEqual(p['field2'],380.);self.assertEqual(home_payload(self.replay.engine.home.evaluate('H01','2017-01-21',420.),'2017-01-21')['field6'],0)
    def test_send_readback_and_no_secret_in_body(self):
        a=self.c.publish('Community',self.payload);self.assertEqual(a['state'],'SENT');req=self.fake.calls[-1];self.assertEqual(req.get_method(),'POST');self.assertNotIn(b'write-community',req.data);self.assertEqual(req.get_header('Thingspeakapikey'),'write-community');self.assertEqual(self.c.read_last('Community')['entry_id'],a['entry_id']);self.assertNotIn('read-community',str(a))
    def test_rate_limit_and_dedup(self):
        self.c.publish('Community',self.payload,automatic=True);self.assertEqual(self.c.publish('Community',self.payload,automatic=True)['state'],'SENT');self.assertEqual(len(self.fake.calls),1);self.now=1.;p={**self.payload,'field4':9.};self.assertEqual(self.c.publish('Community',p)['state'],'RATE LIMITED');self.now=16.;self.assertEqual(self.c.publish('Community',p,automatic=True)['state'],'SENT');self.assertEqual(len(self.fake.calls),2)
    def test_independent_channels(self):
        self.c.publish('Community',self.payload);v=self.replay.engine.home.evaluate('H01','2017-01-21',380.);self.assertEqual(self.c.publish('H01',home_payload(v,'2017-01-21'))['state'],'SENT');self.assertEqual(len(self.fake.calls),2)
    def test_reject_zero_mismatch_and_network_failure(self):
        self.fake.reply=0;self.assertEqual(self.c.publish('Community',self.payload,automatic=True)['state'],'ERROR');self.now=20;self.c.publish('Community',self.payload,automatic=True);self.assertEqual(len(self.fake.calls),1);self.fake.reply={'channel_id':999,'entry_id':1};self.assertEqual(self.c.publish('Community',self.payload)['state'],'ERROR');self.now=40;self.fake.reply=CloudError('Network/TLS error');self.assertEqual(self.c.publish('Community',self.payload)['state'],'ERROR')
    def test_missing_values_not_zero(self):
        p={**self.payload,'field1':None,'field4':None,'field5':None,'field6':4};self.c.publish('Community',p);body=parse_qs(self.fake.calls[-1].data.decode());self.assertNotIn('field1',body);self.assertNotIn('field4',body);self.assertNotIn('field5',body);self.assertEqual(body['field6'],['4'])
    def test_config_optional_and_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'cloud_config.json';self.assertEqual(load_channels(p),{});p.write_text(json.dumps({'Community':{'channel_id':'101','write_key':'w','read_key':'r'},'H00':{'channel_id':'','write_key':'','read_key':''}}));self.assertEqual(set(load_channels(p)),{'Community'});p.write_text(json.dumps({'Community':{'channel_id':'101','write_key':'w','read_key':'r'},'H00':{'channel_id':'101','write_key':'x','read_key':'y'}}));self.assertRaises(CloudError,load_channels,p)

if __name__=='__main__':unittest.main()
