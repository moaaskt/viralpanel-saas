from dataclasses import dataclass
from functools import lru_cache
import logging
from pathlib import Path
import re
import struct
from typing import Final, Literal

from pydantic import BaseModel, Field

from viralpanel.branding import (
    ResolvedFont,
    SafeZones9x16,
    ZuntoPalette,
    ZuntoTypography,
    hex_to_ass_color,
    resolve_typography_font,
)

logger = logging.getLogger(__name__)

# Alpha ASS da caixa do overlay de gancho/CTA (opt-in, não usado no caminho
# padrão): fundo preto #000000 SÓLIDO, sem transparência (0x00). No formato
# ASS, 00 = opaco e FF = transparente.
_SUBTITLE_BOX_ALPHA_HEX: Final[str] = "00"

# Fatores horizontais para cálculo determinístico de largura de linha ASS (hmtx + cmap + unitsPerEm)
_ASS_HORIZONTAL_SCALE_FACTOR: Final[float] = 0.72
# PADRÃO DO ZUNTO (12/12): a largura útil é a largura CHEIA da caixa (680px),
# sem fator de segurança adicional. O medidor já superestima o libass real
# em ~13% (medido no render) — essa superestimação É a margem. Com o fator
# 0,94 antigo o cartão não cabia a 58px e caía de fonte, divergindo do vídeo
# aprovado (58px uniforme); com 1,0 a fronteira reproduz o aprovado.
_SUBTITLE_USABLE_WIDTH_SAFETY_FACTOR: Final[float] = 1.0
_EMERGENCY_MIN_FONT_SIZE: Final[int] = 42
_NARROW_FALLBACK_CHARS: Final[frozenset[str]] = frozenset(" iIljtfr.,;:'\"!|()-")


@lru_cache(maxsize=8)
def _load_ttf_horizontal_metrics(
    ttf_path_str: str,
) -> tuple[int, tuple[int, ...], dict[int, int]] | None:
    """Lê exclusivamente métricas horizontais TrueType (head.unitsPerEm, hhea.numberOfHMetrics, hmtx, cmap).

    Nenhuma métrica vertical (como usWinAscent/usWinDescent da tabela OS/2) é lida ou utilizada.
    Retorna None de forma segura se o arquivo for ausente ou sintético (ex.: TTF dummy em testes).
    """
    path = Path(ttf_path_str)
    if not path.is_file():
        return None

    try:
        data = path.read_bytes()
        if len(data) < 12:
            return None

        num_tables = struct.unpack_from(">H", data, 4)[0]
        if num_tables <= 0 or len(data) < 12 + num_tables * 16:
            return None

        tables: dict[str, tuple[int, int]] = {}
        for idx in range(num_tables):
            tag_bytes, _, offset, length = struct.unpack_from(">4sIII", data, 12 + idx * 16)
            tag = tag_bytes.decode("ascii", errors="ignore")
            if tag in ("head", "hhea", "hmtx", "cmap"):
                tables[tag] = (offset, length)

        if not all(t in tables for t in ("head", "hhea", "hmtx", "cmap")):
            return None

        head_off, head_len = tables["head"]
        hhea_off, hhea_len = tables["hhea"]
        hmtx_off, hmtx_len = tables["hmtx"]
        cmap_off, cmap_len = tables["cmap"]

        if head_len < 20 or hhea_len < 36 or hmtx_len < 4 or cmap_len < 4:
            return None

        units_per_em = struct.unpack_from(">H", data, head_off + 18)[0]
        num_hmetrics = struct.unpack_from(">H", data, hhea_off + 34)[0]
        if units_per_em <= 0 or num_hmetrics <= 0 or hmtx_off + num_hmetrics * 4 > len(data):
            return None

        advances = tuple(
            struct.unpack_from(">H", data, hmtx_off + i * 4)[0]
            for i in range(num_hmetrics)
        )

        num_subtables = struct.unpack_from(">H", data, cmap_off + 2)[0]
        subtable_off: int | None = None
        for i in range(num_subtables):
            rec_pos = cmap_off + 4 + i * 8
            if rec_pos + 8 > len(data):
                break
            platform_id, encoding_id, rel_off = struct.unpack_from(">HHI", data, rec_pos)
            cand_off = cmap_off + rel_off
            if cand_off + 2 > len(data):
                continue
            fmt = struct.unpack_from(">H", data, cand_off)[0]
            if fmt == 4 and ((platform_id == 3 and encoding_id == 1) or platform_id == 0):
                subtable_off = cand_off
                if platform_id == 3 and encoding_id == 1:
                    break

        if subtable_off is None or subtable_off + 14 > len(data):
            return None

        seg_count_x2 = struct.unpack_from(">H", data, subtable_off + 6)[0]
        seg_count = seg_count_x2 // 2
        if seg_count <= 0:
            return None

        end_codes = struct.unpack_from(f">{seg_count}H", data, subtable_off + 14)
        start_codes = struct.unpack_from(f">{seg_count}H", data, subtable_off + 16 + 2 * seg_count)
        id_deltas = struct.unpack_from(f">{seg_count}h", data, subtable_off + 16 + 4 * seg_count)
        id_range_pos = subtable_off + 16 + 6 * seg_count
        id_range_offsets = struct.unpack_from(f">{seg_count}H", data, id_range_pos)

        char_to_gid: dict[int, int] = {}
        for i in range(seg_count):
            start_cp = start_codes[i]
            end_cp = end_codes[i]
            if start_cp == 0xFFFF and end_cp == 0xFFFF:
                continue
            range_off = id_range_offsets[i]
            delta = id_deltas[i]
            for cp in range(start_cp, end_cp + 1):
                if range_off == 0:
                    gid = (cp + delta) & 0xFFFF
                else:
                    addr = id_range_pos + i * 2 + range_off + (cp - start_cp) * 2
                    if addr + 2 > len(data):
                        gid = 0
                    else:
                        gid = struct.unpack_from(">H", data, addr)[0]
                        if gid != 0:
                            gid = (gid + delta) & 0xFFFF
                char_to_gid[cp] = gid

        return units_per_em, advances, char_to_gid
    except (OSError, struct.error, ValueError):
        return None


class FontWidthMeasurer:
    """Medidor horizontal determinístico baseado estritamente em hmtx, cmap e head.unitsPerEm."""

    def __init__(
        self,
        font_path: Path | None = None,
        ass_scale_factor: float = _ASS_HORIZONTAL_SCALE_FACTOR,
    ) -> None:
        self.font_path = Path(font_path).resolve() if font_path is not None else None
        self.ass_scale_factor = float(ass_scale_factor)
        metrics = (
            _load_ttf_horizontal_metrics(str(self.font_path))
            if self.font_path is not None
            else None
        )
        if metrics is not None:
            self._units_per_em: int | None = metrics[0]
            self._advances: tuple[int, ...] = metrics[1]
            self._cmap: dict[int, int] = metrics[2]
            self.uses_ttf_metrics: bool = True
        else:
            self._units_per_em = None
            self._advances = ()
            self._cmap = {}
            self.uses_ttf_metrics = False

    @property
    def units_per_em(self) -> int | None:
        return self._units_per_em

    def measure_text(self, text: str, font_size: float) -> float:
        """Calcula a largura horizontal estimada em pixels para ``text`` no ``font_size`` ASS."""
        if not text:
            return 0.0
        safe_size = max(float(font_size), 1.0)
        if self.uses_ttf_metrics and self._units_per_em and self._advances:
            scale = (safe_size / float(self._units_per_em)) * self.ass_scale_factor
            last_adv = self._advances[-1]
            num_adv = len(self._advances)
            total_advance = 0
            for ch in text:
                gid = self._cmap.get(ord(ch), 0)
                total_advance += self._advances[gid] if gid < num_adv else last_adv
            return float(total_advance) * scale

        # Fallback conservador para fontes sintéticas/dummy em testes unitários
        unit = safe_size * self.ass_scale_factor
        return sum(0.30 * unit if ch in _NARROW_FALLBACK_CHARS else 0.60 * unit for ch in text)


def _join_tokens_with_line_break(
    tokens: list[str], break_idx: int | tuple[int, ...] | None
) -> str:
    """Une tokens com espaço ou quebra explícita ASS (\\N) exatamente nos índices informados."""
    if break_idx is None:
        return " ".join(tokens)
    breaks = (break_idx,) if isinstance(break_idx, int) else tuple(break_idx)
    breaks = tuple(b for b in breaks if 0 < b < len(tokens))
    if not breaks:
        return " ".join(tokens)
    parts: list[str] = []
    prev = 0
    for b in sorted(breaks):
        parts.append(" ".join(tokens[prev:b]))
        prev = b
    parts.append(" ".join(tokens[prev:]))
    return "\\N".join(parts)


# Padrão v8 da abelha: nunca quebrar número+unidade entre duas linhas
# ("385 milhões", "seis metros", "25 horas", "oitenta por cento"). A regra
# é aplicada em find_balanced_n_line_split: quebras proibidas são excluídas
# das combinações candidatas; se nenhuma divisão respeitar a regra, o
# fallback de fonte (fit_chunk_to_two_lines) assume.
_NUMBER_WORDS_PT: Final[frozenset[str]] = frozenset({
    "um", "uma", "dois", "duas", "três", "quatro", "cinco", "seis", "sete",
    "oito", "nove", "dez", "onze", "doze", "treze", "quatorze", "catorze",
    "quinze", "dezesseis", "dezessete", "dezoito", "dezenove", "vinte",
    "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta",
    "noventa", "cem", "cento", "duzentos", "duzentas", "trezentos",
    "trezentas", "quatrocentos", "quatrocentas", "quinhentos", "quinhentas",
    "mil", "milhão", "milhões", "bilhão", "bilhões",
})
_UNIT_WORDS_PT: Final[frozenset[str]] = frozenset({
    "ano", "anos", "mês", "meses", "dia", "dias", "hora", "horas",
    "minuto", "minutos", "segundo", "segundos", "metro", "metros",
    "centímetro", "centímetros", "quilômetro", "quilômetros", "km",
    "milhão", "milhões", "mil", "bilhão", "bilhões", "tonelada", "toneladas",
    "quilo", "quilos", "kg", "grama", "gramas", "litro", "litros",
    "vez", "vezes", "por", "cento", "grau", "graus", "pessoa", "pessoas",
})


def _clean_unit_token(word: str) -> str:
    """Normaliza token para comparação com número/unidade (minúsculas, sem pontuação)."""
    return re.sub(r"[^\w]", "", word.lower())


def _is_numeric_token(word: str) -> bool:
    """True para numeral por extenso ('seis', 'oitenta') ou em dígitos ('385', '2.700', '1,5')."""
    # Mantém '.' e ',' (separadores de milhar/decimal) — _clean_unit_token os
    # removeria e '2.700' viraria '2700', quebrando o fullmatch.
    cleaned = re.sub(r"[^\w.,]", "", word.lower()).strip(".,")
    if not cleaned:
        return False
    if cleaned in _NUMBER_WORDS_PT:
        return True
    return bool(re.fullmatch(r"\d{1,3}([.,]\d{3})*([.,]\d+)?", cleaned))


def _is_forbidden_break(words: list[str], break_idx: int) -> bool:
    """True quando a quebra em ``break_idx`` separaria número+unidade.

    ``break_idx`` é o índice do primeiro token da linha seguinte. Proíbe:
    (a) numeral seguido de unidade ('385 milhões', 'seis metros');
    (b) 'por cento' após numeral ('oitenta por cento');
    (c) símbolo monetário seguido do valor ('R$ 2.700').
    """
    if break_idx <= 0 or break_idx >= len(words):
        return False
    prev_raw = words[break_idx - 1].strip().lower().rstrip(".,;:!?")
    prev = _clean_unit_token(words[break_idx - 1])
    nxt = _clean_unit_token(words[break_idx])
    if prev_raw in {"r$", "us$", "€", "£"}:
        return True
    if _is_numeric_token(words[break_idx - 1]) and nxt in _UNIT_WORDS_PT:
        return True
    if (
        prev == "por"
        and nxt == "cento"
        and break_idx >= 2
        and _is_numeric_token(words[break_idx - 2])
    ):
        return True
    return False


def find_balanced_n_line_split(
    words: list[str],
    measurer: FontWidthMeasurer,
    font_size: float,
    usable_width_px: float,
    max_lines: int = 2,
) -> tuple[tuple[int, ...] | None, list[str]] | None:
    """Retorna a melhor distribuição em 1..``max_lines`` linhas dentro de
    ``usable_width_px`` ou None se exceder ``max_lines`` linhas.

    Retorna (quebras, linhas): ``quebras`` é None quando cabe em 1 linha, ou
    a tupla de índices de quebra (posição do primeiro token da linha seguinte).
    Quebras entre número e unidade são proibidas (padrão v8 da abelha).
    """
    from itertools import combinations

    if not words:
        return None, []
    full_text = " ".join(words)
    if measurer.measure_text(full_text, font_size) <= usable_width_px:
        return None, [full_text]

    if len(words) < 2:
        return None

    for nlines in range(2, max_lines + 1):
        best_split: tuple[tuple[int, ...], list[str]] | None = None
        best_cost: tuple[float, float] | None = None
        for breaks in combinations(range(1, len(words)), nlines - 1):
            if any(_is_forbidden_break(words, b) for b in breaks):
                continue
            idx = [0, *breaks, len(words)]
            lines = [" ".join(words[idx[k]:idx[k + 1]]) for k in range(nlines)]
            widths = [measurer.measure_text(ln, font_size) for ln in lines]
            if max(widths) <= usable_width_px:
                cost = (max(widths), max(widths) - min(widths))
                if best_cost is None or cost < best_cost:
                    best_cost = cost
                    best_split = (tuple(breaks), lines)
        if best_split is not None:
            return best_split
    return None


def find_balanced_two_line_split(
    words: list[str],
    measurer: FontWidthMeasurer,
    font_size: float,
    usable_width_px: float,
) -> tuple[int | None, list[str]] | None:
    """Retorna a melhor distribuição em 1 ou 2 linhas dentro de ``usable_width_px`` ou None se exceder 2 linhas."""
    res = find_balanced_n_line_split(words, measurer, font_size, usable_width_px, max_lines=2)
    if res is None:
        return None
    breaks, lines = res
    if breaks is None:
        return None, lines
    return breaks[0], lines


def fit_chunk_to_two_lines(
    words: list[str],
    measurer: FontWidthMeasurer,
    base_font_size: int = ZuntoTypography.SUBTITLE_FONT_SIZE,
    min_font_size: int = ZuntoTypography.SUBTITLE_MIN_FONT_SIZE,
    usable_width_px: float | None = None,
    max_lines: int = ZuntoTypography.SUBTITLE_MAX_LINES,
) -> tuple[tuple[int, ...] | None, int]:
    """Garante enquadramento em no máximo ``max_lines`` linhas (padrão do
    Zunto, 12/12: 2): prioriza fonte padrão e usa redução controlada apenas
    em fallback.

    Sem ``usable_width_px``, usa a largura útil do padrão atual
    (1080 - MarginL 40 - MarginR 360 = 680px). O default antigo (600px,
    v8) fazia o cartão 4 do gato v7 cair para 50px sem necessidade.

    Retorna (quebras, fonte): ``quebras`` é None quando cabe em 1 linha, ou a
    tupla de índices de quebra. O nome histórico é mantido por compatibilidade.
    """
    if usable_width_px is None:
        usable_width_px = float(
            SafeZones9x16.WIDTH
            - SafeZones9x16.SUBTITLE_MARGIN_LEFT
            - SafeZones9x16.SUBTITLE_MARGIN_RIGHT
        )
    if not words:
        return None, base_font_size

    direct = find_balanced_n_line_split(words, measurer, base_font_size, usable_width_px, max_lines=max_lines)
    if direct is not None:
        return direct[0], base_font_size

    # Fallback moderado e controlado: reduz em passos de 2px até SUBTITLE_MIN_FONT_SIZE (42px)
    for cand_fs in range(base_font_size - 2, min_font_size - 1, -2):
        res = find_balanced_n_line_split(words, measurer, cand_fs, usable_width_px, max_lines=max_lines)
        if res is not None:
            return res[0], cand_fs

    # Fallback de emergência para palavra patológica extrema (> ~24 chars sem espaço): nunca corta/omite palavras
    for cand_fs in range(min_font_size - 2, _EMERGENCY_MIN_FONT_SIZE - 1, -2):
        res = find_balanced_n_line_split(words, measurer, cand_fs, usable_width_px, max_lines=max_lines)
        if res is not None:
            logger.warning(
                "Bloco extremo '%s' exigiu redução emergencial de fonte para %dpx para respeitar limite de %d linhas.",
                " ".join(words),
                cand_fs,
                max_lines,
            )
            return res[0], cand_fs

    full_text = " ".join(words)
    measured_at_emergency = max(measurer.measure_text(full_text, _EMERGENCY_MIN_FONT_SIZE), 1.0)
    if len(words) == 1:
        computed_fs = max(24, int(_EMERGENCY_MIN_FONT_SIZE * (usable_width_px / measured_at_emergency)))
        logger.warning(
            "Palavra indivisível extrema '%s' ajustada proporcionalmente para %dpx sem truncamento.",
            full_text,
            computed_fs,
        )
        return None, computed_fs

    # Para múltiplos tokens ainda excedendo no piso emergencial, escolhe o melhor ponto de quebra
    # (preferindo não separar número+unidade, padrão v8 da abelha).
    best_k = 1
    best_max_w = float("inf")
    for k in range(1, len(words)):
        if _is_forbidden_break(words, k):
            continue
        w_pair = max(
            measurer.measure_text(" ".join(words[:k]), _EMERGENCY_MIN_FONT_SIZE),
            measurer.measure_text(" ".join(words[k:]), _EMERGENCY_MIN_FONT_SIZE),
        )
        if w_pair < best_max_w:
            best_max_w = w_pair
            best_k = k
    if best_max_w == float("inf"):
        # Todas as quebras separam número+unidade: aceita a melhor quebra
        # mesmo assim (nunca corta/omite palavras).
        for k in range(1, len(words)):
            w_pair = max(
                measurer.measure_text(" ".join(words[:k]), _EMERGENCY_MIN_FONT_SIZE),
                measurer.measure_text(" ".join(words[k:]), _EMERGENCY_MIN_FONT_SIZE),
            )
            if w_pair < best_max_w:
                best_max_w = w_pair
                best_k = k
    computed_fs = max(24, int(_EMERGENCY_MIN_FONT_SIZE * (usable_width_px / max(best_max_w, 1.0))))
    logger.warning(
        "Bloco extremo '%s' ajustado para %d linhas com fonte %dpx.",
        full_text,
        max_lines,
        computed_fs,
    )
    return (best_k,), computed_fs

# Stopwords comuns em português para heurística de palavras de impacto
_PORTUGUESE_STOPWORDS: Final[set[str]] = {
    "o", "a", "os", "as", "um", "uma", "uns", "umas",
    "de", "do", "da", "dos", "das", "em", "no", "na", "nos", "nas",
    "por", "pelo", "pela", "pelos", "pelas", "com", "para", "pra", "pro",
    "sem", "sob", "sobre", "ate", "até", "ao", "aos",
    "e", "ou", "mas", "se", "que", "como", "porque", "pois", "nem",
    "eu", "tu", "ele", "ela", "nos", "nós", "eles", "elas", "me", "te", "lhe",
    "isso", "isto", "aquilo", "seu", "sua", "seus", "suas",
    "é", "foi", "ser", "sao", "são", "tem", "vai", "ter",
}
STOPWORDS: Final[set[str]] = _PORTUGUESE_STOPWORDS


def _clean_token(tok: str) -> str:
    """Normaliza token removendo pontuação periférica e aplicando lowercase."""
    return re.sub(r"^[^\w]+|[^\w]+$", "", tok.lower())


def _alnum_token(tok: str) -> str:
    """Remove toda pontuação interna e periférica para comparar hífens/contrações."""
    return re.sub(r"[^\w]", "", tok.lower())


def _interpolate_segment(
    words: list[str],
    start_sec: float,
    end_sec: float,
    total_duration: float,
) -> list[dict]:
    """Distribui um intervalo [start_sec, end_sec] proporcionalmente ao peso em caracteres."""
    clamped_start = round(min(max(0.0, start_sec), total_duration), 3)
    clamped_end = round(min(max(clamped_start, end_sec), total_duration), 3)
    span = max(0.0, clamped_end - clamped_start)
    char_counts = [max(len(w), 1) for w in words]
    total_chars = max(sum(char_counts), 1)

    cur = clamped_start
    items: list[dict] = []
    for idx, (word, count) in enumerate(zip(words, char_counts)):
        if idx == len(words) - 1:
            w_end = clamped_end
        else:
            w_end = round(min(cur + (count / total_chars) * span, clamped_end), 3)
        w_start = round(min(cur, w_end), 3)
        items.append({
            "word": word,
            "start": w_start,
            "end": w_end,
            "duration": round(max(0.0, w_end - w_start), 3),
        })
        cur = w_end
    return items


def align_words_with_timestamps(
    script_words: list[str],
    word_timestamps: list[dict] | None,
    total_duration: float,
) -> list[dict]:
    """Alinha palavras do roteiro com eventos WordBoundary de forma sequencial, monotônica e desambiguada.

    - Trata pontuações periféricas, contrações e palavras compostas por hífen (1<->N e N<->1).
    - Desambiguação no lookahead: evita stopwords curtas (<= 2 caracteres ou em STOPWORDS)
      como âncoras isoladas e exige confirmação bi-gram em repetições ou stopwords.
    - Aplica clamp estrito em [0.0, total_duration] preservando ordem monotônica.
    """
    if not script_words:
        return []

    safe_total = max(float(total_duration), 0.0)
    if not word_timestamps:
        return _interpolate_segment(script_words, 0.0, safe_total, safe_total)

    aligned: list[dict] = []
    s_idx = 0
    wb_idx = 0
    num_script = len(script_words)
    num_wb = len(word_timestamps)
    last_end = 0.0

    while s_idx < num_script:
        word = script_words[s_idx]
        c_word = _clean_token(word)
        a_word = _alnum_token(word)

        if wb_idx >= num_wb:
            remaining = _interpolate_segment(script_words[s_idx:], last_end, safe_total, safe_total)
            aligned.extend(remaining)
            break

        wb = word_timestamps[wb_idx]
        c_wb = _clean_token(str(wb.get("word", "")))
        a_wb = _alnum_token(str(wb.get("word", "")))

        # 1. Correspondência exata após stripping de pontuação
        if c_word == c_wb or (a_word and a_word == a_wb):
            raw_start = float(wb.get("start", last_end))
            raw_end = float(wb.get("end", raw_start))
            start = round(min(max(last_end, raw_start), safe_total), 3)
            end = round(min(max(start, raw_end), safe_total), 3)
            aligned.append({
                "word": word,
                "start": start,
                "end": end,
                "duration": round(max(0.0, end - start), 3),
            })
            last_end = end
            s_idx += 1
            wb_idx += 1
            continue

        # 2. Fusão 1 script word <-> N speech events (ex: "guarda-chuva" ou "d'água")
        if a_wb and a_word and len(a_word) > len(a_wb) and a_word.startswith(a_wb):
            acc = a_wb
            scan_wb = wb_idx + 1
            while scan_wb < num_wb and len(acc) < len(a_word):
                next_a = _alnum_token(str(word_timestamps[scan_wb].get("word", "")))
                if not next_a or not a_word.startswith(acc + next_a):
                    break
                acc += next_a
                scan_wb += 1
            if acc == a_word:
                raw_start = float(wb.get("start", last_end))
                raw_end = float(word_timestamps[scan_wb - 1].get("end", raw_start))
                start = round(min(max(last_end, raw_start), safe_total), 3)
                end = round(min(max(start, raw_end), safe_total), 3)
                aligned.append({
                    "word": word,
                    "start": start,
                    "end": end,
                    "duration": round(max(0.0, end - start), 3),
                })
                last_end = end
                s_idx += 1
                wb_idx = scan_wb
                continue

        # 3. Fissão N script words <-> 1 speech event
        if a_word and a_wb and len(a_wb) > len(a_word) and a_wb.startswith(a_word):
            acc_s = a_word
            scan_s = s_idx + 1
            while scan_s < num_script and len(acc_s) < len(a_wb):
                next_sa = _alnum_token(script_words[scan_s])
                if not next_sa or not a_wb.startswith(acc_s + next_sa):
                    break
                acc_s += next_sa
                scan_s += 1
            if acc_s == a_wb and scan_s > s_idx + 1:
                raw_start = float(wb.get("start", last_end))
                raw_end = float(wb.get("end", raw_start))
                start = max(last_end, min(max(0.0, raw_start), safe_total))
                end = max(start, min(raw_end, safe_total))
                seg = _interpolate_segment(script_words[s_idx:scan_s], start, end, safe_total)
                aligned.extend(seg)
                last_end = seg[-1]["end"]
                s_idx = scan_s
                wb_idx += 1
                continue

        # 4. Lookahead Resync com desambiguação de stopwords e palavras repetidas
        best_anchor: tuple[int, int] | None = None
        best_score: tuple[int, int] = (999, 999)

        max_look_s = min(4, num_script - s_idx)
        max_look_wb = min(4, num_wb - wb_idx)

        for look_s in range(0, max_look_s):
            cand_s = _clean_token(script_words[s_idx + look_s])
            if not cand_s:
                continue
            for look_wb in range(0, max_look_wb):
                if look_s == 0 and look_wb == 0:
                    continue
                cand_wb = _clean_token(str(word_timestamps[wb_idx + look_wb].get("word", "")))
                if cand_s != cand_wb:
                    continue

                is_stopword = len(cand_s) <= 2 or cand_s in STOPWORDS
                has_prev_or_next_repeat = (
                    (s_idx + look_s + 1 < num_script and _clean_token(script_words[s_idx + look_s + 1]) == cand_s)
                    or (s_idx + look_s - 1 >= s_idx and _clean_token(script_words[s_idx + look_s - 1]) == cand_s)
                    or (wb_idx + look_wb + 1 < num_wb and _clean_token(str(word_timestamps[wb_idx + look_wb + 1].get("word", ""))) == cand_s)
                )

                has_next_s = (s_idx + look_s + 1) < num_script
                has_next_wb = (wb_idx + look_wb + 1) < num_wb
                bigram_confirmed = False

                if has_next_s and has_next_wb:
                    next_s = _clean_token(script_words[s_idx + look_s + 1])
                    next_wb = _clean_token(str(word_timestamps[wb_idx + look_wb + 1].get("word", "")))
                    bigram_confirmed = bool(next_s and next_s == next_wb)
                elif (not has_next_s) and (not has_next_wb):
                    bigram_confirmed = True

                if (is_stopword or has_prev_or_next_repeat) and not bigram_confirmed:
                    continue

                # Prefere âncora confirmada por bi-gram e de menor deslocamento (look_s + look_wb)
                score = (0 if bigram_confirmed else 1, look_s + look_wb)
                if score < best_score:
                    best_score = score
                    best_anchor = (look_s, look_wb)

        if best_anchor is not None:
            look_s, look_wb = best_anchor
            if look_s == 0:
                # Evento(s) de fala espúrio(s) descartado(s) antes da palavra atual do roteiro
                wb_idx += look_wb
                continue

            target_start = min(max(last_end, float(word_timestamps[wb_idx + look_wb].get("start", last_end))), safe_total)
            if look_s == 1 and look_wb == 1:
                # Substituição direta 1<->1 (ex: numeral "400" vs "quatrocentos")
                raw_start = float(wb.get("start", last_end))
                raw_end = float(wb.get("end", raw_start))
                start = round(min(max(last_end, raw_start), target_start, safe_total), 3)
                end = round(min(max(start, min(raw_end, target_start)), safe_total), 3)
                aligned.append({
                    "word": word,
                    "start": start,
                    "end": end,
                    "duration": round(max(0.0, end - start), 3),
                })
                last_end = end
            else:
                seg = _interpolate_segment(script_words[s_idx : s_idx + look_s], last_end, target_start, safe_total)
                aligned.extend(seg)
                last_end = seg[-1]["end"]
            s_idx += look_s
            wb_idx += look_wb
            continue

        # 5. Sem âncora no lookahead: consome par local com clamp estrito
        raw_start = float(wb.get("start", last_end))
        raw_end = float(wb.get("end", raw_start))
        start = round(min(max(last_end, raw_start), safe_total), 3)
        end = round(min(max(start, raw_end), safe_total), 3)
        aligned.append({
            "word": word,
            "start": start,
            "end": end,
            "duration": round(max(0.0, end - start), 3),
        })
        last_end = end
        s_idx += 1
        wb_idx += 1

    return aligned


class SubtitleCue(BaseModel):
    """Unidade temporal de legenda compatível com a v1.0 e enriquecida para ZUNTO!."""

    start: float = Field(..., ge=0.0, description="Início do cue em segundos")
    end: float = Field(..., gt=0.0, description="Fim do cue em segundos")
    text: str = Field(..., min_length=1, description="Texto visível do bloco")
    highlight_word: str | None = Field(
        default=None,
        description="Palavra de impacto para destaque branco ZUNTO! (base amarela)",
    )
    timing_mode: str = Field(
        default="proportional_character_estimate",
        description="Modo de temporização ('proportional_character_estimate' ou 'word_timestamp_aligned')",
    )
    font_size_override: int | None = Field(
        default=None,
        description="Sobrescrita controlada de tamanho de fonte ASS (px) apenas quando o reflow não bastar",
    )


@dataclass(frozen=True)
class SubtitleJobConfig:
    """Configuração de geração e estilização do arquivo ASS (Phase 10 / Phase 13.3)."""

    script_text: str
    total_duration: float
    output_path: Path
    brand_style: str = "ZUNTO"
    max_words_per_cue: int = 12
    min_words_per_cue: int = 1
    play_res_x: int = SafeZones9x16.WIDTH
    play_res_y: int = SafeZones9x16.HEIGHT
    margin_l: int = SafeZones9x16.SUBTITLE_MARGIN_LEFT
    margin_r: int = SafeZones9x16.SUBTITLE_MARGIN_RIGHT
    margin_v: int = SafeZones9x16.SUBTITLE_MARGIN_V
    box_padding: int = 8  # Outline (borda preta) no BorderStyle=1; sem caixa
    font_size: int = ZuntoTypography.SUBTITLE_FONT_SIZE  # 58
    font_name: str = ZuntoTypography.PRIMARY_FONT  # Montserrat
    fallback_font: str = ZuntoTypography.FALLBACK_FONT  # DejaVu Sans
    resolved_font: ResolvedFont | None = None
    timing_mode: str = "proportional_character_estimate"
    word_timestamps: list[dict] | None = None
    # Cor da legenda (todo o texto). Padrão do Zunto: #FFD400.
    # No SaaS, vem do nicho escolhido (config/niches.yaml, cor_da_legenda).
    highlight_color: str = "#FFD400"
    # Cor do texto da legenda — no padrão 12/12 é a cor do nicho
    # (``highlight_color``); ``background_color`` é legado do v8 (caixa
    # preta) e não afeta mais o render, porque não há caixa.
    text_color: str = "#FFD400"
    background_color: str = "#000000"

    def __post_init__(self) -> None:
        if self.resolved_font is not None:
            object.__setattr__(self, "font_name", self.resolved_font.font_name)


def build_ass_header(config: SubtitleJobConfig | None = None) -> str:
    """Gera o cabeçalho e estilos ASS v4+ segundo a configuração e branding ZUNTO!."""
    play_res_x = config.play_res_x if config else SafeZones9x16.WIDTH
    play_res_y = config.play_res_y if config else SafeZones9x16.HEIGHT
    margin_l = config.margin_l if config else SafeZones9x16.SUBTITLE_MARGIN_LEFT
    margin_r = config.margin_r if config else SafeZones9x16.SUBTITLE_MARGIN_RIGHT
    margin_v = config.margin_v if config else SafeZones9x16.SUBTITLE_MARGIN_V
    box_padding = config.box_padding if config else 8  # borda preta 8 (12/12)
    font_size = config.font_size if config else ZuntoTypography.SUBTITLE_FONT_SIZE

    resolved = (
        config.resolved_font
        if (config is not None and config.resolved_font is not None)
        else resolve_typography_font()
    )
    font_name = resolved.font_name

    # PADRÃO DO ZUNTO (12/12, gato v7 — substitui o v8 da abelha): texto
    # TODO na cor do nicho (#FFD400 no Zunto), borda preta 8, SEM caixa
    # preta (BorderStyle=1), sem sombra, alinhado à direita junto do
    # avatar (Alignment=3, MarginR 360, base y=1660). B2: texto e cor vêm
    # do nicho (NicheLegenda/cor_da_legenda); sem nicho, valem os padrões.
    text_hex = config.text_color if config else ZuntoPalette.MASTER_YELLOW
    highlight_hex = config.highlight_color if config else ZuntoPalette.MASTER_YELLOW
    primary_color = hex_to_ass_color(text_hex)           # cor do nicho
    outline_color = hex_to_ass_color(ZuntoPalette.PURE_BLACK)  # borda preta 8
    secondary_color = hex_to_ass_color(highlight_hex)      # cor do nicho

    style_line = (
        f"Style: Default,{font_name},{font_size},"
        f"{primary_color},{secondary_color},{outline_color},{outline_color},"
        f"-1,0,0,0,100,100,0,0,1,{box_padding},0,3,{margin_l},{margin_r},{margin_v},1"
    )

    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_res_x}
PlayResY: {play_res_y}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{style_line}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


ASS_HEADER: Final[str] = build_ass_header()


def _format_cs(cs: int) -> str:
    """Formata centésimos inteiros de segundo para carimbo temporal ASS (H:MM:SS.cs)."""
    safe_cs = max(int(cs), 0)
    centis = safe_cs % 100
    total_sec = safe_cs // 100
    secs = total_sec % 60
    total_min = total_sec // 60
    mins = total_min % 60
    hours = total_min // 60
    return f"{hours}:{mins:02d}:{secs:02d}.{centis:02d}"


def _format_ass_timestamp(seconds: float) -> str:
    return _format_cs(max(int(round(seconds * 100)), 0))


def _normalize_ass_color_tag(color: str) -> str:
    cleaned = color.strip()
    return cleaned if cleaned.endswith("&") else f"{cleaned}&"


def generate_word_karaoke_dialogue_events(
    cue_words: list[dict],
    yellow_ass_color: str,
    white_ass_color: str,
    total_audio_duration: float,
    break_idx: int | None = None,
    font_size_override: int | None = None,
) -> list[str]:
    """Gera eventos Dialogue sequenciais por palavra ativa no estilo ZUNTO! Word Highlight.

    PADRÃO DO ZUNTO (12/12): todo o texto na cor do nicho — a palavra ativa
    continua sendo reemitida por evento (timing palavra a palavra), mas sem
    distinção de cor: o chamador passa a cor do nicho nos dois parâmetros
    (``yellow_ass_color`` e ``white_ass_color``). Os nomes dos parâmetros
    são legado do v8 (amarelo sobre branco) e mantidos por compatibilidade.

    Invariantes:
    1. Exclusividade estrita: apenas a palavra ativa recebe a cor de
       destaque, e as demais permanecem/retornam à cor base (sem tags \\k/\\kf).
    2. Piso visual de 50ms sem sobreposição (end_i <= start_{i+1}) e sem propagar drift
       cumulativo; a sincronização acústica real prevalece se a janela < 50ms.
    3. Pausas intra-bloco curtas (<= 120ms) estendem a palavra ativa; pausas longas
       (> 120ms) emitem evento neutro contíguo na cor base.
    4. Contiguidade inteira em centésimos: event[k].end_cs == event[k+1].start_cs.
    """
    if not cue_words:
        return []

    safe_total = max(float(total_audio_duration), 0.0)
    yellow_tag = _normalize_ass_color_tag(yellow_ass_color)
    white_tag = _normalize_ass_color_tag(white_ass_color)
    num_words = len(cue_words)

    calibrated_words: list[dict] = []
    for i in range(num_words):
        raw_start = float(cue_words[i].get("start", 0.0))
        raw_end = float(cue_words[i].get("end", raw_start))
        start_i = min(max(0.0, raw_start), safe_total)
        end_i = min(max(start_i, raw_end), safe_total)

        if i + 1 < num_words:
            next_start = min(max(start_i, float(cue_words[i + 1].get("start", safe_total))), safe_total)
        else:
            next_start = safe_total

        available = max(0.0, next_start - start_i)
        if available < 0.05:
            effective_end = min(next_start, safe_total)
        else:
            effective_end = min(max(end_i, start_i + 0.05), next_start, safe_total)

        calibrated_words.append({
            "word": sanitize_ass_text(str(cue_words[i].get("word", ""))),
            "start": start_i,
            "end": effective_end,
            "duration": round(max(0.0, effective_end - start_i), 3),
        })

    sanitized_words = [w["word"] for w in calibrated_words]
    fs_prefix = f"{{\\fs{int(font_size_override)}}}" if font_size_override is not None else ""
    neutral_text = f"{fs_prefix}{_join_tokens_with_line_break(sanitized_words, break_idx)}"
    start_cs_list = [max(int(round(w["start"] * 100)), 0) for w in calibrated_words]
    end_cs_list = [max(int(round(w["end"] * 100)), start_cs_list[idx]) for idx, w in enumerate(calibrated_words)]

    dialogues: list[str] = []
    for i in range(num_words):
        start_cs = start_cs_list[i]
        end_cs = end_cs_list[i]

        if i + 1 < num_words:
            next_start_cs = start_cs_list[i + 1]
            # Garante invariante de não-sobreposição também após arredondamento em centésimos
            end_cs = min(max(start_cs, end_cs), next_start_cs)
            gap_cs = max(0, next_start_cs - end_cs)
        else:
            next_start_cs = end_cs
            gap_cs = 0

        if 0 < gap_cs <= 12:
            end_cs = next_start_cs

        formatted_tokens: list[str] = []
        for j, token in enumerate(sanitized_words):
            if j == i:
                formatted_tokens.append(f"{{\\c{yellow_tag}}}{token}{{\\c{white_tag}}}")
            else:
                formatted_tokens.append(token)
        dialogue_text = f"{fs_prefix}{_join_tokens_with_line_break(formatted_tokens, break_idx)}"

        dialogues.append(
            f"Dialogue: 0,{_format_cs(start_cs)},{_format_cs(end_cs)},Default,,0,0,0,,{dialogue_text}"
        )

        if gap_cs > 12:
            dialogues.append(
                f"Dialogue: 0,{_format_cs(end_cs)},{_format_cs(next_start_cs)},Default,,0,0,0,,{neutral_text}"
            )

    return dialogues


def sanitize_ass_text(text: str) -> str:
    """Sanitiza o texto eliminando colisões com delimitadores de controle ASS.

    Substitui '{' por '(' e '}' por ')' para impedir injeção acidental no libass.
    Normaliza quebras de linha para '\\N'.
    """
    safe = text.replace("{", "(").replace("}", ")")
    safe = safe.replace("\r\n", "\\N").replace("\n", "\\N").replace("\r", "\\N")
    return safe


def select_highlight_word(words: list[str]) -> str | None:
    """Heurística para seleção da palavra de destaque de maior impacto semântico."""
    clean_words = [re.sub(r"[^\wáéíóúâêîôûãõçÁÉÍÓÚÂÊÎÔÛÃÕÇ]", "", w) for w in words]
    candidates = [
        w for w in clean_words
        if len(w) >= 4 and w.lower() not in _PORTUGUESE_STOPWORDS
    ]
    if candidates:
        return candidates[0]
    valid = [w for w in clean_words if w]
    return max(valid, key=len) if valid else None


def format_ass_dialogue_line(
    cue: SubtitleCue,
    highlight_color: str | None = None,
    base_color: str | None = None,
) -> str:
    """Formata a linha Dialogue com escape blindado e tratamento seguro de \\N.

    Padrão do Zunto (12/12): todo o texto na cor do nicho — quando a cor
    base é igual à de destaque (o caso de produção), a linha sai em texto
    puro, sem tags \\c (como o .ass do gato v7). O destaque de uma palavra
    numa cor diferente só acontece quando base e destaque diferem
    (compatibilidade com o layout antigo); nesse caso o fechamento usa a
    cor base e nunca vaza para as palavras seguintes.
    """
    sanitized = sanitize_ass_text(cue.text)
    start_str = _format_ass_timestamp(cue.start)
    end_str = _format_ass_timestamp(cue.end)

    highlight_hex = highlight_color or ZuntoPalette.MASTER_YELLOW
    base_hex = base_color or highlight_hex
    if highlight_hex.lower() == base_hex.lower():
        formatted_text = sanitized
    else:
        highlight_ass = hex_to_ass_color(highlight_hex)
        base_ass = hex_to_ass_color(base_hex)
        # Trata \\N como separador de palavras antes de select_highlight_word para evitar aglutinação
        words_for_highlight = [w for w in sanitized.replace("\\N", " ").split() if w]
        highlight = cue.highlight_word or select_highlight_word(words_for_highlight)
        if highlight:
            pattern = re.compile(rf"\b({re.escape(highlight)})\b", re.IGNORECASE)
            ass_lines = sanitized.split("\\N")
            replaced = False
            formatted_lines: list[str] = []
            for seg in ass_lines:
                if not replaced and pattern.search(seg):
                    seg = pattern.sub(rf"{{\\c{highlight_ass}}}\1{{\\c{base_ass}}}", seg, count=1)
                    replaced = True
                formatted_lines.append(seg)
            formatted_text = "\\N".join(formatted_lines)
        else:
            formatted_text = sanitized

    if cue.font_size_override is not None:
        formatted_text = f"{{\\fs{int(cue.font_size_override)}}}{formatted_text}"

    return f"Dialogue: 0,{start_str},{end_str},Default,,0,0,0,,{formatted_text}"


def _segment_words_into_chunks(
    words: list[str],
    min_words: int = 1,
    max_words: int = 12,
    *,
    usable_width_px: float | None = None,
    font_size: int = ZuntoTypography.SUBTITLE_FONT_SIZE,
    measurer: FontWidthMeasurer | None = None,
) -> list[list[str]]:
    """Segmenta palavras do roteiro em blocos por frase (padrão v8 da abelha:
    um cartão por frase, até ``SUBTITLE_MAX_LINES`` linhas), sensível à pontuação.

    Uma frase nunca é dividida por limite de palavras quando cabe em
    ``SUBTITLE_MAX_LINES`` linhas; frases longas demais dividem-se em pausas
    (, ; :) ou no teto de ``max_words`` palavras."""
    width_aware = usable_width_px is not None and measurer is not None

    def _fits_lines(candidate_words: list[str]) -> bool:
        if not width_aware or measurer is None or usable_width_px is None:
            return True
        return find_balanced_n_line_split(
            candidate_words, measurer, font_size, usable_width_px,
            max_lines=ZuntoTypography.SUBTITLE_MAX_LINES,
        ) is not None

    chunks: list[list[str]] = []
    current_chunk: list[str] = []

    for i, word in enumerate(words):
        if current_chunk and not _fits_lines(current_chunk + [word]):
            chunks.append(current_chunk)
            current_chunk = [word]
        else:
            current_chunk.append(word)

        has_strong_punct = bool(re.search(r"[.!?]+$", word))
        words_left = len(words) - (i + 1)

        # Fronteira dura de frase: palavra com . ! ? fecha o cartão na hora,
        # mesmo que curto — nenhum cartão pode conter o fim de uma frase e o
        # começo da seguinte (ex.: "açúcar Eles", "depois É surreal").
        if has_strong_punct:
            chunks.append(current_chunk)
            current_chunk = []
            continue

        if words_left == 0:
            break

        next_word = words[i + 1]
        next_has_strong = bool(re.search(r"[.!?]+$", next_word))

        # Padrão v8 da abelha: um cartão por frase. Vírgula NÃO divide o
        # cartão — só o teto de max_words ou o limite de 2 linhas dividem
        # uma frase longa demais.
        if len(current_chunk) >= max_words:
            if (
                next_has_strong
                and len(current_chunk) < max_words + 2
                and _fits_lines(current_chunk + [next_word])
            ):
                continue
            chunks.append(current_chunk)
            current_chunk = []

    if current_chunk:
        if len(current_chunk) < min_words and chunks:
            # Nunca fundir o cartão final com o anterior se o anterior
            # termina uma frase — a fusão cruzaria a fronteira de frase.
            prev_ends_sentence = bool(re.search(r"[.!?]+$", chunks[-1][-1]))
            if (
                not prev_ends_sentence
                and len(chunks[-1]) + len(current_chunk) <= max_words + 2
                and _fits_lines(chunks[-1] + current_chunk)
            ):
                chunks[-1].extend(current_chunk)
            else:
                chunks.append(current_chunk)
        else:
            chunks.append(current_chunk)

    return chunks if chunks else [words]


def split_script_into_cues(
    script_text: str,
    total_duration: float,
    min_words: int = 1,
    max_words: int = 12,
    word_timestamps: list[dict] | None = None,
    *,
    usable_width_px: float | None = None,
    font_size: int = ZuntoTypography.SUBTITLE_FONT_SIZE,
    measurer: FontWidthMeasurer | None = None,
) -> list[SubtitleCue]:
    """Segmenta o roteiro em blocos sintáticos naturais e aloca duração proporcional.

    - Respeita pausas fortes (. ! ?) e pausas moderadas (, ; :) mantendo um cartão
      por frase (até ``SUBTITLE_MAX_LINES`` linhas, padrão v8 da abelha).
    - Distribui o tempo proporcionalmente ao peso de caracteres e pausas (D-02).
    - Assegura contiguidade sequencial estrita sem sobreposições ou gaps.
    - Suporta word_timestamps opcionais quando disponíveis.
    """
    words = [w.strip() for w in script_text.replace("\n", " ").split() if w.strip()]
    if not words:
        return [
            SubtitleCue(
                start=0.0,
                end=max(round(total_duration, 2), 1.0),
                text="...",
                timing_mode="proportional_character_estimate",
            )
        ]

    # 1. Segmentação em blocos rítmicos orientados a pontuação e limite horizontal de 2 linhas
    chunks = _segment_words_into_chunks(
        words,
        min_words=min_words,
        max_words=max_words,
        usable_width_px=usable_width_px,
        font_size=font_size,
        measurer=measurer,
    )

    # 2. Alinhamento temporal com word_timestamps (quando disponível)
    if word_timestamps:
        aligned_ts = (
            word_timestamps
            if len(word_timestamps) >= len(words)
            else align_words_with_timestamps(words, word_timestamps, total_duration=total_duration)
        )
        logger.info(
            "Alinhando cues com word timestamps explícitos (timing_mode='word_timestamp_aligned')"
        )
        cues: list[SubtitleCue] = []
        word_idx = 0
        current_start = 0.0

        for chunk_idx, chunk in enumerate(chunks):
            chunk_len = len(chunk)
            chunk_ts = aligned_ts[word_idx : word_idx + chunk_len]
            word_idx += chunk_len

            start = float(chunk_ts[0].get("start", current_start))
            end = float(chunk_ts[-1].get("end", start + 1.0))

            # Manter contiguidade estrita
            start = round(max(start, current_start), 2)
            if chunk_idx == len(chunks) - 1:
                end = round(max(end, total_duration), 2)
            else:
                end = round(max(end, start + 0.5), 2)

            cues.append(
                SubtitleCue(
                    start=start,
                    end=end,
                    text=" ".join(chunk),
                    timing_mode="word_timestamp_aligned",
                )
            )
            current_start = end
        return cues

    # 3. Fallback: Temporização proporcional por caracteres e pausas
    logger.info(
        "Calculando temporização proporcional por caracteres para %d cues (timing_mode='proportional_character_estimate')",
        len(chunks),
    )

    weights: list[float] = []
    for chunk in chunks:
        chunk_text = " ".join(chunk)
        commas = chunk_text.count(",") + chunk_text.count(";") + chunk_text.count(":")
        periods = chunk_text.count(".") + chunk_text.count("!") + chunk_text.count("?")
        w = float(len(chunk_text) + (commas * 4) + (periods * 7))
        weights.append(max(w, 1.0))

    total_weight = sum(weights)
    # Padrão v8 da abelha (regra mantida): tempo mínimo de 0,9s por cartão de legenda.
    min_cue_dur = 0.9

    if total_duration >= len(chunks) * min_cue_dur:
        remaining_duration = total_duration - (len(chunks) * min_cue_dur)
        durations = [
            min_cue_dur + ((w / total_weight) * remaining_duration) for w in weights
        ]
    else:
        durations = [(w / total_weight) * total_duration for w in weights]

    cues = []
    current_time = 0.0
    for i, (chunk, dur) in enumerate(zip(chunks, durations)):
        is_last = i == len(chunks) - 1
        start = round(current_time, 2)
        if is_last:
            end = round(total_duration, 2)
        else:
            end = round(current_time + dur, 2)

        if end <= start:
            end = round(start + 0.5, 2)

        cues.append(
            SubtitleCue(
                start=start,
                end=end,
                text=" ".join(chunk),
                timing_mode="proportional_character_estimate",
            )
        )
        current_time = end

    return cues


def build_cues_from_script(
    script_text: str, total_duration: float, max_words_per_cue: int = 6
) -> list[SubtitleCue]:
    """Constrói cues de legendas delegando para split_script_into_cues (v1.0 compatível)."""
    min_words = max(2, max_words_per_cue // 2)
    return split_script_into_cues(
        script_text=script_text,
        total_duration=total_duration,
        min_words=min_words,
        max_words=max_words_per_cue,
    )


def write_ass_subtitles(
    cues: list[SubtitleCue], output_path: Path, highlight_color: str | None = None
) -> Path:
    """Grava arquivo ASS v4+ estruturado segundo o branding ZUNTO!."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # Padrão 12/12: o texto é TODO na cor do nicho — text_color acompanha
    # highlight_color; sem cor explícita, vale o amarelo do Zunto.
    niche_color = highlight_color or ZuntoPalette.MASTER_YELLOW
    header = build_ass_header(
        SubtitleJobConfig(
            script_text="",
            total_duration=0.0,
            output_path=output_path,
            highlight_color=niche_color,
            text_color=niche_color,
        )
        if highlight_color
        else None
    )
    lines = [header.rstrip()]
    for cue in cues:
        lines.append(format_ass_dialogue_line(cue, highlight_color=highlight_color))
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path


def generate_subtitles(config: SubtitleJobConfig) -> Path:
    """Gera o arquivo de legendas .ass estruturado a partir da configuração de job com limite global de 2 linhas."""
    config.output_path.parent.mkdir(parents=True, exist_ok=True)
    resolved_font = (
        config.resolved_font
        if config.resolved_font is not None
        else resolve_typography_font()
    )
    header = build_ass_header(config)
    lines = [header.rstrip()]

    measurer = FontWidthMeasurer(font_path=resolved_font.font_path)
    available_box_width = max(float(config.play_res_x - config.margin_l - config.margin_r), 120.0)
    usable_width_px = available_box_width * _SUBTITLE_USABLE_WIDTH_SAFETY_FACTOR

    words = [w.strip() for w in config.script_text.replace("\n", " ").split() if w.strip()]
    if words and config.word_timestamps:
        aligned_words = align_words_with_timestamps(
            words,
            config.word_timestamps,
            total_duration=config.total_duration,
        )
        chunks = _segment_words_into_chunks(
            words,
            min_words=config.min_words_per_cue,
            max_words=config.max_words_per_cue,
            usable_width_px=usable_width_px,
            font_size=config.font_size,
            measurer=measurer,
        )
        # Padrão do Zunto (12/12): todo o texto na cor do nicho — a palavra
        # ativa NÃO muda de cor; os dois parâmetros recebem a cor do nicho
        # e o karaokê vira só timing palavra a palavra, sem destaque.
        niche_ass = hex_to_ass_color(config.highlight_color)

        word_offset = 0
        for chunk in chunks:
            chunk_len = len(chunk)
            cue_words = aligned_words[word_offset : word_offset + chunk_len]
            word_offset += chunk_len
            break_idx, eff_fs = fit_chunk_to_two_lines(
                chunk,
                measurer,
                base_font_size=config.font_size,
                min_font_size=ZuntoTypography.SUBTITLE_MIN_FONT_SIZE,
                usable_width_px=usable_width_px,
            )
            lines.extend(
                generate_word_karaoke_dialogue_events(
                    cue_words=cue_words,
                    yellow_ass_color=niche_ass,
                    white_ass_color=niche_ass,
                    total_audio_duration=config.total_duration,
                    break_idx=break_idx,
                    font_size_override=(eff_fs if eff_fs != config.font_size else None),
                )
            )
    else:
        cues = split_script_into_cues(
            script_text=config.script_text,
            total_duration=config.total_duration,
            min_words=config.min_words_per_cue,
            max_words=config.max_words_per_cue,
            word_timestamps=config.word_timestamps,
            usable_width_px=usable_width_px,
            font_size=config.font_size,
            measurer=measurer,
        )
        for cue in cues:
            cue_tokens = [w for w in cue.text.replace("\\N", " ").split() if w]
            break_idx, eff_fs = fit_chunk_to_two_lines(
                cue_tokens,
                measurer,
                base_font_size=config.font_size,
                min_font_size=ZuntoTypography.SUBTITLE_MIN_FONT_SIZE,
                usable_width_px=usable_width_px,
            )
            fitted_cue = cue.model_copy(
                update={
                    "text": _join_tokens_with_line_break(cue_tokens, break_idx),
                    "font_size_override": (eff_fs if eff_fs != config.font_size else None),
                }
            )
            lines.append(
                format_ass_dialogue_line(fitted_cue, highlight_color=config.highlight_color)
            )

    config.output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return config.output_path


# Overlay de gancho/CTA (opt-in explícito, NÃO usado pelo caminho padrão de
# produção): gancho em texto já no primeiro quadro e CTA como pergunta por
# no máximo 3s na tela. Ambos usam o estilo "Overlay" (topo, amarelo
# #FFD400 sobre caixa preta sólida, sem sombra) sobre o vídeo, sem tocar
# nas legendas palavra-por-palavra do rodapé.
# PADRÃO DO ZUNTO: SEM caixa de gancho no topo — a legenda
# embaixo carrega a pergunta desde o primeiro cartão e o CTA é o cartão
# final da legenda. StudioService.produce NÃO passa hook/cta para o render;
# add_overlay_events continua disponível apenas para uso explícito.
# Geometria do overlay quando usado: gancho topo na caixa x=120-840,
# y=292-462 (MarginV=292 a partir do topo, Alignment=8), fonte 64px,
# máx 2 linhas, visível no primeiro quadro, com o texto da pergunta completa.
OVERLAY_STYLE_NAME: str = "Overlay"
OVERLAY_FONT_SIZE: int = 64
OVERLAY_MIN_FONT_SIZE: int = ZuntoTypography.SUBTITLE_MIN_FONT_SIZE  # 42
OVERLAY_ALIGNMENT: int = 8  # topo centralizado
OVERLAY_MARGIN_L: int = 120
OVERLAY_MARGIN_R: int = 240
OVERLAY_MARGIN_V: int = 292  # 292px do topo, dentro da área segura master (240–1248)
OVERLAY_HOOK_SECONDS: float = 2.0
OVERLAY_CTA_SECONDS: float = 3.0


def _overlay_style_line(font_name: str) -> str:
    """Linha Style do overlay (mesmo formato do Default, topo + amarelo #FFD400, caixa preta sólida)."""
    yellow = hex_to_ass_color(ZuntoPalette.MASTER_YELLOW)
    white = hex_to_ass_color(ZuntoPalette.PURE_WHITE)
    black = hex_to_ass_color(ZuntoPalette.PURE_BLACK, alpha_hex=_SUBTITLE_BOX_ALPHA_HEX)
    return (
        f"Style: {OVERLAY_STYLE_NAME},{font_name},{OVERLAY_FONT_SIZE},"
        f"{yellow},{white},{black},{black},"
        f"-1,0,0,0,100,100,0,0,3,16,0,{OVERLAY_ALIGNMENT},"
        f"{OVERLAY_MARGIN_L},{OVERLAY_MARGIN_R},{OVERLAY_MARGIN_V},1"
    )


def _fit_overlay_text(
    text: str,
    measurer: FontWidthMeasurer,
) -> tuple[str, int | None]:
    """Quebra o texto do overlay em no máximo 2 linhas dentro da área segura.

    Retorna (texto ASS com \\N, font_size_override ou None). A largura útil é
    a caixa do overlay (1080 - 120 - 240) com o mesmo fator de segurança das
    legendas, para a borda direita nunca passar de x=840.
    """
    words = [w.strip() for w in text.replace("\n", " ").split() if w.strip()]
    if not words:
        return "", None
    usable_width_px = (SafeZones9x16.WIDTH - OVERLAY_MARGIN_L - OVERLAY_MARGIN_R) * _SUBTITLE_USABLE_WIDTH_SAFETY_FACTOR
    break_idx, eff_fs = fit_chunk_to_two_lines(
        words,
        measurer,
        base_font_size=OVERLAY_FONT_SIZE,
        min_font_size=OVERLAY_MIN_FONT_SIZE,
        usable_width_px=usable_width_px,
        max_lines=2,  # gancho/CTA no topo: 2 linhas, como antes
    )
    fitted = _join_tokens_with_line_break(words, break_idx)
    override = eff_fs if eff_fs != OVERLAY_FONT_SIZE else None
    return fitted, override


def add_overlay_events(
    ass_text: str,
    hook_text: str | None,
    cta_text: str | None,
    total_duration: float,
    hook_seconds: float = OVERLAY_HOOK_SECONDS,
    cta_seconds: float = OVERLAY_CTA_SECONDS,
    resolved_font: ResolvedFont | None = None,
) -> str:
    """Devolve o ASS acrescido do estilo Overlay e dos eventos de gancho/CTA.

    Gancho: do quadro zero por ``hook_seconds``. CTA: os últimos
    ``cta_seconds`` do vídeo (no máximo 3s na tela). Sem gancho nem CTA,
    devolve o texto intacto. O texto é sanitizado e quebrado em no máximo
    2 linhas dentro da área segura.
    """
    hook = (hook_text or "").strip()
    cta = (cta_text or "").strip()
    if not hook and not cta:
        return ass_text
    total = max(float(total_duration), 0.0)

    resolved = resolved_font or resolve_typography_font()
    measurer = FontWidthMeasurer(font_path=resolved.font_path)
    style_line = _overlay_style_line(resolved.font_name)

    lines = ass_text.splitlines()
    inserted_style = False
    for idx, line in enumerate(lines):
        if line.startswith("Style: Default,"):
            lines.insert(idx + 1, style_line)
            inserted_style = True
            break
    if not inserted_style:
        for idx, line in enumerate(lines):
            if line.startswith("Format: Name, Fontname,"):
                lines.insert(idx + 1, style_line)
                inserted_style = True
                break
    if not inserted_style:
        return ass_text

    events: list[str] = []
    if hook:
        fitted, override = _fit_overlay_text(hook, measurer)
        text = sanitize_ass_text(fitted)
        if override is not None:
            text = f"{{\\fs{int(override)}}}{text}"
        events.append(
            f"Dialogue: 0,{_format_ass_timestamp(0.0)},{_format_ass_timestamp(hook_seconds)},"
            f"{OVERLAY_STYLE_NAME},,0,0,0,,{text}"
        )
    if cta:
        fitted, override = _fit_overlay_text(cta, measurer)
        text = sanitize_ass_text(fitted)
        if override is not None:
            text = f"{{\\fs{int(override)}}}{text}"
        cta_start = max(0.0, total - cta_seconds)
        events.append(
            f"Dialogue: 0,{_format_ass_timestamp(cta_start)},{_format_ass_timestamp(total)},"
            f"{OVERLAY_STYLE_NAME},,0,0,0,,{text}"
        )
    return "\n".join(lines + events) + "\n"
