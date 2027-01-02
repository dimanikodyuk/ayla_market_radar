import os, time, shutil, platform
from contextlib import asynccontextmanager
from fastapi import FastAPI, Query, Request, HTTPException
from pydantic import BaseModel
from urllib.parse import urlsplit
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from .config import load_config,ROOT
from .db import DB
from .engine import Engine
from .detect import TYPES
c=load_config()
db=DB(os.getenv('AYLA_DB',str(ROOT/'data'/('demo.sqlite3' if c['demo'] else 'radar.sqlite3'))))
engine=Engine(c,db)
@asynccontextmanager
async def lifespan(app):
    if os.getenv('AYLA_NO_SCANNER')!='1': await engine.start()
    yield
    if engine.client: await engine.stop()
app=FastAPI(title='Ayla Market Radar',version='1.4',lifespan=lifespan)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
@app.get('/')
def index(): return FileResponse(ROOT/'static/index.html')
@app.get('/health')
@app.get('/api/health')
async def health():
    s=engine.status(); now=time.time()
    healthy=(c['demo'] and s['ready_symbols']>0) or (s['ws_connected'] and now-s['last_ws']<90 and s['ready_symbols']>0)
    return {'name':'Ayla Market Radar','version':'1.4','status':'ok' if healthy else 'starting' if s['seeding'] or now-engine.started<120 else 'degraded','mode':s['mode'],'symbols':s['symbols'],'uptime_sec':s['uptime'],'last_update':s['last_closed']}
@app.get('/api/overview')
async def overview(): return {**engine.status(),**db.counts()}
@app.get('/api/events')
def events(limit:int=Query(100,ge=1,le=500),symbol:str='',kind:str='',score:int=Query(0,ge=0,le=100)): return db.events(limit,symbol.upper(),kind,score)
@app.get('/api/research')
def research(): return db.research()
@app.get('/api/symbols')
async def symbols(): return [{'symbol':s,'price':engine.hist[s][-1]['c'] if engine.hist.get(s) else None,'ready':len(engine.hist.get(s,[]))>=31} for s in engine.symbols]
@app.get('/api/chart/{symbol}')
def chart(symbol:str,limit:int=Query(240,ge=30,le=500)):
    return {'candles':db.history(symbol.upper(),limit),'events':db.events(200,symbol.upper())}
@app.get('/api/diagnostics')
async def diagnostics():
    d=engine.status(); d.update(db.counts()); d.update(db.recovery_health(int(time.time()))); d['disk_free_bytes']=shutil.disk_usage(ROOT).free; d['platform']=platform.system()
    try:
        import resource
        r=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss; d['peak_rss_mb']=round(r/(1024*1024 if platform.system()=='Darwin' else 1024),1)
    except ImportError: d['peak_rss_mb']=None
    try: d['cpu_temp_c']=int(open('/sys/class/thermal/thermal_zone0/temp').read())/1000
    except (OSError,ValueError): d['cpu_temp_c']=None
    return d
@app.get('/api/config')
def settings():
    return {'config':{k:v for k,v in c.items() if k not in ('telegram_token','telegram_chat_id','rest_url','ws_url')},'telegram_configured':bool(c['telegram_token'] and c['telegram_chat_id']),'types':TYPES}

@app.get('/api/paper')
def paper(): return db.paper_summary(c['paper_capital'])

@app.get('/api/heatmap')
def heatmap(days:int=Query(7,ge=1,le=90),kind:str='',symbol:str='',score:int=Query(0,ge=0,le=100),horizon:int=Query(15)):
    if horizon not in (1,5,15,30,60,240):
        from fastapi import HTTPException
        raise HTTPException(422,'Invalid horizon')
    return db.heatmap(int(time.time()),days,kind,symbol.upper(),score,horizon)

@app.get('/api/reverse')
def reverse(days:int=Query(30,ge=1,le=90),horizon:int=Query(0),kind:str='',regime:str='',score:int=Query(0,ge=0,le=100)):
    return db.comparison(int(time.time()),days,horizon,kind,regime,score,'kind')
@app.get('/api/coin-ranking')
def coin_ranking(days:int=Query(30,ge=1,le=90),horizon:int=Query(15),kind:str='',regime:str='',score:int=Query(0,ge=0,le=100)):
    return db.comparison(int(time.time()),days,horizon,kind,regime,score,'symbol')
@app.get('/api/regime')
def regime(days:int=Query(30,ge=1,le=90),horizon:int=Query(15),kind:str='',score:int=Query(0,ge=0,le=100)):
    from .intelligence import classify_market
    now=int(time.time())
    current=classify_market(db.history('BTCUSDT',65),now//60*60,c['regime_threshold_pct'])
    return {'current':current,'threshold':c['regime_threshold_pct'],'distribution':db.regime_counts(now,days),'results':db.comparison(now,days,horizon,kind,'',score,'regime')}
@app.get('/api/intelligence')
def intelligence():
    from .intelligence import intelligence_rating
    now=int(time.time()); stats=list(db.intel_stats(now,c['paper_horizon'],c['intelligence_days']).values())
    for r in stats:r['rating']=intelligence_rating(r['n'],r['avg_net']);r['reverse_rating']=intelligence_rating(r['n'],r['reverse_net'])
    return {'asof':now,'days':c['intelligence_days'],'horizon':c['paper_horizon'],'stats':stats,'recent':db.latest_intelligence()}
@app.get('/api/strategies')
def strategies():return {'enabled':c['multi_enabled'],'experiments_enabled':c['experiments_enabled'],'risk_enabled':c['risk_enabled'],'reset_enabled':c['paper_reset_enabled'],'adaptive_horizons':[1,5,15,30,60,240],'adaptive_min_n':100,'adaptive_min_net':0.05,'adaptive_min_rating':53,'horizon':c['paper_horizon'],'notional':c['paper_notional'],'min_score':c['paper_min_score'],'max_positions':c['paper_max_positions'],'portfolios':db.multi_summary()}

@app.get('/api/risk')
def risk(days:int=Query(7,ge=1,le=30),fee:float=Query(0.16,ge=0,le=5)):
    return db.risk_report(int(time.time()),days,fee)

class ResetBody(BaseModel):
    scope:str
    confirm:str

@app.post('/api/paper/reset')
def reset_paper(body:ResetBody,request:Request):
    if not c['paper_reset_enabled']:raise HTTPException(403,'Paper reset disabled')
    # Explicit non-simple header and same-origin browser requests protect against cross-site forms.
    origin=request.headers.get('origin')
    if request.headers.get('x-ayla-reset')!='1' or (origin and urlsplit(origin).netloc!=request.headers.get('host')):
        raise HTTPException(403,'Reset requires same-origin explicit header')
    if body.confirm!='RESET':raise HTTPException(400,'Type RESET to confirm')
    try:return db.reset_paper(body.scope)
    except ValueError as e:raise HTTPException(400,str(e))
