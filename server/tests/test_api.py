from datetime import datetime,timedelta
from types import SimpleNamespace
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from jimatwatt.main import create_app, resolve_occupancy, OccupancyIn, Energy, Prediction, Alert

D={'X-API-Key':'device-test-key-123'}
A={'X-API-Key':'dashboard-test-key-123'}
def sample(n): return {'device_id':'stick-01','household':'H01','camera_ok':n is not None,'person_count':n}
def test_state():
    t=datetime(2026,1,1)
    assert resolve_occupancy(None,OccupancyIn(**sample(0)),t)[0]=='UNKNOWN'
    assert resolve_occupancy(None,OccupancyIn(**sample(1)),t)[0]=='OCCUPIED'
    p=SimpleNamespace(last_seen=t,clear_since=t,received_at=t+timedelta(seconds=585),camera_ok=True)
    assert resolve_occupancy(p,OccupancyIn(**sample(0)),t+timedelta(seconds=600))[0]=='AWAY'
    assert resolve_occupancy(p,OccupancyIn(**sample(None)),t+timedelta(seconds=600))[0]=='UNKNOWN'
    assert resolve_occupancy(p,OccupancyIn(**sample(0)),t+timedelta(seconds=800))[0]=='UNKNOWN'
def test_api(tmp_path):
    app=create_app('sqlite:///'+str(tmp_path/'test.db'),D['X-API-Key'],A['X-API-Key'])
    with TestClient(app) as c:
        assert c.get('/health').status_code==200
        assert c.post('/v1/occupancy',json=sample(1)).status_code==401
        assert c.post('/v1/occupancy',headers=D,json=sample(1)).json()['state']=='OCCUPIED'
        assert c.get('/v1/occupancy/H01',headers=A).json()['state']=='OCCUPIED'
        assert c.post('/v1/occupancy',headers=D,json=sample(0)).json()['state']=='OCCUPIED'
        assert c.post('/v1/occupancy',headers=D,json=sample(None)).json()['state']=='UNKNOWN'
        assert c.post('/v1/occupancy',headers=D,json={**sample(1),'camera_ok':False}).status_code==422
        p={'channel':'Community','historical_time':'2017-01-01T00:00:00+09:00','fields':{'field4':1.2,'field6':3,'field8':1},'predictions':{'forecast_30min_kw':1.4}}
        first=c.post('/v1/snapshots',headers=A,json=p).json()
        assert first['duplicate'] is False
        assert c.post('/v1/snapshots',headers=A,json=p).json()=={'id':first['id'],'duplicate':True}
        with Session(app.state.engine) as db:
            for table in (Energy,Prediction,Alert):assert db.scalar(select(func.count()).select_from(table))==1
