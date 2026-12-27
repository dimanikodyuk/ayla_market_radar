import unittest, tempfile, time, os
from pathlib import Path
from app.db import DB,HORIZONS
from app.detect import detect
from app.config import load_config
from app.engine import parse_rest,parse_ws,valid,Engine
class RadarTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=DB(Path(self.tmp.name)/'test.db'); self.c=load_config()
    def tearDown(self): self.tmp.cleanup()
    def test_contract_parsing(self):
        r=parse_rest('BTCUSDT',['60000','10','12','9','11','3','33'])
        self.assertEqual(r,('BTCUSDT',120,10,12,9,11,3,33))
        self.assertEqual(parse_ws('BTCUSDT',{'start':60000,'open':'10','high':'12','low':'9','close':'11','volume':'3','turnover':'33'}),r)
        self.assertTrue(valid(r))
        self.assertFalse(valid(('X',120,0,12,0,11,3,33)))
    def test_spike_and_gap(self):
        h=[dict(ts=i*60,o=100,h=101,l=99,c=100,v=10,q=1000) for i in range(31)]
        h[-1].update(c=102,h=103,q=5000)
        sig=detect(h,{},None,0,self.c)
        self.assertIn('volume',[x[0] for x in sig]); self.assertIn('impulse',[x[0] for x in sig]); self.assertIn('combined',[x[0] for x in sig])
        h[-1]['ts']+=60; self.assertEqual(detect(h,{},None,0,self.c),[])
    def test_outcomes_exact_timestamp_and_cost(self):
        ts=60000; self.db.add_events('BTCUSDT',ts,100,[('impulse',90,1,{})],15)
        self.db.candles([('BTCUSDT',ts+120,100,102,99,101,10,1000)])
        self.db.resolve(ts+120,.16)
        self.assertEqual(self.db.events()[0]['outcomes'][0]['status'],'pending')
        self.db.candles([('BTCUSDT',ts+60,100,103,99,102,10,1000)])
        self.db.resolve(ts+120,.16)
        o=self.db.events()[0]['outcomes'][0]; self.assertEqual(o['status'],'ok'); self.assertAlmostEqual(o['ret'],2); self.assertAlmostEqual(o['net'],1.84)
        self.assertEqual(len(self.db.events()[0]['outcomes']),len(HORIZONS))
    def test_dedup_and_neutral(self):
        sig=[('squeeze',90,0,{})]; ts=60000
        self.assertEqual(len(self.db.add_events('X',ts,10,sig,15)),1)
        self.assertEqual(self.db.add_events('X',ts+60,10,sig,15),[])
        self.db.candles([('X',ts+60,10,11,9,11,1,10)]); self.db.resolve(ts+60,.16)
        self.assertIsNone(self.db.events()[0]['outcomes'][0]['net'])
        self.db.resolve(ts+100000,.16); self.assertEqual(self.db.events()[0]['outcomes'][1]['status'],'missing')
    def test_persistence_wal(self):
        self.db.candles([('X',60,10,11,9,10,1,10)])
        db=DB(self.db.path); self.assertEqual(db.history('X')[0]['c'],10)
        with db.conn() as c:self.assertEqual(c.execute('PRAGMA journal_mode').fetchone()[0],'wal')
    def test_paper(self):
        ts=60000
        self.db.paper_open('X',ts,100,[('impulse',90,1)],self.c)
        self.db.paper_open('X',ts+60,100,[('impulse',90,1)],self.c)
        self.assertEqual(self.db.paper_summary(200)['reserved'],25)
        self.db.candles([('X',ts+900,100,103,99,102,10,1000)])
        self.db.paper_resolve(ts+900)
        self.assertAlmostEqual(self.db.paper_summary(200)['realized_pnl'],.46)
    def test_cleanup(self):
        self.db.add_events('X',60,10,[('impulse',90,1,{})],15)
        self.db.cleanup(1000000,1,1); self.assertEqual(self.db.events(),[])
if __name__=='__main__': unittest.main()
