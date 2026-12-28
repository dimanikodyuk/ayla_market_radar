import tempfile,unittest,time
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import AsyncMock
from app.db import DB
from app.config import load_config
from app.engine import Engine
class RecoveryHeatmap(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=DB(Path(self.tmp.name)/'db'); self.c=load_config(); self.e=Engine(self.c,self.db)
    async def asyncTearDown(self): self.tmp.cleanup()
    async def test_12h_outage_exact_paper_resolution(self):
        now=int(time.time())//60*60; ts=now-12*3600
        self.db.add_events('X',ts,100,[('impulse',90,1,{})],15)
        self.db.paper_open('X',ts,100,[('impulse',90,1)],self.c)
        target=ts+900
        self.e.rest=AsyncMock(return_value={'list':[[str((target-60)*1000),'100','103','99','102','10','1020']]})
        plan=self.db.recovery_plan(now,72*3600);self.assertEqual(plan[0]['priority'],1);self.assertEqual(plan[0]['first'],target)
        await self.e.recovery_once()
        self.assertEqual(self.e.rest.await_args.kwargs['start'],(target-60)*1000)
        self.assertEqual(self.e.rest.await_args.kwargs['end'],target*1000-1)
        self.assertAlmostEqual(self.db.paper_summary(200)['realized_pnl'],.46)
        self.assertEqual(self.db.events()[0]['outcomes'][2]['status'],'ok')
        self.assertEqual(self.db.events()[0]['outcomes'][0]['status'],'pending')
        self.assertEqual(self.e.recovery_rows,1)
    async def test_older_missing_research_recovered_but_paper_not_reopened(self):
        now=int(time.time())//60*60; ts=now-30*3600
        self.db.add_events('X',ts,100,[('impulse',90,1,{})],15)
        self.db.paper_open('X',ts,100,[('impulse',90,1)],self.c)
        self.db.resolve(now,.16);self.db.paper_resolve(now)
        self.assertEqual(self.db.events()[0]['outcomes'][0]['status'],'missing')
        self.db.candles([('X',ts+60,100,103,99,101,1,100),('X',ts+900,100,103,99,101,1,100)])
        self.db.resolve(now,.16,72*3600);self.db.paper_resolve(now,72*3600)
        self.assertEqual(self.db.events()[0]['outcomes'][0]['status'],'ok')
        self.assertEqual(self.db.paper_summary(200)['trades'][0]['status'],'missing')
    async def test_heatmap_exact_coverage_and_kyiv(self):
        z=ZoneInfo('Europe/Kyiv'); ts=int(datetime(2026,12,28,12,5,tzinfo=z).timestamp())
        self.db.add_events('X',ts,100,[('impulse',90,1,{})],15)
        self.db.add_events('Y',ts,100,[('impulse',90,-1,{})],15)
        self.db.record_scans([('X',ts),('X',ts),('X',ts+60)])
        self.db.candles([('X',ts+900,100,103,99,102,10,1000),('Y',ts+900,100,103,99,102,10,1000)])
        self.db.resolve(ts+900,.16)
        h=self.db.heatmap(ts+3600,7,'impulse','',0,15)
        self.assertEqual(len(h['cells']),168)
        a=h['cells'][12];self.assertEqual(a['events'],2);self.assertEqual(a['scans'],2);self.assertEqual(a['tracked_events'],1)
        self.assertEqual(a['rate'],500);self.assertAlmostEqual(a['avg_net'],-.16);self.assertEqual(a['win_pct'],50)
        b=self.db.heatmap(ts+3600,7,'impulse','X',85,15)['cells'][12]
        self.assertEqual(b['events'],1);self.assertAlmostEqual(b['avg_net'],1.84)
    async def test_recovery_empty_backoff(self):
        ts=int(time.time())//60*60-3600
        self.db.add_events('X',ts,100,[('impulse',90,1,{})],15)
        self.e.rest=AsyncMock(return_value={'list':[]})
        await self.e.recovery_once();self.assertIn('X',self.e.recovery_deferred)
        self.assertFalse(await self.e.recovery_once());self.assertEqual(self.e.rest.await_count,1)
