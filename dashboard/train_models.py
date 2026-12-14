"""Reproduce existing analysis model configurations; no January observations in fit."""
import joblib
import pandas as pd
from sklearn.ensemble import RandomForestRegressor,RandomForestClassifier
from engine import ROOT,START,features,load_power,load_daily,home_features

def train():
    p,x=features(load_power());valid=x.notna().all(axis=1);threshold=p[p.index<START].quantile(.9)
    cfg=dict(n_estimators=60,max_depth=10,min_samples_leaf=5,random_state=42,n_jobs=2)
    models={}
    for k in (1,2,4):
        y=p.shift(-k);mask=valid&y.notna()&(p.index+pd.Timedelta(minutes=15*k)<START)
        models[k*15]=RandomForestRegressor(**cfg).fit(x[mask],y[mask]);print('Community regression',k*15,'min:',mask.sum(),'training rows')
    joblib.dump({'models':models,'features':list(x.columns),'train_before':str(START)},ROOT/'models/community_regressors.joblib',compress=3)
    future=pd.concat([p.shift(-k) for k in range(1,5)],axis=1);mask=valid&future.notna().all(axis=1)&(p<threshold)&(p.index+pd.Timedelta(hours=1)<START)
    y=future.max(axis=1,skipna=False).ge(threshold)
    clf=RandomForestClassifier(**cfg).fit(x[mask],y[mask]);joblib.dump({'model':clf,'features':list(x.columns),'peak_threshold_kw':float(threshold),'alert_score_threshold':.15,'train_before':str(START)},ROOT/'models/community_peak_classifier.joblib',compress=3);print('Community classifier:',mask.sum(),'training rows; peak',threshold)
    homes={}
    for h,s in load_daily().items():
        s=s[s.index<'2017-01-01'];xx=[home_features(s.iloc[:i],s.index[i]) for i in range(7,len(s))];yy=s.iloc[7:]
        homes[h]=RandomForestRegressor(n_estimators=200,max_depth=5,min_samples_leaf=3,random_state=42,n_jobs=2).fit(xx,yy);print(h,len(yy),'training rows')
    joblib.dump({'models':homes,'train_before':'2017-01-01'},ROOT/'models/home_regressors.joblib',compress=3)
if __name__=='__main__':train()
