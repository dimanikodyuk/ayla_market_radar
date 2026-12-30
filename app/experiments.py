"""Prospective paper-only hypotheses; independent of the original five strategies."""
from .intelligence import intelligence_rating

EXPERIMENTS={
    'impulse_reverse_4h':('Impulse Reversal 4H','Price Impulse · реверс · 240 хв'),
    'impulse_reverse_15m':('Impulse Reversal 15M','Price Impulse · реверс · 15 хв'),
    'regime_reverse':('Regime Reversal','Combined · режим BTC up · реверс · 15 хв'),
    'adaptive':('Adaptive Intelligence','Прямий/реверс · 6 горизонтів · мін. N=100')
}
HORIZONS=(1,5,15,30,60,240)
FIXED_HORIZONS={'impulse_reverse_4h':240,'impulse_reverse_15m':15,'regime_reverse':15}
MIN_N=100
MIN_NET=.05
MIN_RATING=53

def evidence(snapshot,kind,regime,horizon,side,cost):
    """Use matching regime when it has enough observations, otherwise global."""
    row=snapshot.get((kind,regime,horizon)) if regime!='unknown' else None
    source='regime'
    if not row or row['n']<MIN_N:
        row=snapshot.get((kind,'all',horizon));source='global'
    if not row or not row['n']:return {'n':0,'net':None,'rating':None,'source':'none'}
    gross=row['avg_gross']*side # side=+1 forward, -1 reverse relative to original signal
    net=gross-cost
    return {'n':row['n'],'net':net,'rating':intelligence_rating(row['n'],net),'source':source}

def choose_experiments(signals,context,cfg):
    eligible=sorted((x for x in signals if x[2] in (-1,1) and x[1]>=cfg['paper_min_score']),
                    key=lambda x:(-x[1],x[0]))
    if not eligible:return {}
    snapshot=context.get('experimental_stats',{})
    regime=context['regime'];cost=cfg['roundtrip_cost_pct']
    result={}
    def record(name,signal,horizon,relative):
        ev=evidence(snapshot,signal[0],regime,horizon,relative,cost)
        result[name]=(signal,signal[2]*relative,horizon,ev)
    # Fixed hypotheses remain eligible even without historical evidence.
    impulse=next((x for x in eligible if x[0]=='impulse'),None)
    if impulse:
        record('impulse_reverse_4h',impulse,240,-1)
        record('impulse_reverse_15m',impulse,15,-1)
    combined=next((x for x in eligible if x[0]=='combined'),None)
    if combined and regime=='up':record('regime_reverse',combined,15,-1)
    candidates=[]
    for sig in eligible:
        for h in HORIZONS:
            for relative in (1,-1):
                ev=evidence(snapshot,sig[0],regime,h,relative,cost)
                if ev['n']>=MIN_N and ev['net']>=MIN_NET and ev['rating']>=MIN_RATING:
                    # Deterministic tie breaks. Optimize shrunk expected net per trade, not per hour.
                    candidates.append((ev['rating'],ev['n'],sig[1],-h,relative,sig[0],sig,h,ev))
    if candidates:
        _,_,_,_,relative,_,sig,h,ev=max(candidates,key=lambda x:x[:6])
        result['adaptive']=(sig,sig[2]*relative,h,ev)
    return result
