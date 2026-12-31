"""Reading a value out of words, and proving the words are really there."""
import pytest
from conftest import attachment

from firstread.domain.fields import CannotRead, read_value, same_name
from firstread.ingestion.documents import Unreadable, parse_document, text_content
from firstread.ingestion.evidence import NotInDocument, locate_quote, parse_place, within


@pytest.mark.parametrize("kind, text, value, rounding", [
    ("money", "$18,400,000", 18_400_000, 1), ("money", "TIV is about $9.6M.", 9_600_000, 100_000), ("money", "$18.4 million", 18_400_000, 100_000),
    ("money", 2150000.0, 2_150_000, 1), ("money", "$0", 0, 1),
    ("date", "03/01/2027", "2027-03-01", 1), ("date", "April 1, 2027", "2027-04-01", 1), ("date", "2027-03-01", "2027-03-01", 1), ("date", "1 Feb 2027", "2027-02-01", 1),
    ("int", "No claims reported", 0, 1), ("int", "One claim", 1, 1), ("year", "1994", 1994, 1),
    ("state", "Ohio", "OH", 1), ("state", "1150 Dillerville Road, Lancaster, PA", "PA", 1), ("yesno", "Throughout", True, 1), ("yesno", "Partial", False, 1),
    ("construction", "Masonry noncombustible", "masonry_noncombustible", 1), ("construction", "ISO 6 Fire Resistive", "fire_resistive", 1),
])
def test_reads_values(kind, text, value, rounding):
    r = read_value(kind, text)
    assert (r.value, r.rounding) == (value, rounding)


@pytest.mark.parametrize("kind, text", [
    ("money", None), ("money", ""), ("money", "TBD"), ("money", "$1,000 to $2,000"), ("date", "from March 1"), ("date", "03/01/2022 to 03/01/2027"),
    ("year", "built 1950, reroofed 2010"), ("construction", "brick"), ("yesno", "ask the client"), ("state", "Ontario"),
])
def test_refuses_to_guess(kind, text):
    with pytest.raises(CannotRead):
        read_value(kind, text)


def test_company_names_ignore_suffixes_but_not_words():
    assert same_name("Lakefront Self Storage, L.L.C.", "LAKEFRONT SELF STORAGE LLC")
    assert not same_name("Norwick Supply Co. LLC", "Norwick Trucking, Inc.")


def test_a_quote_must_be_on_the_page_word_for_word():
    content = parse_document(*attachment("kessler", "Application"))
    assert locate_quote(content, 1, "$6,900,000").boxes
    assert locate_quote(content, 1, "kessler machine   SHOP, inc.").text == "Kessler Machine Shop, Inc."     # stored in the document's own wording
    for wrong in ("$6,900,001", "$6,900,00", "900,000", "Kessler Machine Works", ""):
        with pytest.raises(NotInDocument):
            locate_quote(content, 1, wrong)
    with pytest.raises(NotInDocument):
        locate_quote(content, 2, "$6,900,000")


def test_part_of_a_number_is_not_the_number():
    assert within("Total insured value $8,350,000", "$8,350,000") == "$8,350,000"
    for part in ("350,000", "$8,350", "8"):
        with pytest.raises(NotInDocument):
            within("Total insured value $8,350,000", part)


def test_an_elided_quote_is_refused():
    content = text_content("Last spring they put a small paint booth and an oil-quench line into the back building.")
    with pytest.raises(NotInDocument):
        locate_quote(content, 1, "they put a small paint booth... into the back building")


def test_places():
    assert parse_place("p2") == ("page", "2") and parse_place("page 2") == ("page", "2") and parse_place("SOV!H6") == ("SOV", "H6")
    with pytest.raises(NotInDocument):
        parse_place("somewhere near the top")


@pytest.mark.parametrize("case, part, problem", [
    ("two-warehouses", "values", "locked"), ("two-warehouses", "scan", "no_text"), ("wexley", "App", "damaged"),
])
def test_unreadable_files_say_why(case, part, problem):
    with pytest.raises(Unreadable) as e:
        parse_document(*attachment(case, part))
    assert e.value.problem == problem


def test_other_unreadable_files():
    for name, data, problem in [("a.pdf", b"", "empty"), ("notes.docx", b"PK..", "unsupported_type"), ("book.xlsx", b"not a workbook", "damaged"), ("big.pdf", b"x" * (21 * 1024 * 1024), "too_large")]:
        with pytest.raises(Unreadable) as e:
            parse_document(name, data)
        assert e.value.problem == problem


def test_spreadsheets_keep_formulas_and_flag_hidden_parts(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Loc", "Building"])
    ws.append([1, 100])
    ws.append(["Total", "=SUM(B2:B2)"])
    ws.row_dimensions[2].hidden = True
    wb.create_sheet("Old").append(["x"])
    wb["Old"].sheet_state = "hidden"
    wb.save(tmp_path / "b.xlsx")
    first, second = parse_document("b.xlsx", (tmp_path / "b.xlsx").read_bytes())["grids"]
    assert first["cells"]["B3"]["f"] == "=SUM(B2:B2)" and first["hidden_parts"] == ["row 2"] and second["hidden"]
