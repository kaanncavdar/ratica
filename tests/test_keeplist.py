import json
import zipfile

import pytest

from ratica.keeplist import KeepListError, parse_text, read_file, unique


def test_typed_names_are_split_by_commas_and_lines():
    assert parse_text(" Dvoretsky, Yusupov ,,\nMark  Dvoretsky\n# a note\nDvoretsky") == \
        ["Dvoretsky", "Yusupov", "Mark Dvoretsky"]


def test_unique_keeps_the_first_order():
    assert unique(["b", " a ", "b", "", "a"]) == ["b", "a"]


def test_text_file_one_name_per_line(tmp_path):
    f = tmp_path / "nomes.txt"
    f.write_text("Capablanca\nLasker\n\n# old masters\nAlekhine, Euwe\n", encoding="utf-8")
    assert read_file(f) == ["Capablanca", "Lasker", "Alekhine", "Euwe"]


def test_text_file_from_old_windows_and_utf16(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes("Réti\nNimzowitsch".encode("cp1252"))
    assert read_file(f) == ["Réti", "Nimzowitsch"]
    f.write_text("Réti\nTal", encoding="utf-16")
    assert read_file(f) == ["Réti", "Tal"]


def test_csv_first_column_without_heading(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("Name;Note\nKarpov;world champion\nKasparov;\n", encoding="utf-8")
    assert read_file(f) == ["Karpov", "Kasparov"]


def test_csv_of_one_row_is_read_whole(tmp_path):
    f = tmp_path / "a.csv"
    f.write_text("Karpov,Kasparov,Kramnik\n", encoding="utf-8")
    assert read_file(f) == ["Karpov", "Kasparov", "Kramnik"]


def test_json_shapes(tmp_path):
    f = tmp_path / "a.json"
    for value, names in (([" Smyslov", "Petrosian"], ["Smyslov", "Petrosian"]),
                         ({"terms": ["Spassky"]}, ["Spassky"]),
                         ({"Fischer": "keep", "Botvinnik": "keep"}, ["Fischer", "Botvinnik"]),
                         ([["Anand", "IND"], {"name": "Carlsen"}], ["Anand", "Carlsen"])):
        f.write_text(json.dumps(value), encoding="utf-8")
        assert read_file(f) == names


def test_bad_json_says_so(tmp_path):
    f = tmp_path / "a.json"
    f.write_text("[1, ", encoding="utf-8")
    with pytest.raises(KeepListError, match="not valid JSON"):
        read_file(f)


def _xlsx(path, rows):
    """A minimal .xlsx as Excel writes it: shared strings, a number cell, a gap in the row."""
    strings = sorted({c for row in rows for c in row if isinstance(c, str) and c})
    cells = []
    for r, row in enumerate(rows, 1):
        out = []
        for c, value in enumerate(row):
            ref = f"{'ABC'[c]}{r}"
            if isinstance(value, str) and value:
                out.append(f'<c r="{ref}" t="s"><v>{strings.index(value)}</v></c>')
            elif isinstance(value, int):
                out.append(f'<c r="{ref}"><v>{value}</v></c>')
        cells.append(f'<row r="{r}">{"".join(out)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rel = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} {rel}><sheets><sheet name="Nomes" sheetId="1" '
                                      f'r:id="rId7"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId7" Target="worksheets/nomes.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml",
                   f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/nomes.xml", f'<worksheet {ns}><sheetData>{"".join(cells)}</sheetData></worksheet>')


def test_xlsx_first_column_of_the_first_sheet(tmp_path):
    f = tmp_path / "nomes.xlsx"
    _xlsx(f, [["Nome", "Obs"], ["Dvoretsky", "autor"], ["", "só nota"], [1960, ""], ["Yusupov"]])
    assert read_file(f) == ["Dvoretsky", "1960", "Yusupov"]


def test_ods_first_column(tmp_path):
    f = tmp_path / "nomes.ods"
    t = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
    x = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    row = lambda *cells: "<table:table-row>" + "".join(  # noqa: E731
        f"<table:table-cell><text:p>{c}</text:p></table:table-cell>" for c in cells) + "</table:table-row>"
    content = (f'<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
               f'xmlns:table="{t}" xmlns:text="{x}"><office:body><office:spreadsheet><table:table>'
               f'{row("Termo")}{row("Zugzwang", "x")}{row("Tal")}</table:table></office:spreadsheet>'
               f'</office:body></office:document-content>')
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("content.xml", content)
    assert read_file(f) == ["Zugzwang", "Tal"]


def test_unreadable_files_say_why(tmp_path):
    with pytest.raises(KeepListError, match="not found"):
        read_file(tmp_path / "missing.txt")
    bad = tmp_path / "bad.xlsx"
    bad.write_text("not a zip", encoding="utf-8")
    with pytest.raises(KeepListError, match="spreadsheet"):
        read_file(bad)
    with pytest.raises(KeepListError, match=".xlsx or .csv"):
        read_file(tmp_path / "old.xls")


def test_xlsx_with_inline_strings_and_no_workbook_reads_the_first_sheet(tmp_path):
    f = tmp_path / "nomes.xlsx"
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rows = "".join(f'<row r="{r}"><c r="A{r}" t="inlineStr"><is><t>{name}</t></is></c></row>'
                   for r, name in enumerate(["Termo", "Zugzwang", "Zwischenzug"], 1))
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{rows}</sheetData></worksheet>')
    assert read_file(f) == ["Zugzwang", "Zwischenzug"]


def test_json_text_is_read_as_typed_and_a_number_is_not_a_list(tmp_path):
    f = tmp_path / "a.json"
    f.write_text(json.dumps("Tal, Petrosian\nSmyslov"), encoding="utf-8")
    assert read_file(f) == ["Tal", "Petrosian", "Smyslov"]
    f.write_text("42", encoding="utf-8")
    with pytest.raises(KeepListError, match="not a list of names"):
        read_file(f)


def test_a_folder_chosen_for_a_list_says_it_cannot_be_opened(tmp_path):
    folder = tmp_path / "nomes.txt"
    folder.mkdir()
    with pytest.raises(KeepListError, match="nomes.txt cannot be opened"):
        read_file(folder)


def test_xlsx_cells_without_a_column_in_their_reference_follow_one_another(tmp_path):
    """The reference is optional in the format; one without letters ("7") says no column either."""
    f = tmp_path / "nomes.xlsx"
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    cell = lambda name, ref="": f'<c{ref} t="inlineStr"><is><t>{name}</t></is></c>'  # noqa: E731
    rows = (f'<row>{cell("Termo")}{cell("Obs")}</row><row>{cell("Zugzwang")}{cell("nota")}</row>'
            f"""<row>{cell("Zwischenzug", ' r="3"')}{cell("nota", ' r="3"')}</row>""")
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{rows}</sheetData></worksheet>')
    assert read_file(f) == ["Zugzwang", "Zwischenzug"]
