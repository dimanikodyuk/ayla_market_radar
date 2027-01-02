import json, os
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
def load_config():
    c = json.loads((ROOT/'config.example.json').read_text())
    path = ROOT/'config.json'
    if path.exists():
        c.update(json.loads(path.read_text()))
    c['telegram_token'] = os.getenv('AYLA_TELEGRAM_TOKEN', c['telegram_token'])
    c['telegram_chat_id'] = os.getenv('AYLA_TELEGRAM_CHAT_ID', c['telegram_chat_id'])
    c['demo'] = c['demo'] or os.getenv('AYLA_DEMO')=='1'
    for k,lo,hi in [('symbols_limit',1,300),('history_minutes',60,1000),('ticker_interval_sec',15,600),('retention_days',1,30),('event_retention_days',1,365),('port',1,65535),('cooldown_minutes',1,1440),('min_score',0,100)]:
        if not isinstance(c[k],int) or not lo<=c[k]<=hi: raise ValueError(f'Invalid config: {k}')
    for k in ('volume_ratio','impulse_pct','squeeze_ratio','oi_change_pct','imbalance_ratio','divergence_pct','spread_bps','funding_pct','roundtrip_cost_pct'):
        if not isinstance(c[k],(int,float)) or not 0<c[k]<10000: raise ValueError(f'Invalid config: {k}')
    if not 0<c['squeeze_ratio']<=1 or not 0<c['imbalance_ratio']<1: raise ValueError('Invalid ratios')
    if not isinstance(c['paper_enabled'],bool) or not 0<c['paper_notional']<=c['paper_capital'] or not 1<=c['paper_max_positions']<=100 or c['paper_horizon'] not in (1,5,15,30,60,240) or not 0<=c['paper_min_score']<=100: raise ValueError('Invalid paper settings')
    if not isinstance(c['rest_min_interval_sec'],(float,int)) or not 0.5<=c['rest_min_interval_sec']<=5: raise ValueError('Invalid REST interval')
    if not isinstance(c["recovery_lookback_hours"],int) or not 24<=c["recovery_lookback_hours"]<=168: raise ValueError("Invalid recovery window")
    if not isinstance(c["multi_enabled"],bool) or not isinstance(c["multi_capital"],(int,float)) or not 0<c["multi_capital"]<=1e9: raise ValueError("Invalid multi capital/settings")
    if not 0<c["regime_threshold_pct"]<=10 or not isinstance(c["intelligence_days"],int) or not 1<=c["intelligence_days"]<=90: raise ValueError("Invalid intelligence settings")
    if not isinstance(c["experiments_enabled"],bool) or not isinstance(c["experimental_capital"],(int,float)) or not 0<c["experimental_capital"]<=1e9: raise ValueError("Invalid experimental settings")
    if not isinstance(c["risk_enabled"],bool) or not isinstance(c["paper_reset_enabled"],bool) or not 0<c["risk_capital"]<=1e9 or not 0<c["risk_coin_max_move_pct"]<=100: raise ValueError("Invalid risk settings")
    return c
