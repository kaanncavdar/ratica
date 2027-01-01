"""base05.py COND LIVRO...: grava <livro>_<cond>.new05 — leitura com SURE .5 e a palavra final obrigada a ser lance inteiro."""
import sys,os,pickle
os.environ["RATICA_HOME"]=os.environ.get("RATICA_HOME") or os.path.join(os.environ["LOCALAPPDATA"],"Ratica"); sys.path.insert(0,"C:/Python-Chess2/Ratica_Xadrez/src")
import numpy as np,pymupdf; from ratica import glyph_ocr as G; from placar import W
from escolhe3 import BOM,norm
M=G.load()
def png(p): x=pymupdf.Pixmap(p); return np.frombuffer(x.samples,np.uint8).reshape(x.height,x.stride)[:,:x.width]
def le(ws,g,S):
    G.SURE=S; n=G._figurines_seen(ws,g,M); t,w=G._read_anew(ws,n,g,M); G._put_signs(ws,n,t,w); n.update(G._joined_moves(ws,n,g,M)); return n
for lv in sys.argv[2:]:
    out={}
    for r in pickle.load(open(W/f"{lv}_{sys.argv[1]}.pkl","rb")):
        g=png(r["png"]); ws=[G.Word(*w) for w in r["words"]]; h=r["new"]; b=le(ws,g,.5)
        out[r["pag"]]={k:(b[k] if b[k]==h.get(k) or BOM.match(norm(b[k])) or b[k]=="" else h.get(k,ws[k].text)) for k in b}
    pickle.dump(out,open(W/f"{lv}_{sys.argv[1]}.new05","wb"))
