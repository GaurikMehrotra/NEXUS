from app.ingestion.analyzer import ANALYZER_VERSION, analyze, term_frequencies


def test_analyzer_is_versioned() -> None:
    assert ANALYZER_VERSION == "analyzer_v1"


def test_stems_folds_case_and_drops_stop_words() -> None:
    assert analyze("The Employees are ACCRUING Leaves") == ["employe", "accru", "leav"]


def test_numbers_and_alphanumerics_are_kept() -> None:
    assert analyze("401k plan, 30 days") == ["401k", "plan", "30", "day"]


def test_unicode_is_normalized_and_casefolded() -> None:
    assert analyze("ＣＡＦÉ Straße") == analyze("café strasse")


def test_contractions_do_not_leave_fragments() -> None:
    assert analyze("Don't we're it's") == []


def test_overlong_tokens_are_dropped() -> None:
    assert analyze("ok " + "x" * 65) == ["ok"]


def test_term_frequencies_count_after_analysis() -> None:
    counts, length = term_frequencies("Leave leaves leaving the leave")
    assert counts["leav"] == 4 and length == 4


def test_empty_text() -> None:
    assert analyze("") == [] and term_frequencies("")[1] == 0
