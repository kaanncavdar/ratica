"""The do-not-translate list: typed in the window (names separated by commas) or read from a file.

A file can be plain text (one name per line, or names separated by commas; a line that starts with ``#`` is a
note), a CSV or TSV table, an Excel (.xlsx) or LibreOffice (.ods) spreadsheet, or JSON. In a table the names
are read from the first column (a row of names is read whole when the table has only that row), and a first
cell such as "Name" or "Termo" is taken for a heading and skipped. JSON can be a list of names, a list of
rows (the first item of each), ``{"terms": [...]}`` (also ``names``, ``keep``, ``do_not_translate``) or an
object whose keys are the names.
"""
import csv
import io
import json
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

FILE_TYPES = (".txt", ".csv", ".tsv", ".xlsx", ".ods", ".json")

HEADINGS = {"name", "names", "term", "terms", "word", "words", "keep", "do not translate", "nome", "nomes",
            "termo", "termos", "palavra", "palavras", "não traduzir", "nao traduzir", "nunca traduzir"}
LIST_KEYS = ("terms", "names", "keep", "do_not_translate", "termos", "nomes")


class KeepListError(ValueError):
    """The file cannot be read as a list of names; the message says why, in words for the reader."""


def unique(terms) -> list[str]:
    """The names trimmed, without empty ones and without repeats, in their first order."""
    seen, out = set(), []
    for term in terms:
        term = " ".join(str(term).split())
        if term and term not in seen:
            seen.add(term)
            out.append(term)
    return out


def parse_text(text: str) -> list[str]:
    """Names from typed or plain text: separated by commas or new lines; ``#`` starts a note line."""
    names = []
    for line in text.splitlines():
        if not line.lstrip().startswith("#"):
            names += line.split(",")
    return unique(names)


def _filled_rows(rows: list[list[str]]) -> list[list[str]]:
    """The rows with their cells trimmed, without the empty ones."""
    rows = [[c.strip() for c in row] for row in rows]
    return [row for row in rows if any(row)]


def _column(rows: list[list[str]]) -> list[str]:
    rows = _filled_rows(rows)
    if len(rows) == 1:
        return unique(rows[0])
    names = [row[0] for row in rows if row and row[0]]
    if names and names[0].casefold() in HEADINGS:
        names = names[1:]
    return unique(names)


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # Notepad's "Unicode"
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")  # an older Windows file


def _csv_rows(text: str, suffix: str) -> list[list[str]]:
    if suffix == ".tsv":
        delimiter = "\t"
    else:
        try:
            delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",;\t").delimiter
        except csv.Error:
            delimiter = ","
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


_XLSX = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def _xlsx_rows(path: Path) -> list[list[str]]:
    """The rows of the first sheet of an .xlsx file, read with the standard library."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = _xlsx_shared_strings(z, names)
        sheet = _xlsx_first_sheet(z, names)
        rows = []
        for row in ElementTree.fromstring(z.read(sheet)).iter(f"{_XLSX}row"):
            cells = {}
            for c in row.iter(f"{_XLSX}c"):
                index = _xlsx_column(c) or max(cells, default=-1) + 2
                cells[index - 1] = _xlsx_cell_text(c, shared)
            rows.append([cells.get(i, "") for i in range(max(cells, default=-1) + 1)])
        return rows


def _xlsx_shared_strings(z: zipfile.ZipFile, names: set[str]) -> list[str]:
    """The texts the cells of type "s" point to by number."""
    shared = []
    if "xl/sharedStrings.xml" in names:
        for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{_XLSX}si"):
            shared.append("".join(t.text or "" for t in si.iter(f"{_XLSX}t")))
    return shared


def _xlsx_first_sheet(z: zipfile.ZipFile, names: set[str]) -> str:
    """The file of the workbook's first sheet: the one its relationships name, else ``sheet1.xml``."""
    sheet = "xl/worksheets/sheet1.xml"
    if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
        first = ElementTree.fromstring(z.read("xl/workbook.xml")).find(f"{_XLSX}sheets/{_XLSX}sheet")
        rels = ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        if first is not None:
            rid = first.get(f"{_REL}id")
            for rel in rels:
                if rel.get("Id") == rid:
                    target = rel.get("Target", "").lstrip("/")
                    sheet = target if target.startswith("xl/") else f"xl/{target}"
    return sheet


def _xlsx_column(c) -> int:
    """The column of cell ``c``, counted from 1 (A), from its reference ("C7"); 0 when it gives none: the cell
    follows the one before it."""
    column = re.match(r"[A-Z]*", c.get("r", "")).group()
    index = 0
    for ch in column:
        index = index * 26 + ord(ch) - 64
    return index


def _xlsx_cell_text(c, shared: list[str]) -> str:
    kind, value = c.get("t"), c.find(f"{_XLSX}v")
    if kind == "s" and value is not None:
        return shared[int(value.text)]
    if kind == "inlineStr":
        return "".join(t.text or "" for t in c.iter(f"{_XLSX}t"))
    return value.text if value is not None and value.text else ""


_ODS_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_ODS_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


def _ods_rows(path: Path) -> list[list[str]]:
    """The rows of the first sheet of a LibreOffice .ods file."""
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("content.xml"))
    table = next(root.iter(f"{_ODS_TABLE}table"), None)
    rows = []
    for row in table.iter(f"{_ODS_TABLE}table-row") if table is not None else ():
        cells = []
        for cell in row:
            if cell.tag not in (f"{_ODS_TABLE}table-cell", f"{_ODS_TABLE}covered-table-cell"):
                continue
            text = "\n".join("".join(p.itertext()) for p in cell.iter(f"{_ODS_TEXT}p"))
            repeat = min(int(cell.get(f"{_ODS_TABLE}number-columns-repeated", "1")), 64)
            cells += [text] * repeat
        rows.append(cells)
    return rows


def _json_names(value) -> list[str]:
    if isinstance(value, dict):
        for key in LIST_KEYS:
            if key in value:
                return _json_names(value[key])
        return unique(value.keys())
    if isinstance(value, list):
        return _json_list_names(value)
    if isinstance(value, str):
        return parse_text(value)
    raise KeepListError("this JSON is not a list of names")


def _json_list_names(value: list) -> list[str]:
    """The names of a JSON list: names, rows (their first item) or objects (their "term", "name"…)."""
    names = []
    for item in value:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, list) and item:
            names.append(item[0])
        elif isinstance(item, dict):
            names += [item[k] for k in ("term", "name", "termo", "nome") if isinstance(item.get(k), str)][:1]
    return unique(names)


def _file_names(path: Path, suffix: str) -> list[str]:
    """The names in the list file ``path``, read by its ``suffix``."""
    if suffix == ".xlsx":
        return _column(_xlsx_rows(path))
    if suffix == ".ods":
        return _column(_ods_rows(path))
    if suffix == ".xls":
        raise KeepListError("old .xls spreadsheets cannot be read: save it as .xlsx or .csv")
    text = _decode(path.read_bytes())
    if suffix == ".json":
        return _json_names(json.loads(text))
    if suffix in (".csv", ".tsv"):
        return _column(_csv_rows(text, suffix))
    return parse_text(text)


def _table_rows(path: Path, suffix: str) -> list[list[str]]:
    """The rows of the table ``path``, read by its ``suffix``; a text file is one with a column separator."""
    if suffix == ".xlsx":
        return _xlsx_rows(path)
    if suffix == ".ods":
        return _ods_rows(path)
    if suffix not in (".csv", ".tsv", ".txt"):
        raise KeepListError("it is not a table: use .csv, .xlsx or .ods")
    text = _decode(path.read_bytes())
    first = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = next((d for d in "\t;" if d in first), ",")
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def read_file(path) -> list[str]:
    """The names in a list file; ``KeepListError`` when it cannot be read."""
    return _read(path, _file_names)


def read_table(path) -> list[list[str]]:
    """The rows of a table in a file; ``KeepListError`` when it cannot be read."""
    return _read(path, _table_rows)


def _read(path, read):
    """``read(path, suffix)``, what goes wrong told in words for the reader."""
    path = Path(path)
    try:
        return read(path, path.suffix.lower())
    except KeepListError:
        raise
    except FileNotFoundError:
        raise KeepListError(f"{path.name} was not found") from None
    except json.JSONDecodeError as e:
        raise KeepListError(f"{path.name} is not valid JSON (line {e.lineno})") from None
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, IndexError, ValueError):
        raise KeepListError(f"{path.name} cannot be read as a spreadsheet") from None
    except OSError as e:
        raise KeepListError(f"{path.name} cannot be opened: {e.strerror or e}") from None
