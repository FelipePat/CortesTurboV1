from __future__ import annotations

from pathlib import Path

from cortes.parsing.gemini_parser import parse_gemini_text


def test_parser_accepts_descricao_as_context() -> None:
    text = """CORTES LONGOS

L001 - O erro que quase quebrou a empresa
Intervalo: 01:20 - 08:10
Gancho: Ninguém percebeu o que estava acontecendo
Descrição: O trecho explica o erro central e a virada da história.

SHORTS

S001 - A decisão que mudou tudo
Intervalo: 02:00 - 02:45
Gancho: Foi ali que tudo mudou
Contexto: Um resumo curto do momento.
"""
    report = parse_gemini_text(text)
    assert [c.id for c in report.clips] == ["L001", "S001"]
    assert report.clips[0].title == "O erro que quase quebrou a empresa"
    assert report.clips[0].context == "O trecho explica o erro central e a virada da história."
    assert report.clips[1].context == "Um resumo curto do momento."
    assert report.errors == []


def test_ask_gemini_prompt_has_title_and_description_rules() -> None:
    app_js = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
    start = app_js.index("function geminiPromptTemplate()")
    end = app_js.index("function setGeminiPrompt()")
    template = app_js[start:end]
    assert "REGRAS DE TÍTULO" in template
    assert "REGRAS DE GANCHO E DESCRIÇÃO" in template
    assert "45 a 75 caracteres" in template
    assert "2 a 4 frases" in template
    assert "NÃO invente números" in template
    assert "Contexto: descrição do corte" in template
