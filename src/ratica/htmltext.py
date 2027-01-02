"""The HTML of a block's text, as the rewritten page, the reflowed PDF and the EPUB write it: escaped, with
its opening label in the label's own style ("<b>Resposta:</b> Trocar…"), its figurines in their font and each
move kept on one line."""
import html
from dataclasses import replace

from . import figurines, notation
from .docmodel import LABEL

# A move never breaks across lines ("c7-" / "c5", "3." / "h7"); a line of moves still breaks between them.
CSS = ".mv { white-space: nowrap; }"
_UNBROKEN = {"move", "descriptive", "result", "placement", "broken"}


# The style of a phrase inside a text set in another (``styles.Run``). A class outweighs a rule for ``*``, for the
# element and all those inside it.
STYLE_CSS = (".sb, .sb * { font-weight: bold; } .sn, .sn * { font-weight: normal; } "
             ".si, .si * { font-style: italic; } .sr, .sr * { font-style: normal; }")


def color_css(runs) -> str:
    """The rules of the colours of ``runs``."""
    colors = sorted({r.color for r in runs if r.color is not None})
    return " ".join(f".c{c:06x}, .c{c:06x} * {{ color: #{c:06x}; }}" for c in colors)


def in_page_style(body: str, run) -> str:
    """``body`` as the page sets it: whatever ``run`` says, bold in a plain text or plain in a bold one."""
    names = [{True: "sb", False: "sn"}.get(run.bold), {True: "si", False: "sr"}.get(run.italic),
             None if run.color is None else f"c{run.color:06x}"]
    names = " ".join(n for n in names if n)
    return f'<span class="{names}">{body}</span>' if names else body


def in_book_style(body: str, run) -> str:
    """``body`` as the EPUB and the reflowed PDF set it: bold and italic, in the text's own colour, as all of
    theirs (a reader's dark page would hide a dark blue)."""
    body = f"<i>{body}</i>" if run.italic else body
    return f"<b>{body}</b>" if run.bold else body


def _html(text: str, runs=(), style=in_page_style) -> str:
    out, last = [], 0
    for kind, start, end in notation.tokens(text):
        if kind not in _UNBROKEN:
            continue
        out.append(_marked(text, last, start, runs, style))
        out.append(f'<span class="mv">{_marked(text, start, end, runs, style)}</span>')
        last = end
    out.append(_marked(text, last, len(text), runs, style))
    return "".join(out)


def _marked(text: str, start: int, end: int, runs, style) -> str:
    """``text[start:end]`` escaped, its figurines in their font and the pieces of ``runs`` in it in their style."""
    out = []
    for r in runs:
        a, b = max(r.start, start), min(r.end, end)
        if a < b:
            out += [_plain(text[start:a]), style(_plain(text[a:b]), r)]
            start = b
    return "".join([*out, _plain(text[start:end])])


def _plain(text: str) -> str:
    return figurines.mark(html.escape(text))


def text_html(text: str, lead: str = "", runs=(), style=in_page_style) -> str:
    """``lead`` is the style of the source's opening label (``Part.lead``): "b", "i" or "bi". ``runs`` are the
    phrases of ``text`` set in another style (``styles``), in order, each written with ``style``."""
    label = LABEL.match(text) if lead else None
    if not label:
        return _html(text, runs, style)
    cut = len(label.group().rstrip())
    after = [replace(r, start=max(r.start - cut, 0), end=r.end - cut) for r in runs if r.end > cut]
    opening = "".join(f"<{t}>" for t in lead)
    closing = "".join(f"</{t}>" for t in reversed(lead))
    return f"{opening}{_html(text[:cut])}{closing}{_html(text[cut:], after, style)}"
