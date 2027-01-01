"""varre.py COND LIVRO...: refaz a etapa de glifos do Ratica com outros limiares, na página inteira."""
import sys, os, pickle, json
from collections import Counter
sys.path.insert(0,"C:/Python-Chess2/Ratica_Xadrez/src"); os.environ["RATICA_HOME"]=os.environ.get("RATICA_HOME") or os.path.join(os.environ["LOCALAPPDATA"],"Ratica")
import numpy as np, pymupdf
from ratica import glyph_ocr as G
from placar import W, lances, prosa, sinais, norm
M=G.load(); cache={}; orig=M.probabilities
def probs(gl):
    ks=[(g.shape,g.tobytes()) for g in gl]; falta=[i for i,k in enumerate(ks) if k not in cache]
    if falta:
        for i,p in zip(falta,orig([gl[i] for i in falta])): cache[ks[i]]=p
    return np.stack([cache[k] for k in ks])
M.probabilities=probs
LET=str.maketrans("♔♕♖♗♘","KQRBN")
def png(p):
    x=pymupdf.Pixmap(p); return np.frombuffer(x.samples,np.uint8).reshape(x.height,x.stride)[:,:x.width]
CFG=[(.98,.9),(.9,.9),(.8,.9),(.7,.9),(.5,.9),(.98,.7),(.7,.7),(.5,.7),(.5,.5)]
cond=sys.argv[1]
for lv in sys.argv[2:]:
    out=W/f"varre_{lv}_{cond}.json"
    if out.exists(): continue
    tot={}
    for r in pickle.load(open(W/f"{lv}_{cond}.pkl","rb")):
        cache.clear(); g=png(r["png"]); ws=[G.Word(*w) for w in r["words"]]; ref=r["ref"].translate(LET)
        for S,WS in CFG:
            G.SURE,G.WORD_SURE=S,WS
            new=G._figurines_seen(ws,g,M); tr,wh=G._read_anew(ws,new,g,M); G._put_signs(ws,new,tr,wh); new.update(G._joined_moves(ws,new,g,M))
            t=" ".join(new.get(i,w.text) for i,w in enumerate(ws)).translate(LET)
            for nome,fn in (("lance",lances),("prosa",prosa),("sinal",sinais)):
                R,O=fn(ref),fn(t); c=tot.setdefault(f"{S}/{WS} {nome}",[0,0,0]); c[0]+=sum(R.values()); c[1]+=sum((R&O).values()); c[2]+=sum((O-R).values())
    json.dump(tot,open(out,"w")); print(lv,cond,flush=True)
