import os, time, shutil, platform
from contextlib import asynccontextmanager
from fastapi import FastAPI, Query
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
app=FastAPI(title='Ayla Market Radar',version='1.0',lifespan=lifespan)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
@app.get('/')
def index(): return FileResponse(ROOT/'static/index.html')
@app.get('/health')
@app.get('/api/health')
async def health():
    s=engine.status(); now=time.time()
    healthy=(c['demo'] and s['ready_symbols']>0) or (s['ws_connected'] and now-s['last_ws']<90 and s['ready_symbols']>0)
    return {'name':'Ayla Market Radar','version':'1.0','status':'ok' if healthy else 'starting' if s['seeding'] or now-engine.started<120 else 'degraded','mode':s['mode'],'symbols':s['symbols'],'uptime_sec':s['uptime'],'last_update':s['last_closed']}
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
    d=engine.status(); d.update(db.counts()); d['disk_free_bytes']=shutil.disk_usage(ROOT).free; d['platform']=platform.system()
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
