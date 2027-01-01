import sys,glob,os,random
sys.path.insert(0,"C:/Python-Chess2/Ratica_Xadrez/src")
import pymupdf; from ratica import scanned
from collections import Counter
C=Counter(); 
for f in sorted(glob.glob("C:/Python-Chess2/ChessVisionOFF_Puro/PDF/*.pdf")):
    try: d=pymupdf.open(f)
    except Exception as e: continue
    n=d.page_count; ps=sorted({int(n*k/9) for k in range(1,9)}&set(range(n)))
    s=[scanned.is_scanned(d[i]) for i in ps]; t=[scanned.has_text(d[i]) for i in ps]
    k=sum(s)>len(ps)/2; tt=sum(t)>len(ps)/2
    c="scan com camada" if k and tt else "scan sem camada" if k else "digital/outro"; C[c]+=1
    im=d[ps[len(ps)//2]].get_image_info() if k else []
    dpi=round(max((i["width"]/max(1,(i["bbox"][2]-i["bbox"][0])/72) for i in im),default=0))
    fig=sum(ch in "♔♕♖♗♘♚♛♜♝♞" for i in ps for ch in d[i].get_text())
    print(c,n,"p",dpi,"dpi fig",fig,(d.metadata.get("producer") or "")[:28],"|",os.path.basename(f)[:55],flush=True)
print(C)
