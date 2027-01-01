"""escolhe.py: por linha, a leitura do Ratica ou a da linha+glifo, escolhida sem a referência (só pela forma dos lances)."""
import pickle,re,random
from collections import defaultdict
from placar import W,lances,sinais,norm
LET=str.maketrans("♔♕♖♗♘","KQRBN"); tr=lambda t:t.translate(LET)
TOK=re.compile(r"\S*[a-h][1-8lI]\S*")
BOM=re.compile(r"^[(\[]*(?:\d+\.*)?(?:[KQRBN♔♕♖♗♘][a-h]?[1-8]?x?[a-h][1-8]|(?:[a-h]x)?[a-h][1-8](?:=?[KQRBN♔♕♖♗♘])?)[+#†‡!?=/\-±∓⩲⩱∞□∆⇆⇄→↑⟳⨀⊙⌓○⯹N.,;:)\]]*$")
def nota(t): s=TOK.findall(norm(t)); b=sum(bool(BOM.match(x)) for x in s); return b,len(s)-b
for cond in ("limpa","ruim"):
    T=defaultdict(lambda:[0,0,0]); troca=n=0; porl=defaultdict(lambda:defaultdict(lambda:[0,0,0]))
    for f in [x for x in sorted(W.glob(f"*_{cond}.pkl")) if not x.name.startswith("comb")]:
        cb=pickle.load(open(W/f"comb_{f.name}","rb"))
        for r in pickle.load(open(f,"rb")):
            ws=r["words"]; tx=[r["new"].get(i,w[1]) for i,w in enumerate(ws)]; L=cb[r["pag"]][.5]; usado=set(); A=[];B=[];C=[]
            for ln,s in zip(r["lines"],L):
                k=[i for i,w in enumerate(ws) if i not in usado and ln[1]-3<=(w[0][1]+w[0][3])/2<=ln[3]+3 and w[0][0]>=ln[0]-3 and w[0][2]<=ln[2]+3]; usado|=set(k)
                a=" ".join(tx[i] for i in k); (ba,ma),(bb,mb)=nota(a),nota(s); n+=1
                usa=mb<ma and bb>=ba or bb>ba and mb<=ma; troca+=usa
                A.append(a); B.append(s if usa else a)
                R=lances(tr(r["ref"]))
            resto=" ".join(t for i,t in enumerate(tx) if i not in usado)
            for nome,o in (("ratica"," ".join(tx)),("escolha"," ".join(B)+" "+resto),("linha+glifo"," ".join(L))):
                for q,fn in (("lance",lances),("sinal",sinais)):
                    R=fn(tr(r["ref"]));O=fn(tr(o)); v=(sum(R.values()),sum((R&O).values()),sum((O-R).values())); T[q,nome]=[a+b for a,b in zip(T[q,nome],v)]
                    if q=="lance": porl[f.name.split("_")[0]][nome]=[a+b for a,b in zip(porl[f.name.split("_")[0]][nome],v)]
            R=lances(tr(r["ref"])); O=lances(tr(" ".join(tx)))|lances(tr(" ".join(L))); T["lance","uniao(teto)"]=[a+b for a,b in zip(T["lance","uniao(teto)"],(sum(R.values()),sum((R&O).values()),0))]
    print(cond,f"{troca}/{n} linhas trocadas"); [print("  ",k,v,f"{v[1]/v[0]:.2%}") for k,v in sorted(T.items())]
    d=[(v["escolha"][1]-v["ratica"][1],v["ratica"][0]) for v in porl.values()]; b=sorted(sum(x for x,_ in s)/sum(y for _,y in s) for s in ([random.choice(d) for _ in d] for _ in range(5000)))
    print("   ganho escolha-ratica por livro",[x for x,_ in d],f"IC95 por livro {b[125]:+.2%} a {b[4874]:+.2%}")
