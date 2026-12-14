"""JimatWatt persistence API. All timestamps are server-received UTC."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import hmac
import json
import os
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Depends
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import create_engine, select, ForeignKey, UniqueConstraint, JSON, String, DateTime, Integer, Boolean
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session

House = Literal['H00', 'H01', 'H12']
Channel = Literal['Community', 'H00', 'H01', 'H12']

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def iso(t):
    return t.isoformat(timespec='seconds') + 'Z' if t else None

class Base(DeclarativeBase): pass

class Occupancy(Base):
    __tablename__ = 'occupancy_readings'
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), index=True)
    household: Mapped[str] = mapped_column(String(12), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    camera_ok: Mapped[bool] = mapped_column(Boolean)
    person_count: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(12))
    last_seen: Mapped[datetime | None] = mapped_column(DateTime)
    clear_since: Mapped[datetime | None] = mapped_column(DateTime)

class Energy(Base):
    __tablename__ = 'energy_readings'
    id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    channel: Mapped[str] = mapped_column(String(12), index=True)
    historical_time: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(32))
    fields: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(512))

class Prediction(Base):
    __tablename__ = 'predictions'
    id: Mapped[int] = mapped_column(primary_key=True)
    energy_id: Mapped[int] = mapped_column(ForeignKey('energy_readings.id'), unique=True)
    values: Mapped[dict] = mapped_column(JSON)

class Alert(Base):
    __tablename__ = 'alerts'
    id: Mapped[int] = mapped_column(primary_key=True)
    energy_id: Mapped[int] = mapped_column(ForeignKey('energy_readings.id'), unique=True)
    code: Mapped[int] = mapped_column(Integer)
    buzzer: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(512))

class OccupancyIn(BaseModel):
    device_id: str = Field(min_length=1, max_length=64, pattern=r'^[a-zA-Z0-9_-]+$')
    household: House
    camera_ok: bool
    person_count: int | None = Field(default=None, ge=0, le=1000)
    @model_validator(mode='after')
    def count_valid(self):
        if self.camera_ok != (self.person_count is not None):
            raise ValueError('person_count must be present only for successful inference')
        return self

class SnapshotIn(BaseModel):
    channel: Channel
    historical_time: str = Field(min_length=1, max_length=64)
    source: Literal['enertalk_replay'] = 'enertalk_replay'
    fields: dict[str, float | None]
    status: str = Field(default='', max_length=512)
    predictions: dict[str, float | None] = Field(default_factory=dict)
    @model_validator(mode='after')
    def valid_fields(self):
        import math
        if any(k not in {f'field{i}' for i in range(1,9)} for k in self.fields):
            raise ValueError('only field1 through field8 are allowed')
        if any(v is not None and not math.isfinite(v) for v in (*self.fields.values(),*self.predictions.values())):
            raise ValueError('non-finite data is not allowed')
        code = self.fields.get('field6')
        if code not in ({0,1,2,3,4,5} if self.channel=='Community' else {0,1,2,3,4,5}):
            raise ValueError('field6 must contain an alert code 0–5')
        return self

def resolve_occupancy(previous, sample, now, away=600, stale=90):
    # A long gap or failed inference breaks the continuous no-person interval.
    last_seen = previous.last_seen if previous else None
    continuous = bool(previous and previous.camera_ok and (now-previous.received_at).total_seconds() <= stale)
    clear_since = previous.clear_since if continuous else None
    if not sample.camera_ok:
        return 'UNKNOWN', last_seen, None
    if sample.person_count > 0:
        return 'OCCUPIED', now, None
    clear_since = clear_since or now
    if (now-clear_since).total_seconds() >= away:
        return 'AWAY', last_seen, clear_since
    if last_seen and (now-last_seen).total_seconds() < away:
        return 'OCCUPIED', last_seen, clear_since
    return 'UNKNOWN', last_seen, clear_since

def create_app(database_url=None, device_key=None, dashboard_key=None):
    @asynccontextmanager
    async def lifespan(app):
        url = database_url or os.environ['DATABASE_URL']
        app.state.keys = (device_key or os.environ['DEVICE_API_KEY'], dashboard_key or os.environ['DASHBOARD_API_KEY'])
        if any(len(k)<12 or k.startswith('replace-') for k in app.state.keys):
            raise RuntimeError('Configure two non-placeholder API keys (at least 12 characters).')
        app.state.engine = create_engine(url, pool_pre_ping=True, connect_args={'check_same_thread':False} if url.startswith('sqlite') else {})
        Base.metadata.create_all(app.state.engine)
        yield
        app.state.engine.dispose()
    app = FastAPI(title='JimatWatt API', version='2.1.0', lifespan=lifespan)
    away = int(os.getenv('OCCUPANCY_AWAY_SECONDS','600'))
    stale = int(os.getenv('OCCUPANCY_STALE_SECONDS','90'))
    def device_auth(x_api_key: str = Header(default='')):
        if not hmac.compare_digest(x_api_key, app.state.keys[0]): raise HTTPException(401,'Invalid device API key')
    def dashboard_auth(x_api_key: str = Header(default='')):
        if not hmac.compare_digest(x_api_key, app.state.keys[1]): raise HTTPException(401,'Invalid dashboard API key')
    @app.get('/health')
    def health(): return {'status':'ok'}
    @app.post('/v1/occupancy', dependencies=[Depends(device_auth)])
    def save_occupancy(sample: OccupancyIn):
        now = utcnow()
        with Session(app.state.engine) as db:
            prev = db.scalar(select(Occupancy).where(Occupancy.device_id==sample.device_id,Occupancy.household==sample.household).order_by(Occupancy.id.desc()).limit(1))
            state, seen, clear = resolve_occupancy(prev,sample,now,away,stale)
            row=Occupancy(**sample.model_dump(), received_at=now,state=state,last_seen=seen,clear_since=clear)
            db.add(row); db.commit(); db.refresh(row)
            return {'id':row.id,'state':state,'received_at':iso(now),'last_seen':iso(seen)}
    @app.get('/v1/occupancy/{household}', dependencies=[Depends(dashboard_auth)])
    def latest_occupancy(household: House):
        with Session(app.state.engine) as db:
            row=db.scalar(select(Occupancy).where(Occupancy.household==household).order_by(Occupancy.id.desc()).limit(1))
            if not row: return {'household':household,'state':'UNKNOWN','received_at':None}
            expired=(utcnow()-row.received_at).total_seconds()>stale
            return {'household':household,'device_id':row.device_id,'state':'UNKNOWN' if expired else row.state,'person_count':None if expired else row.person_count,'received_at':iso(row.received_at),'last_seen':iso(row.last_seen)}
    @app.post('/v1/snapshots', dependencies=[Depends(dashboard_auth)])
    def save_snapshot(sample: SnapshotIn):
        fingerprint=sha256(json.dumps(sample.model_dump(),sort_keys=True,allow_nan=False).encode()).hexdigest()
        with Session(app.state.engine) as db:
            existing=db.scalar(select(Energy).where(Energy.fingerprint==fingerprint))
            if existing: return {'id':existing.id,'duplicate':True}
            energy=Energy(fingerprint=fingerprint,channel=sample.channel,historical_time=sample.historical_time,received_at=utcnow(),source=sample.source,fields=sample.fields,status=sample.status)
            try:
                db.add(energy);db.flush()
                db.add(Prediction(energy_id=energy.id,values=sample.predictions))
                db.add(Alert(energy_id=energy.id,code=int(sample.fields['field6']),buzzer=sample.channel=='Community' and sample.fields.get('field8')==1,status=sample.status))
                db.commit();db.refresh(energy)
                return {'id':energy.id,'duplicate':False}
            except IntegrityError:
                db.rollback()
                existing=db.scalar(select(Energy).where(Energy.fingerprint==fingerprint))
                if existing: return {'id':existing.id,'duplicate':True}
                raise
    return app

app=create_app()
