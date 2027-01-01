"""escolhe2.py: a escolha por linha com veto de peça sumida, e a troca só do lance malformado."""
import re,pickle,random,difflib,sys
from collections import defaultdict,Counter
from placar import W,lances,sinais,norm
src=open("escolhe.py",encoding="utf8").read(); exec("\n".join(l for l in src.splitlines() if l.startswith(("LET","TOK","BOM","def nota"))))
s2=open("esc.py",encoding="utf8").read(); exec("\n".join(l for l in s2.splitlines() if l.startswith(("COMP","comp"))))
SQ=re.compile(r"[a-h][1-8](?!\d)"); CORPO=re.compile(r"^[(\[]*(?:\d+\.+)?")
def casas(t): return tuple(SQ.findall(norm(t)))
def peca(t):  # há algo no lugar da peça, antes da casa?
    c=CORPO.sub("",norm(t)); m=SQ.search(c); return bool(m and re.match(r"[^a-h.…(\[]",c[:m.start()]))
fig=lambda t:any(c in "♔♕♖♗♘" for c in t)
def perde(a,s):
    A=defaultdict(list); 
    for t in a.split():
        if casas(t): A[casas(t)[-1]].append(peca(t))
    for t in s.split():
        q=casas(t)
        if q and not peca(t):
            v=A.get(q[-1])
            if v and all(v): return True
    # casa que só a outra leitura tem, sem peça: não se sabe se é peão
    return False
def novas(a,s): return any(casas(t) and not peca(t) and casas(t)[-1] not in casas(a) for t in s.split())
def funde(a,s):
    x,y=a.split(),s.split(); kx=[casas(t) or t for t in x]; ky=[casas(t) or t for t in y]; out=list(x)
    for tag,i,j,k,l in difflib.SequenceMatcher(None,kx,ky,False).get_opcodes():
        if tag=="equal":
            for u,v in zip(range(i,j),range(k,l)):
                if casas(x[u]) and not BOM.match(norm(x[u])) and BOM.match(norm(y[v])) and not(peca(x[u]) and not fig(y[v])): out[u]=y[v]
        elif tag=="replace" and j-i==1:
            c=[t for t in y[k:l] if casas(t)]
            if len(c)==1 and fig(c[0]) and re.search(r"[a-h1-8]",x[i]) and not BOM.match(norm(x[i])) : out[i]=c[0]
    return " ".join(out)
for cond in("limpa","ruim"):
    T=defaultdict(lambda:[0,0,0]);D=defaultdict(dict); nn=Counter()
    for f in [x for x in sorted(W.glob(f"*_{cond}.pkl")) if not x.name.startswith("comb")]:
        cb=pickle.load(open(W/f"comb_{f.name}","rb")); lv=f.name.split("_")[0]
        for r in pickle.load(open(f,"rb")):
            ws=r["words"]; tx=[r["new"].get(i,w[1]) for i,w in enumerate(ws)]; us=set(); O=defaultdict(list)
            for ln,s in zip(r["lines"],cb[r["pag"]][.5]):
                k=[i for i,w in enumerate(ws) if i not in us and ln[1]-3<=(w[0][1]+w[0][3])/2<=ln[3]+3 and w[0][0]>=ln[0]-3 and w[0][2]<=ln[2]+3]; us|=set(k)
                a=" ".join(tx[i] for i in k);(ba,ma),(bb,mb)=nota(a),nota(s); q=mb<ma and bb>=ba or bb>ba and mb<=ma; m=funde(a,s) if ma else a
                nn["linhas"]+=1; nn["duvidosas"]+=ma>0; nn["trocadas"]+=m!=a
                for n,v in {"0 hoje":a,"1 linha":s if q else a,"2 linha c/ veto":s if q and not perde(a,s) else a,"3 veto+novas":s if q and not perde(a,s) and not novas(a,s) else a,"4 por lance":m,"5 linha se veto ok, senao lance":s if q and not perde(a,s) and not novas(a,s) else m}.items(): O[n].append(v)
            resto=" ".join(t for i,t in enumerate(tx) if i not in us)
            for n,v in O.items():
                t=tr(" ".join(v)+" "+resto)
                for q,fn in(("lance",lances),("nº+lance",comp),("sinal",sinais)):
                    R,X=fn(tr(r["ref"])),fn(t); c=(sum(R.values()),sum((R&X).values()),sum((X-R).values())); T[q,n]=[x+y for x,y in zip(T[q,n],c)]
                    if q=="lance": D[n][lv]=[x+y for x,y in zip(D[n].get(lv,[0]*3),c)]
    print(cond,dict(nn)); 
    for k,v in sorted(T.items()): print("  ",k[0].ljust(9),k[1].ljust(34),v,f"{v[1]/v[0]:.2%}")
    for n in("4 por lance","5 linha se veto ok, senao lance"):
        d=[(D[n][l][1]-D["0 hoje"][l][1],D[n][l][0]) for l in D[n]]; random.seed(1); b=sorted(sum(x for x,_ in s)/sum(y for _,y in s) for s in([random.choice(d) for _ in d] for _ in range(5000))); print("   ganho",n,[x for x,_ in d],f"IC95 {b[125]:+.2%} a {b[4874]:+.2%}")
