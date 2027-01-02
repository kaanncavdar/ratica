"""Make ``src/ratica/assets/figurines.otf``: the chess figurines of Noto Sans Symbols 2, set tight.

Noto Sans Symbols 2 (the font MuPDF falls back to for ♘) gives each figurine an advance of a full em, twice a
digit's, with up to a fifth of an em of white on each side: "15.♗xf6" reads "15. ♗ xf6". MuPDF's HTML ignores
negative margins and letter spacing, so the white has to go from the font itself. This keeps only the twelve
figurines (U+2654–U+265F), moves each outline to the left edge and gives it an advance of its own width plus
PAD on each side.

A development tool, run once; Ratica only reads the result. It needs fontTools, which Ratica does not:

    uv run python -c "import pymupdf,sys; open(sys.argv[1],'wb').write(pymupdf.Font('symbol2').buffer)" s2.otf
    python tools/make_figurine_font.py s2.otf

The font is under the SIL Open Font License 1.1, which allows this change; the changed font has its own name,
as the license asks.
"""
import sys
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.transformPen import TransformPen
from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTFont

FIGURINES = range(0x2654, 0x2660)
PAD = 50  # font units (of 1000) of white on each side
NAME = "Ratica Figurines"
OUT = Path(__file__).resolve().parent.parent / "src" / "ratica" / "assets" / "figurines.otf"


def main(source: str) -> None:
    font = TTFont(source)
    options = Options()
    options.name_IDs = ["*"]
    options.notdef_outline = True
    sub = Subsetter(options)
    sub.populate(unicodes=FIGURINES)
    sub.subset(font)

    cmap = font.getBestCmap()
    glyphs = font.getGlyphSet()
    cff = font["CFF "].cff
    top = cff[cff.fontNames[0]]
    strings = top.CharStrings
    for cp in FIGURINES:
        name = cmap[cp]
        bounds = BoundsPen(glyphs)
        glyphs[name].draw(bounds)
        x0, _, x1, _ = bounds.bounds
        width = round(x1 - x0) + 2 * PAD
        pen = T2CharStringPen(width, glyphs)
        glyphs[name].draw(TransformPen(pen, (1, 0, 0, 1, PAD - x0, 0)))
        charstring = pen.getCharString(private=strings[name].private, globalSubrs=strings[name].globalSubrs)
        strings[name] = charstring
        font["hmtx"][name] = (width, PAD)

    family = NAME
    postscript = NAME.replace(" ", "") + "-Regular"
    top.FullName, top.FamilyName = f"{NAME} Regular", NAME
    cff.fontNames[0] = postscript
    names = font["name"]
    for record in list(names.names):
        if record.nameID in (1, 4, 6, 16, 17, 3):
            names.removeNames(nameID=record.nameID)
    names.setName(family, 1, 3, 1, 0x409)
    names.setName("Regular", 2, 3, 1, 0x409)
    names.setName(f"{NAME}: figurines of Noto Sans Symbols 2, set tight", 3, 3, 1, 0x409)
    names.setName(f"{NAME} Regular", 4, 3, 1, 0x409)
    names.setName(postscript, 6, 3, 1, 0x409)
    names.setName("Modified from Noto Sans Symbols 2 (Google): only the chess figurines, without their side "
                  "bearings.", 10, 3, 1, 0x409)
    font["hhea"].advanceWidthMax = max(font["hmtx"][cmap[cp]][0] for cp in FIGURINES)
    font.save(OUT)
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main(sys.argv[1])
