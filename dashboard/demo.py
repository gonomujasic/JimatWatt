"""Terminal demo, JSON Lines export, and manual stepping."""
import argparse,json,time
from pathlib import Path
from engine import JimatWatt,HomeEngine,load_daily

def main():
    p=argparse.ArgumentParser();p.add_argument('--start',default='2017-01-03 16:00');p.add_argument('--end',default='2017-01-03 20:45');p.add_argument('--speed',type=float,default=0,help='real seconds per 15-min reading');p.add_argument('--manual',action='store_true');p.add_argument('--jsonl',type=Path);p.add_argument('--home-day',help='completed January day YYYY-MM-DD; displays one budget example instead of replay');p.add_argument('--house',choices=['H00','H01','H12'],default='H01');p.add_argument('--target',type=float,default=380);a=p.parse_args()
    if a.speed<0:p.error('speed must be nonnegative')
    if a.home_day:
        from engine import timestamp,START,END
        if not START<=timestamp(a.home_day)<END:p.error('home-day must be in January 2017')
        print(json.dumps(HomeEngine(load_daily()).evaluate(a.house,a.home_day,a.target),indent=2,allow_nan=False));return
    app=JimatWatt(start=a.start,end=a.end,targets={a.house:a.target});out=a.jsonl.open('w') if a.jsonl else None
    try:
        print('JimatWatt | historical replay KST | local only | interval start labels')
        print('Time             H00    H01    H12    Total   Risk     +15m   +30m   +60m  Status')
        fmt=lambda v:f'{v:5.2f}' if v is not None else '   --'
        while True:
            if a.manual:
                cmd=input('[Enter=next, r=reset, q=quit] ').strip().lower()
                if cmd=='q':break
                if cmd=='r':app.reset();continue
            r=app.tick()
            if r is None:break
            c=r['community'];risk=c['risk_score_60min'];rr=f'{100*risk:5.1f}%' if risk is not None else '    --'
            print(r['time_kst'][:16],*(fmt(v) for v in r['households_kw'].values()),fmt(r['combined_kw']),rr,*(fmt(v) for v in c['forecast_kw'].values()),c['status']+(' [BUZZER]' if c['buzzer'] else ''))
            if out:out.write(json.dumps(r,allow_nan=False)+'\n')
            if a.speed:time.sleep(a.speed)
    finally:
        if out:out.close()
if __name__=='__main__':main()
