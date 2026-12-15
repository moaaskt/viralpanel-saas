"""scripts/send_e2e_preview.py — linhas de b-roll e aviso de chaves.

- Cena resolvida/não resolvida aparece com ✅/❌ e provedor/fonte.
- Sem chaves Pexels/Pixabay, a mensagem avisa que o b-roll veio só
  do Wikimedia e aponta a doc com o passo a passo das chaves grátis.
- Com as chaves configuradas, o aviso some.
"""
import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "send_e2e_preview", REPO_ROOT / "scripts" / "send_e2e_preview.py"
)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
_broll_lines = _mod._broll_lines


def _preview(clips, available):
    return {
        "manifest": {"clips": clips},
        "broll_providers_available": available,
    }


def test_broll_lines_mostra_provedor_e_resolucao_por_cena():
    preview = _preview(
        [
            {"scene_index": 0, "provider": "wikimedia", "source": "photo", "resolved": True},
            {"scene_index": 1, "provider": None, "source": None, "resolved": False},
        ],
        ["wikimedia"],
    )
    lines = _broll_lines(preview)
    assert lines[0] == "<b>B-roll por cena:</b>"
    assert "✅ cena 0: wikimedia (photo)" in lines[1]
    assert "❌ cena 1: ? (?)" in lines[2]


def test_broll_lines_avisa_sem_chaves_pexels_pixabay():
    preview = _preview([], ["wikimedia"])
    lines = _broll_lines(preview)
    assert any("sem chaves Pexels/Pixabay" in line for line in lines)
    assert any("07-tokens-apis-bloqueios.md" in line for line in lines)


def test_broll_lines_sem_aviso_com_chaves_configuradas():
    preview = _preview([], ["pexels", "pixabay", "wikimedia"])
    lines = _broll_lines(preview)
    assert not any("sem chaves" in line for line in lines)
