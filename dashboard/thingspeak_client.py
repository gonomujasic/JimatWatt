"""ThingSpeak transport and field contract. No API keys are logged or exported."""
from dataclasses import dataclass, field
from pathlib import Path
import json, math, time
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError

BASE='https://api.thingspeak.com'
MIN_INTERVAL=16.0
CHANNELS=('Community','H00','H01','H12')
COMMUNITY_FIELDS=('H00 demand (kW)','H01 demand (kW)','H12 demand (kW)','Combined demand (kW)','60-min risk score (%)','Alert code','30-min forecast (kW)','Buzzer trigger')
HOME_FIELDS=('Estimated MTD (kWh)','Monthly target (kWh)','Projected month-end (kWh)','Tomorrow forecast (kWh)','Recommended daily limit (kWh/day)','Alert code','Missing days','Expected excess (kWh)')
COMMUNITY_CODES={'NORMAL':0,'PEAK WATCH':1,'HIGH DEMAND':2,'PEAK ALERT':3,'DATA GAP':4,'FORECAST UNAVAILABLE':5}
HOME_CODES={'ON TRACK':0,'BUDGET ALERT':1,'TARGET EXCEEDED':2,'DATA UNAVAILABLE':4,'HIGH USAGE':3,'BUDGET RISK':5}

class CloudError(Exception): pass

@dataclass(frozen=True)
class Channel:
    channel_id: int
    write_key: str=field(repr=False)
    read_key: str=field(repr=False)


def load_channels(path):
    path=Path(path)
    if not path.exists():return {}
    try:
        raw=json.loads(path.read_text())
        if not isinstance(raw,dict):raise ValueError
        result={}
        for name in CHANNELS:
            v=raw.get(name,{})
            if not isinstance(v,dict):raise ValueError
            cid=v.get('channel_id'); w=v.get('write_key',''); r=v.get('read_key','')
            if cid in ('',None,0,'0') and not w and not r:continue
            if not isinstance(w,str) or not isinstance(r,str):raise ValueError
            cid=int(cid);w=w.strip();r=r.strip()
            if cid<=0 or not w or not r:raise ValueError
            result[name]=Channel(cid,w,r)
        if len({v.channel_id for v in result.values()})!=len(result):raise ValueError
        if len({v.write_key for v in result.values()})!=len(result):raise ValueError
        return result
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
        raise CloudError('Invalid cloud_config.json. Check JSON syntax, unique channel IDs and both API keys; leave unused channels blank.') from None


def numeric(v):
    if v is None:return None
    v=float(v)
    return round(v,6) if math.isfinite(v) else None


def make_payload(values,status):
    return {**{f'field{i}':numeric(v) for i,v in enumerate(values,1)},'status':status}


def community_payload(row):
    c=row['community'];risk=c['risk_score_60min'];h=row['households_kw']
    return make_payload([h['H00'],h['H01'],h['H12'],row['combined_kw'],None if risk is None else 100*risk,COMMUNITY_CODES[c['status']],c['forecast_kw'].get('30'),int(c['buzzer'])],f"REPLAY KST {row['available_at_kst']} | {c['status']}")


def home_payload(v,day):
    return make_payload([v.get('estimated_mtd_kwh'),v['target_kwh'],v.get('projected_month_end_kwh'),v.get('next_day_kwh'),v.get('daily_limit_kwh'),HOME_CODES[v['status']],v.get('missing_days'),v.get('expected_excess_kwh')],f"REPLAY KST completed day {day} | {v['house']} | {v['status']}")


def request_json(req,timeout=5):
    try:
        with urlopen(req,timeout=timeout) as response:
            return json.loads(response.read().decode('utf-8'))
    except HTTPError as e:
        raise CloudError(f'ThingSpeak HTTP {e.code}. Check keys, channel and rate limits.') from None
    except (URLError,TimeoutError,OSError):
        raise CloudError('Network/TLS error or timeout. Check internet and retry manually.') from None
    except (ValueError,UnicodeError):
        raise CloudError('Unexpected ThingSpeak response.') from None


class ThingSpeakClient:
    """Rate limit per channel; deduplicate Streamlit reruns; no implicit retry after failure."""
    def __init__(self,channels,transport=request_json,clock=time.monotonic):
        self.channels=channels;self.transport=transport;self.clock=clock
        self.last_attempt={};self.last_auto={};self.results={}
    def remaining(self,name):
        if name not in self.channels:return 0.
        last=self.last_attempt.get(self.channels[name].channel_id)
        return max(0.,MIN_INTERVAL-(self.clock()-last)) if last is not None else 0.
    def publish(self,name,payload,automatic=False):
        if name not in self.channels:return {'state':'NOT CONFIGURED','detail':'Configure this channel first.'}
        channel=self.channels[name];signature=json.dumps(payload,sort_keys=True,allow_nan=False)
        if automatic and self.last_auto.get(name)==signature:
            return self.results.get(name,{'state':'UNCHANGED','detail':'Already attempted.'})
        wait=self.remaining(name)
        if wait>0:return {'state':'RATE LIMITED','detail':f'Wait {math.ceil(wait)} s before sending again.'}
        # Mark attempts, even on errors; timeout could mean the write reached the cloud.
        self.last_attempt[channel.channel_id]=self.clock();self.last_auto[name]=signature
        body={k:v for k,v in payload.items() if v is not None}
        req=Request(BASE+'/update.json',data=urlencode(body).encode(),headers={'Content-Type':'application/x-www-form-urlencoded','THINGSPEAKAPIKEY':channel.write_key},method='POST')
        try:
            data=self.transport(req)
            if not isinstance(data,dict) or int(data.get('entry_id',0))<=0:raise CloudError('Write rejected (no positive entry ID). Check keys and interval.')
            if int(data.get('channel_id',0))!=channel.channel_id:raise CloudError('Write key belongs to a different channel. Check configuration before retrying.')
            result={'state':'SENT','detail':f"Entry #{int(data['entry_id'])} accepted",'entry_id':int(data['entry_id']),'created_at':data.get('created_at'),'historical_status':payload['status']}
        except CloudError as e:result={'state':'ERROR','detail':str(e)}
        except (ValueError,TypeError,KeyError):result={'state':'ERROR','detail':'Unexpected write response.'}
        self.results[name]=result;return result
    def read_last(self,name):
        if name not in self.channels:raise CloudError('Channel not configured.')
        channel=self.channels[name]
        req=Request(f'{BASE}/channels/{channel.channel_id}/feeds/last.json?'+urlencode({'api_key':channel.read_key,'status':'true'}))
        data=self.transport(req)
        if not isinstance(data,dict) or not data.get('entry_id'):raise CloudError('No readable feed yet. Check Read API key or publish first.')
        # Only safe, expected fields are displayed.
        return {k:data.get(k) for k in ('entry_id','created_at','status',*(f'field{i}' for i in range(1,9)))}
