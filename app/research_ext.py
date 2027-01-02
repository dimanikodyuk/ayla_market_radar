import time,json
from .intelligence import STRATEGIES,intelligence_rating,choose_strategies
from .experiments import EXPERIMENTS,FIXED_HORIZONS,choose_experiments
from .risk import RISK_STRATEGIES,RISK_HORIZONS,risk_choices
ALL_STRATEGIES={**STRATEGIES,**EXPERIMENTS,**RISK_STRATEGIES}
EXT_SCHEMA="""
CREATE TABLE IF NOT EXISTS event_context(event_id INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,regime TEXT NOT NULL,btc_return REAL,regime_ts INTEGER,stats_asof INTEGER,stats_horizon INTEGER,intel_n INTEGER,intel_score REAL,intel_reverse_score REAL,intel_net REAL,intel_reverse_net REAL,intel_source TEXT);
CREATE INDEX IF NOT EXISTS context_regime ON event_context(regime);
CREATE INDEX IF NOT EXISTS outcomes_research ON outcomes(horizon,status,target);
CREATE TABLE IF NOT EXISTS strategy_accounts(strategy TEXT PRIMARY KEY,capital REAL NOT NULL,created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS strategy_trades(id INTEGER PRIMARY KEY,strategy TEXT NOT NULL REFERENCES strategy_accounts(strategy),symbol TEXT NOT NULL,kind TEXT NOT NULL,score INTEGER NOT NULL,ts INTEGER NOT NULL,target INTEGER NOT NULL,signal_side INTEGER NOT NULL,side INTEGER NOT NULL,entry REAL NOT NULL,notional REAL NOT NULL,cost_pct REAL NOT NULL,regime TEXT NOT NULL,intel_score REAL,intel_n INTEGER,status TEXT NOT NULL DEFAULT 'open',exit REAL,pnl REAL,UNIQUE(strategy,symbol,ts));
CREATE INDEX IF NOT EXISTS strategy_status ON strategy_trades(strategy,status,target);
CREATE INDEX IF NOT EXISTS strategy_recovery ON strategy_trades(status,target);
CREATE INDEX IF NOT EXISTS strategy_time ON strategy_trades(strategy,ts DESC);
CREATE TABLE IF NOT EXISTS strategy_decisions(trade_id INTEGER PRIMARY KEY REFERENCES strategy_trades(id) ON DELETE CASCADE,asof INTEGER,expected_net REAL,source TEXT,relative_side INTEGER,training_min_score INTEGER);

"""
# The same completed directional sample, with identical modeled cost in both directions.
STATS="""count(*) n,avg(o.ret*e.direction) avg_gross,
avg(o.ret*e.direction-o.net) avg_cost,avg(o.net) avg_net,
avg(o.net-2*o.ret*e.direction) reverse_net,
100.0*avg(o.net>0) win_pct,100.0*avg(o.net-2*o.ret*e.direction>0) reverse_win_pct,
avg(abs(o.ret)) avg_move"""
class ResearchExtensions:
    def ensure_accounts(self,capital,experimental_capital=200):
        with self.conn() as c:
            c.executemany("INSERT OR IGNORE INTO strategy_accounts VALUES(?,?,?)",[(name,capital,int(time.time())) for name in STRATEGIES])
            c.executemany("INSERT OR IGNORE INTO strategy_accounts VALUES(?,?,?)",[(name,experimental_capital,int(time.time())) for name in EXPERIMENTS])
    def intel_stats(self,asof,horizon,days):
        with self.conn() as c:
            base=""" FROM events e JOIN outcomes o ON o.event_id=e.id
            LEFT JOIN event_context x ON x.event_id=e.id
            WHERE e.ts>=? AND e.ts<? AND o.target<=? AND o.horizon=? AND o.status='ok' AND o.net IS NOT NULL """
            args=(asof-days*86400,asof,asof,horizon)
            rows=[dict(r) for r in c.execute("SELECT e.kind,'all' regime,"+STATS+base+"GROUP BY e.kind",args)]
            rows += [dict(r) for r in c.execute("SELECT e.kind,x.regime,"+STATS+base+"AND x.regime IS NOT NULL AND x.regime!='unknown' GROUP BY e.kind,x.regime",args)]
        return {(r['kind'],r['regime']):r for r in rows}
    def experimental_stats(self,asof,days,min_score):
        # One bounded scan for all horizons. Aggregate global stats from the same grouped observations.
        with self.conn() as c:
            rows=c.execute("""SELECT e.kind,coalesce(x.regime,'unknown') regime,o.horizon,count(*) n,sum(o.ret*e.direction) gross_sum
                FROM events e JOIN outcomes o ON o.event_id=e.id LEFT JOIN event_context x ON x.event_id=e.id
                WHERE e.ts>=? AND e.ts<? AND o.target<=? AND e.score>=? AND o.status='ok' AND o.net IS NOT NULL
                AND o.horizon IN (1,5,15,30,60,240)
                GROUP BY e.kind,coalesce(x.regime,'unknown'),o.horizon""",(asof-days*86400,asof,asof,min_score)).fetchall()
        out={};totals={}
        for r in rows:
            key=(r['kind'],r['regime'],r['horizon'])
            out[key]={'n':r['n'],'avg_gross':r['gross_sum']/r['n']}
            glob=(r['kind'],'all',r['horizon'])
            n,g=totals.get(glob,(0,0.));totals[glob]=(n+r['n'],g+r['gross_sum'])
        for key,(n,g) in totals.items():out[key]={'n':n,'avg_gross':g/n}
        return out
    def attach_context(self,symbol,ts,signals,context):
        with self.conn() as c:
            for kind,score,side in signals:
                i=context['intelligence'].get(kind,{})
                c.execute("""INSERT OR IGNORE INTO event_context SELECT e.id,?,?,?,?,?,?,?,?,?,?,? FROM events e WHERE e.symbol=? AND e.ts=? AND e.kind=?""",
                    (context['regime'],context['btc_return'],context['regime_ts'],context['stats_asof'],context['stats_horizon'],i.get('n',0),i.get('rating'),i.get('reverse_rating'),i.get('net'),i.get('reverse_net'),i.get('source','none'),symbol,ts,kind))
    def comparison(self,now,days,horizon,kind,regime,min_score,by):
        group={'kind':'e.kind','symbol':'e.symbol','regime':"coalesce(x.regime,'unknown')"}[by]
        with self.conn() as c:
            rows=[dict(r) for r in c.execute(f"""SELECT {group} name,o.horizon,{STATS}
                FROM events e JOIN outcomes o ON o.event_id=e.id LEFT JOIN event_context x ON x.event_id=e.id
                WHERE e.ts>=? AND e.ts<=? AND o.target<=? AND o.status='ok' AND o.net IS NOT NULL
                AND (?=0 OR o.horizon=?) AND (?='' OR e.kind=?) AND (?='' OR coalesce(x.regime,'unknown')=?)
                AND e.score>=? GROUP BY {group},o.horizon ORDER BY {group},o.horizon""",
                (now-days*86400,now,now,horizon,horizon,kind,kind,regime,regime,min_score))]
        for r in rows:
            r['rating']=intelligence_rating(r['n'],r['avg_net']);r['reverse_rating']=intelligence_rating(r['n'],r['reverse_net'])
        return rows
    def regime_counts(self,now,days):
        with self.conn() as c:
            return [dict(r) for r in c.execute("""SELECT coalesce(x.regime,'unknown') regime,count(*) events,
                sum(e.score>=85) strong FROM events e LEFT JOIN event_context x ON x.event_id=e.id
                WHERE e.ts BETWEEN ? AND ? GROUP BY coalesce(x.regime,'unknown')""",(now-days*86400,now))]
    def latest_intelligence(self,limit=100):
        with self.conn() as c:
            return [dict(r) for r in c.execute("""SELECT e.symbol,e.ts,e.kind,e.score,e.direction,x.* FROM event_context x JOIN events e ON e.id=x.event_id ORDER BY e.ts DESC,e.id DESC LIMIT ?""",(limit,))]
    def multi_open(self,symbol,ts,price,signals,context,cfg):
        if not cfg.get('multi_enabled',True):return
        legacy=choose_strategies(signals,context,cfg['paper_min_score'])
        choices={name:(signal,side,cfg['paper_horizon'],None) for name,(signal,side) in legacy.items()}
        if cfg.get('experiments_enabled',True):choices.update(choose_experiments(signals,context,cfg))
        if cfg.get("risk_enabled",True): choices.update(risk_choices(signals,context,cfg))
        if not choices:return
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            for name,(signal,side,horizon,ev) in choices.items():
                account=c.execute('SELECT capital,created FROM strategy_accounts WHERE strategy=?',(name,)).fetchone()
                if not account:continue
                # No experimental entries at timestamps preceding the account creation.
                if ts<account['created'] and (name in EXPERIMENTS or name in RISK_STRATEGIES or c.execute("SELECT 1 FROM paper_reset_log WHERE scope IN ('all','multi',?) LIMIT 1",(name,)).fetchone()):continue
                reserved,opened=c.execute("SELECT coalesce(sum(notional),0),count(*) FROM strategy_trades WHERE strategy=? AND status='open'",(name,)).fetchone()
                if opened>=cfg['paper_max_positions']:continue
                if c.execute("SELECT 1 FROM strategy_trades WHERE strategy=? AND symbol=? AND status='open'",(name,symbol)).fetchone():continue
                pnl=c.execute("SELECT coalesce(sum(pnl),0) FROM strategy_trades WHERE strategy=? AND status='closed'",(name,)).fetchone()[0]
                if account['capital']+pnl-reserved<cfg['paper_notional']:continue
                kind,score,original=signal; intel=context['intelligence'].get(kind,{})
                rating=ev['rating'] if ev is not None else intel.get('reverse_rating' if name=='reverse' else 'rating')
                n=ev['n'] if ev is not None else intel.get('n',0)
                cur=c.execute("""INSERT OR IGNORE INTO strategy_trades(strategy,symbol,kind,score,ts,target,signal_side,side,entry,notional,cost_pct,regime,intel_score,intel_n)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(name,symbol,kind,score,ts,ts+horizon*60,original,side,price,cfg['paper_notional'],cfg['roundtrip_cost_pct'],context['regime'],rating,n))
                if cur.rowcount and name in RISK_STRATEGIES:
                    c.execute('INSERT INTO risk_paths(trade_id,cursor,sl,tp) VALUES(?,?,?,?)',(cur.lastrowid,ts,1 if name=='impulse_30_exit' else None,2 if name=='impulse_30_exit' else None))
                    if name=='adaptive_v2' and ev:
                        c.execute('INSERT INTO risk_evidence VALUES(?,?,?,?,?,?,?)',(cur.lastrowid,ev['train_n'],ev['valid_n'],ev['train_net'],ev['valid_net'],ev['sd'],ev['coin_move']))
                if cur.rowcount and ev is not None:
                    c.execute("INSERT INTO strategy_decisions VALUES(?,?,?,?,?,?)",(cur.lastrowid,context.get('risk_asof' if name=='adaptive_v2' else 'experimental_asof'),ev['net'],ev['source'],side*original,cfg['paper_min_score']))
    def multi_resolve(self,now,grace):
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            for r in c.execute("""SELECT p.id,p.entry,p.side,p.notional,p.cost_pct,k.c FROM strategy_trades p JOIN candles k ON k.symbol=p.symbol AND k.ts=p.target WHERE p.status='open' AND p.target<=? AND NOT EXISTS(SELECT 1 FROM risk_paths z WHERE z.trade_id=p.id)""",(now,)).fetchall():
                id,entry,side,notional,cost,exit=r
                c.execute("UPDATE strategy_trades SET status='closed',exit=?,pnl=? WHERE id=? AND status='open'",(exit,notional*((exit/entry-1)*side-cost/100),id))
            c.execute("UPDATE strategy_trades SET status='missing' WHERE status='open' AND target<? AND NOT EXISTS(SELECT 1 FROM risk_paths z WHERE z.trade_id=strategy_trades.id)",(now-grace,))
    def multi_summary(self):
        out=[]
        with self.conn() as c:
            for a in c.execute("SELECT * FROM strategy_accounts ORDER BY created,strategy").fetchall():
                name=a['strategy']; capital=a['capital']
                r=dict(c.execute("""SELECT coalesce(sum(CASE WHEN status='closed' THEN pnl ELSE 0 END),0) pnl,
                    coalesce(sum(CASE WHEN status='closed' THEN notional*cost_pct/100 ELSE 0 END),0) costs,
                    coalesce(sum(status='closed'),0) closed,coalesce(sum(status='closed' AND pnl>0),0) wins,
                    coalesce(sum(status='open'),0) open,coalesce(sum(status='missing'),0) missing,
                    coalesce(sum(CASE WHEN status='open' THEN notional ELSE 0 END),0) reserved,
                    coalesce(sum(status='open' AND target<?),0) overdue
                    FROM strategy_trades WHERE strategy=?""",(int(time.time())-120,name)).fetchone())
                balance=capital+r['pnl']; r.update(strategy=name,name=ALL_STRATEGIES.get(name,(name,''))[0],rule=ALL_STRATEGIES.get(name,('',name))[1],group='risk' if name in RISK_STRATEGIES else 'experimental' if name in EXPERIMENTS else 'original',fixed_horizon=RISK_HORIZONS.get(name,FIXED_HORIZONS.get(name)),capital=capital,balance=balance,available=balance-r['reserved'],gross=r['pnl']+r['costs'],return_pct=100*r['pnl']/capital,win_pct=100*r['wins']/r['closed'] if r['closed'] else None,created=a['created'])
                equity=[]; b=balance
                for t in c.execute("SELECT coalesce(p.exit_ts,t.target) target,t.pnl FROM strategy_trades t LEFT JOIN risk_paths p ON p.trade_id=t.id WHERE t.strategy=? AND t.status='closed' ORDER BY target DESC,t.id DESC LIMIT 500",(name,)):
                    equity.append({'ts':t['target'],'balance':b});b-=t['pnl']
                equity.reverse();r['equity_start']=b;r['equity']=equity
                r['trades']=[dict(row) for row in c.execute("SELECT t.*,d.asof evidence_asof,d.expected_net,d.source evidence_source,d.relative_side,d.training_min_score,p.exit_ts,p.reason,p.path_status,z.train_n,z.valid_n,z.train_net,z.valid_net,z.sd,z.coin_move,CASE WHEN p.path_status='complete' THEN p.mfe END mfe,CASE WHEN p.path_status='complete' THEN p.mae END mae FROM strategy_trades t LEFT JOIN strategy_decisions d ON d.trade_id=t.id LEFT JOIN risk_paths p ON p.trade_id=t.id LEFT JOIN risk_evidence z ON z.trade_id=t.id WHERE t.strategy=? ORDER BY t.ts DESC,t.id DESC LIMIT 100",(name,))]
                out.append(r)
        return out
