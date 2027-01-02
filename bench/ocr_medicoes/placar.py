"""Placar por página inteira: lances, casas, palavras de prosa e sinais (multiconjuntos), por leitor."""
import sys, re, pickle
from collections import Counter
from pathlib import Path
W = Path(__file__).parent
FIG="♔♕♖♗♘"
D = str.maketrans({"×":"x","–":"-","−":"-","—":"-","Δ":"∆","ﬁ":"fi","ﬂ":"fl","’":"'","♚":"♔","♛":"♕","♜":"♖","♝":"♗","♞":"♘"})
LANCE = re.compile(r"(?:[%sKQRBN][a-h]?[1-8]?x?[a-h][1-8]|(?<![A-Za-z0-9%s])(?:[a-h]x)?[a-h][1-8](?:=?[%sQRBN])?(?![0-9a-z])|[0O]-[0O](?:-[0O])?)" % (FIG,FIG,FIG))
EVAL = re.compile(r"\+/=|=/\+|\+/-|-/\+|\+-(?![-+])|-\+|[±∓⩲⩱∞□∆⇆⇄→↑⟳⨀⊙⌓○⯹]")
MARK = re.compile(r"(?<=[a-h1-8O0+#])(!!|\?\?|!\?|\?!|!|\?)(?![!?])")
norm = lambda t: t.translate(D)
def lances(t): return Counter(m.group(0).replace("0","O") for m in LANCE.finditer(norm(t)))
def prosa(t): return Counter(w.lower() for w in re.findall(r"[A-Za-zÀ-ÿ]{3,}", norm(t)))
def sinais(t):
    t=norm(t); return Counter(m.group(0) for m in EVAL.finditer(t))+Counter(m.group(1) for m in MARK.finditer(t))
def textos(r, pp=None):
    ws=r["words"]; a={"tess":" ".join(w[1] for w in ws), "ratica":" ".join(r["new"].get(i,w[1]) for i,w in enumerate(ws))}
    if pp is not None: a["ppocr"]=" ".join("".join(c[0] for c in l) for l in pp)
    return a
if __name__=="__main__":
    for cond in ("limpa","ruim"):
        tot={}; n=0
        for f in sorted(W.glob(f"*_{cond}.pkl")):
            p=f.with_suffix(".pp"); pps={x[0]:x[1] for x in pickle.load(open(p,"rb"))} if p.exists() else {}
            for r in pickle.load(open(f,"rb")):
                n+=1
                for k,t in textos(r,pps.get(r["pag"])).items():
                    for nome,fn in (("lance",lances),("prosa",prosa),("sinal",sinais)):
                        R,O=fn(r["ref"]),fn(t); c=tot.setdefault((nome,k),[0,0,0]); c[0]+=sum(R.values()); c[1]+=sum((R&O).values()); c[2]+=sum((O-R).values())
        print(cond,n,"páginas")
        for (nome,k),(R,H,X) in sorted(tot.items()): print(f"  {nome:6}{k:8}{H:6}/{R:<6}{H/max(R,1):7.2%}  a mais {X}")
