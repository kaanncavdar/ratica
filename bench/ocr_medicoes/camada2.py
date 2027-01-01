"""camada2.py livro:lingua:familia ...: lances inteiros bem formados e palavras de prosa, camada contra releitura, 3 páginas sorteadas."""
import sys,os,re,glob,tempfile,random
os.environ["RATICA_HOME"]=os.environ.get("RATICA_HOME") or os.path.join(os.environ["LOCALAPPDATA"],"Ratica")
sys.path.insert(0,"C:/Python-Chess2/Ratica_Xadrez/src")
import pymupdf; from pathlib import Path; from ratica import textocr as T,glyph_ocr as G
from placar import norm
exe=T.find_tesseract();M=G.load()
L=dict(eng="KQRBN",spa="RDTAC",deu="KDTLS",nld="KDTLP",fra="RDTFC",rus="ФЛСК")
def conta(t,lg):
    t=re.sub(r"\s*([-–—−])\s*",r"-",norm(t)); P=f"[{L[lg]}♔♕♖♗♘]" if lg!="rus" else "(?:Кр|[ФЛСК♔♕♖♗♘])"
    F="[a-hасе]" if lg=="rus" else "[a-h]"
    longo=re.findall(rf"(?<!\w){P}?{F}[1-8][-:x]{F}[1-8](?!\w)",t); curto=re.findall(rf"(?<!\w){P}[a-h]?[1-8]?[x:]?{F}[1-8](?![\w]|-{F}[1-8])",t)
    return len(longo)+len(curto),len(re.findall(r"(?<!\w)[^\W\d_]{4,}(?!\w)",t))
for a in sys.argv[1:]:
    alvo,lg,fam=a.split(":"); d=pymupdf.open([x for x in glob.glob("C:/Python-Chess2/ChessVisionOFF_Puro/PDF/*.pdf") if alvo in x][0]); n=d.page_count
    ps=sorted(random.Random(7).sample([i for i in range(n//5,4*n//5) if len(d[i].get_text())>300 and re.search("[a-h][1-8]",d[i].get_text())],3)); S=[[0,0],[0,0]]
    for i in ps:
        with tempfile.TemporaryDirectory() as t:
            T._page_image(d[i],T.board_regions(d[i]),Path(t)/f"p{i}.png"); _,h=T._tesseract_page(exe,t,lg,i); g=T._png_gray(Path(t)/f"p{i}.png").copy()
        ws=G._hocr_words(h); nt={}
        if fam=="fig": nt=G._figurines_seen(ws,g,M); tr,wh=G._read_anew(ws,nt,g,M); G._put_signs(ws,nt,tr,wh); nt.update(G._joined_moves(ws,nt,g,M))
        for s,t in zip(S,(d[i].get_text()," ".join(nt.get(k,w.text) for k,w in enumerate(ws)))):
            c=conta(t,lg); s[0]+=c[0]; s[1]+=c[1]
    print(f"{alvo:18}{lg} {fam} pág {[p+1 for p in ps]} lances camada {S[0][0]} relido {S[1][0]} | palavras 4+ camada {S[0][1]} relido {S[1][1]}",flush=True)
