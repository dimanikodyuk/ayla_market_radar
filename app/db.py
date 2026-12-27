import sqlite3, time, json
from contextlib import contextmanager
from pathlib import Path
HORIZONS=(1,5,15,30,60,240)
SCHEMA="""
CREATE TABLE IF NOT EXISTS candles(symbol TEXT, ts INTEGER, o REAL,h REAL,l REAL,c REAL,v REAL,q REAL,PRIMARY KEY(symbol,ts)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS candles_time ON candles(ts);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,symbol TEXT,ts INTEGER,kind TEXT,score INTEGER,direction INTEGER,price REAL,detail TEXT,UNIQUE(symbol,ts,kind));
CREATE INDEX IF NOT EXISTS events_lookup ON events(symbol,kind,ts DESC);
CREATE INDEX IF NOT EXISTS events_time ON events(ts DESC);
CREATE TABLE IF NOT EXISTS outcomes(event_id INTEGER REFERENCES events(id) ON DELETE CASCADE,horizon INTEGER,target INTEGER,status TEXT DEFAULT 'pending',price REAL,ret REAL,net REAL,PRIMARY KEY(event_id,horizon));
CREATE INDEX IF NOT EXISTS outcomes_pending ON outcomes(status,target);
CREATE TABLE IF NOT EXISTS paper(id INTEGER PRIMARY KEY,symbol TEXT,kind TEXT,ts INTEGER,target INTEGER,side INTEGER,entry REAL,notional REAL,cost_pct REAL,status TEXT DEFAULT 'open',exit REAL,pnl REAL,UNIQUE(symbol,ts));
CREATE INDEX IF NOT EXISTS paper_status ON paper(status,target);

"""
class DB:
    def __init__(self,path):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.conn() as c:
            c.execute('PRAGMA journal_mode=WAL'); c.executescript(SCHEMA)
    @contextmanager
    def conn(self):
        c=sqlite3.connect(self.path, timeout=10); c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=10000'); c.execute('PRAGMA synchronous=NORMAL')
        try:
            with c: yield c
        finally: c.close()
    def candles(self,rows):
        if rows:
            with self.conn() as c: c.executemany('INSERT OR REPLACE INTO candles VALUES(?,?,?,?,?,?,?,?)',rows)
    def history(self,symbol,limit=320):
        with self.conn() as c:
            return [dict(r) for r in reversed(c.execute('SELECT * FROM candles WHERE symbol=? ORDER BY ts DESC LIMIT ?',(symbol,limit)).fetchall())]
    def last_event(self,symbol,kind):
        with self.conn() as c: return c.execute('SELECT max(ts) FROM events WHERE symbol=? AND kind=?',(symbol,kind)).fetchone()[0]
    def add_events(self,symbol,ts,price,signals,cooldown):
        added=[]
        with self.conn() as c:
            for kind,score,direction,detail in signals:
                last=c.execute('SELECT max(ts) FROM events WHERE symbol=? AND kind=?',(symbol,kind)).fetchone()[0]
                if last is not None and ts-last<cooldown*60: continue
                r=c.execute('INSERT OR IGNORE INTO events(symbol,ts,kind,score,direction,price,detail) VALUES(?,?,?,?,?,?,?)',(symbol,ts,kind,score,direction,price,json.dumps(detail,ensure_ascii=False)))
                if r.rowcount:
                    c.executemany('INSERT INTO outcomes(event_id,horizon,target) VALUES(?,?,?)',[(r.lastrowid,h,ts+h*60) for h in HORIZONS]); added.append((kind,score,direction))
        return added
    def resolve(self,now,cost):
        with self.conn() as c:
            # Candle timestamps represent close boundaries. Match only the exact horizon.
            c.execute("""UPDATE outcomes SET status='ok',
                price=(SELECT k.c FROM events e JOIN candles k ON k.symbol=e.symbol AND k.ts=outcomes.target WHERE e.id=outcomes.event_id),
                ret=(SELECT (k.c/e.price-1)*100 FROM events e JOIN candles k ON k.symbol=e.symbol AND k.ts=outcomes.target WHERE e.id=outcomes.event_id),
                net=(SELECT (k.c/e.price-1)*100*e.direction-? FROM events e JOIN candles k ON k.symbol=e.symbol AND k.ts=outcomes.target WHERE e.id=outcomes.event_id AND e.direction<>0)
                WHERE status='pending' AND target<=? AND EXISTS(SELECT 1 FROM events e JOIN candles k ON k.symbol=e.symbol AND k.ts=outcomes.target WHERE e.id=outcomes.event_id)""",(cost,now))
            # Give recovery/backfill time; never substitute a later price.
            c.execute("UPDATE outcomes SET status='missing' WHERE status='pending' AND target<?",(now-86400,))
    def paper_open(self,symbol,ts,price,signals,cfg):
        if not cfg['paper_enabled']: return
        eligible=[x for x in signals if x[2] and x[1]>=cfg['paper_min_score']]
        if not eligible: return
        kind,score,side=max(eligible,key=lambda x:x[1])
        with self.conn() as c:
            count,reserved=c.execute("SELECT count(*),coalesce(sum(notional),0) FROM paper WHERE status='open'").fetchone()
            pnl=c.execute("SELECT coalesce(sum(pnl),0) FROM paper WHERE status='closed'").fetchone()[0]
            if count>=cfg['paper_max_positions'] or cfg['paper_capital']+pnl-reserved<cfg['paper_notional']: return
            if c.execute("SELECT 1 FROM paper WHERE status='open' AND symbol=?",(symbol,)).fetchone(): return
            c.execute("INSERT OR IGNORE INTO paper(symbol,kind,ts,target,side,entry,notional,cost_pct) VALUES(?,?,?,?,?,?,?,?)",
                      (symbol,kind,ts,ts+60*cfg['paper_horizon'],side,price,cfg['paper_notional'],cfg['roundtrip_cost_pct']))
    def paper_resolve(self,now):
        with self.conn() as c:
            pending=c.execute("SELECT p.id,p.entry,p.side,p.notional,p.cost_pct,k.c FROM paper p JOIN candles k ON k.symbol=p.symbol AND k.ts=p.target WHERE p.status='open' AND p.target<=?",(now,)).fetchall()
            for id,entry,side,notional,cost,exit in pending:
                pnl=notional*((exit/entry-1)*side-cost/100)
                c.execute("UPDATE paper SET status='closed',exit=?,pnl=? WHERE id=?",(exit,pnl,id))
            c.execute("UPDATE paper SET status='missing' WHERE status='open' AND target<?",(now-86400,))
    def paper_summary(self,capital):
        with self.conn() as c:
            pnl,closed,wins=c.execute("SELECT coalesce(sum(pnl),0),count(*),coalesce(sum(pnl>0),0) FROM paper WHERE status='closed'").fetchone()
            reserved,opened=c.execute("SELECT coalesce(sum(notional),0),count(*) FROM paper WHERE status='open'").fetchone()
            trades=[dict(r) for r in c.execute("SELECT * FROM paper ORDER BY ts DESC,id DESC LIMIT 200")]
            equity=[]; balance=capital+pnl
            for r in c.execute("SELECT target,pnl FROM paper WHERE status='closed' ORDER BY target DESC,id DESC LIMIT 500"):
                equity.append({'ts':r['target'],'balance':balance}); balance-=r['pnl']
            equity.reverse()
            return {'capital':capital,'balance':capital+pnl,'realized_pnl':pnl,'reserved':reserved,'available':capital+pnl-reserved,'closed':closed,'wins':wins,'open':opened,'trades':trades,'equity':equity[-500:]}
    def events(self,limit=100,symbol='',kind='',score=0):
        with self.conn() as c:
            rows=[dict(r) for r in c.execute("SELECT * FROM events WHERE (?='' OR symbol=?) AND (?='' OR kind=?) AND score>=? ORDER BY ts DESC,id DESC LIMIT ?",(symbol,symbol,kind,kind,score,limit))]
            for row in rows:
                row['detail']=json.loads(row['detail'])
                row['outcomes']=[dict(x) for x in c.execute('SELECT horizon,status,ret,net FROM outcomes WHERE event_id=? ORDER BY horizon',(row['id'],))]
            return rows
    def research(self):
        with self.conn() as c:
            return [dict(r) for r in c.execute("""SELECT kind,horizon,count(*) n,
            sum(status='ok') completed,sum(status='missing') missing,sum(status='pending') pending,
            avg(ret) avg_return,avg(abs(ret)) avg_move, count(net) directional_n,
            avg(net) avg_net,100.0*avg(CASE WHEN net IS NOT NULL THEN net>0 END) win_pct
            FROM outcomes o JOIN events e ON e.id=o.event_id GROUP BY kind,horizon ORDER BY kind,horizon""")]
    def counts(self):
        with self.conn() as c:
            return dict(c.execute("""SELECT (SELECT count(*) FROM events WHERE ts>?) events24,
            (SELECT count(*) FROM events WHERE ts>? AND score>=85) strong24,
            (SELECT count(*) FROM outcomes WHERE status='ok') completed,
            (SELECT count(*) FROM outcomes WHERE status='pending') pending""",(int(time.time())-86400,)*2).fetchone())
    def cleanup(self,now,days,event_days):
        with self.conn() as c:
            c.execute('DELETE FROM candles WHERE ts<?',(now-days*86400,))
            c.execute('DELETE FROM events WHERE ts<?',(now-event_days*86400,))
            c.execute('PRAGMA incremental_vacuum')
    def size(self):
        return sum(p.stat().st_size for p in (self.path,Path(str(self.path)+'-wal'),Path(str(self.path)+'-shm')) if p.exists())
