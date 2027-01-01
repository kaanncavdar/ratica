"""etapa2.py: PP-OCRv6 small nas linhas do Tesseract + classificador de figurina do Ruru. Retomável por livro."""
import sys, pickle, time
from pathlib import Path
import numpy as np, onnxruntime as ort, pymupdf
sys.path.insert(0, "C:/Python-Chess2/AbbyChessCraft")
from abbychess.leitor_de_linha import LeitorDeLinha, pasta_do_modelo
import abbychess.leitor_de_linha as L; L.THREADS = 2
W = Path(__file__).parent; ler = LeitorDeLinha(pasta_do_modelo())
def png(p):
    x = pymupdf.Pixmap(p); return np.frombuffer(x.samples, np.uint8).reshape(x.height, x.stride)[:, :x.width]
for f in [x for x in sorted(W.glob("*_limpa.pkl"))+sorted(W.glob("*_ruim.pkl")) if not x.name.startswith("comb")]:
    o = f.with_suffix(".pp")
    if o.exists(): continue
    saida = []
    for r in pickle.load(open(f, "rb")):
        g = png(r["png"]); t = time.time(); ls = []
        for x0,y0,x1,y1 in r["lines"]:
            if y1-y0 < 8 or x1-x0 < 8: ls.append([]); continue
            m = max(2, (y1-y0)//10)
            a, b = max(0,x0-m), max(0,y0-m)
            ls.append([(c.char, c.confianca, a+c.x) for c in ler.ler(g[b:y1+m, a:x1+m])])
        saida.append((r["pag"], ls, time.time()-t))
    pickle.dump(saida, open(o, "wb")); print(o.name, round(sum(s[2] for s in saida)/len(saida),2), "s/pág", flush=True)
