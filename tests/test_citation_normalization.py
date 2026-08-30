"""Regression tests for citation subdivision normalization.

The livrable proofs exposed these: the model cites "art. 17(1)" or
"L. 442-1, I, 5°" while the corpus keys articles ("17", "L4421").
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phase1_pipeline import normalize_citation


class TestParagraphSuffixes:
    def test_parenthetical_paragraph(self):
        assert normalize_citation("Règlement (UE) 596/2014 (MAR)", "art. 17(1)") == \
            ("Règlement (UE) 596/2014 (MAR)", "17")

    def test_parenthetical_with_space_before(self):
        assert normalize_citation("Code civil", "Art. 1224 (2)") == ("Code civil", "1224")


class TestDotParagraphLocators:
    """EU-style citations: "Article 7.1" is article 7, paragraph 1. Before
    the fix the dot-stripper collapsed "7.1" into the phantom "71" and the
    firewall rejected a genuinely grounded citation."""

    def test_mar_inside_info_definition(self):
        assert normalize_citation("Règlement (UE) 596/2014 (MAR)", "7.1") == \
            ("Règlement (UE) 596/2014 (MAR)", "7")

    def test_mar_disclosure_duty(self):
        assert normalize_citation("Règlement (UE) 596/2014 (MAR)", "17.1") == \
            ("Règlement (UE) 596/2014 (MAR)", "17")

    def test_rts_deferral(self):
        assert normalize_citation("Règlement d'exécution (UE) 2016/1055", "4.1") == \
            ("Règlement d'exécution (UE) 2016/1055", "4")

    def test_fr_dash_article_untouched(self):
        # "1231-1" is a REAL Code civil article number (no dot involved).
        assert normalize_citation("Code civil", "1231-1") == ("Code civil", "12311")

    def test_letter_prefixed_dot_untouched(self):
        assert normalize_citation("Code de commerce", "L442-1") == \
            ("Code de commerce", "L4421")


class TestSubdivisionSuffixes:
    def test_roman_plus_item(self):
        # The real failure from the rupture brutale proof.
        assert normalize_citation("Code de commerce", "L. 442-1, I, 5°") == \
            ("Code de commerce", "L4421")

    def test_roman_only(self):
        assert normalize_citation("Code de commerce", "L442-1, V") == \
            ("Code de commerce", "L4421")

    def test_alinea(self):
        assert normalize_citation("Code civil", "1132, al. 2") == ("Code civil", "1132")

    def test_prose_locators_mar(self):
        # Observed on the MAR disclosure proof: the model writes locators out
        # in prose ("7, paragraphe 1, point a)") while the corpus keys "7".
        assert normalize_citation("Règlement (UE) 596/2014 (MAR)",
                                  "7, paragraphe 1, point a)") == \
            ("Règlement (UE) 596/2014 (MAR)", "7")

    def test_prose_locators_mixed(self):
        assert normalize_citation("Règlement (UE) 596/2014 (MAR)",
                                  "17, paragraphe 4") == \
            ("Règlement (UE) 596/2014 (MAR)", "17")

    def test_repeated_mixed(self):
        assert normalize_citation("Code civil", "1219, IV, 2°") == ("Code civil", "1219")

    def test_plain_article_untouched(self):
        assert normalize_citation("Code civil", "1240") == ("Code civil", "1240")

    def test_letter_prefixed_untouched(self):
        assert normalize_citation("Code de commerce", "L. 145-1") == \
            ("Code de commerce", "L1451")
