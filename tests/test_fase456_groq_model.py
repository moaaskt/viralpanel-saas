"""Fase 5 (decisão do Moacir): modelo padrão da Groq.

O llama-3.3-70b-versatile foi aposentado pela Groq em 16/08/2026 e
retornava HTTP 404 model_not_found em todas as execuções do E2E de
12/12/2026 (o pipeline tratava como `unverified`, fail-safe). O
substituto recomendado pela Groq é openai/gpt-oss-120b — o mesmo que
o .env de produção do Moacir já trazia em GROQ_MODEL. O padrão do
código agora é o substituto, para o sistema não quebrar em silêncio
quando a variável não está definida.
"""

import pytest

from viralpanel.config import Settings
from viralpanel.scripting.gemini import GroqScriptWriter


def test_groq_default_model_is_gpt_oss_120b(monkeypatch):
    """Sem GROQ_MODEL no ambiente, o padrão é openai/gpt-oss-120b."""
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    settings = Settings(_env_file=None, groq_api_key="test-key")
    assert settings.groq_model == "openai/gpt-oss-120b"


def test_groq_writer_uses_default_model_when_none_given(monkeypatch):
    """GroqScriptWriter sem modelo usa o padrão (nunca o aposentado)."""
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    monkeypatch.setattr(
        "viralpanel.scripting.gemini.get_settings",
        lambda: Settings(_env_file=None, groq_api_key="test-key"),
    )
    writer = GroqScriptWriter(api_key="test-key")
    assert writer.model == "openai/gpt-oss-120b"


def test_retired_llama_model_is_gone_from_defaults():
    """O modelo aposentado não aparece mais como valor de código.

    Menções em comentários explicando a troca são permitidas.
    """
    import pathlib

    repo = pathlib.Path(__file__).resolve().parents[1]
    hits = []
    for path in list((repo / "src").rglob("*.py")) + list(
        (repo / "config").rglob("*.yaml")
    ):
        for line in path.read_text(encoding="utf-8").splitlines():
            code = line.split("#", 1)[0]
            if "llama-3.3-70b-versatile" in code:
                hits.append(f"{path.relative_to(repo)}: {line.strip()}")
    assert hits == [], f"modelo aposentado ainda é padrão em: {hits}"
