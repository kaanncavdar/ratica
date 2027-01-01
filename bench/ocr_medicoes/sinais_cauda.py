import sys,re,pickle,os,time
sys.path[:0]=['.','C:/Python-Chess2/Ratica_Xadrez/src']
from collections import Counter,defaultdict
from placar import W,norm,sinais,lances
import numpy as np,pymupdf
from ratica import glyph_ocr as G
M=G.load()
def png(p): x=pymupdf.Pixmap(p); return np.frombuffer(x.samples,np.uint8).reshape(x.height,x.stride)[:,:x.width]
RS=set("±∓⩲⩱∞□△→↑⇄⯹"); EV=set("±∓⩲⩱∞□∆⇆⇄→↑⟳⨀⊙⌓○⯹")|{"+-","-+","+/=","=/+","+/-","-/+"}
TAIL=re.compile(r"^([!?]*)([^!?\])\.,;:]{1,3})([\])\.,;:]*)$")
def cand(t):
    m=list(G.MOVE_END.finditer(t))
    if not m: return None
    e=m[-1].end(); q=TAIL.match(t[e:])
    return (e,q) if q and not (set(q[2])&RS) and q[2] not in("#","+-","-+","—+","+—","–+","+–") else None
def pega(rd,S):
    k=len(rd)-1
    while k>=0 and (rd[k][0] in G.CLOSING or rd[k][1]<.5) : k-=1
    if k>0 and rd[k][0] in RS and rd[k][1]>=S: return rd[k][0]
for cond in ("limpa","ruim"):
    T={}; per=defaultdict(lambda:[0,0]); err=[]
    for f in sorted(W.glob(f"*_{cond}.pkl")):
        if f.name.startswith("comb"):continue
        for r in pickle.load(open(f,"rb")):
            ws=[G.Word(*w) for w in r["words"]]; tx=[r["new"].get(i,w.text) for i,w in enumerate(ws)]; g=png(r["png"])
            C={i:c for i,t in enumerate(tx) if (c:=cand(t))}
            R={i:[] for i in C}
            for d in G.CUTS:
                gl={i:x for i in C if (x:=G._word_glyphs(g,ws[i].box,d))}
                for i,rd in zip(gl,G._read_words(M,list(gl.values()))): R[i].append(rd)
            for S in (None,.9,.8,.7,.6,.5):
                t2=list(tx)
                if S:
                    for i,(e,q) in C.items():
                        s=next(filter(None,(pega(rd,S) for rd in R[i])),None)
                        if s: t2[i]=tx[i][:e]+q[1]+s.replace("△","∆")+q[3]
                a=sinais(r["ref"]);b=sinais(" ".join(t2).replace("△","∆")); A=Counter({k:v for k,v in a.items() if k in EV});B=Counter({k:v for k,v in b.items() if k in EV})
                la,lb=lances(r["ref"]),lances(" ".join(t2))
                c=(sum(A.values()),sum((A&B).values()),sum((B-A).values()),sum((la&lb).values()),sum((lb-la).values()))
                T[S]=[x+y for x,y in zip(T.get(S,[0]*5),c)]
                if S==.7: err+= [(r["livro"],r["pag"],dict(B-A),[t2[i]+"<-"+tx[i] for i in C if t2[i]!=tx[i] and set(t2[i])&set(B-A)])] if B-A else []; per[r["livro"]][0]+=sum(((A&B)).values());per[r["livro"]][1]+=sum(A.values())
    print(cond,"corte: [ref aval, certos, a mais, lances certos, lances a mais]")
    for k,v in T.items(): print(k,v,f"{v[1]/v[0]:.1%}")
    print(dict(per)); print(err)
