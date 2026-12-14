import unittest
from engine import load_power,load_daily,HomeEngine,HOUSES,timestamp
from home_meter import HomeMeter,meter_payload
from home_sync import HomeSync
from thingspeak_client import ThingSpeakClient,Channel
from test_home_sync import FakeAPI

class MeterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.power=load_power();cls.home=HomeEngine(load_daily())
    def meter(self,p=None):return HomeMeter(self.power if p is None else p,self.home,'H01','2017-01-21','15:00')
    def test_demo_transition(self):
        m=self.meter();self.assertEqual(m.projection(420)['status'],'ON TRACK');m.running=True
        for i in range(6):
            m.advance();v=m.projection(420);self.assertEqual(v['status'],'HIGH USAGE' if i<5 else 'BUDGET RISK')
        self.assertAlmostEqual(v['repeat_kwh'],421.349,places=2);self.assertEqual(meter_payload(v,'2017-01-21')['field6'],5)
        energy=m.observed;m.running=False;m.advance();v=m.projection(420)
        self.assertEqual(v['status'],'ON TRACK');self.assertGreater(m.observed,energy);self.assertAlmostEqual(v['adjusted_kwh'],407.0738,places=3)
    def test_no_double_count(self):
        m=self.meter();m.running=True;m.advance();v=m.projection(420)
        self.assertAlmostEqual(v['adjusted_kwh'],m.base['projected_month_end_kwh']+m.observed+m.estimated_missing-m.expected_elapsed)
        self.assertAlmostEqual(v['repeat_kwh'],v['adjusted_kwh']+m.detected*9)
        self.assertAlmostEqual(v['estimated_mtd_kwh'],m.base['estimated_mtd_kwh']+m.observed+m.estimated_missing)
    def test_switch_does_not_consume_before_measurement(self):
        m=self.meter();before=m.projection(420);m.running=True;self.assertEqual(before,m.projection(420));m.advance();m.running=False;self.assertEqual(m.projection(420)['status'],'HIGH USAGE')
    def test_future_not_read(self):
        p=self.power.copy();p.loc[p.index>=timestamp('2017-01-22 15:15'),HOUSES['H01']]=900.;a=self.meter();b=self.meter(p);a.running=b.running=True;a.advance();b.advance();self.assertEqual(a.projection(420),b.projection(420))
    def test_gap(self):
        p=self.power.copy();p.loc[timestamp('2017-01-22 15:00'),HOUSES['H01']]=float('nan');m=self.meter(p);e=m.observed;m.running=True;m.advance();v=m.projection(420);self.assertEqual(m.observed,e);self.assertEqual(v['status'],'DATA UNAVAILABLE');self.assertEqual(v['current_day_missing_slots'],1);self.assertGreater(m.estimated_missing,0)
    def test_reset(self):
        m=self.meter();base=m.projection(420);m.running=True;m.advance();m.reset();self.assertEqual(m.projection(420),base);self.assertFalse(m.running)
    def test_cloud_sequence(self):
        m=self.meter();clock=[0.];api=FakeAPI();cloud=ThingSpeakClient({'H01':Channel(102,'w','r')},api,lambda:clock[0]);sync=HomeSync(lambda:clock[0]);codes=[]
        for i in range(8):
            if i==1:m.running=True
            if i==7:m.running=False
            if i:m.advance()
            clock[0]=20*i;v=m.projection(420);sync.select(('H01','2017-01-21',102),meter_payload(v,'2017-01-21'),True);sync.tick(cloud);self.assertEqual(sync.phase,'VERIFIED');codes.append(int(float(api.feed['field6'])))
        self.assertEqual(codes,[0,3,3,3,3,3,5,0])
if __name__=='__main__':unittest.main()
