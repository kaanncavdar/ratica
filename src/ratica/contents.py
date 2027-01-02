"""Tables of contents and indexes: pages made of entries, a title and its page number, one entry a line.

Read as prose, their lines ran together into paragraphs, and the row of dots before a page number went to the
model with the title: it came back shorter or longer, or not at all, and the page numbers no longer stood under
each other. Here each entry is a text of its own, and only its title is translated: the dots (``Leader``) and the
page number stay where the book prints them.
"""
import re
from collections import Counter
from dataclasses import dataclass, field
from statistics import median

# A row of dots up to the page number: five or more, two when set apart (". ."), or ellipses. Three set tight
# are an ellipsis, four one that ends a sentence.
_DOT = "[.·․‧…]"
LEADER = re.compile(rf"(?<!\.)(?:\.\.\.\s+(?=\.{{4}}))?(?!\.\.\.\s+\.{{4}})"
                    rf"(?P<dots>{_DOT}(?:\s{{0,3}}{_DOT}){{4,}}|{_DOT}(?:\s{{1,3}}{_DOT})+|…(?:\s?…)+)")
# What may follow the dots on the line: a page number, or pages ("12", "xiv", "A-3", "7, 9-12", "1 1 9", "26 1").
PAGES = re.compile(r"^\s*(?:[A-Z]-)?(?:\d{1,4}|\d{1,2}(?:\s\d{1,2}){1,2}|[ivxlc]{1,7})(?:\s*[-–,]\s*\d{1,4})*\s*$", re.I)
TITLE = re.compile(r"""^\W*(?:(?:table\ of\ )?contents?(?:\ in\ brief)?|(?:\w+\ )?ind(?:ex|exes|ices)(?:\ of\ .{3,40})?
                       |índice(?:\s.{3,40})?|[íi]ndice(?:\s.{3,40})?|sum[áa]rio|contenidos?|conteúdo|tabla\ de\ contenidos?
                       |inhalt(?:sverzeichnis|sübersicht)?|(?:\w+)?(?:register|verzeichnis)|inhoud(?:sopgave)?
                       |sommaire|table\ des\ matières|sommario|spis\ treści|obsah|içindekiler|cuprins
                       |содержание|оглавление|(?:\w+\ )?указатель(?:\s.{3,40})?)\W*$""", re.I | re.X)
DOT_STEP = 0.2  # font sizes: dots set closer than this are the same one
TALL = 2.0  # font sizes: a line of one size that is taller than this has a font with a wrong height
TITLE_AT = 0.45  # the title stands in this share of the page from its top
LEADER_ROWS = 4  # rows of dots that make a page one of contents, whatever its title
NUMBERED_ROWS = 6  # the page after one of contents goes on with it when it has this many rows with a page number …
NUMBERED_SHARE = 0.35  # … and they are this share of its rows
PROSE_SHARE = 0.2  # rows that start in lower case: the contents of a magazine, with a text under each title
SHORT_TEXT = 5  # rows: as few may be two entries that each take two
_LETTER = re.compile(r"[^\W\d_]")
_JOINERS = re.compile("[\u200b\u2060\ufeff]")  # take no room; Calibre sets one before each page number
_CONTROLS = "".join(map(chr, range(32)))
_NO_LETTER = re.compile("[\x00-\x1f\x7f-\x9f]")
UNREADABLE = 0.3  # a line with this share of characters the PDF gives no letter for cannot be read nor written again
_HYPHEN = re.compile(r"(?<=[^\W\d_])\x02(?=[^\W\d_])")  # InDesign's hyphen, when its font has no name for it
_ENDS_IN_ECO = re.compile(r"\[[A-E]\d\d\]\s*$")  # "Siwiec,A - Krolik,W [B00]"
_NUMBERED_ENTRY = re.compile(r"^(?:\(\d{1,3}\)|\d{1,3}[.):]?\s|[^\W\d_]+\s#?\d{1,3}:)")  # "(3) …", "7) …", "Game #4: …"
_MID_PHRASE = re.compile(r"(?:[,&–-]|\b(?:of|the|and|an?|in|on|to|for|with|by|from|or|de|la|el|los|las|del|y|en|con|por|para"
                         r"|der|die|das|und|von|mit|et|le|les|du|des|il|di|и|в|с|на))\s*$", re.I)
_ENDS_IN_PAGES = re.compile(r"(?:^|[\s.…,])\d{1,4}\s*$")


@dataclass
class Leader:
    """The dots between a title and its page number, in points on the page."""
    x0: float
    x1: float
    pitch: float  # from one dot to the next
    baseline: float
    size: float
    color: int = 0
    serif: bool = False
    dots: list = field(default_factory=list)  # where each dot starts
    char: str = "."
    bold: bool = False


def spans_of(content, dots: bool) -> list[tuple[str, str]]:
    """(font, text) of the page's spans, without its rows of dots unless ``dots``: counted, they outnumber the
    letters of a font that sets little more than the contents, which then passes for one of symbols."""
    return [kept for b in content["blocks"] for line in b.get("lines", []) for kept in _line_spans_of(line, dots)]


def _line_spans_of(line: dict, dots: bool) -> list[tuple[str, str]]:
    """``spans_of`` for one line."""
    text = "".join(s["text"] for s in line["spans"])
    cut = [] if dots else [m.span("dots") for m in LEADER.finditer(text)]
    out, at = [], 0
    for s in line["spans"]:
        kept = "".join(c for i, c in enumerate(s["text"], at) if not any(a <= i < z for a, z in cut))
        at += len(s["text"])
        out.append((s["font"], kept))
    return out


def _line_chars(chars: list, line: dict) -> list:
    """The page's characters that lie on ``line``, left to right."""
    x0, _, x1, _ = line["bbox"]
    bases = {s["origin"][1] for s in line["spans"]}  # not its box: a font may give it the height of five lines
    return sorted((c for c in chars if x0 - 0.5 <= (c[1] + c[2]) / 2 <= x1 + 0.5
                   and any(abs(c[3] - y) < 1 for y in bases)), key=lambda c: c[1])


def trim_tall_lines(content) -> None:
    """Give the lines of the page (in place) the height of their letters, where the font claims several lines'
    worth: the boxes of neighbouring entries lay over each other, and so none of them could be rewritten."""
    for b in content["blocks"]:
        for l in b.get("lines", []):
            _trim_tall_line(l)


def _trim_tall_line(l: dict) -> None:
    """``trim_tall_lines`` for one line."""
    text = "".join(s["text"] for s in l["spans"])
    if len(_NO_LETTER.findall(text)) > UNREADABLE * len(text):
        return  # what is erased with its neighbours could not be put back: they stay as they are
    for s in l["spans"]:
        x0, y0, x1, y1 = s["bbox"]
        if y1 - y0 > TALL * s["size"]:
            base = s["origin"][1]
            s["bbox"] = (x0, max(y0, base - s["size"]), x1, min(y1, base + 0.3 * s["size"]))
    _fit_line_box(l)


def _fit_line_box(l: dict) -> None:
    """The box of ``l`` cut to those of its spans, when it is taller than its letters."""
    if l["spans"] and l["bbox"][3] - l["bbox"][1] > TALL * max(s["size"] for s in l["spans"]):
        l["bbox"] = (l["bbox"][0], min(s["bbox"][1] for s in l["spans"]),
                     l["bbox"][2], max(s["bbox"][3] for s in l["spans"]))


def page_chars(page) -> list:
    """(character, x0, x1, baseline) of everything on the page."""
    return [c for b in page.get_text("rawdict")["blocks"] for l in b.get("lines", []) for s in l["spans"]
            for c in _placed([(c["c"], c["bbox"][0], c["bbox"][2], c["origin"][1]) for c in s["chars"]])]


def _placed(chars: list[tuple]) -> list[tuple]:
    """A font may draw " ." as one letter: the dot is then given no width, at the end of the space it is drawn in."""
    out = []
    for i, (c, x0, x1, y) in enumerate(chars):
        if re.match(_DOT, c) and x1 - x0 < 0.1 and i and chars[i - 1][0].isspace() and abs(chars[i - 1][2] - x0) < 0.1:
            x0, x1 = chars[i - 1][1:3]
        out.append((c, x0, x1, y))
    return out


def drop_tabs(content, chars: list) -> None:
    """Take the tabs before the page numbers out of the page's lines (in place). Some PDFs map them to a control
    character ("Preface\\x08"), which passes for a symbol nothing is known of, and the entry for a formula.
    The blanks that indent an entry go too: how wide they are is only known from its letters."""
    for b in content["blocks"]:
        for l in b.get("lines", []):
            _drop_line_tabs(l, chars)
        if "lines" in b:
            b["lines"] = [l for l in b["lines"] if l["spans"]]


def _drop_line_tabs(l: dict, chars: list) -> None:
    """``drop_tabs`` for one line: its spans left empty go, and its box is that of the spans left."""
    for i, s in enumerate(l["spans"]):
        _drop_span_tabs(s, not any(p["text"].strip() for p in l["spans"][:i]), chars)
    l["spans"] = [s for s in l["spans"] if s["text"]]
    if l["spans"]:
        l["bbox"] = (min(s["bbox"][0] for s in l["spans"]), l["bbox"][1],
                     max(s["bbox"][2] for s in l["spans"]), l["bbox"][3])


def _drop_span_tabs(s: dict, first: bool, chars: list) -> None:
    """The tabs taken out of the span ``s``, and its indent when it is the ``first`` of its line with text; its box
    then reaches from its first letter to its last."""
    text = _HYPHEN.sub("-", s["text"])
    kept = text.strip(_CONTROLS)
    if first:
        kept = kept.lstrip()
    if kept != text:
        _, y0, _, y1 = s["bbox"]
        ink = _span_ink(chars, s)
        if ink:
            s["bbox"] = (min(c[1] for c in ink), y0, max(c[2] for c in ink), y1)
    s["text"] = kept


def _span_ink(chars: list, s: dict) -> list:
    """The characters of ``chars`` printed in the span ``s``, blanks and control characters left out."""
    x0, _, x1, _ = s["bbox"]
    return [c for c in chars if c[0] not in _CONTROLS and not c[0].isspace()
            and x0 - 0.5 <= (c[1] + c[2]) / 2 <= x1 + 0.5 and abs(c[3] - s["origin"][1]) < 1]


def split_leaders(lines: list[dict], chars) -> None:
    """Take the rows of dots out of ``lines`` (in place). The text before a row of dots gets it as the "leader" of
    its last span, the page number after it becomes a span of its own. ``chars()`` gives the page's characters,
    asked for only when there is something to split."""
    found = []
    for line in lines:
        split = _split_leader(line, chars)
        if split:
            found.append(split)
    for leader, before, line in found:
        _give_leader(lines, line, before, leader)


def _split_leader(line: dict, chars) -> tuple | None:
    """``split_leaders`` for one line: (its leader, the spans before it, the line), or None when it has none."""
    text = "".join(s["text"] for s in line["spans"])
    found = _dots_to_pages(text)
    if not found:
        return None
    a, z = found
    marks = _leader_marks(_line_chars(chars(), line), text, a, z)
    pitch = _pitch(marks, line["spans"][0]["size"])
    if pitch is None:
        return None
    before, dotted, behind = _cut(line["spans"], a, z, marks[0][1], marks[-1][2])
    leader = _leader(marks, pitch, (dotted or before or behind)[0])
    line["spans"] = before + behind
    line["text"] = "".join(s["text"] for s in line["spans"])
    return leader, before, line


def _dots_to_pages(text: str) -> tuple[int, int] | None:
    """Where the row of dots of ``text`` starts and ends, when nothing but its page numbers follows it."""
    dots = LEADER.search(text)
    if not dots:
        return None
    a, z = dots.span("dots")
    if text[z:].strip() and not PAGES.match(_JOINERS.sub("", text[z:])):
        return None
    return a, z


def _leader_marks(here: list, text: str, a: int, z: int) -> list:
    """The characters of the line (``here``) that are the dots ``a:z`` of its ``text``."""
    marks = [c for c in here if re.match(_DOT, c[0])]
    want = sum(1 for c in text[a:z] if re.match(_DOT, c))
    after = sum(1 for c in text[z:] if re.match(_DOT, c))
    marks = marks[:len(marks) - after] if after else marks
    return marks[-want:]


def _pitch(marks: list, size: float) -> float | None:
    """From one dot of ``marks`` to the next; None when they do not stand apart."""
    steps = marks[:1]  # a PDF may print its dots twice, one on the other
    for m in marks[1:]:
        if m[1] - steps[-1][1] >= DOT_STEP * size:
            steps.append(m)
    return median(b[1] - a_[1] for a_, b in zip(steps, steps[1:])) if len(steps) >= 2 else None


def _leader(marks: list, pitch: float, look: dict) -> Leader:
    """The leader of the dots ``marks``, set like the span ``look``."""
    return Leader(marks[0][1], marks[-1][2], pitch, marks[0][3], look["size"], look["color"],
                  bool(look["flags"] & 4), [m[1] for m in marks],
                  Counter(m[0] for m in marks).most_common(1)[0][0], bool(look["flags"] & 16))


def _give_leader(lines: list[dict], line: dict, before: list[dict], leader: Leader) -> None:
    """The leader of ``line`` goes to the last span of its title: ``before`` it, or the line left of the dots."""
    title = before or _left_of(lines, line, leader)
    if title and any(c.isalnum() for s in title for c in s["text"]):
        if leader.size < 0.5 * title[-1]["size"]:  # a font scaled elsewhere: dots of "2 pt" as large as the rest
            leader.size = title[-1]["size"]
        title[-1]["leader"] = leader


def _left_of(lines: list[dict], line: dict, leader: Leader) -> list[dict]:
    """The spans of the line that ends left of the dots, when the PDF stores them apart from their title."""
    beside = [l for l in lines if l is not line and l["spans"] and abs(l["spans"][-1]["origin"][1] - leader.baseline) < 2
              and l["spans"][-1]["bbox"][2] <= leader.x0 + 4]
    return max(beside, key=lambda l: l["bbox"][2])["spans"] if beside else []


def _cut(spans: list[dict], a: int, z: int, x0: float, x1: float):
    """``spans`` before, inside and after the characters ``a:z`` of their text, which lie from ``x0`` to ``x1``."""
    before, inside, after, at = [], [], [], 0
    for s in spans:
        n, text = len(s["text"]), s["text"]
        bx0, by0, bx1, by1 = s["bbox"]
        for into, lo, hi, left, right in ((before, 0, a - at, bx0, min(bx1, x0)),
                                          (inside, a - at, z - at, max(bx0, x0), min(bx1, x1)),
                                          (after, z - at, n, max(bx0, x1), bx1)):
            piece = text[max(lo, 0):max(hi, 0)]
            if piece.strip():
                into.append({**s, "text": piece, "bbox": (left, by0, max(right, left + 0.1), by1),
                             "origin": (left, s["origin"][1])})
        at += n
    return before, inside, after


def contents_pages(page_dicts) -> set[int]:
    """The pages (from 1) that are a table of contents or an index: by their title, by their rows of dots, or as
    the next page of one."""
    pages = set()
    for pno, content in enumerate(page_dicts, start=1):
        if _is_contents_page(content, pno - 1 in pages):
            pages.add(pno)
    return pages


def _is_contents_page(content, after_one: bool) -> bool:
    """``contents_pages`` for one page; ``after_one``: the page before it is one of contents."""
    rows = [(y, _JOINERS.sub("", t)) for y, t in _row_texts(content)]
    if not rows:
        return False
    numbered = _numbered_rows(rows)
    titled = _has_title(content)
    dotted = sum(_leads_to_pages(t) for _, t in rows)
    goes_on = after_one and numbered >= NUMBERED_ROWS and numbered >= NUMBERED_SHARE * len(rows)
    return dotted >= LEADER_ROWS or goes_on or (titled and len(rows) >= LEADER_ROWS)


def _numbered_rows(rows: list[tuple[float, str]]) -> int:
    """How many of the (top, text) ``rows`` are words that end in a page number."""
    return sum(bool(_ENDS_IN_PAGES.search(t) and _LETTER.search(t)) for _, t in rows)


def _has_title(content) -> bool:
    """Whether the page has the title of a table of contents or an index near its top."""
    # Line by line, not by rows: on a spread the title stands beside the facing page's text.
    return any(TITLE.match("".join(s["text"] for s in l["spans"]).strip())
               and l["bbox"][1] < TITLE_AT * content["height"]
               for b in content["blocks"] for l in b.get("lines", []))


def _leads_to_pages(text: str) -> bool:
    """A title, a row of dots and its page number; not "English ......... K Q R B Kt P"."""
    dots = LEADER.search(text)
    return bool(dots and text[:dots.start()].strip() and PAGES.match(text[dots.end():]))


def _row_texts(content) -> list[tuple[float, str]]:
    """(top, text) of the page's lines, those on one baseline joined."""
    rows: list[list] = []
    for b in content["blocks"]:
        for l in b.get("lines", []):
            text = "".join(s["text"] for s in l["spans"]).strip()
            if not text:
                continue
            for r in reversed(rows):  # the page numbers may be a block of their own
                if abs(r[0] - l["bbox"][1]) < 2:
                    r[1].append((l["bbox"][0], text))
                    break
            else:
                rows.append([l["bbox"][1], [(l["bbox"][0], text)]])
    return [(y, " ".join(t for _, t in sorted(cells))) for y, cells in rows]


COLUMN_REACH = 60.0  # points: lines that start this close to a block's left edge are of its column
COLUMN_ROWS = 4  # lines of the page that start at one place make it the start of a column


def line_boxes(content) -> list[tuple]:
    """The boxes of the page's lines of text."""
    return [tuple(l["bbox"]) for b in content["blocks"] for l in b.get("lines", [])
            if any(s["text"].strip() for s in l["spans"])]


def column_edge(boxes: list[tuple], x0: float) -> float:
    """How far right the lines of the column that starts at ``x0`` reach."""
    return max((b[2] for b in boxes if abs(b[0] - x0) <= COLUMN_REACH), default=0.0)


def column_starts(boxes: list[tuple]) -> list[float]:
    """Where the page's columns start: a cell set close to the one before it is told from it there ("Game" over the
    games' numbers, "Players, opening, event" over their players)."""
    return [x for x in {round(b[0], 1) for b in boxes} if sum(abs(b[0] - x) < 1 for b in boxes) >= COLUMN_ROWS]


def has_label(row: dict, boxes: list[tuple]) -> bool:
    """Something of the page's stands before ``row`` on its line ("Chapter 14"): it opens an entry of its own."""
    x0, y0, _, y1 = row["bbox"]
    return any(b[2] <= x0 + 1 and x0 - b[2] < 2 * COLUMN_REACH
               and min(y1, b[3]) - max(y0, b[1]) > 0.5 * (y1 - y0) for b in boxes)


def entry_gap(content) -> float | None:
    """The room between two entries of a list without page numbers ("Contents" of an e-book, a link a line), where
    a title that ends near the edge may be whole; None for a page whose entries end in their page number."""
    rows = [_JOINERS.sub("", t) for _, t in _row_texts(content)]
    if _numbered_or_prose(rows):
        return None
    gaps = _gaps_below(line_boxes(content))
    return gaps[int(0.75 * len(gaps))] if gaps else None


def _numbered_or_prose(rows: list[str]) -> bool:
    """Rows of which enough end in a page number, or start in lower case: no list without page numbers."""
    return (sum(bool(_ENDS_IN_PAGES.search(t)) for t in rows) >= NUMBERED_SHARE * len(rows)
            or sum(t[:1].islower() for t in rows) >= PROSE_SHARE * len(rows))


def _gaps_below(lines: list[tuple]) -> list[float]:
    """The room from each of the boxes ``lines`` to the nearest one below it in its column, smallest first."""
    below = [[b[1] for b in lines if abs(a[0] - b[0]) <= COLUMN_REACH and b[1] > a[1] + 1] for a in lines]
    return sorted(min(tops) - a[3] for a, tops in zip(lines, below) if tops)


def goes_on(prev: dict, row: dict, edge: float, gap: float | None = None) -> bool:
    """True when ``row`` is the rest of the title on the row above: that title has no page number yet, and either
    this row starts in lower case or its first word did not fit up there. In a list without page numbers (``gap``,
    see ``entry_gap``) the two must also stand closer than its entries do, or the title above end in mid-phrase."""
    last, first = prev["spans"][-1], row["spans"][0]
    if _entry_ends(prev):
        return False
    text = row["text"].strip()
    if _ENDS_IN_ECO.fullmatch(text):
        return True
    if gap is not None and _apart_in_list(prev, row, text, gap):
        return False
    if (last["font"], round(last["size"], 1)) != (first["font"], round(first["size"], 1)):
        return False
    if text[:1].islower() and not re.match(r"^[a-z]?\d*[).]", text):
        return True
    return prev["bbox"][2] + (len(text.split()[0]) if text else 0) * 0.5 * first["size"] > edge + 1


def _entry_ends(prev: dict) -> bool:
    """The row ends its entry: with its dots, its page number or its opening code."""
    return bool(prev["spans"][-1].get("leader") or _ENDS_IN_PAGES.search(prev["text"])
                or _ENDS_IN_ECO.search(prev["text"]))


def _apart_in_list(prev: dict, row: dict, text: str, gap: float) -> bool:
    """In a list without page numbers, ``row`` (``text``) opens an entry of its own below ``prev``."""
    return bool(_NUMBERED_ENTRY.match(text) or not (
        text.lstrip("([“\"")[:1].islower() or _MID_PHRASE.search(prev["text"])
        or row["bbox"][1] - prev["bbox"][3] < gap - 0.15 * row["spans"][0]["size"]))


def is_prose(rows: list[dict], edge: float, gap: float | None = None) -> bool:
    """A paragraph on a page of contents (an editorial beside it): nearly all its lines run to the edge."""
    if len(rows) < 3 or any("leader" in s for r in rows for s in r["spans"]):
        return False
    if _two_entries_of_two_lines(rows):
        return False  # "… Championship 2022", "Zilberstein – Lakdawala, …"
    return sum(goes_on(a, b, edge, gap) for a, b in zip(rows, rows[1:])) >= 0.6 * (len(rows) - 1)


def _two_entries_of_two_lines(rows: list[dict]) -> bool:
    """A short text whose row after a page number starts in capitals: entries that each take two lines."""
    return len(rows) <= SHORT_TEXT and any(_ENDS_IN_PAGES.search(a["text"]) and b["text"].strip()[:1].isupper()
                                           for a, b in zip(rows, rows[1:]))

