"""g3.py: o portão G3 no gabarito de scans. A regra do P12, com as mudanças que o plano pede, fora do aplicativo.

    python g3.py ler LIVRO       (ambiente do Ratica)  a leitura de hoje, palavra a palavra, e o texto que sai em extract
    python g3.py linhas          (ambiente do AbbyChessCraft)  as mesmas linhas pelo PP-OCRv6
    python g3.py placar          (ambiente do Ratica)  a escolha por linha contra o gabarito

Só as páginas abertas são lidas. Grava em bench/out/ocr/g3/, fora do git.
"""
import difflib
import pickle
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pymupdf

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
W = RAIZ / "bench" / "out" / "ocr" / "g3"
sys.path[:0] = [str(RAIZ / "src"), str(RAIZ / "bench")]
LINHA = re.compile(r"class='ocr_(?:line|caption|textfloat|header)'[^>]*?bbox (\d+) (\d+) (\d+) (\d+)")


# ---- leitura de hoje
def ler(nome):
    import json

    import ocr
    from ratica import glyph_ocr as G
    from ratica import textocr
    told = json.loads((ocr.GOLD / f"{nome}.json").read_text(encoding="utf-8"))
    pags = [p for p, t in told["pages"].items() if t and int(p) not in told["sealed"]]
    src = pymupdf.open(next(p for p in ocr.SCANS.glob("*.pdf") if told["pdf"] in p.name))
    doc = pymupdf.open()
    for p in pags:
        old = src[int(p) - 1]
        doc.new_page(width=old.rect.width, height=old.rect.height).insert_image(
            old.rect, pixmap=old.get_pixmap(dpi=ocr.DPI, colorspace=pymupdf.csGRAY))
    W.mkdir(parents=True, exist_ok=True)
    pdf = W / f"{nome}.pdf"
    doc.save(pdf)
    ocr._copies_in(W)
    vistas, corrige = [], G.corrected_words

    def fix(layer, hocr, gray, model, book=G.Print()):
        ws = G._hocr_words(hocr)
        novo = corrige(ws, gray, model, book)
        vistas.append(dict(gray=gray, words=[tuple(w) for w in ws], texto=[novo.get(i, w.text) for i, w in enumerate(ws)],
                           lines=[tuple(map(int, m)) for m in LINHA.findall(hocr)]))
        return G._patched(layer, ws, novo) if novo else (layer, 0)
    G.fix_figurines = fix
    got = ocr.page_texts(textocr.searchable(pdf, told["lang"]))
    assert len(vistas) == len(pags), (len(vistas), pags)
    for n, (p, v) in enumerate(zip(pags, vistas), 1):
        v.update(livro=nome, pag=p, ref=told["pages"][p], lang=told["lang"], extract=got.get(n, ""))
    (W / f"{nome}.pkl").write_bytes(pickle.dumps(vistas))
    print(nome, pags, flush=True)


# ---- PP-OCRv6
def linhas():
    sys.path.insert(0, "C:/Python-Chess2/AbbyChessCraft")
    from abbychess.leitor_de_linha import LeitorDeLinha, pasta_do_modelo
    leitor = LeitorDeLinha(pasta_do_modelo())
    for f in sorted(W.glob("*.pkl")):
        saida, t = [], time.time()
        for r in pickle.loads(f.read_bytes()):
            g, ls = r["gray"], []
            for x0, y0, x1, y1 in r["lines"]:
                if y1 - y0 < 8 or x1 - x0 < 8:
                    ls.append([])
                    continue
                m = max(2, (y1 - y0) // 10)
                a, b = max(0, x0 - m), max(0, y0 - m)
                ls.append([(c.char, c.confianca, a + c.x) for c in leitor.ler(g[b:y1 + m, a:x1 + m])])
            saida.append(ls)
        f.with_suffix(".pp").write_bytes(pickle.dumps(saida))
        print(f.stem, f"{(time.time() - t) / len(saida):.1f} s por página", flush=True)


# ---- figurinas da rede atual na linha do PP-OCRv6 (combina.py)
FIG = "♔♕♖♗♘"
LARGO = str.maketrans({"，": ",", "．": ".", "：": ":", "；": ";", "！": "!", "？": "?", "（": "(", "）": ")", "。": ".",
                       "、": ",", "…": "."})
CASA = re.compile(r"[a-h][1-8lI](?!\d)")


def candidatos(G, g, ln, chars):
    x0, y0, x1, y1 = ln
    m = max(2, (y1 - y0) // 10)
    x0, y0 = max(0, x0 - m), max(0, y0 - m)
    faixa = g[y0:y1 + m, x0:x1 + m]
    ink, h, vaos, out = faixa < G.INK, y1 - y0, None, {}
    for k in CASA.finditer("".join(c[0].translate(LARGO)[:1] for c in chars)):
        xc = chars[k.start()][2] - x0
        vaos = G._glyph_spans(ink) if vaos is None else vaos
        ant = xc - .15 * h
        for a, b in reversed([v for v in vaos if v[1] <= xc + .05 * h and v[0] >= xc - 3.2 * h][-7:]):
            if ant - b > .45 * h:
                break
            ant = a
            rows = np.flatnonzero(ink[:, a:b].any(axis=1))
            if len(rows) >= .35 * h and b - a >= .3 * h:
                out[a, b] = faixa[rows[0]:rows[-1] + 1, a:b]
    return x0, out


def com_figurinas(G, M, g, lines, pp, corte=.5):
    todos, figs, saida = [], defaultdict(list), []
    for j, (ln, ch) in enumerate(zip(lines, pp)):
        if ch:
            x0, o = candidatos(G, g, ln, ch)
            todos += [(j, x0 + a, x0 + b, pic) for (a, b), pic in o.items()]
    if todos:
        for (j, a, b, _), p in zip(todos, M.probabilities([t[3] for t in todos])):
            k = int(p.argmax())
            if M.classes[k] in FIG and p[k] >= corte:
                figs[j].append((a, b, M.classes[k]))
    for j, ch in enumerate(pp):
        fs, s, n = sorted(figs[j]), "", 0
        for c, _, x in ch:
            while n < len(fs) and x >= fs[n][0] - 1:
                s = s.rstrip() + ("" if re.search(r"(\d\.+|[(\[=])$", s.rstrip()) else " ") + fs[n][2]
                n += 1
            if n and x <= fs[n - 1][1] + 1 and c not in " .":
                continue
            if not (c == " " and s and s[-1] in FIG):
                s += c.translate(LARGO)
        saida.append(s + "".join(f[2] for f in fs[n:]))
    return saida


# ---- a regra (escolhe2.py e escolhe3.py, mais as mudanças do plano)
D = str.maketrans({"×": "x", "–": "-", "−": "-", "—": "-", "Δ": "∆", "△": "∆", "ﬁ": "fi", "ﬂ": "fl", "’": "'", "♚": "♔",
                   "♛": "♕", "♜": "♖", "♝": "♗", "♞": "♘"})
TOK = re.compile(r"\S*[a-h][1-8](?!\d)\S*")
BOM = re.compile(r"^[(\[]*(?:\d+\.*)?(?:[KQRBN♔♕♖♗♘][a-h]?[1-8]?[x:]?[a-h][1-8]|(?:[a-h][x:])?[a-h][1-8](?:=?[KQRBN♔♕♖♗♘])?)"
                 r"[+#†‡!?=/\-±∓⩲⩱∞□∆⇆⇄→↑⟳⨀⊙⌓○⯹N.,;:)\]]*$")
SQ = re.compile(r"[a-h][1-8](?!\d)")
CORPO = re.compile(r"^[(\[]*(?:\d+\.+)?")
EVAL = re.compile(r"\+/=|=/\+|\+/-|-/\+|\+-(?![-+])|-\+|[±∓⩲⩱∞□∆⇆⇄→↑⟳⨀⊙⌓○⯹]")
MARK = re.compile(r"(?<=[a-h1-8O0+#])(!!|\?\?|!\?|\?!|!|\?)(?![!?])")


def norm(t):
    return t.translate(D)


def casas(t):
    return tuple(SQ.findall(norm(t)))


def nota(t):
    s = TOK.findall(norm(t))
    b = sum(bool(BOM.match(x)) for x in s)
    return b, len(s) - b


def duvidosa(t):
    return nota(t)[1] > 0 or bool(re.search(r"(?<!\w)[^a-z\s]?[a-h]?x?[a-h][lIS](?![a-z])", t))


def peca(t):
    c = CORPO.sub("", norm(t))
    m = SQ.search(c)
    return bool(m and re.match(r"[^a-h.…(\[]", c[:m.start()]))


def sinais(t):
    t = norm(t)
    return Counter(m.group() for m in EVAL.finditer(t)) + Counter(m.group(1) for m in MARK.finditer(t))


def perde(a, s):
    """s tem casa sem peça onde a tem algo no lugar dela."""
    antes = defaultdict(list)
    for t in a.split():
        if casas(t):
            antes[casas(t)[-1]].append(peca(t))
    return any(casas(t) and not peca(t) and antes[casas(t)[-1]] and all(antes[casas(t)[-1]]) for t in s.split())


def novas(a, s):
    return any(casas(t) and not peca(t) and casas(t)[-1] not in casas(a) for t in s.split())


def capturas(t):
    return Counter(re.findall(r":([a-h][1-8])", norm(t)))


def sem_sinal_novo(a, s):
    """O PP-OCRv6 não traz sinal de avaliação: sai de s o que a não tem."""
    resto = Counter(EVAL.findall(norm(a)))

    def troca(m):
        resto[m.group()] -= 1
        return m.group() if resto[m.group()] >= 0 else ""
    return EVAL.sub(troca, norm(s))


def funde(a, s):
    x, y = a.split(), s.split()
    out = list(x)
    for tag, i, j, k, l in difflib.SequenceMatcher(None, [casas(t) or t for t in x], [casas(t) or t for t in y],
                                                   False).get_opcodes():
        if tag == "equal":
            for u, v in zip(range(i, j), range(k, l)):
                if (casas(x[u]) and not BOM.match(norm(x[u])) and BOM.match(norm(y[v]))
                        and not (peca(x[u]) and not any(c in FIG for c in y[v]))):
                    out[u] = y[v]
        elif tag == "replace" and j - i == 1:
            c = [t for t in y[k:l] if casas(t)]
            if (len(c) == 1 and any(f in c[0] for f in FIG) and re.search(r"[a-h1-8]", x[i])
                    and not BOM.match(norm(x[i]))):
                out[i] = c[0]
    return " ".join(out)


def regra(a, s, plano=True):
    """A linha escolhida. ``plano``: com as mudanças da seção P12; sem, a regra como foi medida em 31/12/2026."""
    if not duvidosa(a):
        return a
    if plano:
        s = sem_sinal_novo(a, s)

    def serve(t):
        return not sinais(a) - sinais(t) and not (plano and capturas(a) - capturas(t))
    (ba, ma), (bb, mb) = nota(a), nota(s)
    if (mb < ma and bb >= ba or bb > ba and mb <= ma) and not perde(a, s) and not novas(a, s) and serve(s):
        return s
    junto = funde(a, s)
    return junto if serve(junto) else a


def placar():
    import ocr
    from ratica import glyph_ocr as G
    M = G.load()
    conta = defaultdict(lambda: defaultdict(lambda: np.zeros(3, int)))
    trocas, n_linhas, n_duv = [], 0, 0
    for f in sorted(W.glob("*.pkl")):
        for r, pp in zip(pickle.loads(f.read_bytes()), pickle.loads(f.with_suffix(".pp").read_bytes())):
            ws, tx, usadas, saem = r["words"], r["texto"], set(), defaultdict(list)
            ref = ocr.items(r["ref"], r["lang"])["move"]
            for ln, s in zip(r["lines"], com_figurinas(G, M, r["gray"], r["lines"], pp)):
                k = [i for i, w in enumerate(ws) if i not in usadas and ln[1] - 3 <= (w[0][1] + w[0][3]) / 2 <= ln[3] + 3
                     and w[0][0] >= ln[0] - 3 and w[0][2] <= ln[2] + 3]
                usadas |= set(k)
                a = " ".join(tx[i] for i in k if tx[i])
                n_linhas, n_duv = n_linhas + 1, n_duv + duvidosa(a)
                b = regra(a, s)
                if b != a:
                    trocas.append((r["livro"], r["pag"], a, b))
                for nome, t in (("hoje", a), ("P12", b), ("P12 de 31/12", regra(a, s, False)), ("só PP-OCRv6", s)):
                    saem[nome].append(t)
            resto = " ".join(t for i, t in enumerate(tx) if i not in usadas)
            textos = {n: "\n".join(t + [resto]) for n, t in saem.items()} | {"extract": r["extract"]}
            for nome, t in textos.items():
                for tipo, c in ocr.compare(r["ref"], t, r["lang"]).items():
                    conta[nome, tipo][r["livro"]] += c
            lido = [ocr.items(textos[n], r["lang"])["move"] for n in ("hoje", "só PP-OCRv6")]
            conta["teto", "move"][r["livro"]] += [ref.total(), (ref & (lido[0] | lido[1])).total(), 0]
    print(f"{n_linhas} linhas, {n_duv} duvidosas, {len(trocas)} trocadas\n")
    for tipo in ("move", "numbered", "colon", "sign", "mark"):
        for nome in ("extract", "hoje", "P12", "P12 de 31/12", "só PP-OCRv6", "teto"):
            if (nome, tipo) in conta:
                t, h, x = sum(conta[nome, tipo].values())
                print(f"{tipo:9}{nome:14}{h:5}/{t:<5}{h / t:7.1%}  a mais {x}")
    print("\nlances por livro: certos/total (a mais)")
    for livro in conta["hoje", "move"]:
        print(f"{livro:16}", *(f"{n} {v[1]}/{v[0]} ({v[2]})  " for n in ("extract", "hoje", "P12", "teto")
                              for v in [conta[n, "move"][livro]]))
    print()
    for t in trocas:
        print(t[0], t[1], "\n   a:", t[2], "\n   b:", t[3])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    {"ler": ler, "linhas": linhas, "placar": placar}[sys.argv[1]](*sys.argv[2:])
