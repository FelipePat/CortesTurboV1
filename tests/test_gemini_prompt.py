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

    # Fonte única: contrato estruturado (desacopla do texto/prosa do prompt).
    start = app_js.index("const GEMINI_PROMPT_CONTRACT")
    end = app_js.index("};", start) + 2
    contract = app_js[start:end]

    # Regras essenciais do contrato (título/descrição/contexto).
    assert "sectionTitle" in contract
    assert "REGRAS DE TÍTULO" in contract
    assert "sectionContext" in contract
    assert "REGRAS DE GANCHO E DESCRIÇÃO" in contract
    assert "titleLength" in contract
    assert "45 a 75 caracteres" in contract
    assert "contextLength" in contract
    assert "2 a 4 frases" in contract
    assert "noInventedFacts" in contract
    assert "NÃO invente números" in contract
    assert "contextFormat" in contract
    assert "Contexto: descrição do corte" in contract

    # O template deve consumir o contrato (fonte única), não só declará-lo.
    tpl_start = app_js.index("function geminiPromptTemplate()")
    tpl_end = app_js.index("function setGeminiPrompt()")
    template = app_js[tpl_start:tpl_end]
    assert "GEMINI_PROMPT_CONTRACT.sectionTitle" in template
    assert "GEMINI_PROMPT_CONTRACT.sectionContext" in template
    assert "GEMINI_PROMPT_CONTRACT.titleLength" in template
    assert "GEMINI_PROMPT_CONTRACT.contextLength" in template
    assert "GEMINI_PROMPT_CONTRACT.noInventedFacts" in template
    assert "GEMINI_PROMPT_CONTRACT.contextFormat" in template
