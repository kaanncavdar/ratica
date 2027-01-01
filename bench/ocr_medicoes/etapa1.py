"""etapa1.py LIVRO...: por livro grava limpa/ruim em <livro>_<cond>.pkl (retomável)"""
import sys, re, pickle, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pymupdf
from ratica import textocr, glyph_ocr, extract
W = Path(__file__).parent; B = Path("C:/Python-Chess2/Ratica_Xadrez/bench/out/sinais")
exe = textocr.find_tesseract(); model = glyph_ocr.load(); assert model
def tess(png):
    t=time.time(); base = png.with_suffix("")
    textocr._run([exe, png, base, "-l", "eng", "--dpi", 300, "hocr"])
    return base.with_suffix(".hocr").read_text(encoding="utf-8"), time.time()-t
for name in sys.argv[1:]:
    d = next(B/x for x in ("fase41_ajuste","fase41_novos") if (B/x/f"{name}_imagem.pdf").exists())
    ref = {}
    for b in extract.extract(d/f"{name}_digital.pdf").blocks:
        if b.kind not in ("diagram","image","figure"): ref.setdefault(b.page-1, []).append(b.text)
    rng = np.random.default_rng(7)
    for cond in ("limpa","ruim"):
        out = W/cond; out.mkdir(exist_ok=True); pk = W/f"{name}_{cond}.pkl"
        if pk.exists(): continue
        pngs = []
        with pymupdf.open(d/f"{name}_imagem.pdf") as doc:
            for i, page in enumerate(doc):
                png = out/f"{name}_{i}.png"
                if cond == "limpa": textocr._page_image(page, textocr.board_regions(page), png)
                else:
                    g = textocr._png_gray(W/"limpa"/f"{name}_{i}.png"); h, w = g.shape
                    s = glyph_ocr._bilinear(g, int(h*.6), int(w*.6))
                    k = np.pad(s, 1, mode="edge"); s = (k[1:-1,1:-1]*4+k[:-2,1:-1]+k[2:,1:-1]+k[1:-1,:-2]+k[1:-1,2:])/8
                    s = np.clip(s*0.82+30+rng.normal(0, 14, s.shape), 0, 255)
                    a = np.clip(glyph_ocr._bilinear(s, h, w), 0, 255).astype(np.uint8).copy()
                    pymupdf.Pixmap(pymupdf.csGRAY, w, h, a.tobytes(), False).save(png)
                pngs.append(png)
        rows = []
        with ThreadPoolExecutor(2) as pool:
            for i, (png, (hocr, tt)) in enumerate(zip(pngs, pool.map(tess, pngs))):
                t=time.time(); g = textocr._png_gray(png); words = glyph_ocr._hocr_words(hocr)
                new = glyph_ocr._figurines_seen(words, g, model)
                tries, whole = glyph_ocr._read_anew(words, new, g, model)
                glyph_ocr._put_signs(words, new, tries, whole); new.update(glyph_ocr._joined_moves(words, new, g, model))
                lines = [tuple(map(int, m)) for m in re.findall(r"class='ocr_(?:line|caption|textfloat|header)'[^>]*?bbox (\d+) (\d+) (\d+) (\d+)", hocr)]
                rows.append(dict(livro=name, pag=i, cond=cond, png=str(png), ref="\n".join(ref.get(i, [])), words=[(w.box, w.text, w.sure) for w in words], new=new, lines=lines, t_tess=tt, t_glifo=time.time()-t))
        pickle.dump(rows, open(pk, "wb")); print(name, cond, flush=True)
