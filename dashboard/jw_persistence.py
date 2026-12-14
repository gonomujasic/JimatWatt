"""Copy this adapter beside the existing app.py. No new RF model is trained."""
import math
import os
import requests

class PersistenceError(RuntimeError): pass

def call(method, path, data=None):
    url=os.getenv('JIMATWATT_API_URL','').rstrip('/')
    key=os.getenv('DASHBOARD_API_KEY','')
    if not url or not key: raise PersistenceError('Database API not configured')
    try:
        response=requests.request(method,url+path,json=data,headers={'X-API-Key':key},timeout=3)
        response.raise_for_status()
        return response.json()
    except (requests.RequestException,ValueError) as exc:
        raise PersistenceError('Database API request failed') from exc

def number(v):
    try:
        n=float(v)
        return n if math.isfinite(n) else None
    except (ValueError,TypeError):return None

def save_snapshot(channel, historical_time, payload, predictions):
    return call('POST','/v1/snapshots',{
        'channel':channel,'historical_time':str(historical_time),
        'fields':{f'field{i}':number(payload.get(f'field{i}')) for i in range(1,9)},
        'status':str(payload.get('status',''))[:512],
        'predictions':{str(k):number(v) for k,v in predictions.items()},
    })

def latest_occupancy(household):
    return call('GET','/v1/occupancy/'+household)
