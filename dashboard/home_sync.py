"""Reconstructed nonblocking ThingSpeak write/readback state machine."""
import time
import math
from thingspeak_client import CloudError

class HomeSync:
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.identity=None;self.payload=None;self.enabled=False;self.phase='LOCAL ONLY';self.detail='';self.entry=None;self.feed=None;self.next_check=0.;self.attempts=0
    def select(self,identity,payload,enabled):
        changed=identity!=self.identity or payload!=self.payload
        enabling=enabled and not self.enabled
        self.enabled=enabled
        if changed or enabling:
            self.identity=identity;self.payload=dict(payload);self.entry=None;self.feed=None;self.attempts=0
            self.phase='QUEUED' if enabled else 'LOCAL ONLY';self.detail='Waiting for next permitted write.' if enabled else ''
        elif not enabled and self.phase=='QUEUED':self.phase='LOCAL ONLY'
    def request(self):
        if self.payload is not None:self.phase='QUEUED';self.detail='Manual publish requested.';self.entry=None;self.attempts=0
    def _verify(self,cloud):
        try:
            feed=cloud.read_last(self.identity[0]);self.feed=feed
            def matches(k,v):
                actual=feed.get(k)
                if k=='status':return actual==v
                if v is None:return actual in (None,'')
                try:return math.isclose(float(actual),float(v),rel_tol=1e-9,abs_tol=1e-6)
                except (TypeError,ValueError):return False
            if (self.entry is None or int(feed['entry_id'])==self.entry) and all(matches(k,v) for k,v in self.payload.items()):
                self.entry=int(feed['entry_id']);self.phase='VERIFIED';self.detail='All eight fields and historical status match.';return
            self.detail='Latest cloud entry does not yet match.'
        except (CloudError,ValueError,TypeError,KeyError) as exc:self.detail=str(exc)
        self.attempts+=1;self.next_check=self.clock()+2
        self.phase='NOT VERIFIED' if self.attempts>=5 else 'VERIFYING'
    def manual_check(self,cloud):
        if self.identity is not None:self.attempts=0;self._verify(cloud)
    def tick(self,cloud):
        if self.identity is None:return
        name=self.identity[0]
        if self.phase=='QUEUED':
            if cloud.remaining(name)>0:return
            result=cloud.publish(name,self.payload)
            if result['state']=='RATE LIMITED':return
            if result['state']!='SENT':self.phase='ERROR';self.detail=result['detail'];return
            self.entry=result['entry_id'];self.phase='VERIFYING';self.next_check=self.clock();self.attempts=0
        if self.phase=='VERIFYING' and self.clock()>=self.next_check:self._verify(cloud)
