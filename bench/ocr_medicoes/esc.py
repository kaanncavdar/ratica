import sys,re,pickle; sys.stdout.reconfigure(encoding="utf-8")
from collections import defaultdict,Counter
from placar import W,lances,sinais,norm
src=open(W/'escolhe.py',encoding='utf-8').read(); exec("\n".join(l for l in src.splitlines() if l.startswith(("LET","TOK","BOM","def nota"))))
def prosa(t): return Counter(w.lower() for w in re.findall(r"(?<![\w♔♕♖♗♘])[^\W\d_]{3,}(?![\w♔♕♖♗♘])", norm(t)))
NUM=re.compile(r"(?<![\w.])(\d{1,3})\s?(\.\s?\.\s?\.|…|\.)(?!\d)")
num=lambda t:Counter(m.group(1)+("..." if len(m.group(2))>1 or m.group(2)=="…" else ".") for m in NUM.finditer(norm(t)))
COMP=re.compile(r"(?<!\d)(\d{1,3})\s?(\.\s?\.\s?\.|…|\.)\s?((?:[KQRBN][a-h]?[1-8]?x?[a-h][1-8]|(?:[a-h]x)?[a-h][1-8]|O-O(?:-O)?|0-0(?:-0)?))")
comp=lambda t:Counter((m[1],len(m[2])>1 or m[2]=="…",m[3].replace("0","O")) for m in COMP.finditer(norm(t)))
for cond in("limpa","ruim"):
    T=defaultdict(lambda:[0,0,0]); ex=[]
    for f in [x for x in sorted(W.glob(f"*_{cond}.pkl")) if not x.name.startswith("comb")]:
        cb=pickle.load(open(W/f"comb_{f.name}","rb"))
        for r in pickle.load(open(f,"rb")):
            ws=r["words"]; tx=[r["new"].get(i,w[1]) for i,w in enumerate(ws)]; usado=set();A=[];B=[]
            ref=lances(tr(r["ref"]))
            for ln,s in zip(r["lines"],cb[r["pag"]][.5]):
                k=[i for i,w in enumerate(ws) if i not in usado and ln[1]-3<=(w[0][1]+w[0][3])/2<=ln[3]+3 and w[0][0]>=ln[0]-3 and w[0][2]<=ln[2]+3]; usado|=set(k)
                a=" ".join(tx[i] for i in k); (ba,ma),(bb,mb)=nota(a),nota(s)
                usa=mb<ma and bb>=ba or bb>ba and mb<=ma
                if usa:
                    novos=lances(tr(s))-lances(tr(a))-ref
                    if novos: ex.append((f.name[:9],dict(novos),a[:90],s[:90]))
                A.append(a);B.append(s if usa else a)
            resto=" ".join(t for i,t in enumerate(tx) if i not in usado)
            for nome,o in (("ratica"," ".join(tx)),("escolha"," ".join(B)+" "+resto)):
                for q,fn in (("lance",lances),("prosa",prosa),("numero",num),("num+lance",comp)):
                    R=fn(tr(r["ref"]) if q!="prosa" else r["ref"]);O=fn(tr(o) if q!="prosa" else o)
                    T[q,nome]=[a+b for a,b in zip(T[q,nome],(sum(R.values()),sum((R&O).values()),sum((O-R).values())))]
    print(cond); [print("  ",k,v,f"{v[1]/v[0]:.2%}") for k,v in sorted(T.items())]; print("  linhas trocadas com lance fora da pagina:",len(ex)); [print("    ",x) for x in ex[::max(1,len(ex)//12)]]
print("---- ruim: lances a mais por tipo")
PE=re.compile(r"^[KQRBN]"); cont=Counter(); num_ref=Counter()
for f in [x for x in sorted(W.glob("*_ruim.pkl")) if not x.name.startswith("comb")]:
    cb=pickle.load(open(W/f"comb_{f.name}","rb"))
    for r in pickle.load(open(f,"rb")):
        ws=r["words"]; tx=[r["new"].get(i,w[1]) for i,w in enumerate(ws)]; ref=comp(tr(r["ref"])); usado=set()
        num_ref["figurina"]+=len(re.findall("[♔♕♖♗♘][a-h1-8x]",norm(r["ref"]))); num_ref["letra"]+=len(re.findall(r"\b[KQRBN][a-h]?x?[a-h][1-8]",r["ref"])); num_ref["roque"]+=len(re.findall(r"[0O]-[0O]",norm(r["ref"]))); num_ref["longa"]+=len(re.findall(r"[a-h][1-8][-x:][a-h][1-8]",norm(r["ref"]))); num_ref["promo"]+=len(re.findall(r"[a-h][18]=?[♔♕♖♗♘QRBN]",norm(r["ref"])))
        for ln,s in zip(r["lines"],cb[r["pag"]][.5]):
            k=[i for i,w in enumerate(ws) if i not in usado and ln[1]-3<=(w[0][1]+w[0][3])/2<=ln[3]+3 and w[0][0]>=ln[0]-3 and w[0][2]<=ln[2]+3]; usado|=set(k)
            a=" ".join(tx[i] for i in k); (ba,ma),(bb,mb)=nota(a),nota(s)
            if not(mb<ma and bb>=ba or bb>ba and mb<=ma): continue
            cont["linhas trocadas"]+=1
            for (n,b,m) in comp(tr(s))-comp(tr(a))-ref:
                piece=[x for x in ref if x[0]==n and x[1]==b and x[2].endswith(m[-2:]) and PE.match(x[2]) and not PE.match(m)]
                cont["numerado errado novo"]+=1; cont["  destes, a peça sumiu e virou lance de peao"]+=bool(piece)
print(cont,"referencia:",num_ref)
