from __future__ import annotations

import pytest

from cortes.parsing.gemini_parser import parse_gemini_text
from cortes.parsing.normalize import clean_line, normalize_text, strip_markdown
from cortes.parsing.timeparse import (
    find_all_ranges,
    find_first_range,
    format_ts,
    parse_timestamp,
)


# --- timeparse: timestamps -------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("00:00", 0.0),
        ("01:30", 90.0),
        ("00:05", 5.0),
        ("90:30", 5430.0),  # sem horas, minutos podem passar de 59
        ("01:02:03", 3723.0),
        ("1:02:03", 3723.0),
        ("01:02:03.5", 3723.5),
        ("00:00:01,250", 1.25),
        ("00:00:00.123", 0.123),
        (" 02:00 ", 120.0),
    ],
)
def test_parse_timestamp_accepts_common_formats(raw: str, expected: float) -> None:
    assert parse_timestamp(raw) == pytest.approx(expected)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "abc",
        "10:0",  # segundos precisa de 2 dígitos
        "00:60",  # segundos > 59
        "01:60:00",  # minutos > 59 quando há horas
        "1:2:3:4",
        "00:00:00.1234",
        "-01:00",
    ],
)
def test_parse_timestamp_rejects_invalid_values(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_timestamp(raw)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "00:00"),
        (-5, "00:00"),
        (65.5, "01:05.5"),
        (3661, "01:01:01"),
        (3723.25, "01:02:03.25"),
    ],
)
def test_format_ts_outputs(seconds: float, expected: str) -> None:
    assert format_ts(seconds) == expected


def test_format_ts_round_trips_parse_timestamp() -> None:
    for raw in ("00:00", "01:05", "01:02:03.25", "12:34:56.789"):
        assert format_ts(parse_timestamp(raw)) == raw


# --- timeparse: intervalos -------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "00:10-00:20",
        "00:10 - 00:20",
        "00:10 – 00:20",  # en dash
        "00:10 — 00:20",  # em dash
        "00:10 a 00:20",
        "00:10 A 00:20",
        "00:10 até 00:20",
        "00:10 ate 00:20",
        "00:10 to 00:20",
        "01:00:00 a 01:00:05,5",
    ],
)
def test_find_first_range_accepts_separator_variants(raw: str) -> None:
    rng = find_first_range(raw)
    assert rng is not None
    assert rng.end_sec > rng.start_sec


def test_find_first_range_keeps_expected_times() -> None:
    rng = find_first_range("Intervalo: 01:20 - 08:10")
    assert rng is not None
    assert (rng.start_sec, rng.end_sec) == (80.0, 490.0)
    assert rng.raw == "01:20 - 08:10"

    rng = find_first_range("x 10:00-11:00 y")
    assert rng is not None
    assert (rng.start_sec, rng.end_sec) == (600.0, 660.0)


@pytest.mark.parametrize(
    "raw",
    [
        "01:00a02:00",  # "a" colado não é separador
        "10:00até11:00",
        "10:00 a",
        "às 10:00",
        "capítulo 2: a equipe chegou",
        "10:00 a.m. — início",
        "00:99 - 01:30",  # timestamp fora do formato
    ],
)
def test_find_first_range_does_not_false_positive(raw: str) -> None:
    assert find_first_range(raw) is None


def test_find_first_range_stops_at_first_pair() -> None:
    rng = find_first_range("00:10 - 00:20 - 00:30")
    assert rng is not None
    assert (rng.start_sec, rng.end_sec) == (10.0, 20.0)


def test_find_first_range_never_raises_on_invalid_timestamp() -> None:
    assert find_first_range("00:99 - 01:30") is None
    assert find_first_range("01:30 - 00:75") is None


def test_find_all_ranges_collects_valid_and_skips_invalid() -> None:
    text = "00:10-00:20 e 01:00 ate 01:30 e 00:99-01:00 e 02:00 a 02:45"
    ranges = find_all_ranges(text)
    assert [(r.start_sec, r.end_sec) for r in ranges] == [
        (10.0, 20.0),
        (60.0, 90.0),
        (120.0, 165.0),
    ]


def test_find_all_ranges_empty_text() -> None:
    assert find_all_ranges("") == []
    assert find_all_ranges("sem horários aqui") == []


# --- normalize -------------------------------------------------------------


def test_normalize_text_handles_bom_newlines_dashes_nbsp() -> None:
    raw = "\ufeffA\r\nB\u00a0C  \n\n\n\nD\u2013E\u2014F\u2192G\rH\n"
    out = normalize_text(raw)
    assert out == "A\nB C\n\nD-E-F->G\nH"


def test_normalize_text_strips_outer_whitespace_and_empty() -> None:
    assert normalize_text("   \n  texto  \n ") == "texto"
    assert normalize_text("") == ""
    assert normalize_text(None) == ""  # type: ignore[arg-type]


def test_clean_line_removes_bullets_and_numbering() -> None:
    assert clean_line("  - item um") == "item um"
    assert clean_line("* item dois") == "item dois"
    assert clean_line("• item três") == "item três"
    assert clean_line("2) item quatro") == "item quatro"
    assert clean_line("1. item cinco") == "item cinco"
    assert clean_line("  texto normal  ") == "texto normal"


def test_clean_line_preserves_markdown_bold_at_line_start() -> None:
    # O asterisco de negrito não pode ser confundido com bullet.
    assert clean_line("**Título: Algo**") == "**Título: Algo**"
    assert clean_line("__Título: Algo__") == "__Título: Algo__"


def test_strip_markdown_removes_bold_italic_code_and_headings() -> None:
    assert strip_markdown("## Título **forte** com `code` __x__") == "Título forte com code x"
    assert strip_markdown("texto simples") == "texto simples"
    assert strip_markdown("") == ""


# --- gemini_parser: matriz de formatos -------------------------------------


def test_parser_blocks_with_labeled_fields() -> None:
    text = """CORTES LONGOS

L001 - O erro que quase quebrou a empresa
Intervalo: 01:20 - 08:10
Gancho: Ninguém percebeu o que estava acontecendo
Descrição: O trecho explica o erro central e a virada da história.

SHORTS

S001 - A decisão que mudou tudo
Tempo: 02:00 a 02:45
Gancho: Foi ali que tudo mudou
Contexto: Um resumo curto do momento.
"""
    report = parse_gemini_text(text)
    assert [(c.id, c.category) for c in report.clips] == [("L001", "long"), ("S001", "short")]
    assert report.clips[0].title == "O erro que quase quebrou a empresa"
    assert report.clips[0].hook == "Ninguém percebeu o que estava acontecendo"
    assert report.clips[0].context == "O trecho explica o erro central e a virada da história."
    assert (report.clips[0].start_sec, report.clips[0].end_sec) == (80.0, 490.0)
    assert report.clips[1].title == "A decisão que mudou tudo"
    assert report.clips[1].context == "Um resumo curto do momento."
    assert report.errors == []


def test_parser_title_above_blank_line_is_recovered() -> None:
    text = """CORTES LONGOS

O erro que quase quebrou a empresa

Intervalo: 01:20 - 08:10
Gancho: Ninguém percebeu
Descrição: O trecho explica.
"""
    report = parse_gemini_text(text)
    assert len(report.clips) == 1
    clip = report.clips[0]
    assert clip.category == "long"
    assert clip.title == "O erro que quase quebrou a empresa"
    assert clip.hook == "Ninguém percebeu"


def test_parser_bold_title_and_english_labels() -> None:
    text = """SHORTS (9:16)

**Título: A decisão que mudou tudo**
Tempo: 02:00 a 02:45
Hook: Foi ali
Context: Um resumo.
"""
    report = parse_gemini_text(text)
    assert len(report.clips) == 1
    clip = report.clips[0]
    assert clip.title == "A decisão que mudou tudo"
    assert clip.hook == "Foi ali"
    assert clip.context == "Um resumo."


def test_parser_pipe_separated_line() -> None:
    text = """CORTES LONGOS
- L001 - Erro grave | 02:00 - 05:30 | Gancho: olha isso | Contexto: porque sim
"""
    report = parse_gemini_text(text)
    assert len(report.clips) == 1
    clip = report.clips[0]
    assert (clip.id, clip.category) == ("L001", "long")
    assert clip.title == "Erro grave"
    assert clip.hook == "olha isso"
    assert clip.context == "porque sim"


def test_parser_markdown_table_with_time_column() -> None:
    text = """## Shorts (9:16)

| Título | Tempo | Gancho | Contexto |
|---|---|---|---|
| Corte A | 00:10 - 00:40 | Olha isso | Explica A |
| Corte B | 01:00 a 01:30 | Veja | Explica B |
"""
    report = parse_gemini_text(text)
    assert [(c.id, c.category, c.title) for c in report.clips] == [
        ("S001", "short", "Corte A"),
        ("S002", "short", "Corte B"),
    ]
    assert (report.clips[0].start_sec, report.clips[0].end_sec) == (10.0, 40.0)
    assert (report.clips[1].start_sec, report.clips[1].end_sec) == (60.0, 90.0)
    assert report.clips[0].context == "Explica A"
    assert report.errors == []


def test_parser_markdown_table_with_start_and_end_columns() -> None:
    text = """| Início | Fim | Título | Descrição |
|---|---|---|---|
| 00:10 | 00:40 | Primeiro | Explica 1 |
| 01:00 | 01:30 | Segundo | Explica 2 |
"""
    report = parse_gemini_text(text)
    assert [(c.title, c.start_sec, c.end_sec) for c in report.clips] == [
        ("Primeiro", 10.0, 40.0),
        ("Segundo", 60.0, 90.0),
    ]
    assert [c.context for c in report.clips] == ["Explica 1", "Explica 2"]


def test_parser_table_without_time_column_is_ignored() -> None:
    text = """| Título | Gancho |
|---|---|
| A | B |
"""
    report = parse_gemini_text(text)
    assert report.clips == []
    assert report.errors and report.errors[0]["reason"].startswith("nenhum intervalo")


def test_parser_infers_category_by_duration_with_warning() -> None:
    short = parse_gemini_text("Sem categoria\n00:10 - 00:40\n")
    assert len(short.clips) == 1
    assert short.clips[0].category == "short"
    assert short.clips[0].id == "S001"
    assert short.clips[0].title == "Sem categoria"
    assert any("inferido como short" in w for w in short.warnings)

    long = parse_gemini_text("Sem categoria\n01:00 - 05:00\n")
    assert len(long.clips) == 1
    assert long.clips[0].category == "long"
    assert long.clips[0].id == "L001"
    assert any("inferido como long" in w for w in long.warnings)


def test_parser_assigns_sequential_ids_per_category() -> None:
    text = """SHORTS
S001 - Um
00:10 - 00:20
S002 - Dois
00:30 - 00:40

LONGOS
00:50 - 05:50
06:00 - 09:00
"""
    report = parse_gemini_text(text)
    assert [(c.id, c.category) for c in report.clips] == [
        ("S001", "short"),
        ("S002", "short"),
        ("L001", "long"),
        ("L002", "long"),
    ]


def test_parser_uses_millisecond_timestamps() -> None:
    report = parse_gemini_text("SHORTS\nTempo: 00:00:01,500 - 00:00:05,250\nTítulo: Com ms\n")
    assert len(report.clips) == 1
    clip = report.clips[0]
    assert clip.start_sec == pytest.approx(1.5)
    assert clip.end_sec == pytest.approx(5.25)


def test_parser_falls_back_to_time_title_when_title_missing() -> None:
    report = parse_gemini_text("SHORTS\nTempo: 00:10 - 00:20\n")
    assert len(report.clips) == 1
    assert report.clips[0].title == "Clip 00:10"


# --- gemini_parser: erros e avisos -----------------------------------------


def test_parser_reports_invalid_range_and_keeps_valid_clips() -> None:
    text = """SHORTS
S001 - A
Intervalo: 00:10 - 00:20
S002 - B
Intervalo: 00:30 - 00:20
"""
    report = parse_gemini_text(text)
    assert [(c.id, c.title) for c in report.clips] == [("S001", "A")]
    assert len(report.errors) == 1
    assert "fim <= início" in report.errors[0]["reason"]
    assert "00:30 - 00:20" in report.errors[0]["line"]


def test_parser_reports_invalid_timestamp_without_crashing() -> None:
    report = parse_gemini_text("SHORTS\n00:99 - 01:30\n")
    assert report.clips == []
    assert len(report.errors) == 1
    assert "timestamp fora do formato" in report.errors[0]["reason"]


def test_parser_deduplicates_identical_clips_with_warning() -> None:
    text = """SHORTS
S001 - A
Intervalo: 00:10 - 00:20
S002 - A
Intervalo: 00:10 - 00:20
"""
    report = parse_gemini_text(text)
    assert [(c.id, c.title) for c in report.clips] == [("S001", "A")]
    assert any("Clip duplicado ignorado" in w for w in report.warnings)
    assert report.errors == []


def test_parser_same_range_different_category_is_not_deduplicated() -> None:
    text = """SHORTS
S001 - A
Intervalo: 00:10 - 00:20

LONGOS
L001 - A
Intervalo: 00:10 - 00:20
"""
    report = parse_gemini_text(text)
    assert [(c.id, c.category) for c in report.clips] == [("S001", "short"), ("L001", "long")]


def test_parser_no_ranges_reports_single_error() -> None:
    for text in ("texto solto sem tempo", "", "   \n\n  "):
        report = parse_gemini_text(text)
        assert report.clips == []
        assert len(report.errors) == 1
        assert "nenhum intervalo" in report.errors[0]["reason"]
        assert report.warnings == []


def test_parser_strips_markdown_heading_from_category() -> None:
    text = """## Shorts (9:16)

- Título: Teste
  Tempo: 00:00 - 00:05
"""
    report = parse_gemini_text(text)
    assert len(report.clips) == 1
    clip = report.clips[0]
    assert clip.category == "short"
    assert clip.title == "Teste"
    assert (clip.start_sec, clip.end_sec) == (0.0, 5.0)
