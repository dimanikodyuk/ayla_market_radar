"""Paper-only risk research. Candle-close exits; no invented intrabar fills."""
import math, time
from .intelligence import intelligence_rating

RISK_STRATEGIES={
    'impulse_30_control':('Impulse 30M Control','Реверс імпульсу · 30 хв, контроль'),
    'impulse_30_exit':('Impulse 30M SL/TP','Реверс імпульсу · 30 хв · SL 1% / TP 2% за закриттям'),
    'adaptive_v2':('Adaptive 2.0','Стабільність двох періодів, 5–60 хв, фільтр волатильності'),
}
RISK_HORIZONS={'impulse_30_control':30,'impulse_30_exit':30}
RISK_SCHEMA="""
CREATE TABLE IF NOT EXISTS risk_paths(
 trade_id INTEGER PRIMARY KEY REFERENCES strategy_trades(id) ON DELETE CASCADE,
 cursor INTEGER NOT NULL, mfe REAL NOT NULL DEFAULT 0, mae REAL NOT NULL DEFAULT 0,
 sl REAL, tp REAL, exit_ts INTEGER, reason TEXT, path_status TEXT NOT NULL DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS paper_paths(
 trade_id INTEGER PRIMARY KEY REFERENCES paper(id) ON DELETE CASCADE,
 mfe REAL,mae REAL,path_status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS paper_reset_log(id INTEGER PRIMARY KEY,ts INTEGER NOT NULL,scope TEXT NOT NULL,removed INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS paper_epoch(id INTEGER PRIMARY KEY CHECK(id=1),ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS risk_evidence(trade_id INTEGER PRIMARY KEY REFERENCES strategy_trades(id) ON DELETE CASCADE,train_n INTEGER,valid_n INTEGER,train_net REAL,valid_net REAL,sd REAL,coin_move REAL);
"""
def risk_choices(signals,context,cfg):
    eligible=sorted((s for s in signals if s[2] in (-1,1) and s[1]>=cfg['paper_min_score']),key=lambda s:(-s[1],s[0]))
    out={}
    impulse=next((s for s in eligible if s[0]=='impulse'),None)
    if impulse:
        for name in ('impulse_30_control','impulse_30_exit'):
            out[name]=(impulse,-impulse[2],30,None)
    if context.get('risk_coin_move') is None or context['risk_coin_move']>cfg.get('risk_coin_max_move_pct',8):return out
    candidates=[]
    for s in eligible:
        for h in (5,15,30,60):
            stats=context.get('risk_stats',{})
            a=stats.get((s[0],context['regime'],h))
            source='regime'
            if not a or min(a['train_n'],a['valid_n'])<50:
                a=stats.get((s[0],'all',h));source='global'
            if not a or min(a['train_n'],a['valid_n'])<50:continue
            for rel in (1,-1):
                tr=a['train_gross']*rel-cfg['roundtrip_cost_pct']
                va=a['valid_gross']*rel-cfg['roundtrip_cost_pct']
                conservative=min(tr,va)-.25*a['sd']
                if min(tr,va)<.05 or conservative<=0:continue
                ev={'n':a['train_n']+a['valid_n'],'net':min(tr,va),'rating':intelligence_rating(a['train_n']+a['valid_n'],conservative),'source':source,
                    'train_n':a['train_n'],'valid_n':a['valid_n'],'train_net':tr,'valid_net':va,'sd':a['sd'],'coin_move':context['risk_coin_move']}
                candidates.append((conservative,ev['n'],s[1],-h,rel,s[0],s,h,ev))
    if candidates:
        _,_,_,_,rel,_,s,h,ev=max(candidates,key=lambda x:x[:6]);out['adaptive_v2']=(s,s[2]*rel,h,ev)
    return out

def excursion(entry,side,k):
    return ((k['h']/entry-1)*100,(1-k['l']/entry)*100) if side==1 else ((1-k['l']/entry)*100,(k['h']/entry-1)*100)

class RiskResearch:
    def ensure_risk_accounts(self,capital):
        with self.conn() as c:
            c.executemany('INSERT OR IGNORE INTO strategy_accounts VALUES(?,?,?)',[(k,capital,int(time.time())) for k in RISK_STRATEGIES])
    def risk_snapshot(self,asof,days,min_score):
        # Chronological split, no overlapping label horizons across boundary.
        start=asof-days*86400
        with self.conn() as c:
            earliest=c.execute('SELECT min(ts) FROM events WHERE ts>=? AND ts<?',(start,asof)).fetchone()[0]
            if earliest is None:return {}
            start=max(start,earliest);split=start+(asof-start)*2//3
            rows=c.execute("""SELECT e.kind,coalesce(x.regime,'unknown') regime,o.horizon,
                CASE WHEN o.target<=? THEN 0 ELSE 1 END part,count(*) n,
                sum(o.ret*e.direction) g,sum(o.ret*o.ret) sq
                FROM outcomes o JOIN events e ON e.id=o.event_id LEFT JOIN event_context x ON x.event_id=e.id
                WHERE e.ts>=? AND e.ts<? AND o.target<=? AND (o.target<=? OR e.ts>=?)
                AND e.score>=? AND o.status='ok' AND o.net IS NOT NULL AND o.horizon IN (5,15,30,60)
                GROUP BY e.kind,coalesce(x.regime,'unknown'),o.horizon,part""",
                (split,start,asof,asof,split,split,min_score)).fetchall()
        groups={}
        for r in rows:
            for regime in (r['regime'],'all'):
                key=(r['kind'],regime,r['horizon'],r['part'])
                n,g,sq=groups.get(key,(0,0,0));groups[key]=(n+r['n'],g+r['g'],sq+r['sq'])
        result={}
        for key in {k[:3] for k in groups}:
            a=groups.get((*key,0));b=groups.get((*key,1))
            if not a or not b:continue
            n,g,sq=(a[i]+b[i] for i in range(3))
            result[key]={'train_n':a[0],'valid_n':b[0],'train_gross':a[1]/a[0],'valid_gross':b[1]/b[0],'sd':math.sqrt(max(0,sq/n-(g/n)**2))}
        return result
    def risk_resolve(self,now,grace):
        # New profiles advance only through contiguous closed-minute candles. Persistent cursor survives outage.
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            for t in c.execute("""SELECT t.*,p.cursor,p.mfe,p.mae,p.sl,p.tp FROM strategy_trades t JOIN risk_paths p ON p.trade_id=t.id
                 WHERE t.status='open' ORDER BY t.id""").fetchall():
                cursor,mfe,mae=t['cursor'],t['mfe'],t['mae']; reason=None
                for k in c.execute('SELECT ts,h,l,c FROM candles WHERE symbol=? AND ts>? AND ts<=? ORDER BY ts',(t['symbol'],cursor,min(now,t['target']))):
                    if k['ts']!=cursor+60 or k['c']<=0:break
                    cursor=k['ts']; f,a=excursion(t['entry'],t['side'],k);mfe=max(mfe,f);mae=max(mae,a)
                    gross=(k['c']/t['entry']-1)*100*t['side']
                    if t['sl'] is not None and gross<=-t['sl']:reason='sl'
                    elif t['tp'] is not None and gross>=t['tp']:reason='tp'
                    elif cursor==t['target']:reason='time'
                    if reason:
                        c.execute("UPDATE strategy_trades SET status='closed',exit=?,pnl=? WHERE id=?",(k['c'],t['notional']*(gross-t['cost_pct'])/100,t['id']))
                        break
                status='complete' if reason else 'pending'
                if not reason and now>t['target']+grace:
                    status='missing';c.execute("UPDATE strategy_trades SET status='missing' WHERE id=?",(t['id'],))
                c.execute('UPDATE risk_paths SET cursor=?,mfe=?,mae=?,exit_ts=?,reason=?,path_status=? WHERE trade_id=?',(cursor,mfe,mae,cursor if reason else None,reason,status,t['id']))
    def collect_paths(self,now,limit=120):
        # Historical fixed exits: only complete paths, no additional REST or inferred gaps.
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            for source,table,path in [('paper','paper','paper_paths'),('strategy','strategy_trades','risk_paths')]:
                rows=c.execute(f"""SELECT t.* FROM {table} t LEFT JOIN {path} p ON p.trade_id=t.id
                    WHERE t.status='closed' AND p.trade_id IS NULL ORDER BY t.id DESC LIMIT ?""",(limit,)).fetchall()
                for t in rows:
                    ks=c.execute('SELECT ts,h,l FROM candles WHERE symbol=? AND ts>? AND ts<=? ORDER BY ts',(t['symbol'],t['ts'],t['target'])).fetchall()
                    ok=bool(ks) and len(ks)==(t['target']-t['ts'])//60 and all(k['ts']==t['ts']+60*(i+1) for i,k in enumerate(ks))
                    f,a=(max(0,*[excursion(t['entry'],t['side'],k)[0] for k in ks]),max(0,*[excursion(t['entry'],t['side'],k)[1] for k in ks])) if ok else (None,None)
                    # A failed historical path is explicitly unavailable; do not confuse with zero excursion.
                    if source=='paper':c.execute('INSERT INTO paper_paths VALUES(?,?,?,?)',(t['id'],f,a,'complete' if ok else 'missing'))
                    else:c.execute('INSERT INTO risk_paths(trade_id,cursor,mfe,mae,exit_ts,reason,path_status) VALUES(?,?,?,?,?,?,?)',(t['id'],t['target'],f or 0,a or 0,t['target'],'time','complete' if ok else 'missing'))
    def risk_report(self,now,days,fee):
        start=now-days*86400; out=[]; coins={}; validation={}
        with self.conn() as c:
            accounts=[dict(a) for a in c.execute('SELECT * FROM strategy_accounts ORDER BY created,strategy')]
            for a in [{'strategy':'paper','capital':None,'created':0}]+accounts:
                name=a['strategy']; paper=name=='paper'; table='paper' if paper else 'strategy_trades'; path='paper_paths' if paper else 'risk_paths'
                condition='' if paper else 'AND t.strategy=?'; args=(start,now) if paper else (start,now,name)
                # Period cohort: close times, not entry dates. Drawdown on realized changes within window.
                exit_expr='t.target' if paper else 'coalesce(p.exit_ts,t.target)'
                reason_expr="'time'" if paper else "coalesce(p.reason,'time')"
                rows=c.execute(f"""SELECT t.id,t.ts,t.symbol,t.notional,t.pnl,t.cost_pct,p.mfe,p.mae,p.path_status,{exit_expr} exit_ts,{reason_expr} reason
                    FROM {table} t LEFT JOIN {path} p ON p.trade_id=t.id
                    WHERE t.status='closed' AND {exit_expr} BETWEEN ? AND ? {condition} ORDER BY exit_ts,t.id""",args).fetchall()
                gain=sum(t['pnl'] for t in rows); costs=sum(t['notional']*t['cost_pct']/100 for t in rows); volume=sum(t['notional'] for t in rows)
                before=c.execute(f"""SELECT coalesce(sum(t.pnl),0) FROM {table} t LEFT JOIN {path} p ON p.trade_id=t.id WHERE t.status='closed' AND {exit_expr}<? {condition}""",(start,) if paper else (start,name)).fetchone()[0]
                balance=(a['capital'] if not paper else 0)+before; peak=balance; dd=dd_pct=0; complete=[t for t in rows if t['path_status']=='complete']
                for t in rows:
                    balance+=t['pnl'];peak=max(peak,balance);dd=max(dd,peak-balance)
                    if peak>0:dd_pct=max(dd_pct,(peak-balance)/peak*100)
                    if name=='adaptive_v2':
                        e=c.execute('SELECT * FROM risk_evidence WHERE trade_id=?',(t['id'],)).fetchone()
                        if e:
                            x=validation.setdefault((t['ts']//86400)*86400,{'n':0,'expected_sum':0.,'actual_sum':0.})
                            x['n']+=1;x['expected_sum']+=min(e['train_net'],e['valid_net']);x['actual_sum']+=t['pnl']/t['notional']*100
                    if not paper:
                        x=coins.setdefault(t['symbol'],{'n':0,'pnl':0.,'worst':0.,'mae_max':None})
                        x['n']+=1;x['pnl']+=t['pnl'];x['worst']=min(x['worst'],t['pnl'])
                        if t['path_status']=='complete':x['mae_max']=max(x['mae_max'] or 0,t['mae'])
                out.append(dict(strategy=name,created=a['created'],n=len(rows),pnl=gain,gross=gain+costs,costs=costs,fee_net=gain+costs-volume*fee/100,break_even_fee=(gain+costs)/volume*100 if volume else None,
                    avg_net=gain/volume*100 if volume else None,win_pct=100*sum(t['pnl']>0 for t in rows)/len(rows) if rows else None,drawdown=dd,drawdown_pct=dd_pct if not paper else None,
                    exit_sl=sum(t['reason']=='sl' for t in rows),exit_tp=sum(t['reason']=='tp' for t in rows),exit_time=sum(t['reason']=='time' for t in rows),path_n=len(complete),avg_mfe=sum(t['mfe'] for t in complete)/len(complete) if complete else None,avg_mae=sum(t['mae'] for t in complete)/len(complete) if complete else None))
            resets=[dict(r) for r in c.execute('SELECT * FROM paper_reset_log ORDER BY id DESC LIMIT 30')]
        return {'start':start,'end':now,'fee_pct':fee,'leaderboard':out,'coins':[dict(symbol=k,**v) for k,v in sorted(coins.items(),key=lambda x:x[1]['pnl'])],
                'forward':[dict(day=k,n=v['n'],expected=v['expected_sum']/v['n'],actual=v['actual_sum']/v['n']) for k,v in sorted(validation.items())],'resets':resets}
    def reset_paper(self,scope,now=None):
        now=int(time.time()) if now is None else now
        with self.conn() as c:
            c.execute('BEGIN IMMEDIATE')
            names=[r[0] for r in c.execute('SELECT strategy FROM strategy_accounts')]
            if scope not in ('paper','all','multi') and scope not in names:raise ValueError('Unknown scope')
            removed=0
            if scope in ('paper','all'):
                removed+=c.execute('DELETE FROM paper').rowcount
                c.execute('INSERT INTO paper_epoch VALUES(1,?) ON CONFLICT(id) DO UPDATE SET ts=excluded.ts',(now,))
            if scope in ('all','multi'):
                removed+=c.execute('DELETE FROM strategy_trades').rowcount
                c.execute('UPDATE strategy_accounts SET created=?',(now,))
            elif scope in names:
                removed+=c.execute('DELETE FROM strategy_trades WHERE strategy=?',(scope,)).rowcount
                c.execute('UPDATE strategy_accounts SET created=? WHERE strategy=?',(now,scope))
            c.execute('INSERT INTO paper_reset_log(ts,scope,removed) VALUES(?,?,?)',(now,scope,removed))
        return {'scope':scope,'removed':removed,'reset_at':now}
