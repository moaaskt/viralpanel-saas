"""B-roll animado da Fase 1B (V1–V7).

Cascata por cena: banco de vídeos gratuito (Pexels, Pixabay de reserva) ->
geração por IA só com orçamento (padrão zero) -> foto com movimento
(zoompan, nunca quadro parado) -> montagem 1080x1920 -> validador.
O resultado vira o ``source.mp4`` real que o layout ``reaction`` já espera;
o ``full_avatar`` fica só como emergência, com alerta no Telegram.
"""
from viralpanel.broll.planner import Scene, ScenePlan, build_scene_plan

__all__ = ["Scene", "ScenePlan", "build_scene_plan"]
