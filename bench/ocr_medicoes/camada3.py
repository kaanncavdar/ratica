"""camada3.py livro:lingua:familia...: camada e releitura, 3 páginas sorteadas (semente 7), critério único; grava reais_<n>.json."""
import sys,json,re,tempfile,random,glob,os
sys.argv,ARG=[sys.argv[0]],sys.argv[1:]
exec(open("camada2.py",encoding="utf8").read())
from pathlib import Path
CASA=re.compile(r"\S*[a-h][1-8](?!\d)\S*")
BOM=re.compile(r"^[(\[]*(?:\d+\.*)?(?:[KQRBN♔♕♖♗♘][a-h]?[1-8]?[x:]?[a-h][1-8]|(?:[a-h][x:])?[a-h][1-8](?:=?[KQRBN♔♕♖♗♘])?)\W*N?\W*$")
for a in ARG:
    alvo,lg,fam=a.split(":"); o=Path("reais")/(re.sub(r"\W","_",alvo)+".json"); o.parent.mkdir(exist_ok=True)
    if o.exists(): continue
    d=pymupdf.open([x for x in glob.glob("C:/Python-Chess2/ChessVisionOFF_Puro/PDF/*.pdf") if alvo in x][0]); n=d.page_count; R=random.Random(7)
    tem=sum(bool(d[i].get_text().strip()) for i in range(n//5,4*n//5,max(1,n//20)))>5
    pool=[i for i in range(n//5,4*n//5) if not tem or len(d[i].get_text())>300 and re.search("[a-h][1-8]",d[i].get_text())]; R.shuffle(pool); S=[0]*4; mal=tot=0; ps=[]
    for i in pool[:9]:
        with tempfile.TemporaryDirectory() as t:
            T._page_image(d[i],T.board_regions(d[i]),Path(t)/f"p{i}.png"); _,h=T._tesseract_page(exe,t,lg,i); g=T._png_gray(Path(t)/f"p{i}.png").copy()
        ws=G._hocr_words(h)
        if len(CASA.findall(" ".join(w.text for w in ws)))<8 and not tem: continue
        nt={}
        if fam=="fig": nt=G._figurines_seen(ws,g,M); tr,wh=G._read_anew(ws,nt,g,M); G._put_signs(ws,nt,tr,wh); nt.update(G._joined_moves(ws,nt,g,M))
        txt=" ".join(nt.get(k,w.text) for k,w in enumerate(ws)); a1,b1=conta(d[i].get_text(),lg); a2,b2=conta(txt,lg); S=[x+y for x,y in zip(S,(a1,a2,b1,b2))]
        c=CASA.findall(norm(txt)); tot+=len(c); mal+=sum(not BOM.match(x) for x in c); ps.append(i+1)
        if len(ps)==3: break
    json.dump(dict(livro=alvo,lg=lg,fam=fam,pags=sorted(ps),camada=S[0],relido=S[1],pc=S[2],pr=S[3],casas=tot,mal=mal),open(o,"w",encoding="utf8"),ensure_ascii=False); print(alvo,flush=True)
