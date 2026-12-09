from app.api.csv import csv_cell, to_csv


def test_formula_cells_are_neutralized() -> None:
    for bad in ["=1+1", "+cmd|' /C calc'!A0", "-2+3", "@SUM(A1)", "\tx", "\rx"]:
        assert csv_cell(bad).startswith("'")
    assert csv_cell("plain") == "plain" and csv_cell(None) == "" and csv_cell(5) == "5"


def test_to_csv_quotes_and_neutralizes() -> None:
    out = to_csv(["a", "b"], [['=HYPERLINK("x")', "has,comma"]])
    assert "'=HYPERLINK" in out and '"has,comma"' in out
