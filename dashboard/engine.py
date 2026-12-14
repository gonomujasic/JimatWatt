"""JimatWatt offline replay and prediction engines. All replay times are KST."""
from pathlib import Path
from calendar import monthrange
from functools import lru_cache
import pandas as pd
import numpy as np
import joblib

ROOT = Path(__file__).resolve().parent
HOUSES = {'H00':'house_00_kw','H01':'house_01_kw','H12':'house_12_kw'}
START = pd.Timestamp('2017-01-01',tz='Asia/Seoul')
END = pd.Timestamp('2017-02-01',tz='Asia/Seoul')
STEP = pd.Timedelta(minutes=15)

def load_power(root=ROOT):
    d = pd.read_csv(root/'data/household_demand_15min.csv',index_col='time_kst',parse_dates=True).sort_index().asfreq('15min')
    d.index = d.index.tz_convert('Asia/Seoul')
    return d.loc[d.index<END,list(HOUSES.values())]

def load_daily(root=ROOT):
    d=pd.read_csv(root/'data/ml_daily_household.csv',parse_dates=['date_kst'])
    return {h:d[d.house==int(h[1:])].set_index('date_kst').total_kwh.sort_index().dropna() for h in HOUSES}

def features(d):
    p=d[list(HOUSES.values())].sum(axis=1,min_count=3)
    x=pd.DataFrame({'current':p,**{c:d[c] for c in HOUSES.values()}})
    for lag in (1,2,4): x[f'lag_{lag}']=p.shift(lag)
    x['mean_4']=p.rolling(4).mean(); x['std_4']=p.rolling(4).std(); x['change_1']=p-p.shift()
    a=2*np.pi*(p.index.hour*60+p.index.minute)/1440
    x['time_sin']=np.sin(a);x['time_cos']=np.cos(a);x['weekend']=(p.index.dayofweek>=5).astype(int)
    return p,x

def home_features(hist,date):
    z=hist.to_numpy();day=date.dayofweek
    return [z[-1],z[-2],z[-3],z[-7],np.mean(z[-3:]),np.mean(z[-7:]),np.std(z[-3:]),np.std(z[-7:]),(date-hist.index[-1]).days,day,int(day>=5),np.mean(z[-7:])-np.mean(z[-3:])]

def timestamp(t):
    t=pd.Timestamp(t)
    return t.tz_localize('Asia/Seoul') if t.tz is None else t.tz_convert('Asia/Seoul')

def number(v): return None if pd.isna(v) else float(v)

class VirtualMeter:
    """One cursor shared by all three meters. Never fill a missing reading with zero."""
    def __init__(self,d,start='2017-01-03 16:00',end='2017-01-03 20:45'):
        self.d=d;self.start=timestamp(start);self.end=timestamp(end)
        if not START<=self.start<=self.end<END or self.start not in d.index or self.end not in d.index:
            raise ValueError('Select aligned 15-minute timestamps within January 2017 (KST).')
        self.cursor=self.start-STEP
    def reset(self): self.cursor=self.start-STEP
    def next(self):
        t=self.cursor+STEP
        if t>self.end: return None
        self.cursor=t
        row=self.d.loc[t]
        return {'time_kst':t.isoformat(),'available_at_kst':(t+STEP).isoformat(),'households_kw':{h:number(row[c]) for h,c in HOUSES.items()},'combined_kw':number(row.sum(min_count=3))}

class CommunityEngine:
    def __init__(self,d,root=ROOT):
        self.d=d;self.bundle=joblib.load(root/'models/community_peak_classifier.joblib')
        self.reg=joblib.load(root/'models/community_regressors.joblib')
        self.threshold=float(self.bundle['peak_threshold_kw']);self.watch=float(self.bundle['alert_score_threshold']);self.previous=None
        self.p,self.x=features(d)
        self.bundle['model'].n_jobs=1
        for m in self.reg['models'].values(): m.n_jobs=1
    def reset(self): self.previous=None
    def evaluate(self,reading):
        t=timestamp(reading['time_kst']);p=reading['combined_kw'];x=self.x.loc[[t],self.bundle['features']];valid=x.notna().all(axis=None)
        risk=None;forecast={str(k):None for k in self.reg['models']}
        if valid:
            forecast={str(k):float(m.predict(x)[0]) for k,m in self.reg['models'].items()}
            if p is not None and p<self.threshold: risk=float(self.bundle['model'].predict_proba(x)[0,1])
        if p is None: status='DATA GAP';msg='Missing meter readings; community demand unavailable.'
        elif p>=self.threshold: status='PEAK ALERT';msg='Reduce or defer non-essential electricity use now.'
        elif p>=.8*self.threshold: status='HIGH DEMAND';msg='Consider postponing flexible loads.'
        elif risk is not None and risk>=self.watch: status='PEAK WATCH';msg='Peak risk within 60 minutes; consider delaying heavy usage.'
        elif risk is None: status='FORECAST UNAVAILABLE';msg='Waiting for sufficient valid recent readings.'
        else: status='NORMAL';msg='Community demand below warning levels.'
        # A missing reading does not re-arm a latched peak alarm.
        buzzer=status=='PEAK ALERT' and self.previous!='PEAK ALERT'
        if status not in ('DATA GAP','FORECAST UNAVAILABLE'): self.previous=status
        return {'status':status,'message':msg,'buzzer':buzzer,'risk_score_60min':risk,'forecast_kw':forecast,'peak_threshold_kw':self.threshold,'high_threshold_kw':.8*self.threshold,'watch_score_threshold':self.watch,'forecast_available':bool(valid)}

class HomeEngine:
    def __init__(self,daily,root=ROOT):
        self.daily=daily;self.models=joblib.load(root/'models/home_regressors.joblib')['models']
        for m in self.models.values(): m.n_jobs=1
    @lru_cache(maxsize=256)
    def projection(self,house,asof):
        # asof is the final completed calendar day, not the current partial day.
        asof=pd.Timestamp(asof).normalize();s=self.daily[house];past=s[s.index<=asof];mtd=past[past.index>=asof.replace(day=1)]
        days=monthrange(asof.year,asof.month)[1];remaining=days-asof.day
        if not len(mtd) or len(past)<7: return None
        observed=float(mtd.sum());elapsed=float(mtd.mean()*asof.day);missing=asof.day-len(mtd)
        model=self.models[house];hist=past.copy();seq=[]
        for date in pd.date_range(asof+pd.Timedelta(days=1),periods=remaining):
            v=float(model.predict([home_features(hist,date)])[0]);seq.append(v);hist.loc[date]=v
        return {'as_of_completed_day':asof.date().isoformat(),'observed_mtd_kwh':observed,'estimated_mtd_kwh':elapsed,'missing_days':missing,'observed_days':len(mtd),'remaining_days':remaining,'next_day_kwh':seq[0] if seq else None,'projected_month_end_kwh':elapsed+sum(seq),'method':'RF recursive + elapsed missing-day mean estimate'}
    def evaluate(self,house,asof,target):
        if house not in HOUSES or not np.isfinite(target) or target<=0: raise ValueError('Valid house and positive monthly target required.')
        data=self.projection(house,asof)
        if data is None:return {'house':house,'target_kwh':target,'status':'DATA UNAVAILABLE','message':'Not enough completed-day observations for this month.'}
        remain=target-data['estimated_mtd_kwh'];excess=data['projected_month_end_kwh']-target
        status='TARGET EXCEEDED' if remain<0 else 'BUDGET ALERT' if excess>0 else 'ON TRACK'
        limit=max(0,remain/data['remaining_days']) if data['remaining_days'] else None
        return {'house':house,'target_kwh':target,**data,'remaining_budget_kwh':remain,'expected_excess_kwh':max(0,excess),'daily_limit_kwh':limit,'status':status,'message':('Estimated target already exceeded.' if remain<0 else f'Keep daily consumption at or below {limit:.2f} kWh.' if status=='BUDGET ALERT' and limit is not None else 'Within projected target.')}

class JimatWatt:
    def __init__(self,root=ROOT,start='2017-01-03 16:00',end='2017-01-03 20:45',targets=None):
        d=load_power(root);self.meter=VirtualMeter(d,start,end);self.community=CommunityEngine(d,root);self.home=HomeEngine(load_daily(root),root)
        self.targets={'H00':330.,'H01':380.,'H12':140.};self.targets.update(targets or {})
    def reset(self): self.meter.reset();self.community.reset()
    def tick(self):
        r=self.meter.next()
        if r is None:return None
        # Interval-start labels are assumed; only release the 15-min average at interval end.
        available=timestamp(r['available_at_kst']);completed=available.normalize().tz_localize(None)-pd.Timedelta(days=1)
        # Do not display December as the January budget before any January day completes.
        home={h:self.home.evaluate(h,completed,self.targets[h]) if completed>=pd.Timestamp('2017-01-01') else {'house':h,'target_kwh':self.targets[h],'status':'DATA UNAVAILABLE','message':'First January day not completed.'} for h in HOUSES}
        return {**r,'community':self.community.evaluate(r),'home':home}
