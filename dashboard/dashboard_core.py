"""Presentation helpers. Core model and alarm logic are deliberately unchanged."""
from dataclasses import dataclass, field
from pathlib import Path
import time
import numpy as np
import pandas as pd
from engine import JimatWatt, HOUSES, ROOT, STEP, START, END, load_power, timestamp

@dataclass
class Replay:
    engine: JimatWatt
    rows: list = field(default_factory=list)
    playing: bool = False
    due: float = 0.0
    finished: bool = False

    @classmethod
    def create(cls, start='2017-01-03 16:00', end='2017-01-03 20:45'):
        r=cls(JimatWatt(start=start,end=end)); r.advance(); return r

    def advance(self):
        if self.finished: return None
        row=self.engine.tick()
        if row is None:
            self.finished=True;self.playing=False;return None
        self.rows.append(row)
        if self.engine.meter.cursor>=self.engine.meter.end:
            self.finished=True;self.playing=False
        return row

    def reset(self):
        self.engine.reset();self.rows.clear();self.playing=False;self.finished=False;self.due=0.;self.advance()

    def play(self, seconds):
        if not self.finished:
            self.playing=True;self.due=time.monotonic()+seconds

    def pulse(self, seconds, now=None):
        now=time.monotonic() if now is None else now
        if self.playing and now>=self.due:
            self.advance();self.due=now+seconds

    def set_target(self,house,target):
        self.engine.targets[house]=float(target)
        # Latest home state depends on completed date, not on a new meter tick.
        if self.rows:
            current=self.rows[-1]; old=current['home'][house]
            if old.get('as_of_completed_day'):
                current['home'][house]=self.engine.home.evaluate(house,old['as_of_completed_day'],float(target))
            else: current['home'][house]={**old,'target_kwh':float(target)}

    def history(self):
        return pd.DataFrame([{'available_at':pd.Timestamp(r['available_at_kst']), 'Community':r['combined_kw'], **r['households_kw'], 'Status':r['community']['status']} for r in self.rows])

STRATEGIES={'Uniform (2 hours later)':'uniform','Staggered (4 intervals)':'staggered','Historical low-demand':'historical_low'}
PRESETS={'Conservative':(.3,.1),'Moderate':(.5,.2),'Optimistic':(.7,.3),'Full participation':(1.,.3)}

class DemandResponse:
    """Same open-loop scenario logic as the prior analysis. No future actuals for destination choice."""
    def __init__(self,root=ROOT):
        d=load_power(root); self.power=d.sum(axis=1,min_count=3)
        self.train=self.power[self.power.index<START]
        self.historical=self.train.groupby(self.train.index.hour*4+self.train.index.minute//15).mean()
        import joblib
        self.threshold=float(joblib.load(root/'models/community_peak_classifier.joblib')['peak_threshold_kw'])
        risk=pd.read_csv(root/'data/evaluation/community_risk_replay.csv',parse_dates=['time_kst']).set_index('time_kst')
        self.flags=risk['watch'].astype(str).str.lower().eq('true')
        self.jan=self.power[(self.power.index>=START)&(self.power.index<END)]
        self.days=[str(day.date()) for day,g in self.jan.groupby(self.jan.index.normalize()) if len(g)==96 and g.notna().all()]
    def simulate(self,day,participation,flexibility,strategy):
        if day not in self.days: raise ValueError('Choose a complete day.')
        if not 0<=participation<=1 or not 0<=flexibility<=1 or strategy not in STRATEGIES.values(): raise ValueError('Invalid scenario.')
        start=timestamp(day);g=self.jan.loc[start:start+pd.Timedelta(hours=23,minutes=45)]
        arr=g.to_numpy();net=arr.copy();moved=0.
        active=np.array([any(self.flags.get(t-k*STEP,False) for k in range(1,5)) for t in g.index]);applied=np.zeros(96,dtype=bool)
        for i in range(96):
            if not active[i] or i+15>=96: continue
            if strategy=='uniform': dest=[i+8]
            elif strategy=='staggered': dest=list(range(i+8,i+12))
            else: dest=sorted(range(i+8,i+16),key=lambda j:self.historical.loc[j])[:4]
            shift=arr[i]*participation*flexibility
            net[i]-=shift;net[dest]+=shift/len(dest);moved+=shift*.25;applied[i]=shift>0
        assert np.isclose(net.sum(),arr.sum()) and (net>=-1e-10).all()
        old=float(arr.max());new=float(net.max())
        return {'date':day,'baseline_peak_kw':old,'new_peak_kw':new,'peak_reduction_pct':100*(1-new/old),'shifted_kwh':moved,'daily_kwh':float(arr.sum()*.25),'new_peak_above_original':new>old+1e-9,'baseline_high_slots':int(sum(arr>=self.threshold)),'new_high_slots':int(sum(net>=self.threshold)),'alerted_slots':int(sum(active))},pd.DataFrame({'time_kst':g.index,'Baseline':arr,'With response':net,'Warning active':active,'Shift applied':applied})
    def all_days(self,participation,flexibility,strategy):
        return pd.DataFrame([self.simulate(d,participation,flexibility,strategy)[0] for d in self.days])
