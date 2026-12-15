"""A paragraph's translation shared out over its boxes at the ends of
sentences and clauses (translate.split_boxes)."""
from preserved_translations import translate as T

TEXT = ("First sentence here. Second one goes on for a while, with a clause, and then ends at last. "
        "A third **bold lead.** follows (Bereishit 1:1) and more words come after it to fill the box.")


def whole(parts):
    return " ".join(p for p in parts if p)


def test_one_box_and_nothing_lost():
    assert T.split_boxes(TEXT, [1.0]) == [TEXT]
    for w in ([1, 5], [5, 1], [1, 1, 1], [3, 1, 2], [1] * 6, [1, 0.1], [0.1, 1]):
        parts = T.split_boxes(TEXT, w)
        assert len(parts) == len(w)
        assert whole(parts).replace("**", "") == TEXT.replace("**", ""), w


def test_cut_falls_at_the_sentence_end_that_is_near():
    # by size alone the cut would fall after "Second one"
    assert T.split_boxes(TEXT, [1, 5])[0] == "First sentence here."
    a, b = T.split_boxes(TEXT, [1, 1])
    assert a.endswith("at last.") and b.startswith("A third")


def test_a_clause_end_when_no_sentence_end_is_near():
    t = "He went up to the house of the king in the morning, and there he stood before him all the day long"
    a, b = T.split_boxes(t, [1, 1])
    assert a.endswith("morning,")


def test_a_far_sentence_end_does_not_empty_a_box():
    t = "Short. " + "and the words go on and on without any stop at all " * 6
    a, b = T.split_boxes(t.strip(), [1, 1])
    assert 0.6 < len(a) / len(b) < 1.6          # near the shares, not "Short." alone


def test_no_cut_inside_a_reference_or_short_bold_or_before_a_marker():
    t = "The verse says it plainly (Shemot Rabbah 12:3, see there at length) and so we rule in practice today"
    for w in ([1, 1], [2, 3], [3, 2]):
        for part in T.split_boxes(t, w):
            assert part.count("(") == part.count(")")
    t = "He taught the matter in the name of his teacher [^3] and then they all went on their way home again"
    for w in ([1, 1], [2, 3], [9, 11], [4, 6]):
        assert not T.split_boxes(t, w)[1].startswith("[^")
    t = "Some words come first in this box and then **these are the lead words** of the comment that follows"
    for w in ([1, 1], [5, 4], [4, 5]):
        parts = T.split_boxes(t, w)
        assert all(p.count("**") in (0, 2) for p in parts) and "**these are the lead words**" in whole(parts)


def test_a_marker_after_a_full_stop_closes_the_sentence_with_it():
    t = "This is the first sentence of the note. [^4] And here the second sentence begins and runs on a little"
    a, b = T.split_boxes(t, [1, 1])
    assert a.endswith("[^4]") and b.startswith("And here")
    t = "[^4]: The note opens with its number and says a thing. Then it says another thing, at some length too"
    assert T.split_boxes(t, [1, 6])[0] != "[^4]:"


def test_long_bold_is_closed_and_opened_again():
    t = "**" + "a very long run of bold words that goes on " * 5 + "to the end**"
    parts = T.split_boxes(t, [1, 1, 1])
    assert all(p.startswith("**") and p.endswith("**") for p in parts)


def test_more_boxes_than_words():
    assert T.split_boxes("one", [1, 1]) == ["one", ""]
    assert whole(T.split_boxes("one two", [1, 1, 1])) == "one two"
    assert T.split_boxes("", [1, 1]) == ["", ""]


def test_abbreviation_is_not_a_sentence_end():
    t = "And so said R. Yochanan in the name of R. Shimon ben Yochai. The matter was then settled among them"
    a, b = T.split_boxes(t, [1, 2])
    assert not a.endswith(" R.")
