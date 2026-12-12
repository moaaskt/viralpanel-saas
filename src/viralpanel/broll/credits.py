"""V7 — Licenças, créditos e rastreio.

Cada vídeo grava em ``run_metadata["broll"]`` a lista de clipes usados
(provedor, id, URL de origem, autor, licença) e o custo estimado — ver
``BrollService.manifest``. Os créditos vão também para a descrição do post:

- Pexels: a API pede link de crédito ao usar os vídeos.
- Pixabay: pede indicar a origem ao exibir os resultados.
- Omni (IA): sem autor externo; o crédito informa que o clipe foi gerado.
"""
from __future__ import annotations


def build_credits_text(manifest: dict | None) -> str:
    """Bloco de créditos para a descrição do post, a partir do manifesto.

    Uma linha por clipe distinto (sem repetir o mesmo clipe), com autor e
    URL de origem. Manifesto vazio ou sem clipes resolvidos -> "".
    """
    if not manifest:
        return ""
    lines: list[str] = []
    seen: set[tuple] = set()
    for clip in manifest.get("clips") or []:
        if not clip.get("resolved"):
            continue
        key = (clip.get("provider"), clip.get("id"))
        if key in seen:
            continue
        seen.add(key)
        provider = str(clip.get("provider") or "")
        author = str(clip.get("author") or provider or "Autor desconhecido")
        url = str(clip.get("url") or "")
        kind = "Foto" if clip.get("is_photo") else "Vídeo"
        if provider == "omni":
            lines.append("Vídeo gerado por IA (Gemini Omni)")
        elif provider == "pexels":
            lines.append(f"{kind}: {author} (Pexels){' — ' + url if url else ''}")
        elif provider == "pixabay":
            lines.append(f"{kind}: {author} (Pixabay){' — ' + url if url else ''}")
        elif provider:
            lines.append(f"{kind}: {author} ({provider}){' — ' + url if url else ''}")
        else:
            lines.append(f"{kind}: {author}{' — ' + url if url else ''}")
    if not lines:
        return ""
    return "Créditos do b-roll:\n" + "\n".join(lines)
