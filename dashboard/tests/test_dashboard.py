import sys, unittest
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dashboard_core import Replay, DemandResponse, PRESETS
from engine import ROOT

class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dr=DemandResponse();cls.r=Replay.create()
    def test_replay_clock(self):
        r=self.r;r.reset();self.assertEqual(len(r.rows),1);r.play(3);due=r.due;r.pulse(3,due-1);self.assertEqual(len(r.rows),1);r.pulse(3,due);self.assertEqual(len(r.rows),2);r.playing=False;r.pulse(3,due+100);self.assertEqual(len(r.rows),2);r.reset();self.assertEqual(len(r.rows),1)
        while not r.finished:r.advance()
        self.assertEqual(len(r.rows),20);self.assertFalse(r.playing);self.assertIsNone(r.advance());self.assertEqual(len(r.rows),20)
    def test_scenario_reproduces_all_previous_results(self):
        expected=pd.read_csv(ROOT/'data/evaluation/dr_daily_results.csv');self.assertEqual(len(expected),156)
        for x in expected.itertuples():
            v,_=self.dr.simulate(x.date,x.participation,x.flexibility,x.strategy)
            for key in ['baseline_peak_kw','new_peak_kw','peak_reduction_pct','shifted_kwh','daily_kwh','baseline_high_slots','new_high_slots','alerted_slots']:
                self.assertAlmostEqual(v[key],getattr(x,key),places=8)
            self.assertEqual(v['new_peak_above_original'],x.new_peak_above_original)
    def test_energy_conservation_and_no_response(self):
        for day in self.dr.days:
            v,p=self.dr.simulate(day,0,.3,'uniform');np.testing.assert_allclose(p.Baseline,p['With response']);self.assertAlmostEqual(v['peak_reduction_pct'],0)
            for strategy in ['uniform','staggered','historical_low']:
                v,p=self.dr.simulate(day,1,.5,strategy);self.assertAlmostEqual(p.Baseline.sum(),p['With response'].sum(),places=8)
    def test_target_and_history(self):
        r=self.r;r.reset();old=r.rows[-1]['community'].copy();r.set_target('H01',1.);self.assertEqual(r.rows[-1]['home']['H01']['target_kwh'],1.);self.assertEqual(r.rows[-1]['community'],old);self.assertEqual(len(r.history()),1)

if __name__=='__main__':unittest.main()
