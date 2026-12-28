import time,json
from .intelligence import STRATEGIES,intelligence_rating,choose_strategies
EXT_SCHEMA="""
CREATE TABLE IF NOT EXISTS event_context(event_id INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,regime TEXT NOT NULL,btc_return REAL,regime_ts INTEGER,stats_asof INTEGER,stats_horizon INTEGER,intel_n INTEGER,intel_score REAL,intel_reverse_score REAL,intel_net REAL,intel_reverse_net REAL,intel_source TEXT);
CREATE INDEX IF NOT EXISTS context_regime ON event_context(regime);
CREATE INDEX IF NOT EXISTS outcomes_research ON outcomes(horizon,status,target);
CREATE TABLE IF NOT EXISTS strategy_accounts(strategy TEXT PRIMARY KEY,capital REAL NOT NULL,created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS strategy_trades(id INTEGER PRIMARY KEY,strategy TEXT NOT NULL REFERENCES strategy_accounts(strategy),symbol TEXT NOT NULL,kind TEXT NOT NULL,score INTEGER NOT NULL,ts INTEGER NOT NULL,target INTEGER NOT NULL,signal_side INTEGER NOT NULL,side INTEGER NOT NULL,entry REAL NOT NULL,notional REAL NOT NULL,cost_pct REAL NOT NULL,regime TEXT NOT NULL,intel_score REAL,intel_n INTEGER,status TEXT NOT NULL DEFAULT 'open',exit REAL,pnl REAL,UNIQUE(strategy,symbol,ts));
CREATE INDEX IF NOT EXISTS strategy_status ON strategy_trades(strategy,status,target);
CREATE INDEX IF NOT EXISTS strategy_recovery ON strategy_trades(status,target);
CREATE INDEX IF NOT EXISTS strategy_time ON strategy_trades(strategy,ts DESC);
"""
# The same completed directional sample, with identical modeled cost in both directions.
STATS="""count(*) n,avg(o.ret*e.direction) avg_gross,
avg(o.ret*e.direction-o.net) avg_cost,avg(o.net) avg_net,
avg(o.net-2*o.ret*e.direction) reverse_net,
100.0*avg(o.net>0) win_pct,100.0*avg(o.net-2*o.ret*e.direction>0) reverse_win_pct,
avg(abs(o.ret)) avg_move"""
class ResearchExtensions:
    def ensure_accounts(self,capital):
        with self.conn() as c:
            c.executemany("INSERT OR IGNORE INTO strategy_accounts VALUES(?,?,?)",[(name,capital,int(time.time())) for name in STRATEGIES])
    def intel_stats(self,asof,horizon,days):
        with self.conn() as c:
            base=""" FROM events e JOIN outcomes o ON o.event_id=e.id
            LEFT JOIN event_context x ON x.event_id=e.id
            WHERE e.ts>=? AND e.ts<? AND o.target<=? AND o.horizon=? AND o.status='ok' AND o.net IS NOT NULL """
            args=(asof-days*86400,asof,asof,horizon)
            rows=[dict(r) for r in c.execute("SELECT e.kind,'all' regime,"+STATS+base+"GROUP BY e.kind",args)]
            rows += [dict(r) for r in c.execute("SELECT e.kind,x.regime,"+STATS+base+"AND x.regime IS NOT NULL AND x.regime!='unknown' GROUP BY e.kind,x.regime",args)]
        return {(r['kind'],r['regime']):r for r in rows}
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
        choices=choose_strategies(signals,context,cfg['paper_min_score'])
        if not choices:return
        with self.conn() as c:
            for name,(signal,side) in choices.items():
                account=c.execute('SELECT capital FROM strategy_accounts WHERE strategy=?',(name,)).fetchone()
                if not account:continue
                reserved,opened=c.execute("SELECT coalesce(sum(notional),0),count(*) FROM strategy_trades WHERE strategy=? AND status='open'",(name,)).fetchone()
                if opened>=cfg['paper_max_positions']:continue
                if c.execute("SELECT 1 FROM strategy_trades WHERE strategy=? AND symbol=? AND status='open'",(name,symbol)).fetchone():continue
                pnl=c.execute("SELECT coalesce(sum(pnl),0) FROM strategy_trades WHERE strategy=? AND status='closed'",(name,)).fetchone()[0]
                if account['capital']+pnl-reserved<cfg['paper_notional']:continue
                kind,score,original=signal; intel=context['intelligence'].get(kind,{})
                c.execute("""INSERT OR IGNORE INTO strategy_trades(strategy,symbol,kind,score,ts,target,signal_side,side,entry,notional,cost_pct,regime,intel_score,intel_n)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(name,symbol,kind,score,ts,ts+cfg['paper_horizon']*60,original,side,price,cfg['paper_notional'],cfg['roundtrip_cost_pct'],context['regime'],intel.get('reverse_rating' if name=='reverse' else 'rating'),intel.get('n',0)))
    def multi_resolve(self,now,grace):
        with self.conn() as c:
            for r in c.execute("""SELECT p.id,p.entry,p.side,p.notional,p.cost_pct,k.c FROM strategy_trades p JOIN candles k ON k.symbol=p.symbol AND k.ts=p.target WHERE p.status='open' AND p.target<=?""",(now,)).fetchall():
                id,entry,side,notional,cost,exit=r
                c.execute("UPDATE strategy_trades SET status='closed',exit=?,pnl=? WHERE id=? AND status='open'",(exit,notional*((exit/entry-1)*side-cost/100),id))
            c.execute("UPDATE strategy_trades SET status='missing' WHERE status='open' AND target<?",(now-grace,))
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
                balance=capital+r['pnl']; r.update(strategy=name,name=STRATEGIES.get(name,(name,''))[0],rule=STRATEGIES.get(name,('',name))[1],capital=capital,balance=balance,available=balance-r['reserved'],gross=r['pnl']+r['costs'],return_pct=100*r['pnl']/capital,win_pct=100*r['wins']/r['closed'] if r['closed'] else None,created=a['created'])
                equity=[]; b=balance
                for t in c.execute("SELECT target,pnl FROM strategy_trades WHERE strategy=? AND status='closed' ORDER BY target DESC,id DESC LIMIT 500",(name,)):
                    equity.append({'ts':t['target'],'balance':b});b-=t['pnl']
                equity.reverse();r['equity_start']=b;r['equity']=equity
                r['trades']=[dict(row) for row in c.execute("SELECT * FROM strategy_trades WHERE strategy=? ORDER BY ts DESC,id DESC LIMIT 100",(name,))]
                out.append(r)
        return out
