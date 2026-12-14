import sys, unittest
from pathlib import Path
import pandas as pd
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine import JimatWatt, VirtualMeter, CommunityEngine, HomeEngine, load_power, load_daily, features, timestamp

class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=JimatWatt();cls.rows=[]
        while (r:=cls.app.tick()) is not None: cls.rows.append(r)
    def test_replay_and_reset(self):
        self.assertEqual(len(self.rows),20);self.assertEqual(self.rows[0]['community']['status'],'NORMAL')
        self.app.reset();self.assertEqual(self.app.tick()['time_kst'],self.rows[0]['time_kst'])
    def test_alert_sequence(self):
        states={r['time_kst'][11:16]:r['community'] for r in self.rows}
        self.assertEqual(states['17:30']['status'],'PEAK WATCH');self.assertAlmostEqual(states['17:30']['risk_score_60min'],.575165,places=5)
        self.assertEqual(states['18:00']['status'],'HIGH DEMAND');self.assertTrue(states['18:15']['buzzer']);self.assertIsNone(states['18:15']['risk_score_60min']);self.assertEqual(states['19:15']['status'],'NORMAL')
        self.app.community.reset();r=self.rows[9];self.assertTrue(self.app.community.evaluate(r)['buzzer']);self.assertFalse(self.app.community.evaluate(r)['buzzer'])
    def test_missing(self):
        d=load_power();t=timestamp('2017-01-03 16:00');d.loc[t,'house_00_kw']=np.nan
        r=VirtualMeter(d,t,t).next();self.assertIsNone(r['combined_kw']);self.assertEqual(CommunityEngine(d).evaluate(r)['status'],'DATA GAP')
    def test_causal_features(self):
        d=load_power();t=timestamp('2017-01-03 17:30');_,a=features(d);d.loc[d.index>t,:]=999.;_,b=features(d)
        pd.testing.assert_series_equal(a.loc[t],b.loc[t])
    def test_home(self):
        h=self.app.home;r=h.evaluate('H01','2017-01-21',380)
        self.assertAlmostEqual(r['projected_month_end_kwh'],405.978108,places=5);self.assertEqual(r['missing_days'],4);self.assertEqual(r['status'],'BUDGET ALERT');self.assertEqual(h.evaluate('H01','2017-01-21',420)['status'],'ON TRACK')
    def test_no_partial_day(self):
        self.assertEqual(self.rows[0]['home']['H01']['as_of_completed_day'],'2017-01-02')
        self.assertEqual(VirtualMeter(load_power(),'2017-01-03 23:45','2017-01-03 23:45').next()['available_at_kst'],'2017-01-04T00:00:00+09:00')
if __name__=='__main__':unittest.main()
