"""combina.py COND LIVRO...: a linha do PP-OCRv6 com as figurinas lidas no lugar delas pela rede do ChessVisionOFF."""
import sys, os, re, pickle, json, time
sys.path.insert(0,"C:/Python-Chess2/Ratica_Xadrez/src"); os.environ["RATICA_HOME"]=os.environ.get("RATICA_HOME") or os.path.join(os.environ["LOCALAPPDATA"],"Ratica")
import numpy as np, pymupdf
from ratica import glyph_ocr as G
from placar import W
FIG="♔♕♖♗♘"; M=G.load(); fi=[M.classes.index(c) for c in FIG]
LARGO=str.maketrans({"，":",","．":".","：":":","；":";","！":"!","？":"?","（":"(","）":")","。":".","、":",","…":"."})
CASA=re.compile(r"[a-h][1-8lI](?!\d)")
def png(p):
    x=pymupdf.Pixmap(p); return np.frombuffer(x.samples,np.uint8).reshape(x.height,x.stride)[:,:x.width]
def candidatos(g,ln,chars):
    x0,y0,x1,y1=ln; m=max(2,(y1-y0)//10); x0=max(0,x0-m); y0=max(0,y0-m); faixa=g[y0:y1+m,x0:x1+m]; ink=faixa<G.INK; h=y1-y0
    s="".join(c[0].translate(LARGO)[:1] for c in chars); vaos=None; out={}
    for k in CASA.finditer(s):
        xc=chars[k.start()][2]-x0
        if vaos is None: vaos=G._glyph_spans(ink)
        esq=[v for v in vaos if v[1]<=xc+.05*h and v[0]>=xc-3.2*h]; ant=xc-.15*h
        for a,b in reversed(esq[-7:]):
            if ant-b>.45*h: break
            ant=a
            rows=np.flatnonzero(ink[:,a:b].any(axis=1))
            if len(rows)<.35*h or b-a<.3*h: continue
            out[(a,b)]=faixa[rows[0]:rows[-1]+1,a:b]
    return x0,out
def ler(g,lines,pp,corte):
    todos=[]; 
    for j,(ln,ch) in enumerate(zip(lines,pp)):
        if not ch: continue
        x0,o=candidatos(g,ln,ch); todos+=[(j,x0+a,x0+b,pic) for (a,b),pic in o.items()]
    figs={}
    if todos:
        P=M.probabilities([t[3] for t in todos])
        for (j,a,b,_),p in zip(todos,P):
            k=int(p.argmax())
            if k in fi and p[k]>=corte: figs.setdefault(j,[]).append((a,b,M.classes[k]))
    linhas=[]
    for j,ch in enumerate(pp):
        fs=sorted(figs.get(j,[])); s=""; n=0
        for c,p,x in ch:
            while n<len(fs) and x>=fs[n][0]-1:
                s=s.rstrip()+("" if re.search(r"(\d\.+|[(\[=])$",s.rstrip()) else " ")+fs[n][2]; n+=1
            if n and x<=fs[n-1][1]+1 and c!=" " and c not in ".": continue
            if c==" " and s[-1:] in FIG and s: continue
            s+=c.translate(LARGO)
        linhas.append(s+"".join(f[2] for f in fs[n:]))
    return linhas
cond=sys.argv[1]
for lv in sys.argv[2:]:
    o=W/f"comb_{lv}_{cond}.pkl"
    if o.exists() or not (W/f"{lv}_{cond}.pp").exists(): continue
    pps={x[0]:x[1] for x in pickle.load(open(W/f"{lv}_{cond}.pp","rb"))}; saida={}
    for r in pickle.load(open(W/f"{lv}_{cond}.pkl","rb")):
        t=time.time(); g=png(r["png"]); saida[r["pag"]]={c:ler(g,r["lines"],pps[r["pag"]],c) for c in (.5,.9)}; saida[r["pag"]]["t"]=(time.time()-t)/2
    pickle.dump(saida,open(o,"wb"))
