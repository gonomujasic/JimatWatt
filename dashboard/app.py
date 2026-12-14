"""Run with: python -m streamlit run app.py"""
import datetime as dt
from pathlib import Path
import json
import os
import jw_persistence as store
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dashboard_core import Replay, DemandResponse, PRESETS, STRATEGIES
from engine import HOUSES, ROOT, STEP
from home_sync import HomeSync
from home_meter import HomeMeter, meter_payload
from thingspeak_client import (ThingSpeakClient, load_channels, CloudError, CHANNELS, COMMUNITY_FIELDS, HOME_FIELDS, community_payload, home_payload, COMMUNITY_CODES, HOME_CODES)

st.set_page_config(page_title='JimatWatt | Energy Management',page_icon='⚡',layout='wide')
COLORS={'NORMAL':'#4ade80','PEAK WATCH':'#facc15','HIGH DEMAND':'#fb923c','PEAK ALERT':'#f87171','DATA GAP':'#94a3b8','FORECAST UNAVAILABLE':'#94a3b8','BUDGET ALERT':'#f87171','TARGET EXCEEDED':'#f87171','ON TRACK':'#4ade80','DATA UNAVAILABLE':'#94a3b8','HIGH USAGE':'#facc15','BUDGET RISK':'#fb923c'}

def fmt(v,unit='',digits=2): return '—' if v is None or pd.isna(v) else f'{v:,.{digits}f}{unit}'
def axis(fig,y='Power (kW)'):
    fig.update_layout(template='plotly_dark',paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)',margin=dict(l=10,r=15,t=20,b=10),height=360,xaxis_title='Historical time (KST)',yaxis_title=y,legend=dict(orientation='h',y=1.1),hovermode='x unified')
    return fig

def screen(mode,state,value,message):
    import html
    c=COLORS.get(state,'#94a3b8')
    st.markdown(f'''<div style="border:3px solid #D97706;border-radius:16px;background:#090E13;padding:16px 10px;text-align:center;max-width:340px;margin:auto"><div style="font-size:12px;color:#B2BFCD">JIMATWATT · {html.escape(mode)}</div><div style="font-size:22px;font-weight:700;color:{c};margin-top:12px">{html.escape(state)}</div><div style="font-size:24px;color:white;margin:8px">{html.escape(value)}</div><div style="font-size:13px;color:{c}">{html.escape(message)}</div></div>''',unsafe_allow_html=True)
    st.caption('M5StickS3 screen preview · physical device status not monitored here')

@st.cache_resource
def dr_engine(): return DemandResponse()

@st.cache_data
def table(name): return pd.read_csv(ROOT/'data/evaluation'/name)

if 'replay' not in st.session_state: st.session_state.replay=Replay.create()
r=st.session_state.replay
st.sidebar.title('⚡ JimatWatt')
st.sidebar.caption('Intelligent Energy Management · v2.1 · v0.6 replay')
page=st.sidebar.radio('Navigation',['Community','Household','Model Performance','Cloud Integration'],label_visibility='collapsed')
# Local config is reloaded on full rerun; secrets never appear in the dashboard.
try:
    configured=load_channels(ROOT/'cloud_config.json');config_error=None
except CloudError as exc:
    configured={};config_error=str(exc)
if 'cloud_client' not in st.session_state:
    st.session_state.cloud_client=ThingSpeakClient(configured)
cloud=st.session_state.cloud_client
if cloud.channels!=configured:
    # Preserve per-channel attempt timers when credentials are edited.
    cloud.channels=configured;cloud.last_auto.clear();cloud.results.clear()
    st.session_state.pop("home_sync_v043",None)
if config_error:st.sidebar.error(config_error)
auto_cloud=st.sidebar.checkbox('Auto-publish Community to cloud',value=False,key='auto_cloud',disabled='Community' not in configured)
auto_cloud=auto_cloud and 'Community' in configured
st.sidebar.divider();st.sidebar.caption(f'ENERTALK · H00 / H01 / H12\n\nHistorical replay · January 2017\n\nCloud channels configured: {len(configured)}/4')

def show_result(result):
    if result['state']=='SENT':st.success(result['detail'])
    elif result['state']=='ERROR':st.error(result['detail'])
    else:st.info(result['detail'])

def persist_snapshot(channel, when, payload, predictions):
    if not os.getenv('JIMATWATT_API_URL') or not os.getenv('DASHBOARD_API_KEY'):
        st.caption('MySQL API not configured; existing functions remain available.')
        return
    # Streamlit reruns repeatedly; suppress duplicate HTTP calls after success.
    cache = st.session_state.setdefault('jw_saved', set())
    signature = (channel, str(when), str(payload), str(predictions))
    if signature in cache: return
    try:
        store.save_snapshot(channel, when, payload, predictions)
        if len(cache) >= 5000: cache.clear()
        cache.add(signature)
    except store.PersistenceError as exc:
        st.warning(str(exc))

def cloud_controls(name,payload,key,auto=False):
    if name not in configured:
        st.caption('Cloud not configured. See Cloud Integration.')
        return
    if auto:
        result=cloud.publish(name,payload,automatic=True)
        show_result(result)
        if result['state']!='SENT' and name in cloud.results and cloud.results[name]['state']=='ERROR':
            st.caption('Retry manually after disabling automatic replay and waiting for the rate limit.')
    if st.button('Publish current snapshot',key=key,disabled=auto or (name=='Community' and r.playing)):
        show_result(cloud.publish(name,payload))
    elif not auto and name in cloud.results:
        last=cloud.results[name];st.caption(f"Last write: {last['state']} · {last['detail']}")
    if name in cloud.results and cloud.results[name]['state']=='SENT':
        st.caption(cloud.results[name]['historical_status'])

if page!='Community': r.playing=False
if page!='Household':
    st.session_state.pop('home_sync_v043',None)
    if 'home_meter' in st.session_state: st.session_state.home_meter.playing=False

if page=='Community':
    st.title('Community energy management')
    st.caption('Virtual smart meters → live Random Forest inference → decision engine | 15-minute mean power')
    with st.expander('Replay settings',expanded=False):
        with st.form('window'):
            a,b,c=st.columns(3)
            date=a.date_input('Date (KST)',dt.date(2017,1,3),min_value=dt.date(2017,1,1),max_value=dt.date(2017,1,31))
            times=[f'{i//4:02d}:{i%4*15:02d}' for i in range(96)]
            start=b.selectbox('First interval start',times,index=64);end=c.selectbox('Last interval start',times,index=83)
            if st.form_submit_button('Apply replay window'):
                if start>end: st.error('End must be at or after start.')
                else:
                    try:
                        new=Replay.create(f'{date} {start}',f'{date} {end}')
                        for h,v in r.engine.targets.items():new.set_target(h,v)
                        st.session_state.replay=new;r=new
                    except ValueError as exc: st.error(str(exc))
    controls=st.columns([1,1,1,1,2])
    if controls[0].button('▶ Play',disabled=r.playing or r.finished,use_container_width=True):r.play(20 if auto_cloud else st.session_state.get('speed',3))
    if controls[1].button('⏸ Pause',disabled=not r.playing,use_container_width=True):r.playing=False
    if controls[2].button('Next +15m',disabled=r.playing or r.finished,use_container_width=True):r.advance()
    if controls[3].button('↺ Reset',use_container_width=True):r.reset()
    local_speed=controls[4].selectbox('Seconds per 15-min interval',[1,2,3,5,10,15],index=2,key='speed',disabled=auto_cloud)
    speed=20 if auto_cloud else local_speed
    if auto_cloud:st.info('Active replay speed: 20 seconds per historical 15-minute interval (automatic cloud mode). Use Play or wait before pressing Next; fast manual steps may skip cloud uploads.')
    # Widgets above are refreshed on full reruns. A fragment advances at most one reading per pulse.
    @st.fragment(run_every=1 if r.playing else None)
    def render_community():
        was_playing=r.playing
        # Avoid advancing too soon when enabling cloud mode mid-play.
        if not auto_cloud or cloud.remaining('Community')<=0:r.pulse(speed)
        if was_playing and not r.playing:
            if auto_cloud:cloud.publish('Community',community_payload(r.rows[-1]),automatic=True)
            st.rerun()
        row=r.rows[-1];c=row['community'];state=c['status'];at=pd.Timestamp(row['available_at_kst']);interval=pd.Timestamp(row['time_kst'])
        persist_snapshot('Community', at.isoformat(), community_payload(row), {f'forecast_{k}min_kw':v for k,v in c['forecast_kw'].items()} | {'risk_score_60min':c['risk_score_60min']})
        st.subheader(f'{at:%d %b %Y · %H:%M} KST')
        st.caption(f'Reading interval: {interval:%H:%M}–{at:%H:%M} · {"Replay finished" if r.finished else "Playing" if r.playing else "Paused"}')
        m=st.columns(5)
        for i,h in enumerate(HOUSES):m[i].metric(h,fmt(row['households_kw'][h],' kW'))
        m[3].metric('Combined demand',fmt(row['combined_kw'],' kW',3));m[4].metric('60-min risk score',fmt(None if c['risk_score_60min'] is None else 100*c['risk_score_60min'],'%',1))
        left,right=st.columns([3,1])
        with left:
            hist=r.history();fig=go.Figure()
            fig.add_scatter(x=hist.available_at.dt.tz_localize(None),y=hist.Community,mode='lines+markers',name='Observed total',line=dict(color='#38BDF8',width=3),connectgaps=False)
            for h,color in zip(HOUSES,['#A78BFA','#F59E0B','#2DD4BF']):fig.add_scatter(x=hist.available_at.dt.tz_localize(None),y=hist[h],name=h,mode='lines',line=dict(color=color,width=1),visible='legendonly',connectgaps=False)
            pairs=[(at,row['combined_kw'])]+[(at+pd.Timedelta(minutes=int(k)),v) for k,v in sorted(c['forecast_kw'].items(),key=lambda x:int(x[0]))]
            if c['forecast_available']:fig.add_scatter(x=[p[0].tz_localize(None) for p in pairs],y=[p[1] for p in pairs],name='RF forecast',mode='lines+markers',line=dict(color='#FBBF24',dash='dash',width=2),connectgaps=False)
            fig.add_hline(y=c['peak_threshold_kw'],line_dash='dot',line_color='#F87171',annotation_text='Peak threshold')
            fig.add_hline(y=c['high_threshold_kw'],line_dash='dot',line_color='#FB923C',annotation_text='High demand')
            st.plotly_chart(axis(fig),use_container_width=True,key='community_chart')
        with right:
            st.subheader('Household notification');screen('COMMUNITY',state,fmt(row['combined_kw'],' kW'),c['message'])
            if c['buzzer']:st.warning('Buzzer trigger generated (preview only)')
            st.caption(f"Experimental peak: {c['peak_threshold_kw']:.3f} kW · watch score: {c['watch_score_threshold']:.0%}")
            st.subheader('ThingSpeak')
            cloud_controls('Community',community_payload(row),'publish_community',auto=auto_cloud)
        p=st.columns(3)
        for col,k in zip(p,['15','30','60']):col.metric(f'Forecast +{k} min',fmt(c['forecast_kw'].get(k),' kW',3))
        st.caption('Risk score is an uncalibrated model output. Forecasts use information through the completed 15-minute interval only; missing readings are not filled with zero.')
        with st.expander('Replay history and output'):
            st.dataframe(hist.iloc[::-1],hide_index=True,use_container_width=True)
            st.download_button('Export replay JSONL','\n'.join(json.dumps(x,allow_nan=False) for x in r.rows),'replay.jsonl','application/x-ndjson',key='export_replay')
    render_community()

elif page=='Household':
    st.title('Household energy budget')
    st.caption('15-minute virtual smart meter · automatic high-usage detection · RF-based budget monitoring')
    a,b,c=st.columns(3)
    house=a.selectbox('Household',list(HOUSES),index=1)
    day=b.date_input('Last completed day',dt.date(2017,1,21),min_value=dt.date(2017,1,1),max_value=dt.date(2017,1,30))
    target=c.number_input('Monthly target (kWh)',min_value=1.,max_value=2000.,step=5.,value=float(r.engine.targets[house]),key=f'target_{house}')
    r.set_target(house,target)
    times=[f'{i//4:02d}:{i%4*15:02d}' for i in range(96)]
    start=st.selectbox('Start monitoring at (following day, KST)',times,index=60)
    auto_home=st.checkbox('Auto-sync all Household changes to ThingSpeak',value=house in configured,key=f'appliance_publish_{house}',disabled=house not in configured)
    identity=(house,str(day),start)
    if st.session_state.get('home_meter_identity')!=identity:
        try:
            st.session_state.home_meter=HomeMeter(r.engine.meter.d,r.engine.home,house,str(day),start)
            st.session_state.home_meter_identity=identity
        except ValueError as exc:
            st.warning(str(exc));st.stop()
    m=st.session_state.home_meter
    if 'home_sync_v043' not in st.session_state: st.session_state.home_sync_v043=HomeSync()
    sync=st.session_state.home_sync_v043
    if house not in configured: st.caption('Cloud not configured for this household. Local monitoring still works.')
    enabled=auto_home and house in configured
    def desired(v): return meter_payload(v,str(day))
    sync_id=(house,str(day),start,configured[house].channel_id if house in configured else None)

    @st.fragment(run_every=1)
    def render_home():
        import time
        sync.select(sync_id,desired(m.projection(target)),enabled)
        now=time.monotonic()
        # In cloud mode, do not skip alarm states while writes are pending or unverified.
        blocked=enabled and (sync.phase!='VERIFIED' or cloud.remaining(house)>0)
        speed=20 if enabled else 3
        st.subheader(f'{m.available_at:%d %b %Y · %H:%M} KST')
        st.caption(f'{"Finished for this day" if m.finished else "Playing" if m.playing else "Paused"} · Each completed reading represents 15 minutes · {speed} real seconds per replay step')
        a,b=st.columns([2,1])
        watts=a.number_input('Virtual appliance input (W)',min_value=100,max_value=5000,value=1000,step=100,key='meter_watts_'+str(identity),disabled=m.running)
        m.watts=watts
        if b.button('Switch OFF' if m.running else 'Switch ON',key='home_switch',disabled=m.finished,use_container_width=True):
            m.running=not m.running
            st.rerun()
        st.caption(f"Virtual appliance: {'ON' if m.running else 'OFF'} · applies to the next complete interval. No future operating time is entered. The detector sees combined meter power only.")
        a,b,c,d=st.columns(4)
        if a.button('▶ Play',key='home_play',disabled=m.playing or m.finished,use_container_width=True):
            m.playing=True;m.due=now+speed
            st.rerun()
        if b.button('⏸ Pause',key='home_pause',disabled=not m.playing,use_container_width=True):
            m.playing=False;st.rerun()
        manual=c.button('Next +15m',key='home_next',disabled=m.playing or m.finished or blocked,use_container_width=True)
        if d.button('↺ Reset simulation',key='home_reset',use_container_width=True):
            m.reset();st.rerun()
        if manual or (m.playing and now>=m.due and not blocked):
            m.advance();m.due=time.monotonic()+speed
        v=m.projection(target)
        sync.select(sync_id,desired(v),enabled)
        persist_snapshot(house, m.available_at.isoformat(), desired(v), {
            'next_day_kwh':v.get('next_day_kwh'),
            'projected_month_end_kwh':v.get('projected_month_end_kwh'),
            'adjusted_kwh':v.get('adjusted_kwh'),
            'repeat_kwh':v.get('repeat_kwh'),
        })
        if os.getenv('JIMATWATT_API_URL') and os.getenv('DASHBOARD_API_KEY'):
            try:
                occ=store.latest_occupancy(house)
                st.metric('Live room occupancy',occ['state'])
                st.caption('Live camera context only; not historical replay occupancy or a model input.')
            except store.PersistenceError as exc:
                st.caption('Room occupancy: UNKNOWN — '+str(exc))
        else:
            st.caption('Live room occupancy: UNKNOWN — database API not configured.')
        last=m.rows[-1] if m.rows else None
        a,b,c,d=st.columns(4)
        a.metric('Last measured demand',fmt(last['actual_kw'] if last else None,' kW'))
        b.metric('Expected demand',fmt(last['expected_kw'] if last else None,' kW'))
        c.metric('Observed energy today',fmt(v['current_day_observed_kwh'],' kWh'))
        d.metric('Detected excess since replay start',fmt(v['detected_kwh'],' kWh'))
        if last and last['actual_kw'] is None: st.warning('Missing historical reading. Expected energy is used only as an explicit estimate; no excess is inferred.')
        elif v['active_excess']:
            st.warning(f"HIGH USAGE DETECTED · {last['residual_kw']:+.2f} kW above expected. At this excess rate, approximately {v['minutes_to_allowance']:.0f} more minutes would use the allocated additional daily allowance (equal-allocation assumption).")
        if v['conditional'] and v['repeat_kwh']>target and v['adjusted_kwh']<=target:
            st.error('BUDGET RISK · If the detected excess repeats each remaining day, the monthly target may be exceeded. Audible warning condition generated; delivery depends on cloud and device status.')
        elif v['status']=='BUDGET ALERT':st.error(v['message'])
        elif v['status']=='TARGET EXCEEDED':st.error(v['message'])
        elif not v['active_excess'] and v['status']=='ON TRACK':st.success('ON TRACK · Current forecast assumes no further unusual consumption.')
        a,b,c=st.columns(3)
        a.metric('Original RF month-end baseline',fmt(m.base['projected_month_end_kwh'],' kWh'))
        b.metric('Updated forecast · observed use',fmt(v['adjusted_kwh'],' kWh'))
        c.metric('If detected excess repeats daily',fmt(v['repeat_kwh'],' kWh'))
        st.caption('Conditional scenario, not a prediction of future appliance operating hours. Detected excess is estimated against historical patterns, not appliance identification. Previously measured energy remains counted after switching off.')
        a,b,c,d=st.columns(4)
        a.metric('Estimated MTD incl. today',fmt(v['estimated_mtd_kwh'],' kWh'))
        b.metric('Tomorrow forecast (active scenario)',fmt(v['next_day_kwh'],' kWh'))
        c.metric('Forecast sent to device',fmt(v['projected_month_end_kwh'],' kWh'))
        d.metric('Remaining average daily limit',fmt(v['daily_limit_kwh'],' kWh'))
        left,right=st.columns([3,1])
        with left:
            fig=go.Figure()
            if m.rows:
                hist=pd.DataFrame(m.rows);x=hist.available_at.dt.tz_localize(None)
                fig.add_scatter(x=x,y=hist.actual_kw,name='Measured (historical + simulated load)',mode='lines+markers',connectgaps=False,line=dict(color='#38BDF8',width=3))
                fig.add_scatter(x=x,y=hist.expected_kw,name='Expected normal demand',mode='lines',line=dict(color='#94A3B8',dash='dash'))
                fig.add_scatter(x=x,y=hist.expected_kw+hist.threshold_kw,name='High-use detection threshold',mode='lines',line=dict(color='#FBBF24',dash='dot'))
            st.plotly_chart(axis(fig),use_container_width=True,key='home_meter_chart')
            st.progress(min(1.,max(0.,v['projected_month_end_kwh']/target)),text=f"Active projected budget utilisation: {v['projected_month_end_kwh']/target:.1%}")
            st.caption(f"Observed days before today: {v['observed_days']} · Estimated missing days: {v['missing_days']} · Today missing intervals: {v['current_day_missing_slots']} ({v['current_day_gap_estimate_kwh']:.2f} kWh estimated). Prior elapsed readings are accounted for before the chosen replay start.")
        with right:
            screen(f'HOME · {house}',v['status'],f"{v['projected_month_end_kwh']:.1f} / {target:.0f} kWh",v['message'])
            st.caption('BUDGET RISK is conditional; BUDGET ALERT means the updated RF-based forecast exceeds the target without the daily-repeat assumption.')
        st.subheader('ThingSpeak')
        if house in configured:
            a,b=st.columns(2)
            if a.button('Publish current snapshot',key='publish_home',disabled=sync.phase in ('QUEUED','VERIFYING')): sync.request()
            if b.button('Check latest cloud entry',key='check_home',disabled=sync.phase in ('QUEUED','VERIFYING')): sync.manual_check(cloud)
            sync.tick(cloud)
            if sync.phase=='VERIFIED':
                st.success(f'Cloud synced · entry #{sync.entry} · {sync.detail}')
                st.caption('Compare the entry # on the M5StickS3. This firmware build reads ThingSpeak via HTTPS; MQTT restoration is pending. Cloud verification is not a device acknowledgement.')
                if enabled and cloud.remaining(house)>0: st.caption(f'Next cloud-enabled reading available in {cloud.remaining(house):.0f} seconds.')
            elif sync.phase in ('QUEUED','VERIFYING'):st.info(f'{sync.phase} · {sync.detail} The stick may still show the previous entry.')
            elif sync.phase in ('ERROR','NOT VERIFIED'):st.error(f'{sync.phase} · {sync.detail} Retry with Publish current snapshot or Check latest cloud entry. Auto replay waits for verification.')
            else:st.warning('LOCAL ONLY · Enable auto-sync or publish manually.')
            if sync.feed:st.caption(f"Cloud #{sync.feed.get('entry_id')} · Projected {sync.feed.get('field3')} / {sync.feed.get('field2')} kWh · Alert code {sync.feed.get('field6')}")
        with st.expander('Completed interval readings'):
            if m.rows:st.dataframe(pd.DataFrame(m.rows).iloc[::-1],hide_index=True,use_container_width=True)
    render_home()

elif page=='Cloud Integration':
    st.title('ThingSpeak cloud integration')
    st.caption('HTTPS REST API · configure private channels locally')
    st.write('Create the channels in [ThingSpeak](https://thingspeak.mathworks.com/channels). Copy cloud_config.example.json to cloud_config.json, fill channel IDs and keys, save, then rerun the page. Start with Community and H01; H00 and H12 are optional.')
    if st.button('Reload configuration'):st.rerun()
    for name in CHANNELS:
        st.subheader(name)
        ch=configured.get(name)
        if ch is None:st.caption('Not configured');continue
        st.write(f'Configured · channel ID {ch.channel_id} (credentials hidden)')
        if name in cloud.results:show_result(cloud.results[name])
        if st.button('Read latest cloud entry',key='read_'+name):
            try:
                feed=cloud.read_last(name);st.success(f"Readback entry #{feed['entry_id']}")
                last=cloud.results.get(name,{})
                if last.get('entry_id') is not None:
                    if int(feed['entry_id'])==last['entry_id']:st.success('Readback matches last accepted write.')
                    else:st.warning('Latest entry differs from last accepted write.')
                st.json(feed)
            except CloudError as exc:st.error(str(exc))
    st.subheader('Field mapping')
    st.dataframe(pd.DataFrame({'Field':range(1,9),'Community':COMMUNITY_FIELDS,'Home':HOME_FIELDS}),hide_index=True)
    st.caption('Community codes: '+', '.join(f'{v}={k}' for k,v in COMMUNITY_CODES.items()))
    st.caption('Home codes: 0=ON TRACK, 1=BUDGET ALERT, 2=TARGET EXCEEDED, 3=HIGH USAGE, 4=DATA UNAVAILABLE, 5=BUDGET RISK')
    st.info('Cloud created_at is the real upload time. Historical replay time is carried in the status field. Missing numbers are omitted, not replaced by zero. Community auto replay is opt-in; Home snapshots are sent manually or automatically when the selected household, date, target or completed interval changes and auto-sync is enabled.')

else:
    st.title('Model evaluation');st.caption('Previously calculated test results · January 2017 · not a new experiment')
    perf=table('peak_regression_metrics.csv');fig=go.Figure()
    for model,g in perf.groupby('model',sort=False):
        fig.add_bar(x=[f'+{h} min' for h in g.horizon_min],y=g.MAE_kw,name=model)
    fig.update_layout(template='plotly_dark',barmode='group',paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)',height=320,margin=dict(l=10,r=10,t=30,b=10),yaxis_title='MAE (kW)')
    st.plotly_chart(fig,use_container_width=True)
    for title,name,note in [('Short-term load forecasts','peak_regression_metrics.csv','MAE: lower is better. Persistence is the current-demand baseline.'),('Peak onset detection','peak_event_metrics.csv','Event recall differs from interval recall; high recall may produce many false alerts. Lead times use equally spaced interval labels.'),('Monthly energy forecasts','budget_summary.csv','Reference is an estimated monthly total because some daily observations are missing.')]:
        st.subheader(title);st.caption(note);st.dataframe(table(name),hide_index=True,use_container_width=True)
    st.warning('Exploratory results from three households and one test month; no independent external validation or statistical significance claim.')
