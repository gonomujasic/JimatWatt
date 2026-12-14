"""Reconstruction of the v0.6 household meter contract from supplied app/tests.
Expected intraday profile: pre-January median by slot, scaled to RF daily forecast.
Threshold policy is reconstructed, not original source.
"""
import pandas as pd
import numpy as np
from engine import HOUSES, START, END, STEP, timestamp
from thingspeak_client import make_payload, HOME_CODES

class HomeMeter:
    def __init__(self,power,home,house,day,start):
        self.power=power[HOUSES[house]]; self.house=house; self.day=day
        self.base=home.projection(house,day)
        if not self.base or self.base['next_day_kwh'] is None: raise ValueError('Not enough completed daily data.')
        self.today=timestamp(day)+pd.Timedelta(days=1)
        self.start=timestamp(f'{self.today.date()} {start}')
        if not START<=self.today<END or self.start<self.today or self.start>=self.today+pd.Timedelta(days=1) or self.start.minute%15: raise ValueError('Select a valid replay start.')
        train=self.power[self.power.index<START].dropna()
        slots=train.index.hour*4+train.index.minute//15
        med=train.groupby(slots).median().reindex(range(96))
        if med.isna().any() or med.sum()<=0: raise ValueError('Incomplete historical profile.')
        self.expected=med*self.base['next_day_kwh']/(med.sum()*.25)
        # Conservative reconstructed threshold: three median absolute deviations, at least 0.3 kW.
        mad=(train-pd.Series(med.loc[slots].to_numpy(),index=train.index)).abs().groupby(slots).median().reindex(range(96))
        self.threshold=(3*mad).clip(lower=.3)
        self.watts=1000;self.reset()
    def reset(self):
        self.rows=[]; self.running=False; self.playing=False; self.due=0.; self.finished=False
        self.available_at=self.today;self.observed=0.;self.estimated_missing=0.;self.expected_elapsed=0.;self.missing_slots=0;self.detected=0.
        while self.available_at<self.start:self._read(False,False)
    def _read(self,load,record):
        t=self.available_at; slot=t.hour*4+t.minute//15; exp=float(self.expected.iloc[slot]); threshold=float(self.threshold.iloc[slot]); raw=self.power.get(t,np.nan)
        actual=None if pd.isna(raw) else float(raw)+(self.watts/1000 if load else 0.)
        residual=None if actual is None else actual-exp
        active=residual is not None and residual>threshold
        self.expected_elapsed+=exp*.25
        if actual is None:self.estimated_missing+=exp*.25;self.missing_slots+=1
        else:self.observed+=actual*.25
        # Only detected excess within the selected replay window enters the conditional scenario.
        if record and active:self.detected+=residual*.25
        self.available_at=t+STEP
        if record:self.rows.append(dict(time_kst=t,available_at=self.available_at,actual_kw=actual,expected_kw=exp,threshold_kw=threshold,residual_kw=residual,active_excess=active))
        if self.available_at>=self.today+pd.Timedelta(days=1):self.finished=True;self.playing=False
    def advance(self):
        if not self.finished:self._read(self.running,True)
    def projection(self,target):
        target=float(target)
        if not np.isfinite(target) or target<=0:raise ValueError('Positive monthly target required.')
        b=self.base; adjusted=b['projected_month_end_kwh']+self.observed+self.estimated_missing-self.expected_elapsed
        mtd=b['estimated_mtd_kwh']+self.observed+self.estimated_missing
        last=self.rows[-1] if self.rows else None; active=bool(last and last['active_excess']); gap=bool(last and last['actual_kw'] is None)
        repeat=adjusted+self.detected*max(0,b['remaining_days']-1);conditional=active and not gap
        projected=repeat if conditional else adjusted
        daily_limit=max(0,(target-mtd)/max(1,b['remaining_days']-1))
        allowance=max(0,(target-adjusted)/max(1,b['remaining_days']-1)-self.detected)
        minutes=60*allowance/last['residual_kw'] if active else 0.
        if gap:status='DATA UNAVAILABLE';message='Missing meter reading.'
        elif mtd>target:status='TARGET EXCEEDED';message='Estimated target already exceeded.'
        elif adjusted>target:status='BUDGET ALERT';message='Updated forecast exceeds monthly target.'
        elif conditional and repeat>target:status='BUDGET RISK';message='Repeated excess may exceed target.'
        elif active:status='HIGH USAGE';message='Demand above expected normal use.'
        else:status='ON TRACK';message='Within projected target.'
        # Next-day display uses RF forecast for following day, plus conditional excess if active.
        next_day=b['next_day_kwh']+self.detected if conditional else b['next_day_kwh']
        return {**b,'house':self.house,'target_kwh':target,'adjusted_kwh':adjusted,'repeat_kwh':repeat,'estimated_mtd_kwh':mtd,'projected_month_end_kwh':projected,'next_day_kwh':next_day,'daily_limit_kwh':daily_limit,'expected_excess_kwh':max(0,projected-target),'current_day_observed_kwh':self.observed,'current_day_missing_slots':self.missing_slots,'current_day_gap_estimate_kwh':self.estimated_missing,'detected_kwh':self.detected,'active_excess':active,'conditional':conditional,'minutes_to_allowance':minutes,'status':status,'message':message,'available_at_kst':self.available_at.isoformat()}

def meter_payload(v,day):
    return make_payload([v['estimated_mtd_kwh'],v['target_kwh'],v['projected_month_end_kwh'],v['next_day_kwh'],v['daily_limit_kwh'],HOME_CODES[v['status']],v['missing_days'],v['expected_excess_kwh']],f"REPLAY KST {v['available_at_kst']} | completed day {day} | {v['house']} | {v['status']}")
