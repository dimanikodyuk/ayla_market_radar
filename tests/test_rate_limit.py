import unittest,tempfile,time
from pathlib import Path
from unittest.mock import patch,AsyncMock
import httpx
from app.config import load_config
from app.db import DB
from app.engine import Engine,RateLimitExhausted

class RateLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=DB(Path(self.tmp.name)/'test.sqlite')
        self.e=Engine(load_config(),self.db)
    async def asyncTearDown(self):
        if self.e.client: await self.e.client.aclose()
        self.tmp.cleanup()
    async def test_10006_retry_and_shared_pause(self):
        replies=[httpx.Response(200,json={'retCode':10006,'retMsg':'Too many visits'}),httpx.Response(200,json={'retCode':0,'result':{'list':[]}})]
        self.e.client=httpx.AsyncClient(transport=httpx.MockTransport(lambda request: replies.pop(0)))
        with patch('app.engine.asyncio.sleep',new_callable=AsyncMock) as sleep:
            out=await self.e.rest('/v5/market/kline')
            self.assertEqual(out,{'list':[]})
            self.assertGreaterEqual(sleep.await_args.args[0],14)
        self.assertEqual(self.e.requests,2); self.assertEqual(self.e.failures,1)
        self.assertEqual(self.e.rate_limits,1);self.assertEqual(self.e.rest_retries,1)
        self.assertGreater(self.e.rest_interval,1.5)
    async def test_http_429_retry_after(self):
        replies=[httpx.Response(429,headers={'Retry-After':'45'}),httpx.Response(200,json={'retCode':0,'result':{}})]
        self.e.client=httpx.AsyncClient(transport=httpx.MockTransport(lambda request: replies.pop(0)))
        with patch('app.engine.asyncio.sleep',new_callable=AsyncMock) as sleep:
            await self.e.rest('/v5/market/tickers')
            self.assertGreaterEqual(sleep.await_args.args[0],44)
    async def test_ip_rate_limit_403(self):
        replies=[httpx.Response(403,text='Access too frequent'),httpx.Response(200,json={'retCode':0,'result':{}})]
        self.e.client=httpx.AsyncClient(transport=httpx.MockTransport(lambda request: replies.pop(0)))
        with patch('app.engine.asyncio.sleep',new_callable=AsyncMock) as sleep:
            await self.e.rest('/v5/market/tickers')
            self.assertGreaterEqual(sleep.await_args.args[0],599)
    async def test_other_403_not_retried(self):
        self.e.client=httpx.AsyncClient(transport=httpx.MockTransport(lambda request:httpx.Response(403,text='Restricted location')))
        with self.assertRaises(httpx.HTTPStatusError): await self.e.rest('/v5/market/tickers')
        self.assertEqual(self.e.requests,1); self.assertEqual(self.e.rate_limits,0)
    async def test_exhausted_retry_does_not_clear_cooldown(self):
        self.e.client=httpx.AsyncClient(transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'retCode':10006})))
        with patch('app.engine.asyncio.sleep',new_callable=AsyncMock):
            with self.assertRaises(RateLimitExhausted): await self.e.rest('/v5/market/kline')
        self.assertEqual(self.e.requests,4); self.assertGreater(self.e.status()['rest_pause_remaining_sec'],0)
    async def test_cache_reused(self):
        cutoff=int(time.time())//60*60
        n=self.e.c['history_minutes']
        self.db.candles([('BTCUSDT',cutoff-i*60,100,102,99,101,1,100) for i in range(n)])
        await self.e.seed(['BTCUSDT'],cutoff)
        self.assertEqual(self.e.seed_cached,1); self.assertEqual(self.e.requests,0)
        self.assertEqual(len(self.e.hist['BTCUSDT']),n)
    async def test_failed_seed_deferred(self):
        self.e.rest=AsyncMock(side_effect=RateLimitExhausted('limited'))
        await self.e.seed(['ETHUSDT'])
        self.assertIn('ETHUSDT',self.e.gaps)
        self.assertEqual(self.e.seed_done,1)
