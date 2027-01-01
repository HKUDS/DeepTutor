from __future__ import annotations

from deeptutor.utils.bibtex_converter import bibtex_to_markdown

SAMPLE_BIBTEX = r"""
@string{venue = {Advances}}

@article{vaswani2017attention,
  author = {Vaswani, Ashish and Shazeer, Noam},
  title = {Attention {Is} All You Need},
  journal = {Advances in Neural Information Processing Systems},
  year = {2017},
  doi = {10.5555/3295222},
  abstract = {The dominant models use recurrent networks.}
}

@inproceedings{devlin2019bert,
  author = {Devlin, Jacob and Chang, Ming-Wei},
  title = {"BERT": Pre-training of Deep Bidirectional Transformers},
  booktitle = {NAACL},
  year = 2019
}
"""


def test_bibtex_to_markdown_extracts_structured_entries() -> None:
    result = bibtex_to_markdown(SAMPLE_BIBTEX, "references")

    assert "Total entries: 2" in result
    assert "## 1. Attention Is All You Need" in result
    assert "**Authors:** Ashish Vaswani, Noam Shazeer" in result
    assert "**Type:** Journal Article" in result
    assert "10.5555/3295222" in result
    assert "The dominant models use recurrent networks." in result
    assert "@string" not in result
    assert '## 2. "BERT": Pre-training' in result
    assert "**Type:** Conference Paper" in result


def test_bibtex_to_markdown_keeps_value_with_nested_braces_intact() -> None:
    text = r"""
    @article{nested,
      title = {A {Nested {Title}} Here},
      year = {2020}
    }
    """

    result = bibtex_to_markdown(text)

    assert "A Nested Title Here" in result
    assert "2020" in result


def test_bibtex_to_markdown_skips_entry_with_unterminated_value() -> None:
    text = """
    @article{valid,
      title = {Valid Entry},
      year = {2020}
    }

    @article{broken,
      title = {Unterminated
    """

    result = bibtex_to_markdown(text)

    assert "Valid Entry" in result
    assert "broken" not in result


def test_bibtex_to_markdown_passes_non_bibtex_through() -> None:
    assert bibtex_to_markdown("not a bibliography") == "not a bibliography"


def test_bibtex_to_markdown_keeps_entry_with_accent_quote_in_braces() -> None:
    text = r"""
    @article{mueller2020,
      author = {M{\"u}ller, Hans and Smith, Jane},
      title = {Deep Learning},
      year = {2020}
    }

    @article{second2021,
      title = {Second Paper},
      year = {2021}
    }
    """

    result = bibtex_to_markdown(text)

    assert "Total entries: 2" in result
    assert "## 1. Deep Learning" in result
    assert "mueller2020" in result
    assert "## 2. Second Paper" in result


def test_bibtex_to_markdown_keeps_quoted_value_with_braced_quote() -> None:
    text = r"""
    @inproceedings{q2020,
      title = "The {"}Quoted{"} Paper",
      author = "Doe, Jane",
      year = 2020
    }
    """

    result = bibtex_to_markdown(text)

    assert '## 1. The "Quoted" Paper' in result
    assert "**Authors:** Jane Doe" in result
    assert "**Year:** 2020" in result


def test_bibtex_to_markdown_formats_jr_and_braced_author_names() -> None:
    text = r"""
    @article{king1963,
      author = {King, Jr., Martin Luther and {Food and Agriculture Organization}},
      title = {Letter},
      year = {1963}
    }
    """

    result = bibtex_to_markdown(text)

    assert "**Authors:** Martin Luther King Jr., Food and Agriculture Organization" in result


def test_bibtex_to_markdown_preserves_spaces_in_concatenated_values() -> None:
    text = """
    @article{joined,
      title = "Attention " # {Is All } # "You Need",
      author = "Doe, " # {Jane and } # "Smith, John",
      abstract = {First sentence.} # " " # {Second sentence.},
      year = 20 # 26
    }
    """

    result = bibtex_to_markdown(text)

    assert "## 1. Attention Is All You Need" in result
    assert "**Authors:** Jane Doe, John Smith" in result
    assert "**Abstract:** First sentence. Second sentence." in result
    assert "**Year:** 2026" in result


def test_bibtex_to_markdown_does_not_insert_spaces_between_joined_values() -> None:
    text = """
    @article{joined,
      title = "Sub" # {word},
      doi = "10.1000/" # "example",
      year = 20 # 26
    }
    """

    result = bibtex_to_markdown(text)

    assert "## 1. Subword" in result
    assert "**DOI:** 10.1000/example" in result
    assert "**Year:** 2026" in result


def test_string_macro_expands_in_later_fields() -> None:
    markdown = bibtex_to_markdown(
        '@string{jname = "Journal of Testing"}\n'
        "@string{short = {J. Test.}}\n"
        '@article{key, title={T}, year=2024, journal=jname, publisher=short # " Press"}'
    )

    assert "**Journal:** Journal of Testing" in markdown
    assert "J. Test. Press" in markdown
    assert "**Year:** 2024" in markdown


def test_bibtex_preserves_escaped_braces_in_math() -> None:
    text = r"""
    @article{sets,
      title = {Counting {Finite} Sets $\{1, 2\}$},
      abstract = "Let $S = \{x \mid x > 0\}$.\\{Example}",
      year = 2026
    }
    """

    result = bibtex_to_markdown(text)

    assert r"## 1. Counting Finite Sets $\{1, 2\}$" in result
    assert r"**Abstract:** Let $S = \{x \mid x > 0\}$.\\Example" in result


def test_bibtex_keeps_one_sided_math_delimiters_and_following_entries() -> None:
    text = r"""
    @article{left, title={Cases $\left\{ x \right.$}, year=2025}
    @article(right, title={Cases $\left. x \right\}$}, year=2026)
    @article{next, title={Next paper}}
    """

    result = bibtex_to_markdown(text)

    assert "Total entries: 3" in result
    assert r"## 1. Cases $\left\{ x \right.$" in result
    assert r"## 2. Cases $\left. x \right\}$" in result
    assert "## 3. Next paper" in result


def test_biblatex_date_and_journaltitle_are_kept() -> None:
    # Zotero's BibLaTeX export writes these instead of year/journal.
    rendered = bibtex_to_markdown(
        "@article{vaswani2017,\n"
        "  title = {Attention Is All You Need},\n"
        "  date = {2017-06-12},\n"
        "  journaltitle = {Advances in {{NeurIPS}}},\n"
        "}\n"
    )

    assert "**Date:** 2017-06-12" in rendered
    assert "**Journal:** Advances in NeurIPS" in rendered


def test_bibtex_journal_wins_over_journaltitle() -> None:
    rendered = bibtex_to_markdown(
        "@article{both2020,\n"
        "  title = {Both},\n"
        "  year = {2020},\n"
        "  journal = {Short Name},\n"
        "  journaltitle = {Long Name},\n"
        "}\n"
    )

    assert rendered.count("**Journal:**") == 1
    assert "**Journal:** Short Name" in rendered
    assert "**Year:** 2020" in rendered
    assert "**Date:**" not in rendered
