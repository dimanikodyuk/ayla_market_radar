import tempfile,time,unittest
from pathlib import Path
from app.db import DB
from app.config import load_config
from app.risk import risk_choices

class RiskTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=DB(Path(self.tmp.name)/'db');self.c=load_config()
        self.ts=int(time.time())//60*60-3600
        self.db.ensure_accounts(200,200);self.db.ensure_risk_accounts(200)
        with self.db.conn() as c:c.execute('UPDATE strategy_accounts SET created=?',(self.ts-60,))
        self.ctx={'regime':'range','intelligence':{},'risk_coin_move':3,'risk_asof':self.ts}
    def tearDown(self):self.tmp.cleanup()
    def open(self):
        self.db.multi_open('X',self.ts,100,[('impulse',90,1)],self.ctx,self.c)
    def candle(self,minute,close,high=None,low=None):
        self.db.candles([('X',self.ts+minute*60,100,high or max(100,close),low or min(100,close),close,1,100)])
    def portfolios(self):
        return {x['strategy']:x for x in self.db.multi_summary()}
    def test_exit_and_control_gap_and_restart(self):
        self.open();self.candle(2,97)
        self.db.risk_resolve(self.ts+120,259200)
        self.assertEqual(self.portfolios()['impulse_30_exit']['open'],1)
        self.assertEqual(self.db.recovery_plan(self.ts+240,259200)[0]['first'],self.ts+60)
        self.candle(1,100.5,101,99)
        self.db=DB(self.db.path);self.db.risk_resolve(self.ts+120,259200)
        p=self.portfolios();t=p['impulse_30_exit']['trades'][0]
        self.assertEqual(t['reason'],'tp');self.assertEqual(t['exit_ts'],self.ts+120)
        self.assertAlmostEqual(t['pnl'],.71);self.assertAlmostEqual(t['mfe'],3);self.assertAlmostEqual(t['mae'],1)
        self.assertEqual(p['impulse_30_control']['open'],1)
        for m in range(3,31):self.candle(m,99)
        self.db.multi_resolve(self.ts+1800,259200);self.db.risk_resolve(self.ts+1800,259200)
        p=self.portfolios();self.assertEqual(p['impulse_30_control']['closed'],1)
        self.assertAlmostEqual(p['impulse_30_control']['pnl'],.21)
        report=self.db.risk_report(self.ts+1800,7,.08)
        r=next(r for r in report['leaderboard'] if r['strategy']=='impulse_30_exit')
        self.assertEqual(r['path_n'],1);self.assertEqual(r['exit_tp'],1);self.assertAlmostEqual(r['fee_net'],.73)
    def test_stop_is_candle_close_not_threshold(self):
        self.open();self.candle(1,101.5,103,97)
        self.db.risk_resolve(self.ts+60,259200)
        t=self.portfolios()['impulse_30_exit']['trades'][0]
        self.assertEqual(t['reason'],'sl');self.assertAlmostEqual(t['exit'],101.5);self.assertAlmostEqual(t['pnl'],-.415)
    def test_missing_not_zero(self):
        self.open();self.candle(30,97)
        self.db.risk_resolve(self.ts+1800+259201,259200)
        t=self.portfolios()['impulse_30_exit']['trades'][0];self.assertEqual(t['status'],'missing');self.assertIsNone(t['mfe'])
    def test_adaptive_stability_and_volatility(self):
        self.ctx['risk_stats']={('impulse','range',30):dict(train_n=100,valid_n=100,train_gross=-1.,valid_gross=-.8,sd=.4),
                                ('impulse','range',60):dict(train_n=100,valid_n=100,train_gross=-5.,valid_gross=.1,sd=.1)}
        x=risk_choices([('impulse',90,1)],self.ctx,self.c)
        self.assertEqual(x['adaptive_v2'][1:3],(-1,30))
        self.open();t=self.portfolios()['adaptive_v2']['trades'][0]
        self.assertEqual(t['valid_n'],100);self.assertAlmostEqual(t['valid_net'],.64)
        self.ctx['risk_coin_move']=9
        self.assertNotIn('adaptive_v2',risk_choices([('impulse',90,1)],self.ctx,self.c))
    def test_snapshot_no_future_and_split(self):
        # 3 events in separate chronological parts + future label excluded.
        base=self.ts-6000
        for sym,ts in [('A',base),('B',base+4200),('C',self.ts-60)]:
            self.db.add_events(sym,ts,100,[('impulse',90,1,{})],1)
            self.db.candles([(sym,ts+300,100,100,98,98,1,100)])
        self.db.resolve(self.ts+300,.16)
        s=self.db.risk_snapshot(self.ts,7,85)[('impulse','all',5)]
        self.assertEqual((s['train_n'],s['valid_n']),(1,1));self.assertAlmostEqual(s['train_gross'],-2)
    def test_reset_scope_and_research(self):
        self.open();self.db.add_events('X',self.ts,100,[('impulse',90,1,{})],1)
        self.db.paper_open('X',self.ts,100,[('impulse',90,1)],self.c)
        self.db.reset_paper('impulse_30_exit',self.ts+60)
        p=self.portfolios()
        self.assertEqual(p['impulse_30_exit']['open'],0);self.assertEqual(p['baseline']['open'],1)
        self.open();self.assertEqual(self.portfolios()['impulse_30_exit']['open'],0)
        self.db.reset_paper('all',self.ts+60)
        self.assertTrue(all(x['balance']==200 and x['open']==0 for x in self.portfolios().values()))
        self.assertEqual(self.db.paper_summary(200)['open'],0);self.assertEqual(len(self.db.events()),1)
        self.open();self.db.paper_open('X',self.ts,100,[('impulse',90,1)],self.c)
        self.assertTrue(all(x['open']==0 for x in self.portfolios().values()))
        self.assertEqual(self.db.paper_summary(200)['open'],0)
        with self.db.conn() as c:self.assertEqual(c.execute('SELECT count(*) FROM risk_paths').fetchone()[0],0)
    def test_old_trade_paths(self):
        self.db.paper_open('X',self.ts,100,[('impulse',90,1)],self.c)
        for m in range(1,16):self.candle(m,101,102,98)
        self.db.paper_resolve(self.ts+900);self.db.collect_paths(self.ts+900)
        r=self.db.risk_report(self.ts+900,7,.16)['leaderboard'][0]
        self.assertEqual(r['path_n'],1);self.assertAlmostEqual(r['avg_mfe'],2);self.assertAlmostEqual(r['avg_mae'],2)
