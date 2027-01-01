import sys,re,pickle,os
sys.path[:0]=['.','C:/Python-Chess2/Ratica_Xadrez/src']
from collections import Counter,defaultdict
src=open('escolhe3.py',encoding='utf8').read(); src=src[:src.index('if __name__')]
exec(src)
EV=set("±∓⩲⩱∞□∆⇆⇄→↑⟳⨀⊙⌓○⯹")|{"+-","-+","+/=","=/+","+/-","-/+"}
def split(c): return Counter({k:v for k,v in c.items() if k in EV}),Counter({k:v for k,v in c.items() if k not in EV})
for cond in("limpa","ruim"):
    T=defaultdict(lambda:[0,0,0]); lost=defaultdict(Counter); ex=defaultdict(Counter)
    for f in sorted(W.glob(f"*_{cond}.pkl")):
        if f.name.startswith("comb"):continue
        cb=pickle.load(open(W/f"comb_{f.name}","rb")); n5=W/f.name.replace(".pkl",".new05"); n5=pickle.load(open(n5,"rb")) if n5.exists() else None
        for j,r in enumerate(pickle.load(open(f,"rb"))):
            ws=r["words"]
            for nome,new in (("hoje",r["new"]),("P2",None if n5 is None else (n5[r["pag"]] if not isinstance(n5,dict) or r["pag"] in n5 else list(n5.values())[j]))):
                if new is None: continue
                tx=[new.get(i,w[1]) for i,w in enumerate(ws)]; us=set();O=[]
                for ln,s in zip(r["lines"],cb[r["pag"]][.5]):
                    k=[i for i,w in enumerate(ws) if i not in us and ln[1]-3<=(w[0][1]+w[0][3])/2<=ln[3]+3 and w[0][0]>=ln[0]-3 and w[0][2]<=ln[2]+3]; us|=set(k)
                    a=" ".join(tx[i] for i in k); O.append(regra(a,s))
                resto=" ".join(t for i,t in enumerate(tx) if i not in us)
                for v,t in ((nome," ".join(tx)),(nome+"+P11"," ".join(O)+" "+resto)):
                    for q,R,X in zip(("aval","marca"),split(sinais(tr(r["ref"]))),split(sinais(tr(t)))):
                        c=(sum(R.values()),sum((R&X).values()),sum((X-R).values())); T[q,v]=[x+y for x,y in zip(T[q,v],c)]
                        lost[v]+=R-X; ex[v]+=X-R
    print(cond)
    for k,v in sorted(T.items()): print(k,v,f"{v[1]/v[0]:.1%}")
    for k in lost: print(k,"perde",dict(lost[k].most_common()),"a mais",dict(ex[k]))
