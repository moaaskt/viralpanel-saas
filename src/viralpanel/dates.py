"""Data/hora no fuso do perfil (B4).

O "dia" da esteira é o dia em ``settings.timezone`` (America/Sao_Paulo),
não o dia do relógio do servidor: numa VPS em UTC, ``date.today()``
vira o dia seguinte às 21h de Brasília e a trava diária e o ``run_date``
mudam no meio da noite. Toda leitura de "hoje" no pipeline passa por
``today_local()``.
"""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from viralpanel.config import get_settings


def local_timezone() -> ZoneInfo:
    """Fuso configurado do perfil (``settings.timezone``)."""
    return ZoneInfo(get_settings().timezone)


def now_local(now: datetime | None = None) -> datetime:
    """Instante atual (ou ``now``) convertido para o fuso do perfil."""
    tz = local_timezone()
    ref = now if now is not None else datetime.now(tz)
    return ref.astimezone(tz)


def today_local(now: datetime | None = None) -> date:
    """A data de hoje no fuso do perfil.

    ``now`` (opcional) é um instante de referência — usado nos testes
    para simular o relógio — e é convertido para o fuso do perfil antes
    de extrair a data.
    """
    return now_local(now).date()
