import json,glob
for cond in ("limpa","ruim"):
    fs=sorted(glob.glob(f"varre_*_{cond}.json")); T={}
    for f in fs:
        for k,v in json.load(open(f)).items(): T[k]=[a+b for a,b in zip(T.get(k,[0,0,0]),v)]
    print(cond,len(fs),"livros")
    for k,(R,H,X) in T.items(): print(f"  {k:18}{H}/{R} {H/max(R,1):.2%} a mais {X}")
