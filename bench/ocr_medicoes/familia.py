# (a) regra dos sinais em paginas reais; (b) taxa de figurina em livros de letras x figurina
import sys,re,pickle,glob
sys.argv=[sys.argv[0]]
src=open("sinais_cauda.py",encoding="utf8").read(); exec(src[:src.index("for cond in")])
from pathlib import Path
from ratica import textocr as T
OUT=Path("../critico5"); QUAD=re.compile(r"[a-h][1-8](?!\d)")
def sinal(nome,ws,tx,g):
    C={i:c for i,t in enumerate(tx) if (c:=cand(t))}; R={i:[] for i in C}
    for d in G.CUTS:
        gl={i:x for i in C if (x:=G._word_glyphs(g,ws[i].box,d))}
        for i,rd in zip(gl,G._read_words(M,list(gl.values()))): R[i].append(rd)
    n=0
    for i,(e,q) in C.items():
        s=next(filter(None,(pega(rd,.8) for rd in R[i])),None)
        if s:
            print("   ",nome,tx[i],"->",tx[i][:e]+q[1]+s+q[3]); x0,y0,x1,y1=ws[i].box; a=g[max(0,y0-8):y1+8,max(0,x0-8):x1+8].copy(); pymupdf.Pixmap(pymupdf.csGRAY,a.shape[1],a.shape[0],a.tobytes(),False).save(OUT/f"r_{nome}_{i}.png"); n+=1
    print(nome,"candidatos",len(C),"trocas",n)
for f in sorted(glob.glob("../critico3/real_*.pkl")):
    for r in pickle.load(open(f,"rb")):
        g=png("../critico3/"+r["png"]); ws=[G.Word(*w) for w in r["words"]]; sinal(r["livro"]+str(r["pag"]),ws,[r["new"].get(i,w.text) for i,w in enumerate(ws)],g)
        n=G._figurines_seen(ws,g,M); print("  FAMILIA",r["livro"],"figurinas",len(n),"palavras com casa",sum(bool(QUAD.search(w.text)) for w in ws),flush=True)
for a,h in (("Brinckmann","Brinckmann_deu_60"),("Kemeri","Kemeri_deu_60"),("Estrin","Estrin_deu_40"),("Болеслав","Болеславский_rus_60")):
    d=pymupdf.open([x for x in glob.glob("C:/Python-Chess2/ChessVisionOFF_Puro/PDF/*.pdf") if a in x][0]); i=int(h.split("_")[-1])
    p=OUT/f"{h}.png"; T._page_image(d[i],T.board_regions(d[i]),p); g=png(str(p)); ws=G._hocr_words(open(f"../critico/{h}.h",encoding="utf8").read())
    mx=max(w.box[2] for w in ws); n=G._figurines_seen(ws,g,M)
    print("  FAMILIA",h,"imagem",g.shape,"max x hocr",mx,"figurinas",len(n),[(ws[k].text,v) for k,v in n.items()][:8],"palavras com casa",sum(bool(QUAD.search(w.text)) for w in ws),flush=True)
    n,t=dict(n),0; tr,wh=G._read_anew(ws,n,g,M); print("     depois de _read_anew, palavras com figurina:",sum(any(c in G.FIGURINES for c in v) for v in n.values()),"mudadas",len(n))
