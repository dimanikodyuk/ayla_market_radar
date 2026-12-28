"""Research-only intelligence and independent virtual portfolios."""
import math
STRATEGIES={
    'baseline':('Базова','Той самий напрям найсильнішої аномалії'),
    'reverse':('Реверс','Протилежний напрям тієї самої аномалії'),
    'combined':('Комбінована','Лише комбіновані напрямні сигнали, оцінка ≥90'),
    'trend':('За трендом','Напрям сигналу збігається з режимом BTC'),
    'intelligent':('Intelligence','Позитивна історична оцінка, мінімум 60 вимірів')
}
REGIMES={'up':'Зростання','down':'Падіння','range':'Флет','unknown':'Невідомо'}
def classify_market(history,ts,threshold=.75):
    h=[x for x in history if x['ts']<=ts][-61:]
    if len(h)<61 or ts-h[-1]['ts']>60 or any(b['ts']-a['ts']!=60 for a,b in zip(h,h[1:])) or h[0]['c']<=0:
        return {'regime':'unknown','btc_return':None,'regime_ts':None}
    ret=(h[-1]['c']/h[0]['c']-1)*100
    return {'regime':'up' if ret>=threshold else 'down' if ret<=-threshold else 'range','btc_return':ret,'regime_ts':h[-1]['ts']}
def intelligence_rating(n,net):
    if not n or net is None: return None
    # Shrink toward zero to discount tiny samples. Not a calibrated probability.
    return round(50+50*math.tanh((net*n/(n+60))/.5),1)
def intelligence_for(kind,regime,stats):
    if regime!='unknown':
        r=stats.get((kind,regime))
        if r and r['n']>=60: source='regime'
        else: r=stats.get((kind,'all')); source='global'
    else: r=stats.get((kind,'all'));source='global'
    if not r: return {'n':0,'net':None,'reverse_net':None,'rating':None,'reverse_rating':None,'source':'none'}
    return {'n':r['n'],'net':r['avg_net'],'reverse_net':r['reverse_net'],
            'rating':intelligence_rating(r['n'],r['avg_net']),'reverse_rating':intelligence_rating(r['n'],r['reverse_net']),'source':source}
def choose_strategies(signals,context,min_score):
    eligible=sorted([x for x in signals if x[2] and x[1]>=min_score],key=lambda x:-x[1])
    if not eligible:return {}
    top=eligible[0]
    out={'baseline':(top,top[2]),'reverse':(top,-top[2])}
    combined=next((x for x in eligible if x[0]=='combined' and x[1]>=90),None)
    if combined:out['combined']=(combined,combined[2])
    target={'up':1,'down':-1}.get(context['regime'])
    aligned=next((x for x in eligible if x[2]==target),None)
    if aligned:out['trend']=(aligned,aligned[2])
    # Select only positive forward evidence; no dynamic switching of reverse rule.
    rich=[x for x in eligible if (context['intelligence'].get(x[0]) or {}).get('n',0)>=60
          and (context['intelligence'][x[0]].get('rating') or 0)>=53
          and (context['intelligence'][x[0]].get('net') or 0)>0]
    if rich:
        pick=max(rich,key=lambda x:(context['intelligence'][x[0]]['rating'],x[1]));out['intelligent']=(pick,pick[2])
    return out
