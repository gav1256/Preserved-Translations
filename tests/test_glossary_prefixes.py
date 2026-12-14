"""Glossary terms are found under Hebrew prefix letters (and only there)."""
from preserved_translations import translate as T

G = [{"source": "בעל שם טוב", "target": "Baal Shem Tov"},
     {"source": 'רמב"ם', "target": "Rambam"},
     {"source": "קדושה", "target": "kedushah"},
     {"source": "תורה", "target": "Torah"}]


def found(text, terms=G):
    return [t["target"] for t in T.relevant_terms(terms, text)]


def test_terms_with_prefix_letters_are_found():
    assert found('והבעל שם טוב אמר להרמב"ם בקדושה') == ["Baal Shem Tov", "Rambam", "kedushah"]


def test_prefix_combinations():
    for word in ("ובתורה", "ומהתורה", "שבתורה", "וכשהתורה", "לתורה", "כתורה", "מתורה", "התורה", "שהתורה"):
        assert found(f"אמר {word} היום") == ["Torah"], word


def test_exact_hits_come_first():
    assert found("בקדושה של תורה") == ["Torah", "kedushah"]


def test_no_match_inside_a_word_or_after_a_letter_that_is_no_prefix():
    assert found("תורתו סתורה קדושהא") == []      # ends differently / ס is not a prefix
    assert found("בעל שם") == []                 # a term of several words needs them all
    assert found("והבעל שם רע") == []
    # the rest of the word must be the whole term
    assert found("מלכות", [{"source": "לך", "target": "go"}]) == []
    # too little left: one letter is not a word
    assert found("בא", [{"source": "א", "target": "a"}]) == []
    # only the first word of a term may carry the prefix
    assert found("בעל השם טוב") == []


def test_latin_words_get_no_prefix_treatment():
    assert found("below the hall", [{"source": "all", "target": "x"}, {"source": "low", "target": "y"}]) == []


def test_merge_terms_does_not_store_a_prefixed_duplicate():
    terms = [{"source": 'רמב"ם', "target": "Rambam"}]
    n = T.merge_terms(terms, [{"source": 'הרמב"ם', "target": "the Rambam"},
                              {"source": 'ולהרמב"ם', "target": "and to Rambam"},
                              {"source": "משה", "target": "Moshe"}], "p1",
                      fixed=[{"source": "שה", "target": "lamb"}])
    assert n == 1 and [t["source"] for t in terms] == ['רמב"ם', "משה"]
