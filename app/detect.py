from statistics import median
from math import isfinite
TYPES={'volume':'Сплеск обсягу','impulse':'Ціновий імпульс','squeeze':'Стиснення волатильності','oi':'Сплеск OI','imbalance':'Дисбаланс BBO','divergence':'Розбіжність із BTC','volume_div':'Розбіжність ціни й обсягу','spread':'Аномальний спред','funding':'Аномальний funding','combined':'Комбінація'}
def num(d,k):
    try:
        v=float(d.get(k,0)); return v if isfinite(v) else 0
    except (TypeError,ValueError): return 0
def pct(a,b): return (a/b-1)*100 if b>0 else 0
def detect(hist,ticker,old_ticker,btc_ret,c):
    if len(hist)<31 or any(b['ts']-a['ts']!=60 for a,b in zip(hist[-31:],hist[-30:])): return []
    a=hist[-1]; prev=hist[-31:-1]; direction=1 if a['c']>prev[-1]['c'] else -1 if a['c']<prev[-1]['c'] else 0
    r=pct(a['c'],prev[-1]['c']); r5=pct(a['c'],hist[-6]['c']); base=median(x['q'] for x in prev)
    ratio=a['q']/base if base>0 else 0
    signals=[]
    def add(kind,ratio,side,detail):
        score=min(100,round(65+20*(ratio-1)))
        if score>=c['min_score']: signals.append((kind,score,side,detail))
    if ratio>=c['volume_ratio']: add('volume',ratio/c['volume_ratio'],direction,{'volume_ratio':ratio,'return_pct':r})
    if abs(r)>=c['impulse_pct']: add('impulse',abs(r)/c['impulse_pct'],direction,{'return_pct':r})
    ranges=[(x['h']-x['l'])/x['c'] for x in hist[-30:] if x['c']>0]
    if len(ranges)==30:
        b=median(ranges[:25]); recent=median(ranges[-5:])
        if b>0 and recent/b<=c['squeeze_ratio']: add('squeeze',c['squeeze_ratio']/max(recent/b,0.01),0,{'range_ratio':recent/b})
    if btc_ret is not None and abs(r5-btc_ret)>=c['divergence_pct']:
        delta=r5-btc_ret; add('divergence',abs(delta)/c['divergence_pct'],1 if delta>0 else -1,{'return_5m':r5,'btc_5m':btc_ret})
    if abs(r5)>=c['divergence_pct'] and ratio<=0.5 and base>0: add('volume_div',abs(r5)/c['divergence_pct'],0,{'return_5m':r5,'volume_ratio':ratio})
    if ticker:
        oi=num(ticker,'openInterest'); old=num(old_ticker or {},'openInterest'); change=pct(oi,old)
        if oi>0 and old>0 and abs(change)>=c['oi_change_pct']: add('oi',abs(change)/c['oi_change_pct'],0,{'oi_change_pct':change})
        bid,ask=num(ticker,'bid1Price'),num(ticker,'ask1Price'); bs,as_=num(ticker,'bid1Size'),num(ticker,'ask1Size')
        if ask>=bid>0:
            spread=(ask-bid)/((ask+bid)/2)*10000
            if spread>=c['spread_bps']: add('spread',spread/c['spread_bps'],0,{'spread_bps':spread})
        if bs>0 and as_>0:
            im=(bs-as_)/(bs+as_)
            if abs(im)>=c['imbalance_ratio']: add('imbalance',abs(im)/c['imbalance_ratio'],1 if im>0 else -1,{'bbo_imbalance':im})
        funding=num(ticker,'fundingRate')*100
        if abs(funding)>=c['funding_pct']: add('funding',abs(funding)/c['funding_pct'],0,{'funding_pct':funding})
    directional={x[2] for x in signals if x[2]}
    if len(signals)>=2:
        signals.append(('combined',min(100,max(x[1] for x in signals)+8),next(iter(directional)) if len(directional)==1 else 0,{'components':[x[0] for x in signals]}))
    return signals
