"""Perfil de canal Zunto para o ViralPanel.

Pluga nos módulos existentes:
  Scriptwriter -> build_prompt() + parse_script()
  Publisher    -> plan_distribution() + platform_metadata()
  Notifier     -> approval_preview()  (Telegram, modo supervisionado)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from viralpanel.dates import today_local
from viralpanel.niches import Niche


class ScriptValidationError(ValueError):
    pass


@dataclass
class ChannelProfile:
    cfg: dict
    prompt_template: str

    @classmethod
    def load(cls, cfg_path: str | Path, prompt_path: str | Path) -> "ChannelProfile":
        cfg = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8"))
        return cls(cfg, Path(prompt_path).read_text(encoding="utf-8"))

    @classmethod
    def from_niche(cls, niche: Niche, repo_root: str | Path | None = None) -> "ChannelProfile":
        """Perfil de canal a partir de um nicho do SaaS.

        Copia o perfil Zunto (a referência que funciona) e altera o que
        o nicho manda: tema (garimpagem), tom da voz (roteiro), cor da
        legenda, avatar e legenda. Todo o resto — layout, grade, aprovação —
        continua igual ao Zunto. O que o nicho não define usa o padrão do Zunto.
        """
        import copy

        root = Path(repo_root) if repo_root else Path(__file__).resolve().parents[3]
        base = cls.load(
            root / "config" / "channels" / "zunto.yaml",
            root / "src" / "viralpanel" / "prompts" / "zunto_scriptwriter.md",
        )
        cfg = copy.deepcopy(base.cfg)
        cfg["brand"]["tone"] = niche.tom_da_voz or cfg["brand"]["tone"]
        cfg["brand"]["colors"]["primary"] = niche.cor_da_legenda
        cfg["brand"]["avatar"] = {
            "imagem": niche.avatar.imagem,
            "tamanho": niche.avatar.tamanho,
            "posicao": niche.avatar.posicao,
            "borda_cor": niche.avatar.borda_cor,
            "borda_largura": niche.avatar.borda_largura,
        }
        cfg["brand"]["legenda"] = {
            "fonte": niche.legenda.fonte,
            "tamanho": niche.legenda.tamanho,
            "cor_texto": niche.legenda.cor_texto,
            "cor_fundo": niche.legenda.cor_fundo,
            "posicao": niche.legenda.posicao,
        }
        if niche.tema.topicos:
            cfg["discovery"]["niches"] = list(niche.tema.topicos)
            cfg["discovery"]["topic_rotation"] = list(niche.tema.topicos)
        if niche.tema.hashtags:
            cfg["discovery"]["hashtags"] = list(niche.tema.hashtags)
        return cls(cfg, base.prompt_template)

    # ---------- Scriptwriter ----------
    def pick_topic(self, recent_topics: list[str], day: date | None = None) -> str:
        rotation = self.cfg["discovery"]["topic_rotation"]
        free = [t for t in rotation if t not in recent_topics] or rotation
        day = day or today_local()
        return free[day.toordinal() % len(free)]

    def build_prompt(self, transcript: str, topic: str, recent_topics: list[str]) -> str:
        b, s = self.cfg["brand"], self.cfg["script"]
        min_s, max_s = self.cfg["studio"]["target_duration_s"]
        return self.prompt_template.format(
            promise=b["promise"], character=b["character"], tone=b["tone"], format=b["format"],
            banned_openers=", ".join(f'"{o}"' for o in s["banned_openers"]),
            facts_per_video=s["facts_per_video"],
            max_words_per_sentence=s["max_words_per_sentence"],
            min_s=min_s, max_s=max_s, topic=topic,
            recent_topics=", ".join(recent_topics) or "nenhum",
            transcript=transcript,
        )

    def parse_script(self, raw: str) -> dict:
        """Valida a resposta do Gemini. Lança erro para o retry do pipeline."""
        clean = re.sub(r"```(?:json)?", "", raw).strip()
        try:
            data = json.loads(clean)
        except json.JSONDecodeError as e:
            raise ScriptValidationError(f"JSON inválido: {e}") from e

        s = self.cfg["script"]
        errors = []
        if len(data.get("facts", [])) != s["facts_per_video"]:
            n = s["facts_per_video"]
            errors.append(f"esperava {n} fato" if n == 1 else f"esperava {n} fatos")
        hook = data.get("hook", "")
        if any(hook.lower().startswith(o.lower()) for o in s["banned_openers"]):
            errors.append("gancho começa com abertura proibida")
        if s["require_fact_sources"] and any(not f.get("source") for f in data.get("facts", [])):
            errors.append("fato sem fonte")
        if s["require_loop_ending"] and not data.get("loop_line"):
            errors.append("sem frase de loop")
        if s.get("require_audience_question"):
            question = str(data.get("audience_question") or "").strip()
            if not question:
                errors.append("sem pergunta ao público")
            elif not question.endswith("?"):
                errors.append("pergunta ao público sem '?' no fim")
            elif not str(data.get("full_narration") or "").strip().endswith(question):
                errors.append("narração não termina com a pergunta ao público")
        for k in ("tiktok", "youtube", "instagram"):
            if k not in data.get("metadata", {}):
                errors.append(f"metadata sem {k}")
        if errors:
            raise ScriptValidationError("; ".join(errors))

        # limita hashtags conforme config
        for plat, pc in self.cfg["distribution"]["platforms"].items():
            cap = pc.get("hashtags_max")
            meta = data["metadata"].get(plat, {})
            if cap and "hashtags" in meta:
                meta["hashtags"] = meta["hashtags"][:cap]
        return data

    # ---------- Publisher ----------
    def slots_for_day(self, day: date | None = None) -> dict[str, list[str]]:
        """Slots 'HH:MM' por plataforma para o dia (grade seg-sex vs sáb-dom).

        Sábado e domingo usam ``slots_weekend`` quando a plataforma define;
        sem ele, valem os ``slots`` normais. Limitado a ``per_day``.
        Plataformas de crosspost (ex.: facebook, sem publicador) não entram:
        o horário pretendido delas é derivado do Instagram no agendamento.
        """
        day = day or today_local()
        weekend = day.weekday() >= 5  # 5 = sábado, 6 = domingo
        out: dict[str, list[str]] = {}
        for plat, pc in self.cfg["distribution"]["platforms"].items():
            if "crosspost_from" in pc:
                continue
            slots = pc.get("slots_weekend") if weekend and pc.get("slots_weekend") else pc["slots"]
            out[plat] = list(slots[: pc["per_day"]])
        return out

    def plan_distribution(self, video_ids: list[str], day: date | None = None) -> list[dict]:
        """Recebe os vídeos do dia em ordem de prioridade e devolve o plano de postagem.

        ``day`` escolhe a grade (semana vs fim de semana); sem ele, usa hoje.
        O vídeo i da lista ocupa o slot i de cada plataforma.
        """
        plan = []
        for plat, slots in self.slots_for_day(day).items():
            for i, slot in enumerate(slots):
                if i < len(video_ids):
                    plan.append({"video_id": video_ids[i], "platform": plat, "time": slot})
        platforms = self.cfg["distribution"]["platforms"]
        for plat, pc in platforms.items():
            if src := pc.get("crosspost_from"):
                plan += [{**p, "platform": plat, "crosspost": True} for p in plan if p["platform"] == src]
        return sorted(plan, key=lambda p: p["time"])

    @staticmethod
    def platform_metadata(script: dict, platform: str) -> dict:
        return script["metadata"][platform]

    # ---------- Notifier ----------
    @staticmethod
    def approval_preview(script: dict) -> str:
        m = script["metadata"]
        facts = "\n".join(f"{f['n']}. {f['text']} — fonte: {f['source']}" for f in script["facts"])
        verification = ""
        if script.get("fact_verification"):
            ver_lines = []
            for v in script["fact_verification"]:
                mark = "✓" if v.get("verdict") == "confirmed" else "?"
                ver_lines.append(f"{mark} {v.get('verdict')}: {v.get('source') or '—'}")
            verification = "\n\nVERIFICAÇÃO:\n" + "\n".join(ver_lines)
        return (
            f"🎬 PAUTA: {script['topic']}\n\n"
            f"GANCHO: {script['hook']}\n\n{facts}{verification}\n\nLOOP: {script['loop_line']}\n\n"
            f"PERGUNTA: {script.get('audience_question', '')}\n\n"
            f"📱 TikTok: {m['tiktok']['caption']} {' '.join(m['tiktok'].get('hashtags', []))}\n"
            f"▶️ YouTube: {m['youtube']['title']}\n"
            f"📸 Instagram: {m['instagram']['caption']}\n"
            f"   Stories: " + " | ".join(m["instagram"].get("stories", [])) + "\n\n"
            "Aprova para postar?"
        )

    @property
    def requires_approval(self) -> bool:
        return self.cfg["approval"]["mode"] == "supervised"
