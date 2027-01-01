"""escolhe3.py: a regra final do P9, escrita como no plano. Detector com algarismo de verdade, ':' aceito, sinais preservados."""
import re,pickle,random,sys
src=open("escolhe2.py",encoding="utf8").read(); exec(src[:src.index("for cond in")])
TOK=re.compile(r"\S*[a-h][1-8](?!\d)\S*")
BOM=re.compile(BOM.pattern.replace("x?[a-h]","[x:]?[a-h]").replace("[a-h]x)","[a-h][x:])"))
RAROS="⩲⩱⟳⨀⌓⯹△∆□∞±∓"
def duv(t): return any(not BOM.match(x) for x in TOK.findall(norm(t))) or bool(re.search(r"(?<!\w)[^a-z\s]?[a-h]?x?[a-h][lIS](?![a-z])",t))
def sinais_ok(a,s): 
    A,S=sinais(a),sinais(s); return not(A-S)
def regra(a,s):
    if not duv(a): return a
    (ba,ma),(bb,mb)=nota(a),nota(s)
    if (mb<ma and bb>=ba or bb>ba and mb<=ma) and not perde(a,s) and not novas(a,s) and sinais_ok(a,s): return s
    return funde(a,s) if sinais_ok(a,funde(a,s)) else a
import json
def base(f): return pickle.load(open(f,"rb"))
if __name__=="__main__":
  for cond in("ruim",):
    T=defaultdict(lambda:[0,0,0]);D=defaultdict(dict);nd=nt=n=0
    for f in [x for x in sorted(W.glob(f"*_{cond}.pkl")) if not x.name.startswith("comb")]:
        cb=pickle.load(open(W/f"comb_{f.name}","rb")); lv=f.name.split("_")[0]
        for r in base(f):
            ws=r["words"]; h5=pickle.load(open(W/f"{lv}_{cond}.new05","rb"))[r["pag"]]; tx=[h5.get(i,w[1]) for i,w in enumerate(ws)]; us=set(); O=[]
            for ln,s in zip(r["lines"],cb[r["pag"]][.5]):
                k=[i for i,w in enumerate(ws) if i not in us and ln[1]-3<=(w[0][1]+w[0][3])/2<=ln[3]+3 and w[0][0]>=ln[0]-3 and w[0][2]<=ln[2]+3]; us|=set(k)
                a=" ".join(tx[i] for i in k); b=regra(a,s); O.append(b); n+=1; nd+=duv(a); nt+=b!=a
            resto=" ".join(t for i,t in enumerate(tx) if i not in us)
            for nome,t in(("P2"," ".join(tx)),("P9"," ".join(O)+" "+resto)):
                for q,fn in(("lance",lances),("nº",comp),("sinal",sinais)):
                    R,X=fn(tr(r["ref"])),fn(tr(t)); c=(sum(R.values()),sum((R&X).values()),sum((X-R).values())); T[q,nome]=[x+y for x,y in zip(T[q,nome],c)]
                    if q=="lance": D[nome][lv]=[x+y for x,y in zip(D[nome].get(lv,[0]*3),c)]
    print(cond,"linhas",n,"duvidosas",nd,"trocadas",nt); [print("  ",k,v,f"{v[1]/v[0]:.2%}") for k,v in sorted(T.items())]
    d=[(D["P9"][l][1]-D["P2"][l][1],D["P2"][l][0]) for l in D["P9"]]; random.seed(1); b=sorted(sum(x for x,_ in s)/sum(y for _,y in s) for s in([random.choice(d) for _ in d] for _ in range(5000))); print("   por livro",dict(zip(D["P9"],[x for x,_ in d])),f"IC95 {b[125]:+.2%} a {b[4874]:+.2%}")
