import tempfile,unittest,time
from pathlib import Path
from unittest.mock import AsyncMock
from app.db import DB
from app.engine import Engine
from app.config import load_config
from app.intelligence import classify_market,intelligence_for,intelligence_rating,choose_strategies
class IntelligenceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=DB(Path(self.tmp.name)/'db');self.c=load_config();self.e=Engine(self.c,self.db)
        self.ts=int(time.time())//60*60-7200
    async def asyncTearDown(self):self.tmp.cleanup()
    def ctx(self,regime='up',n=100):
        return {'regime':regime,'btc_return':1.,'regime_ts':self.ts,'stats_asof':self.ts,'stats_horizon':15,'intelligence':{'combined':{'n':n,'net':.4,'reverse_net':-.7,'rating':73,'reverse_rating':20,'source':'global'}}}
    async def test_reverse_math_and_future_exclusion(self):
        ts=self.ts;sig=[('impulse',90,1,{})]
        self.db.add_events('X',ts,100,sig,15)
        self.db.candles([('X',ts+900,100,103,99,102,1,100)])
        self.db.resolve(ts+900,.16)
        self.assertEqual(self.db.intel_stats(ts+899,15,30),{})
        r=self.db.intel_stats(ts+900,15,30)[('impulse','all')]
        self.assertAlmostEqual(r['avg_net'],1.84);self.assertAlmostEqual(r['reverse_net'],-2.16)
        self.assertAlmostEqual(r['avg_cost'],.16)
        self.assertEqual(r['n'],1)
        self.assertLess(intelligence_rating(1,2),intelligence_rating(100,2))
        self.assertEqual(intelligence_for('impulse','up',self.db.intel_stats(ts+900,15,30))['source'],'global')
        self.assertEqual(self.db.comparison(ts+900,1,15,'','unknown',0,'symbol')[0]['name'],'X')
    async def test_regime_no_future_or_gap(self):
        ts=self.ts;h=[{'ts':ts-i*60,'c':100+(60-i)*.02} for i in range(60,-1,-1)]
        self.assertEqual(classify_market(h,ts)['regime'],'up')
        self.assertEqual(classify_market(h,ts-60)['regime'],'unknown')
        self.assertEqual(classify_market(h[:30]+h[31:],ts)['regime'],'unknown')
        self.assertEqual(classify_market(h,ts+120)['regime'],'unknown')
    async def test_paper_portfolios_independent_exact_resolution_and_recovery(self):
        ts=self.ts;sig=[('combined',95,1)]
        self.db.add_events('X',ts,100,[('combined',95,1,{})],15)
        self.db.attach_context('X',ts,sig,self.ctx())
        self.db.multi_open('X',ts,100,sig,self.ctx(),self.c)
        self.db.multi_open('X',ts,100,sig,self.ctx(),self.c)
        p={x['strategy']:x for x in self.db.multi_summary()}
        self.assertEqual(len(p),12);self.assertTrue(all(x['open']==1 and x['reserved']==25 for x in p.values() if x['group']=='original'));self.assertTrue(all(x['open']==0 for x in p.values() if x['group']=='experimental'))
        self.assertEqual(p['reverse']['trades'][0]['side'],-1)
        self.assertEqual(self.db.paper_summary(200)['open'],0)
        self.assertEqual(self.db.events()[0]['context']['intel_score'],73)
        self.assertEqual(self.db.recovery_plan(int(time.time()),72*3600)[0]['priority'],1)
        tar=ts+900
        self.e.rest=AsyncMock(return_value={'list':[[str((tar-60)*1000),'100','103','99','102','1','100']]})
        await self.e.recovery_once()
        p={x['strategy']:x for x in self.db.multi_summary()}
        self.assertAlmostEqual(p['baseline']['pnl'],.46)
        self.assertAlmostEqual(p['reverse']['pnl'],-.54)
        self.assertTrue(all(x['open']==0 for x in p.values()))
        self.db.ensure_accounts(500);self.assertEqual(self.db.multi_summary()[0]['capital'],200)
    async def test_selective_rules_and_capacity(self):
        self.assertEqual(set(choose_strategies([('combined',95,1)],self.ctx('range',1),85)),{'baseline','reverse','combined'})
        self.c['paper_max_positions']=1
        self.db.multi_open('X',self.ts,100,[('combined',95,1)],self.ctx(),self.c)
        self.db.multi_open('Y',self.ts,100,[('combined',95,1)],self.ctx(),self.c)
        self.assertTrue(all(x['open']==1 for x in self.db.multi_summary() if x['group']=='original'))
    async def test_old_context_unknown_and_new_context_group(self):
        ts=self.ts
        self.db.add_events('X',ts,100,[('combined',95,1,{})],15)
        self.db.add_events('Y',ts,100,[('combined',95,1,{})],15)
        self.db.attach_context('Y',ts,[('combined',95,1)],self.ctx())
        for symbol in ['X','Y']:self.db.candles([(symbol,ts+900,100,103,99,102,1,100)])
        self.db.resolve(ts+900,.16)
        r=self.db.comparison(ts+900,1,15,'','up',0,'regime')
        self.assertEqual(r[0]['n'],1);self.assertEqual(r[0]['name'],'up')
        self.assertEqual(len(self.db.regime_counts(ts+900,1)),2)
