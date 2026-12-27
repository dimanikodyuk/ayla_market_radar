import unittest,tempfile,time
from collections import deque
from pathlib import Path
from app.engine import Engine
from app.config import load_config
from app.db import DB
class EngineTest(unittest.IsolatedAsyncioTestCase):
    async def test_confirmed_batch_to_research_and_paper(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=DB(Path(tmp)/'engine.sqlite'); c=load_config(); c['demo']=True
            e=Engine(c,db); ts=int(time.time())//60*60
            e.hist['SOLUSDT']=deque([dict(symbol='SOLUSDT',ts=ts-i*60,o=100,h=101,l=99,c=100,v=10,q=1000) for i in range(31,0,-1)],maxlen=320)
            row=('SOLUSDT',ts,100,106,99,105,100,10000)
            e.queue[('SOLUSDT',ts)]=(row,time.time()-4)
            await e.flush()
            self.assertIn('combined',[r['kind'] for r in db.events()])
            self.assertEqual(db.paper_summary(200)['open'],1)
            e.queue[('SOLUSDT',ts)]=(row,time.time()-4)
            await e.flush()
            self.assertEqual(db.paper_summary(200)['open'],1)
            db.candles([('SOLUSDT',ts+60,105,108,104,107,10,1000)])
            db.resolve(ts+60,.16)
            self.assertGreater(db.counts()['completed'],0)
