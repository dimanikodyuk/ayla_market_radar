import tempfile,time,unittest,sqlite3
from pathlib import Path
from unittest.mock import AsyncMock
from app.config import load_config
from app.db import DB
from app.engine import Engine
from app.experiments import choose_experiments,evidence
class ExperimentsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/'db'; self.db=DB(self.path);self.cfg=load_config();self.cfg["risk_enabled"]=False;self.e=Engine(self.cfg,self.db)
        self.ts=int(time.time())//60*60
        # Simulated account creation before the incoming event.
        with self.db.conn() as c:c.execute('UPDATE strategy_accounts SET created=?',(self.ts-60,))
    async def asyncTearDown(self):self.tmp.cleanup()
    def ctx(self,regime='up',stats=None):
        return {'regime':regime,'btc_return':1.,'regime_ts':self.ts,'stats_asof':self.ts,'stats_horizon':15,'intelligence':{},'experimental_asof':self.ts,'experimental_stats':stats or {}}
    async def test_fixed_profiles_reverse_direction_and_horizon(self):
        signal=[('impulse',90,1),('combined',88,-1)]
        self.db.multi_open('X',self.ts,100,signal,self.ctx(),self.cfg)
        x={r['strategy']:r for r in self.db.multi_summary()}
        for k,h,side in [('impulse_reverse_4h',240,-1),('impulse_reverse_15m',15,-1),('regime_reverse',15,1)]:
            t=x[k]['trades'][0];self.assertEqual(t['side'],side);self.assertEqual(t['target'],self.ts+h*60)
        self.assertEqual(x['adaptive']['open'],0)
        self.db.candles([('X',self.ts+900,100,103,95,98,1,100)])
        self.db.multi_resolve(self.ts+900,259200)
        y={r['strategy']:r for r in self.db.multi_summary()}
        self.assertEqual(y['impulse_reverse_4h']['open'],1)
        self.assertAlmostEqual(y['impulse_reverse_15m']['pnl'],.46)
        self.db.candles([('X',self.ts+14400,100,103,95,96,1,100)])
        self.db.multi_resolve(self.ts+14400,259200)
        y={r['strategy']:r for r in self.db.multi_summary()}
        self.assertAlmostEqual(y['impulse_reverse_4h']['pnl'],.96)
    async def test_adaptive_requires_sample_and_net_selects_best_horizon(self):
        snap={('impulse','all',240):{'n':150,'avg_gross':-.6},('impulse','up',240):{'n':20,'avg_gross':1.5},('impulse','all',15):{'n':200,'avg_gross':.18},('combined','all',60):{'n':99,'avg_gross':3}}
        out=choose_experiments([('impulse',90,1),('combined',95,-1)],self.ctx(stats=snap),self.cfg)
        sig,side,h,ev=out['adaptive'];self.assertEqual((sig[0],side,h),('impulse',-1,240));self.assertEqual(ev['source'],'global')
        self.db.multi_open('X',self.ts,100,[('impulse',90,1),('combined',95,-1)],self.ctx(stats=snap),self.cfg)
        p=next(x for x in self.db.multi_summary() if x['strategy']=='adaptive');t=p['trades'][0]
        self.assertAlmostEqual(t['expected_net'],.44);self.assertEqual(t['evidence_asof'],self.ts);self.assertEqual(t['relative_side'],-1)
        self.assertEqual(t['target'],self.ts+14400)
    async def test_only_known_past_and_score_filtered(self):
        ts=self.ts-3600
        self.db.add_events('A',ts,100,[('impulse',90,1,{})],15)
        self.db.add_events('B',ts,100,[('impulse',70,1,{})],15)
        for sym in ('A','B'):self.db.candles([(sym,ts+900,100,105,90,98,1,100)])
        self.db.resolve(ts+900,.16)
        self.assertEqual(self.db.experimental_stats(ts+899,30,85),{})
        x=self.db.experimental_stats(ts+900,30,85)[('impulse','all',15)]
        self.assertEqual(x['n'],1);self.assertAlmostEqual(x['avg_gross'],-2)
    async def test_account_migration_idempotent_and_no_retroactive_entries(self):
        # Preserve existing account and trade; repeated initialization does not overwrite.
        self.db.multi_open('X',self.ts-120,100,[('impulse',90,1)],self.ctx(),self.cfg)
        self.db.ensure_accounts(500,500)
        self.db=DB(self.path);self.db.ensure_accounts(500,500)
        p={x['strategy']:x for x in self.db.multi_summary()}
        self.assertEqual(len(p),12);self.assertEqual(p['baseline']['open'],1)
        self.assertTrue(all(x['capital']==200 for x in p.values()))
        self.assertTrue(all(x['open']==0 for x in p.values() if x['group']=='experimental'))
    async def test_recovery_four_hour_target_after_outage(self):
        ts=self.ts-12*3600
        with self.db.conn() as c:c.execute('UPDATE strategy_accounts SET created=?',(ts-60,))
        self.db.multi_open('X',ts,100,[('impulse',90,1)],self.ctx(),self.cfg)
        t=ts+14400
        # The recovery plan must include the missing long horizon after short targets close.
        self.db.candles([('X',ts+900,100,103,95,98,1,100)])
        self.db.multi_resolve(self.ts,259200)
        plan=self.db.recovery_plan(self.ts,259200)
        self.assertEqual(plan[0]['first'],t)
        self.e.rest=AsyncMock(return_value={'list':[[str((t-60)*1000),'100','103','95','96','1','100']]})
        await self.e.recovery_once()
        p=next(x for x in self.db.multi_summary() if x['strategy']=='impulse_reverse_4h')
        self.assertEqual(p['open'],0);self.assertAlmostEqual(p['pnl'],.96)
    async def test_disable_experiments_without_disabling_original(self):
        self.cfg['experiments_enabled']=False
        self.db.multi_open('X',self.ts,100,[('impulse',90,1)],self.ctx(),self.cfg)
        p={x['strategy']:x for x in self.db.multi_summary()}
        self.assertEqual(p['baseline']['open'],1)
        self.assertTrue(all(x['open']==0 for x in p.values() if x['group']=='experimental'))
