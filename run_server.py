import logging
import uvicorn
from app.config import load_config
if __name__=='__main__':
    c=load_config()
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    print(f"Ayla Market Radar 1.4 • http://127.0.0.1:{c['port']} • {'DEMO' if c['demo'] else 'PUBLIC / NO TRADING'}")
    uvicorn.run('app.main:app',host=c['host'],port=c['port'],workers=1,access_log=False)
