import sys
src=open("sinais_cauda.py",encoding="utf8").read(); exec(src[:src.index("for cond in")])
OUT="../critico5/"
for h in ("Болеславский_rus_60","Estrin_deu_40"):
    g=png(OUT+h+".png"); ws=G._hocr_words(open(f"../critico/{h}.h",encoding="utf8").read())
    n={} ; tr,wh=G._read_anew(ws,n,g,M); G._put_signs(ws,n,tr,wh); n.update(G._joined_moves(ws,n,g,M))
    print(h,len(n),[(ws[k].text,v) for k,v in n.items()])
# sinais (0,8) + P2 + P11
e3=open('escolhe3.py',encoding='utf8').read(); ns={}
exec(e3[:e3.index('if __name__')],globals())
T=defaultdict(lambda:[0]*3)
for f in sorted(W.glob("*_ruim.pkl")):
    if f.name.startswith("comb"):continue
    cb=pickle.load(open(W/f"comb_{f.name}","rb")); n5=pickle.load(open(W/f.name.replace(".pkl",".new05"),"rb"))
    for r in pickle.load(open(f,"rb")):
        ws=[G.Word(*w) for w in r["words"]]; new=n5[r["pag"]]; tx=[new.get(i,w.text) for i,w in enumerate(ws)]; g=png(r["png"])
        C={i:c for i,t in enumerate(tx) if (c:=cand(t))}; R={i:[] for i in C}
        for d in G.CUTS:
            gl={i:x for i in C if (x:=G._word_glyphs(g,ws[i].box,d))}
            for i,rd in zip(gl,G._read_words(M,list(gl.values()))): R[i].append(rd)
        t2=list(tx)
        for i,(e,q) in C.items():
            s=next(filter(None,(pega(rd,.8) for rd in R[i])),None)
            if s: t2[i]=tx[i][:e]+q[1]+s+q[3]
        for nome,tt in (("P2",tx),("P2+sinais",t2)):
            us=set();O=[]
            for ln,s in zip(r["lines"],cb[r["pag"]][.5]):
                k=[i for i,w in enumerate(ws) if i not in us and ln[1]-3<=(w.box[1]+w.box[3])/2<=ln[3]+3 and w.box[0]>=ln[0]-3 and w.box[2]<=ln[2]+3]; us|=set(k); O.append(regra(" ".join(tt[i] for i in k),s))
            resto=" ".join(t for i,t in enumerate(tt) if i not in us)
            for n2,t in ((nome," ".join(tt)),(nome+"+P11"," ".join(O)+" "+resto)):
                for q,fn in (("lance",lances),("sinal",sinais)):
                    a,b=fn(r["ref"]),fn(t)
                    if q=="sinal":
                        A,B=[Counter({k:v for k,v in x.items() if k in EV}) for x in (a,b)]; c=(sum(A.values()),sum((A&B).values()),sum((B-A).values())); T["aval",n2]=[x+y for x,y in zip(T["aval",n2],c)]
                    c=(sum(a.values()),sum((a&b).values()),sum((b-a).values())); T[q,n2]=[x+y for x,y in zip(T[q,n2],c)]
for k,v in sorted(T.items()): print(k,v,f"{v[1]/v[0]:.1%}")
