"""Local B-Line screenshot benchmark. Python 3.10+, standard library."""
import argparse,base64,hashlib,http.client,json,os,random,statistics,struct,time,math
from pathlib import Path
root=Path(__file__).resolve().parent
tasks=json.loads((root/'tasks.json').read_text())
profiles=json.loads((root/'profiles.json').read_text())
def verify():
    assert len(set(t['sha256'] for t in tasks))==84
    assert len(tasks)==len(set(t['id'] for t in tasks))==192
    for t in tasks:
        b=(root/t['image']).read_bytes()
        assert hashlib.sha256(b).hexdigest()==t['sha256']
        assert struct.unpack('>II',b[16:24])==(t['width'],t['height'])
def score(t,s,a):
    point=t['mode']=='point'
    n=1 if point or t['mode']=='action' else len(a)
    try: v=json.loads(s)
    except ValueError:v=None
    if t['mode']=='action':
        if v==['DONE']:return True,int(a==v),1
        if not (type(v)==list and len(v)==3 and v[0]=='CLICK' and all(type(z)==int and 0<=z<=1000 for z in v[1:])):return False,0,1
        if a==['DONE']:return True,0,1
        v=v[1:];a=a[1:];point=True;n=1
    good=isinstance(v,list) and len(v)==(2 if point else n)
    if point:
        good=good and all(type(x)==int and 0<=x<=1000 for x in v)
        if good:
            x,y=v[0]*t['width']/1000,v[1]*t['height']/1000
            return True,int(a[0]<=x<a[2] and a[1]<=y<a[3]),1
    elif good and all(type(x)==type(y) for x,y in zip(v,a)):
        return True,sum(x==y for x,y in zip(v,a)),n
    return False,0,n
def request(t,opt):
    row=dict(id=t['id'],text='',first_ms=None,answer_ms=None,reasoning='',error=None,model=opt.model)
    data=base64.b64encode((root/t['image']).read_bytes()).decode()
    body=json.dumps(dict(model=opt.model,**profiles[opt.profile],stream=True,**({"max_tokens":opt.limit} if opt.limit else {}),
        messages=[dict(role='user',content=[dict(type='image_url',image_url=dict(url='data:image/png;base64,'+data)),dict(type='text',text=t['prompt'])])])).encode()
    h={'Content-Type':'application/json'}
    if os.getenv('BLINE_API_KEY'):h['Authorization']='Bearer '+os.environ['BLINE_API_KEY']
    c=http.client.HTTPConnection('127.0.0.1',opt.port,timeout=opt.timeout)
    start=time.perf_counter()
    def ms():return round((time.perf_counter()-start)*1000,3)
    try:
        c.request('POST','/v1/chat/completions',body,h)
        r=c.getresponse()
        if r.status!=200:raise ValueError(f'HTTP {r.status}: '+r.read(400).decode(errors='replace'))
        for line in r:
            if ms()>opt.timeout*1000:raise TimeoutError('deadline')
            if not line.startswith(b'data:'):continue
            raw=line[5:].strip()
            if raw==b'[DONE]':break
            event=json.loads(raw)
            if 'error' in event:raise ValueError(str(event['error'])[:400])
            if event.get('usage'):row['usage']=event['usage']
            for choice in event.get('choices',[]):
                if choice.get('finish_reason'):row['finish']=choice['finish_reason']
                d=choice.get('delta',{})
                a=d.get('content') or '';z=d.get('reasoning_content') or d.get('reasoning') or ''
                if (a.strip() or z.strip()) and row['first_ms'] is None:row['first_ms']=ms()
                if a.strip() and row['answer_ms'] is None:row['answer_ms']=ms()
                row['text']+=a;row['reasoning']+=z
        else:raise ValueError('missing SSE DONE')
        if not row['text'].strip():raise ValueError('empty content')
        if row.get('finish') in ('length','content_filter'):raise ValueError(row['finish'])
    except Exception as e:row['error']=str(e)
    finally:row['end_ms']=ms();c.close()
    row['reasoning_chars']=len(row.pop('reasoning'))
    row.update(profile=opt.profile,sampling=profiles[opt.profile],limit=opt.limit)
    return row
def summary(path):
    key=json.loads((root/'key.json').read_text())
    table={t['id']:t for t in tasks}
    groups={}
    for line in Path(path).read_text().splitlines():
        row=json.loads(line)
        if row['round']<1:continue
        t=table[row['id']]
        valid,hits,total=score(t,row['text'] if not row['error'] else '',key[t['id']])
        row.update(valid=valid,correct=hits==total,hits=hits,total=total)
        suite=t['suite']
        cats=['all',suite,suite+'/'+t['mode'],suite+'/'+t['kind'],suite+'/round'+str(row['round'])]
        if suite=='basic':cats+=['basic/'+str(t['width']),t['kind']+'-'+str(t['width'])]
        else:
            cats+=[suite+'/app/'+t['app'],suite+'/'+('first' if row.get('seen')==0 else 'repeat')]
            if t['mode']=='point':
                x,y,u,v=key[t['id']]
                cats+=[suite+'/target_min_px/'+('lt20' if min(u-x,v-y)<20 else 'ge20')]
        if t['mode']=='action':
            cats+=['jp/action/'+key[t['id']][0]]
            if key[t['id']]==['DONE']:
                try:pred=json.loads(row['text'])
                except ValueError:pred=None
                if isinstance(pred,list) and pred[:1]==['CLICK']:row['extra_click']=True
        for group in cats:
            groups.setdefault(group,[]).append(row)
    for group,rows in sorted(groups.items()):
        out=dict(group=group,n=len(rows),errors=sum(bool(r['error']) for r in rows),valid=sum(r['valid'] for r in rows),correct=sum(r['correct'] for r in rows))
        out['extra_clicks']=sum(bool(r.get('extra_click')) for r in rows)
        out['correct_by_1000ms']=sum(r['correct'] and r['end_ms']<=1000 for r in rows)
        out['correct_by_2000ms']=sum(r['correct'] and r['end_ms']<=2000 for r in rows)
        if '-' in group or group.endswith('_read'):out['items']=[sum(r['hits'] for r in rows),sum(r['total'] for r in rows)]
        for m in ['first_ms','answer_ms','end_ms','correct_end_ms']:
            vals=sorted(r[m.replace('correct_','')] for r in rows if not r['error'] and (m!='correct_end_ms' or r['correct']) and r[m.replace('correct_','')] is not None)
            if vals:out[m+'_n_p50_p95']=[len(vals),statistics.median(vals),vals[math.ceil(.95*len(vals))-1]]
        print(json.dumps(out))
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--score');ap.add_argument('--out');ap.add_argument('--model')
    for name,d in [('port',59005),('limit',0),('timeout',600),('rounds',3),('seed',20261226)]:
        ap.add_argument('--'+name,type=int,default=d)
    ap.add_argument('--suite',choices=['all','real','basic','jp'],default='jp')
    ap.add_argument('--profile',choices=sorted(profiles))
    ap.add_argument('--smoke',action='store_true');o=ap.parse_args()
    verify()
    if o.score:return summary(o.score)
    if not o.out:
        key=json.loads((root/'key.json').read_text())
        for t in tasks:
            a=key[t['id']];v=a
            if t['mode']=='point' or a[0]=='CLICK':
                box=a[-4:]
                v=(['CLICK'] if a[0]=='CLICK' else [])+[round(500*(box[i]+box[i+2])/t[d]) for i,d in enumerate(['width','height'])]
                assert not score(t,'[0,0]' if t['mode']=='point' else '["DONE"]',a)[1]
            if a==['DONE']:assert not score(t,'["CLICK",5,5]',a)[1]
            ok,h,n=score(t,json.dumps(v),a);assert ok and h==n
            assert not score(t,'[]',a)[0]
        print('PASS: 84 images, 192 tasks, hashes, dimensions and scoring tests');return
    if not o.model or not o.profile:ap.error('--model and --profile required')
    if o.rounds<1:ap.error('rounds must be positive')
    basic=[t for t in tasks if t['suite']=='basic' and o.suite in ('all','basic')]
    real=[t for t in tasks if t['suite']!='basic' and o.suite in ('all',t['suite'])]
    assert all(t['scene']==real[4*(i//4)]['scene'] for i,t in enumerate(real))
    seen={}
    with open(o.out,'x') as f:
        for j in range(1 if o.smoke else o.rounds+1):
            if o.smoke:
                batch=basic[::4]+[real[base+i] for base in range(0,len(real),72) for i in (0,10,24,38,53,71)]
            elif not j:
                batch=tasks[:2]+tasks[16:17]
            elif not real:
                batch=basic.copy();random.Random(o.seed+j).shuffle(batch)
            else:
                rng=random.Random(o.seed+j)
                base=basic.copy();rng.shuffle(base)
                batch=[]
                for k in range(4):
                    part=base[12*k:12*(k+1)]+[real[4*i+((i+j+k-1)%4)] for i in range(len(real)//4)]
                    rng.shuffle(part)
                    if batch and batch[-1]['sha256']==part[0]['sha256']:part.reverse()
                    batch.extend(part)
            for t in batch:
                row=request(t,o);row['round']=j if not o.smoke else 1
                h=t['sha256']
                row.update(seen=seen.get(h,0),suite=t['suite'],mode=t['mode'],scene=t['scene'],seed=o.seed,smoke=o.smoke)
                seen[h]=row['seen']+1
                row['requested_suite']=o.suite
                print(json.dumps(row,ensure_ascii=False),file=f,flush=True)
                print(j,t['id'],row['end_ms'],row['error'] or 'ok',flush=True)
                if row['error'] and (row['error'].startswith('HTTP') or 'refused' in row['error']):raise SystemExit('Check endpoint and flags')
if __name__=='__main__':main()
