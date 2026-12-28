import os, tempfile, unittest
from fastapi.testclient import TestClient
class APITest(unittest.TestCase):
    def test_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ['AYLA_DB']=tmp+'/api.sqlite'; os.environ['AYLA_NO_SCANNER']='1'
            try:
                from app.main import app,db
                db.add_events('BTCUSDT',60000,100,[('impulse',90,1,{})],15)
                with TestClient(app) as c:
                    for url in ['/', '/static/app.js','/static/style.css','/health','/api/health','/api/overview','/api/events','/api/research','/api/symbols','/api/chart/BTCUSDT','/api/diagnostics','/api/config','/api/paper','/api/heatmap','/api/reverse','/api/coin-ranking','/api/regime','/api/intelligence','/api/strategies']:
                        self.assertEqual(c.get(url).status_code,200,url)
                    self.assertEqual(c.get('/api/events?score=95').json(),[])
                    self.assertEqual(c.get('/api/events?symbol=BTCUSDT').json()[0]['symbol'],'BTCUSDT')
                    self.assertNotIn('telegram_token',c.get('/api/config').json()['config'])
                    self.assertEqual(c.get('/api/events?limit=0').status_code,422)
            finally:
                os.environ.pop('AYLA_DB',None);os.environ.pop('AYLA_NO_SCANNER',None)
if __name__=='__main__':unittest.main()
