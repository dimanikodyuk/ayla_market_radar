import asyncio, json, logging, random, time, math
from collections import deque
import httpx, websockets
from .detect import detect, num, pct
from .intelligence import classify_market,intelligence_for
log=logging.getLogger('radar')
class RateLimitExhausted(RuntimeError): pass
def parse_rest(symbol,row):
    return (symbol,int(row[0])//1000+60,*map(float,(row[1],row[2],row[3],row[4],row[5],row[6])))
def parse_ws(symbol,row):
    return (symbol,int(row['start'])//1000+60,*[float(row[k]) for k in ('open','high','low','close','volume','turnover')])
def valid(row):
    _,ts,o,h,l,c,v,q=row
    return ts%60==0 and all(math.isfinite(x) for x in row[2:]) and min(o,c,l)>0 and l<=min(o,c)<=max(o,c)<=h and min(v,q)>=0
def as_dict(row): return dict(zip(('symbol','ts','o','h','l','c','v','q'),row))
class Engine:
    def __init__(self,c,db):
        self.c=c; self.db=db; self.symbols=[]; self.hist={}; self.tickers={}; self.old={}; self.queue={}; self.ticker_at=0
        self.started=int(time.time()); self.ws_connected=False; self.last_ws=0; self.last_closed=0; self.last_resolve=0; self.last_cleanup=0
        self.errors=deque(maxlen=25); self.requests=0; self.failures=0; self.reconnects=0; self.backfilled=0; self.seeding=False; self.telegram_sent=0; self.last_alert=0
        self.tasks=[]; self.client=None; self.gaps=set()
        self.rest_lock=asyncio.Lock(); self.rest_next=0.; self.rest_pause_until=0.
        self.rest_interval=float(c.get('rest_min_interval_sec',1.5)); self.rate_limits=0; self.rest_retries=0
        self.seed_total=0; self.seed_done=0; self.seed_cached=0
        self.recovery_deferred={}; self.recovery_requests=0; self.recovery_rows=0; self.recovery_jobs=0; self.recovery_last=0; self.recovery_active=None
        self.intel_cache={}; self.intel_asof=0; self.market_regime={"regime":"unknown","btc_return":None,"regime_ts":None}
        self.db.ensure_accounts(float(c.get("multi_capital",200)),float(c.get("experimental_capital",200)))
        self.experimental_cache={};self.experimental_asof=0
        self.db.ensure_risk_accounts(float(c.get("risk_capital",200)))
        self.risk_cache={};self.risk_asof=0
        self.last_tick_wall=time.time(); self.last_outage_gap_sec=0; self.startup_data_gap_sec=0
        with self.db.conn() as conn: last=conn.execute('SELECT max(ts) FROM candles').fetchone()[0]
        if last is not None: self.startup_data_gap_sec=max(0,int(self.started-last))
    def error(self,where,e):
        # Do not expose secrets or full URLs.
        msg=str(e).split('?')[0][:180] if where!='telegram' else type(e).__name__
        self.errors.appendleft({'ts':int(time.time()),'where':where,'message':msg}); log.warning('%s: %s',where,msg)
    async def rest(self,path,**params):
        # Shared limiter for universe, history, ticker snapshots and gap recovery.
        # A rate-limit response pauses ALL REST consumers of this process.
        for attempt in range(4):
            async with self.rest_lock:
                wait=max(self.rest_next,self.rest_pause_until)-time.monotonic()
                if wait>0: await asyncio.sleep(wait)
                self.rest_next=time.monotonic()+self.rest_interval
                self.requests+=1
                try:
                    r=await self.client.get(self.c['rest_url']+path,params={'category':'linear',**params})
                    try: j=r.json()
                    except ValueError: j={}
                    code=str(j.get('retCode','')) if isinstance(j,dict) else ''
                    ip_limit=r.status_code==403 and ('too frequent' in r.text.lower() or 'rate limit' in r.text.lower())
                    limited=ip_limit or r.status_code==429 or code in ('10006','10429')
                    if limited:
                        self.failures+=1; self.rate_limits+=1
                        self.rest_interval=min(5.,max(float(self.c.get('rest_min_interval_sec',1.5)),self.rest_interval*1.5))
                        pause=600 if ip_limit else min(120,15*2**attempt)
                        try: pause=max(pause,float(r.headers.get('Retry-After',0)))
                        except (ValueError,TypeError): pass
                        try:
                            reset=float(r.headers.get('X-Bapi-Limit-Reset-Timestamp',0))/1000-time.time()
                            pause=max(pause,reset)
                        except (ValueError,TypeError): pass
                        pause+=random.uniform(.2,1.)
                        self.rest_pause_until=max(self.rest_pause_until,time.monotonic()+pause)
                        log.warning('Bybit REST rate limit (HTTP %s, retCode %s): global pause %.0fs; spacing %.1fs',r.status_code,code or '-',pause,self.rest_interval)
                        if attempt==3: raise RateLimitExhausted('Bybit rate limit; retry deferred')
                        self.rest_retries+=1
                        continue
                    r.raise_for_status()
                    if not isinstance(j,dict) or code!='0': raise RuntimeError(f"Bybit {code}: {j.get('retMsg') if isinstance(j,dict) else 'invalid response'}")
                    return j['result']
                except RateLimitExhausted:
                    raise
                except (httpx.TimeoutException,httpx.TransportError) as e:
                    self.failures+=1
                    if attempt==3: raise
                    self.rest_retries+=1
                    self.rest_pause_until=max(self.rest_pause_until,time.monotonic()+min(30,2**(attempt+1)))
                    log.warning('Bybit transport issue: %s; retry %s/3',type(e).__name__,attempt+1)
                except Exception:
                    self.failures+=1; raise
        raise RateLimitExhausted('Bybit rate limit; retry deferred')
    async def universe(self):
        instruments=set(); cursor=''
        while True:
            j=await self.rest('/v5/market/instruments-info',limit=1000,**({'cursor':cursor} if cursor else {}))
            instruments.update(x['symbol'] for x in j['list'] if x.get('status')=='Trading' and x.get('quoteCoin')=='USDT' and x.get('contractType')=='LinearPerpetual')
            new=j.get('nextPageCursor','')
            if not new or new==cursor: break
            cursor=new
        j=await self.rest('/v5/market/tickers')
        items=[x for x in j['list'] if x['symbol'] in instruments and num(x,'turnover24h')>=self.c['min_turnover_24h']]
        items.sort(key=lambda x:num(x,'turnover24h'),reverse=True)
        self.symbols=[x['symbol'] for x in items[:self.c['symbols_limit']]]
        if 'BTCUSDT' in instruments and 'BTCUSDT' not in self.symbols: self.symbols=['BTCUSDT']+self.symbols[:max(0,self.c['symbols_limit']-1)]
        if not self.symbols: raise RuntimeError('No eligible instruments')
        self.tickers={x['symbol']:x for x in j['list'] if x['symbol'] in self.symbols}; self.ticker_at=time.time()
    async def seed(self,symbols,cutoff=None):
        self.seeding=True; self.seed_total=len(symbols); self.seed_done=0; self.seed_cached=0
        cutoff=cutoff if cutoff is not None else int(time.time())//60*60
        try:
            for symbol in symbols:
                s=symbol
                cached=self.db.history(s,self.c['history_minutes'])
                # Keep a full, contiguous recent history without repeating REST on restart.
                prior=[x for x in cached if x['ts']<=cutoff]
                if (len(prior)>=self.c['history_minutes']-1 and prior[-1]['ts']==cutoff
                    and all(b['ts']-a['ts']==60 for a,b in zip(prior,prior[1:]))):
                    self.seed_cached+=1
                else:
                    try:
                        j=await self.rest('/v5/market/kline',symbol=s,interval=1,limit=self.c['history_minutes'],end=cutoff*1000-1)
                        rows=[parse_rest(s,x) for x in reversed(j['list'])]
                        rows=[x for x in rows if x[1]<=cutoff and valid(x)]
                        self.db.candles(rows); self.backfilled+=len(rows)
                        if not rows: self.gaps.add(s)
                    except Exception as e:
                        self.error('history '+s,e); self.gaps.add(s)
                # Merge already persisted live candles, rather than overwriting WS progress.
                self.hist[s]=deque(self.db.history(s,self.c['history_minutes']),maxlen=self.c['history_minutes'])
                h=self.hist[s]
                if len(h)>=31 and h[-1]['ts']>=cutoff and all(h[i]['ts']-h[i-1]['ts']==60 for i in range(len(h)-30,len(h))): self.gaps.discard(s)
                self.seed_done+=1
                if self.seed_done%10==0 or self.seed_done==self.seed_total:
                    log.info('History warmup %s/%s (cache %s, deferred %s)',self.seed_done,self.seed_total,self.seed_cached,len(self.gaps))
        finally: self.seeding=False
    async def ticker_loop(self):
        while True:
            await asyncio.sleep(self.c['ticker_interval_sec'])
            if not self.symbols: continue
            try:
                j=await self.rest('/v5/market/tickers')
                t=time.time(); fresh={x['symbol']:x for x in j['list'] if x['symbol'] in self.symbols}
                self.old=self.tickers if t-self.ticker_at<=self.c['ticker_interval_sec']*2.5 else {}
                self.tickers=fresh; self.ticker_at=t
            except Exception as e: self.error('tickers',e)
    async def repair_loop(self):
        while True:
            await asyncio.sleep(2)
            if self.seeding or not self.gaps: continue
            s=self.gaps.pop()
            try:
                j=await self.rest('/v5/market/kline',symbol=s,interval=1,limit=self.c['history_minutes'])
                now=int(time.time())//60*60
                rows=[parse_rest(s,x) for x in reversed(j['list'])]
                self.db.candles([r for r in rows if r[1]<=now and valid(r)])
                self.hist[s]=deque(self.db.history(s,self.c['history_minutes']),maxlen=self.c['history_minutes'])
            except Exception as e:
                self.error('gap '+s,e); self.gaps.add(s)
    async def recovery_once(self):
        now=int(time.time()); window=self.c.get('recovery_lookback_hours',72)*3600
        plan=await asyncio.to_thread(self.db.recovery_plan,now,window)
        self.recovery_jobs=len({x['symbol'] for x in plan})
        self.recovery_deferred={k:v for k,v in self.recovery_deferred.items() if v>time.monotonic()}
        item=next((x for x in plan if x['symbol'] not in self.recovery_deferred),None)
        if item is None: return False
        s=item['symbol']; first=item['first']; last=min(item['last'],first+999*60,now//60*60)
        self.recovery_active=s; self.recovery_requests+=1
        try:
            result=await self.rest('/v5/market/kline',symbol=s,interval=1,limit=min(1000,(last-first)//60+1),start=(first-60)*1000,end=last*1000-1)
            rows=[parse_rest(s,r) for r in result['list']]
            rows=[r for r in rows if first<=r[1]<=last and valid(r)]
            self.db.candles(rows); self.recovery_rows+=len(rows); self.recovery_last=int(time.time())
            # Resolve immediately; paper slots must not stay occupied after data returned.
            self.db.resolve(self.recovery_last,self.c['roundtrip_cost_pct'],window)
            self.db.paper_resolve(self.recovery_last,window); self.db.multi_resolve(self.recovery_last,window); self.db.risk_resolve(self.recovery_last,window)
            # Prevent hammering an unavailable range/delisted symbol. Retry later.
            if not rows or first not in {r[1] for r in rows}: self.recovery_deferred[s]=time.monotonic()+300
            return True
        except Exception as e:
            self.error('recovery '+s,e); self.recovery_deferred[s]=time.monotonic()+300
            return False
        finally: self.recovery_active=None
    async def recovery_loop(self):
        while True:
            try:
                if self.ws_connected:
                    worked=await self.recovery_once()
                    await asyncio.sleep(3 if worked else 30)
                else: await asyncio.sleep(10)
            except Exception as e:
                self.error('recovery',e); await asyncio.sleep(30)
    async def stream(self):
        delay=2
        while True:
            seed_task=None
            try:
                if not self.symbols: await self.universe()
                cutoff=int(time.time())//60*60
                for s in self.symbols:
                    self.hist[s]=deque(self.db.history(s,self.c['history_minutes']),maxlen=self.c['history_minutes'])
                async with websockets.connect(self.c['ws_url'],ping_interval=20,ping_timeout=20,open_timeout=15,max_queue=64) as ws:
                    self.ws_connected=True; delay=2
                    for i in range(0,len(self.symbols),20):
                        await ws.send(json.dumps({'op':'subscribe','args':['kline.1.'+s for s in self.symbols[i:i+20]]})); await asyncio.sleep(.1)
                    seed_task=asyncio.create_task(self.seed(self.symbols,cutoff))
                    last_ping=time.monotonic()
                    while True:
                        if time.monotonic()-last_ping>=20:
                            await ws.send(json.dumps({'op':'ping'})); last_ping=time.monotonic()
                        try: raw=await asyncio.wait_for(ws.recv(),timeout=20)
                        except asyncio.TimeoutError:
                            await ws.send(json.dumps({'op':'ping'})); raw=await asyncio.wait_for(ws.recv(),timeout=15)
                        self.last_ws=int(time.time()); j=json.loads(raw)
                        if j.get('op')=='subscribe' and j.get('success') is False: raise RuntimeError('Subscription rejected: '+str(j.get('ret_msg','')))
                        topic=j.get('topic','')
                        if not topic.startswith('kline.1.'): continue
                        s=topic.split('.')[-1]
                        if s not in self.hist: continue
                        for k in j.get('data',[]):
                            if k.get('confirm') is not True: continue
                            row=parse_ws(s,k)
                            if valid(row): self.queue[(s,row[1])]=(row,time.time())
            except asyncio.CancelledError: raise
            except Exception as e:
                self.error('websocket',e); self.reconnects+=1
            finally:
                self.ws_connected=False
                if seed_task is not None:
                    seed_task.cancel()
                    await asyncio.gather(seed_task,return_exceptions=True)
            await asyncio.sleep(delay); delay=min(delay*2,60)
    async def alert(self,s,ts,signals):
        if not self.c['telegram_token'] or not self.c['telegram_chat_id'] or self.c['demo']: return
        top=max(signals,key=lambda x:x[1])
        if top[1]<self.c['telegram_min_score'] or time.time()-self.last_alert<30: return
        self.last_alert=time.time()
        try:
            r=await self.client.post('https://api.telegram.org/bot'+self.c['telegram_token']+'/sendMessage',json={'chat_id':self.c['telegram_chat_id'],'text':f'Ayla Market Radar | {s}\n{top[0]}: {top[1]}/100\nДослідницька подія, не торгова рекомендація.'})
            r.raise_for_status()
            if not r.json().get('ok'): raise RuntimeError('Telegram rejected')
            self.telegram_sent+=1
        except Exception as e: self.error('telegram',e)
    async def flush(self):
        # Wait briefly for BTC and other symbols at same minute. Batch inserts.
        ready=[key for key,(r,t) in self.queue.items() if time.time()-t>=3]
        # Also include other candles with the same close boundary already received.
        stamps={key[1] for key in ready}
        rows=[self.queue.pop(key)[0] for key in list(self.queue) if key[1] in stamps]
        if not rows: return
        rows.sort(key=lambda r:(r[1],r[0]!='BTCUSDT',r[0]))
        self.db.candles(rows)
        observations=[]
        for row in rows:
            s,ts,*_=row; h=self.hist.setdefault(s,deque(maxlen=self.c['history_minutes']))
            if h and ts<=h[-1]['ts']: continue
            if h and ts-h[-1]['ts']>60 and not self.c['demo']: self.gaps.add(s)
            h.append(as_dict(row)); self.last_closed=max(self.last_closed,ts)
            if time.time()-ts>90 or ts>time.time()+5: continue
            btc=self.hist.get('BTCUSDT',[])
            regime=classify_market(btc,ts,self.c.get('regime_threshold_pct',.75))
            if ts>= (self.market_regime.get('regime_ts') or 0): self.market_regime=regime
            br=pct(btc[-1]['c'],btc[-6]['c']) if len(btc)>=6 and btc[-1]['ts']==ts and btc[-6]['ts']==ts-300 and s!='BTCUSDT' else None
            fresh=time.time()-self.ticker_at<=self.c['ticker_interval_sec']*2.5
            if len(h)>=31 and h[-1]['ts']-h[-31]['ts']==30*60 and all(h[i]['ts']-h[i-1]['ts']==60 for i in range(len(h)-30,len(h))): observations.append((s,ts))
            sig=detect(list(h),self.tickers.get(s) if fresh else None,self.old.get(s) if fresh else None,br,self.c)
            if sig:
                added=self.db.add_events(s,ts,row[5],sig,self.c['cooldown_minutes'])
                if added:
                    # The cache contains only outcomes already resolved, with targets at or before signal time.
                    if not self.intel_asof or ts-self.intel_asof>=300 or ts<self.intel_asof:
                        self.intel_cache=self.db.intel_stats(ts,self.c['paper_horizon'],self.c.get('intelligence_days',30))
                        self.intel_asof=ts
                    context={**regime,'stats_asof':self.intel_asof,'stats_horizon':self.c['paper_horizon'],
                             'intelligence':{kind:intelligence_for(kind,regime['regime'],self.intel_cache) for kind,_,_ in added}}
                    # Separate prospective model: one historical query for all horizons, at most every 15 min.
                    if self.c.get('multi_enabled',True) and self.c.get('experiments_enabled',True) and any(side and score>=self.c['paper_min_score'] for _,score,side in added):
                        if not self.experimental_asof or ts-self.experimental_asof>=900 or ts<self.experimental_asof:
                            try:
                                self.experimental_cache=await asyncio.to_thread(self.db.experimental_stats,ts,self.c.get('intelligence_days',30),self.c['paper_min_score'])
                                self.experimental_asof=ts
                            except Exception as ex:
                                self.error('experimental intelligence',ex);self.experimental_cache={};self.experimental_asof=ts
                        context.update(experimental_stats=self.experimental_cache,experimental_asof=self.experimental_asof)
                    if self.c.get('multi_enabled',True) and self.c.get('risk_enabled',True) and any(side and score>=self.c['paper_min_score'] for _,score,side in added):
                        if not self.risk_asof or ts-self.risk_asof>=1800 or ts<self.risk_asof:
                            try:
                                self.risk_cache=await asyncio.to_thread(self.db.risk_snapshot,ts,self.c.get('intelligence_days',30),self.c['paper_min_score'])
                            except Exception as ex:
                                self.error('risk snapshot',ex);self.risk_cache={}
                            self.risk_asof=ts
                        recent=list(h)[-31:]
                        move=(max(k['h'] for k in recent)/min(k['l'] for k in recent)-1)*100 if len(recent)==31 and min(k['l'] for k in recent)>0 and all(recent[i]['ts']-recent[i-1]['ts']==60 for i in range(1,31)) else None
                        context.update(risk_stats=self.risk_cache,risk_asof=self.risk_asof,risk_coin_move=move)
                    self.db.attach_context(s,ts,added,context)
                    self.db.paper_open(s,ts,row[5],added,self.c)
                    self.db.multi_open(s,ts,row[5],added,context,self.c)
                    await self.alert(s,ts,added)
        self.db.record_scans(observations)
    async def maintenance(self):
        while True:
            try:
                await self.flush()
                now=int(time.time())
                gap=now-self.last_tick_wall
                if gap>120: self.last_outage_gap_sec=int(gap)
                self.last_tick_wall=now
                if now-self.last_resolve>=15:
                    grace=self.c.get('recovery_lookback_hours',72)*3600
                    self.db.resolve(now,self.c['roundtrip_cost_pct'],grace); self.db.paper_resolve(now,grace); self.db.multi_resolve(now,grace); self.db.risk_resolve(now,grace); self.db.collect_paths(now); self.last_resolve=now
                if now-self.last_cleanup>=3600:
                    self.db.cleanup(now,self.c['retention_days'],self.c['event_retention_days']); self.last_cleanup=now
            except Exception as e: self.error('maintenance',e)
            await asyncio.sleep(1)
    async def demo(self):
        self.symbols=['BTCUSDT','ETHUSDT','SOLUSDT','LINKUSDT','XRPUSDT']
        random.seed(42); now=int(time.time())//60*60; prices=dict(zip(self.symbols,[97000,3400,180,22,2.1]))
        for s in self.symbols:
            rows=[]
            for i in range(99,-1,-1):
                p=prices[s]; n=p*(1+random.uniform(-.002,.002)); prices[s]=n
                rows.append((s,now-i*60,p,max(p,n)*1.001,min(p,n)*.999,n,100,100*n))
            self.db.candles(rows); self.hist[s]=deque(self.db.history(s,100),maxlen=self.c['history_minutes'])
        # Real wall-clock minute timestamps; no accelerated/fake future outcomes.
        while True:
            await asyncio.sleep(max(.1,(now+60)-time.time()))
            ts=int(time.time())//60*60
            if ts<now: continue
            now=ts
            for s in self.symbols:
                p=prices[s]; spike=random.random()<.28; n=p*(1+random.uniform(-.018,.018) if spike else 1+random.uniform(-.002,.002)); prices[s]=n
                v=700 if spike else 100
                self.queue[(s,ts)]=((s,ts,p,max(p,n)*1.001,min(p,n)*.999,n,v,v*n),time.time()-4)
            self.last_ws=int(time.time())
    async def start(self):
        self.client=httpx.AsyncClient(timeout=15,trust_env=False,limits=httpx.Limits(max_connections=4))
        self.tasks=[asyncio.create_task(self.maintenance()),asyncio.create_task(self.demo() if self.c['demo'] else self.stream())]
        if not self.c['demo']: self.tasks.extend([asyncio.create_task(self.ticker_loop()),asyncio.create_task(self.repair_loop()),asyncio.create_task(self.recovery_loop())])
    async def stop(self):
        for t in self.tasks: t.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)
        await self.client.aclose()
    def status(self):
        return {'version':'1.4','mode':'demo' if self.c['demo'] else 'public','ws_connected':self.ws_connected,'seeding':self.seeding,'symbols':len(self.symbols),'ready_symbols':sum(len(x)>=31 for x in self.hist.values()),'last_ws':self.last_ws,'last_closed':self.last_closed,'ticker_at':int(self.ticker_at),'uptime':int(time.time())-self.started,'requests':self.requests,'failures':self.failures,'reconnects':self.reconnects,'backfilled':self.backfilled,'telegram_sent':self.telegram_sent,'db_bytes':self.db.size(),'errors':list(self.errors),'queue':len(self.queue),'gap_repairs':len(self.gaps),'market_regime':self.market_regime['regime'],'btc_return_60m':self.market_regime['btc_return'],'intel_asof':self.intel_asof,'experimental_asof':self.experimental_asof,'risk_asof':self.risk_asof,'recovery_jobs':self.recovery_jobs,'recovery_active':self.recovery_active,'recovery_requests':self.recovery_requests,'recovery_rows':self.recovery_rows,'recovery_deferred':len(self.recovery_deferred),'recovery_last':self.recovery_last,'last_outage_gap_sec':self.last_outage_gap_sec,'startup_data_gap_sec':self.startup_data_gap_sec,'rest_rate_limits':self.rate_limits,'rest_retries':self.rest_retries,'rest_interval_sec':round(self.rest_interval,2),'rest_pause_remaining_sec':max(0,round(self.rest_pause_until-time.monotonic())),'seed_total':self.seed_total,'seed_done':self.seed_done,'seed_cached':self.seed_cached,'retention_days':self.c['retention_days'],'event_retention_days':self.c['event_retention_days']}
