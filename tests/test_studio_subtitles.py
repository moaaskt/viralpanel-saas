from pathlib import Path
import pytest

from viralpanel.branding import (
    ResolvedFont,
    SafeZones9x16,
    ZuntoPalette,
    ZuntoTypography,
    hex_to_ass_color,
    resolve_typography_font,
)
from viralpanel.studio.subtitles import (
    FontWidthMeasurer,
    SubtitleCue,
    SubtitleJobConfig,
    _load_ttf_horizontal_metrics,
    _segment_words_into_chunks,
    add_overlay_events,
    align_words_with_timestamps,
    build_ass_header,
    build_cues_from_script,
    find_balanced_n_line_split,
    find_balanced_two_line_split,
    fit_chunk_to_two_lines,
    format_ass_dialogue_line,
    generate_subtitles,
    generate_word_karaoke_dialogue_events,
    sanitize_ass_text,
    select_highlight_word,
    split_script_into_cues,
    write_ass_subtitles,
)


def test_subtitle_job_config_defaults(tmp_path: Path):
    """Testa instanciação de SubtitleJobConfig com valores padrão ZUNTO!."""
    out = tmp_path / "captions.ass"
    config = SubtitleJobConfig(
        script_text="Texto do roteiro de alta retenção.",
        total_duration=5.0,
        output_path=out,
    )
    assert config.brand_style == "ZUNTO"
    assert config.max_words_per_cue == 12
    assert config.min_words_per_cue == 1
    assert config.margin_l == SafeZones9x16.SUBTITLE_MARGIN_LEFT  # 40
    assert config.margin_l == 40
    assert config.margin_r == SafeZones9x16.SUBTITLE_MARGIN_RIGHT  # 360
    assert config.margin_r == 360
    assert config.margin_v == SafeZones9x16.SUBTITLE_MARGIN_V  # 260
    assert config.margin_v == 260
    assert config.resolved_font is None
    assert config.box_padding == 8
    assert config.font_size == ZuntoTypography.SUBTITLE_FONT_SIZE  # 58
    assert config.font_name == ZuntoTypography.PRIMARY_FONT  # Montserrat
    assert config.play_res_x == 1080
    assert config.play_res_y == 1920
    assert config.timing_mode == "proportional_character_estimate"


def test_ass_header_zunto_style():
    """Valida que o cabeçalho ASS possui BorderStyle=1, margens (40,360,260) e cores do padrão do Zunto (12/12): texto todo na cor do nicho (amarelo #FFD400), borda preta 8, sem caixa, alinhado à direita junto do avatar."""
    header = build_ass_header()

    assert "PlayResX: 1080" in header
    assert "PlayResY: 1920" in header
    assert "[V4+ Styles]" in header

    # Cores esperadas convertidas de branding.py
    expected_primary = hex_to_ass_color(ZuntoPalette.MASTER_YELLOW)  # &H0000D4FF&
    expected_secondary = hex_to_ass_color(ZuntoPalette.MASTER_YELLOW)  # &H0000D4FF&
    expected_outline = hex_to_ass_color(ZuntoPalette.PURE_BLACK)  # &H00000000&

    assert expected_primary == "&H0000D4FF&"
    assert expected_secondary == "&H0000D4FF&"
    assert expected_outline == "&H00000000&"

    # Verificar linha Style
    style_lines = [line for line in header.splitlines() if line.startswith("Style: Default")]
    assert len(style_lines) == 1
    style = style_lines[0]

    # Style: Default,Montserrat,58,&H0000D4FF&,&H0000D4FF&,&H00000000&,&H00000000&,-1,0,0,0,100,100,0,0,1,8,0,3,40,360,260,1
    tokens = style.replace("Style: ", "").split(",")
    assert tokens[0] == "Default"
    assert tokens[2] == "58"
    assert tokens[3] == expected_primary
    assert tokens[4] == expected_secondary
    assert tokens[5] == expected_outline
    assert tokens[6] == expected_outline
    assert tokens[15] == "1"  # BorderStyle=1 (borda, sem caixa)
    assert tokens[16] == "8"  # Outline=8 (borda preta)
    assert tokens[17] == "0"  # Shadow=0
    assert tokens[18] == "3"  # Alignment=3 (Bottom-right, junto do avatar)
    assert tokens[19] == "40"  # MarginL=40
    assert tokens[20] == "360"  # MarginR=360
    assert tokens[21] == "260"  # MarginV=260


def test_generate_subtitles_tracer_end_to_end(tmp_path: Path):
    """Teste tracer ponta a ponta gerando arquivo ASS válido em disco com estilo ZUNTO!."""
    out_file = tmp_path / "subtitles_zunto.ass"
    config = SubtitleJobConfig(
        script_text="Pare de procrastinar agora mesmo.",
        total_duration=3.0,
        output_path=out_file,
    )

    result_path = generate_subtitles(config)
    assert result_path == out_file
    assert out_file.exists()

    content = out_file.read_text(encoding="utf-8")
    assert "[Script Info]" in content
    assert "PlayResX: 1080" in content
    assert "PlayResY: 1920" in content
    assert "[V4+ Styles]" in content
    assert "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV" in content
    assert (
        f",1,8,0,3,{SafeZones9x16.SUBTITLE_MARGIN_LEFT},"
        f"{SafeZones9x16.SUBTITLE_MARGIN_RIGHT},{SafeZones9x16.SUBTITLE_MARGIN_V},1"
    ) in content
    assert ",1,8,0,3,40,360,260,1" in content
    assert "Dialogue: 0," in content


def test_cue_chunking_punctuation_aware():
    """Valida segmentação por frase (padrão v8 da abelha): um cartão por frase,
    nunca juntando fim de frase com começo da próxima; vírgula não divide o cartão."""
    script = "Pare de esperar o momento ideal. Comece agora, mesmo sem motivação, e veja o resultado!"
    cues = split_script_into_cues(script, total_duration=8.0)

    assert len(cues) == 2
    assert cues[0].text == "Pare de esperar o momento ideal."
    assert cues[1].text == "Comece agora, mesmo sem motivação, e veja o resultado!"
    for cue in cues:
        word_count = len(cue.text.split())
        # Um cartão por frase: até 12 palavras (frase longa cabe em 2 linhas a 44px)
        assert 1 <= word_count <= 12, f"Cue fora do intervalo: {cue.text!r}"

    # O texto concatenado deve conter todo o roteiro original
    reconstructed = " ".join(c.text for c in cues)
    for word in ["esperar", "ideal.", "Comece", "motivação,", "resultado!"]:
        assert word in reconstructed
    # Nenhum cartão junta o fim de uma frase com o começo da seguinte
    assert all("ideal." not in c.text or "Comece" not in c.text for c in cues)


def test_chunking_never_joins_end_of_sentence_with_next_sentence():
    """Regressão (abelha v5): nenhum cartão pode conter o fim de uma frase e o
    começo da seguinte — a v5 juntava 'açúcar Eles' e 'depois É surreal'
    porque a fusão de cartões curtos cruzava a fronteira de frase."""
    words = (
        "Cientistas de Cambridge provaram isso usando água com açúcar. "
        "Eles mostraram várias imagens de pessoas para os insetos. "
        "A abelha junta linhas e pontos para memorizar a imagem. "
        "Elas acertaram o rosto em mais de oitenta por cento dos testes. "
        "O mais incrível é que lembravam da pessoa dois dias depois. "
        "É surreal pensar no poder da memória de uma abelha. "
        "E você reconheceria a mesma abelha se visse ela de novo?"
    ).split()
    chunks = _segment_words_into_chunks(words, min_words=3, max_words=5)
    assert len(chunks) >= 7  # ao menos um cartão por frase
    joined = [
        " ".join(c)
        for c in chunks
        if ("açúcar." in c and "Eles" in c)
        or ("insetos." in c and "A" in c)
        or ("imagem." in c and "Elas" in c)
        or ("testes." in c and "O" in c)
        or ("depois." in c and "É" in c)
        or ("abelha." in c and "E" in c)
    ]
    assert joined == [], f"cartões juntando frases: {joined}"
    # Cada frase termina exatamente no fim de um cartão
    flat_ends = [c[-1] for c in chunks]
    for end in ["açúcar.", "insetos.", "imagem.", "testes.", "depois.", "abelha.", "novo?"]:
        assert end in flat_ends, f"fim de frase {end!r} não fecha um cartão: {chunks}"


def test_proportional_timing_allocation():
    """Valida alocação de tempo proporcional ao peso de caracteres e pausas."""
    # Frase 1: curta (10 chars, 1 ponto)
    # Frase 2: longa (58 chars, 1 vírgula, 1 ponto)
    script = "Comece já. A disciplina diária supera a motivação temporária de qualquer pessoa."
    cues = split_script_into_cues(script, total_duration=7.0, min_words=2, max_words=6)

    assert len(cues) >= 2
    # O primeiro cue é curto ("Comece já.")
    # Os cues subsequentes são mais longos
    cue_first = cues[0]
    cue_last = cues[-1]

    dur_first = cue_first.end - cue_first.start
    dur_last = cue_last.end - cue_last.start

    assert dur_first >= 0.9  # Piso mínimo (padrão v8, regra mantida: 0,9s por cartão)
    assert dur_last > dur_first, f"Cue mais longo deve ter mais tempo: {dur_last} vs {dur_first}"


def test_temporal_contiguity_and_no_overlaps():
    """Valida contiguidade temporal estrita sem sobreposições e sem gaps."""
    script = (
        "Você não precisa de mais tempo. Precisa de foco implacável. "
        "A cada minuto perdido, sua concorrência dá mais um passo à frente."
    )
    total_duration = 9.4
    cues = split_script_into_cues(script, total_duration=total_duration, min_words=3, max_words=5)

    assert len(cues) > 1
    assert cues[0].start == 0.0

    for i in range(len(cues)):
        assert cues[i].start < cues[i].end, f"Cue {i} inválido: start >= end"
        if i > 0:
            # Contiguidade estrita sem gaps nem overlaps
            assert cues[i].start == pytest.approx(cues[i - 1].end, abs=1e-2)
            assert cues[i - 1].end <= cues[i].start

    assert cues[-1].end == pytest.approx(total_duration, abs=1e-2)


def test_timing_mode_metadata_and_word_timestamps():
    """Valida metadados de timing_mode com fallback heurístico e word timestamps."""
    script = "Aja agora mesmo."

    # Cenário 1: Fallback heurístico proporcional
    cues_heur = split_script_into_cues(script, total_duration=3.0)
    assert all(c.timing_mode == "proportional_character_estimate" for c in cues_heur)

    # Cenário 2: Word timestamps fornecidos explicitamente
    w_timestamps = [
        {"word": "Aja", "start": 0.2, "end": 0.8},
        {"word": "agora", "start": 0.85, "end": 1.6},
        {"word": "mesmo.", "start": 1.65, "end": 2.8},
    ]
    cues_aligned = split_script_into_cues(
        script,
        total_duration=3.0,
        word_timestamps=w_timestamps,
    )
    assert all(c.timing_mode == "word_timestamp_aligned" for c in cues_aligned)
    assert cues_aligned[0].start == pytest.approx(0.2, abs=0.05)
    assert cues_aligned[-1].end == pytest.approx(3.0, abs=0.05)


def test_build_cues_from_script_backwards_compatibility():
    """Valida que build_cues_from_script preserva compatibilidade delegando com sucesso."""
    cues = build_cues_from_script(
        "Foco diário constrói resultados duradouros.",
        total_duration=4.5,
        max_words_per_cue=5,
    )
    assert isinstance(cues, list)
    assert len(cues) >= 1
    assert all(isinstance(c, SubtitleCue) for c in cues)
    assert cues[0].start == 0.0
    assert cues[-1].end == pytest.approx(4.5, abs=0.05)


def test_ass_sanitization_brackets_and_newlines():
    """Valida substituição estrita de {} por () e normalização de quebras para \\N."""
    raw = "Atenção {chave_perigosa} e mais {outra}\nNova linha aqui\r\nTerceira linha"
    sanitized = sanitize_ass_text(raw)

    assert "{" not in sanitized
    assert "}" not in sanitized
    assert "(chave_perigosa)" in sanitized
    assert "(outra)" in sanitized
    assert "\r" not in sanitized
    assert "\n" not in sanitized
    assert "\\N" in sanitized


def test_select_highlight_word_heuristics():
    """Valida que stopwords em português e palavras curtas não são selecionadas para destaque."""
    words = ["e", "para", "o", "com", "disciplina", "diária"]
    chosen = select_highlight_word(words)
    assert chosen == "disciplina"

    # Caso com apenas stopwords/palavras curtas: escolhe a mais longa disponível
    fallback_words = ["o", "de", "que"]
    chosen_fallback = select_highlight_word(fallback_words)
    assert chosen_fallback == "que"


def test_format_ass_dialogue_line_highlight_and_explicit_closure():
    """Padrão do Zunto (12/12): texto uniforme na cor do nicho, sem tags de cor.

    Com base e destaque iguais (o caso de produção), a linha sai em texto
    puro. O caminho de duas cores (legado) continua fechando o destaque
    com a cor base, sem vazar para as palavras seguintes.
    """
    cue = SubtitleCue(
        start=1.25,
        end=3.50,
        text="Pare de procrastinar agora.",
        highlight_word="Pare",
    )
    line = format_ass_dialogue_line(cue)

    assert line.startswith("Dialogue: 0,0:00:01.25,0:00:03.50,Default,,0,0,0,,")
    # Texto puro, sem tags de cor (todo o texto na cor do nicho)
    assert r"\c" not in line
    assert line.endswith("Pare de procrastinar agora.")

    # Caminho legado de duas cores: destaque amarelo sobre base branca,
    # com fechamento compulsório na cor base (sem vazamento).
    line_two_colors = format_ass_dialogue_line(
        cue, highlight_color="#FFD400", base_color="#FFFFFF"
    )
    assert r"{\c&H0000D4FF&}Pare{\c&H00FFFFFF&}" in line_two_colors
    assert line_two_colors.endswith(
        r"{\c&H0000D4FF&}Pare{\c&H00FFFFFF&} de procrastinar agora."
    )


def test_no_style_leakage_between_cues_and_words(tmp_path: Path):
    """Valida que não há tags de cor sem fechamento (e que o padrão atual nem usa tags)."""
    cues = [
        SubtitleCue(start=0.0, end=2.0, text="FOCO absoluto no objetivo."),
        SubtitleCue(start=2.0, end=4.0, text="Execute sem desculpas hoje."),
    ]
    ass_path = tmp_path / "leakage_test.ass"
    write_ass_subtitles(cues, ass_path)

    content = ass_path.read_text(encoding="utf-8")
    dialogue_lines = [l for l in content.splitlines() if l.startswith("Dialogue:")]
    assert len(dialogue_lines) == 2

    for line in dialogue_lines:
        text_part = line.split(",,", 1)[1]
        # Padrão 12/12: texto puro, nenhuma tag de cor
        assert r"\c" not in text_part

    # Caminho legado de duas cores: aberturas == fechamentos, sem vazamento.
    cue = SubtitleCue(start=0.0, end=2.0, text="FOCO absoluto no objetivo.")
    line = format_ass_dialogue_line(cue, highlight_color="#FFD400", base_color="#FFFFFF")
    text_part = line.split(",,", 1)[1]
    yellow_opens = text_part.count(r"{\c&H0000D4FF&}")
    white_closes = text_part.count(r"{\c&H00FFFFFF&}")
    assert yellow_opens == white_closes == 1, f"Style leakage detectado na linha: {line}"
    pos_yellow = text_part.find(r"{\c&H0000D4FF&}")
    pos_white = text_part.find(r"{\c&H00FFFFFF&}")
    assert pos_white > pos_yellow


def test_align_words_with_timestamps_handles_punctuation_and_numbers():
    """Alinhador trata pontuações periféricas e numerais falados por extenso sem perder o fluxo."""
    script_words = "Você, não sabia... Mas 400 pessoas viram!".split()
    wb = [
        {"word": "você", "start": 0.1, "end": 0.4},
        {"word": "não", "start": 0.45, "end": 0.7},
        {"word": "sabia", "start": 0.75, "end": 1.2},
        {"word": "mas", "start": 1.3, "end": 1.5},
        {"word": "quatrocentos", "start": 1.55, "end": 2.1},
        {"word": "pessoas", "start": 2.15, "end": 2.6},
        {"word": "viram", "start": 2.65, "end": 3.1},
    ]

    aligned = align_words_with_timestamps(script_words, wb, total_duration=3.5)
    assert [w["word"] for w in aligned] == script_words
    assert aligned[0]["start"] == pytest.approx(0.1, abs=1e-3)
    assert aligned[4]["start"] == pytest.approx(1.55, abs=1e-3)
    assert aligned[4]["end"] == pytest.approx(2.1, abs=1e-3)
    assert aligned[5]["start"] == pytest.approx(2.15, abs=1e-3)
    assert aligned[6]["end"] == pytest.approx(3.1, abs=1e-3)


def test_align_words_with_timestamps_handles_compound_and_hyphenated_words():
    """Alinhador absorve múltiplos eventos WordBoundary em palavras com hífen e contrações."""
    script_words = ["O", "guarda-chuva", "d'água", "abriu."]
    wb = [
        {"word": "o", "start": 0.0, "end": 0.15},
        {"word": "guarda", "start": 0.2, "end": 0.5},
        {"word": "chuva", "start": 0.5, "end": 0.85},
        {"word": "d'", "start": 0.9, "end": 1.0},
        {"word": "água", "start": 1.0, "end": 1.35},
        {"word": "abriu", "start": 1.4, "end": 1.9},
    ]

    aligned = align_words_with_timestamps(script_words, wb, total_duration=2.0)
    assert [w["word"] for w in aligned] == script_words
    assert aligned[1]["start"] == pytest.approx(0.2, abs=1e-3)
    assert aligned[1]["end"] == pytest.approx(0.85, abs=1e-3)
    assert aligned[2]["start"] == pytest.approx(0.9, abs=1e-3)
    assert aligned[2]["end"] == pytest.approx(1.35, abs=1e-3)
    assert aligned[3]["start"] == pytest.approx(1.4, abs=1e-3)


def test_align_words_with_timestamps_handles_ambiguous_lookahead_and_repeated_words():
    """Lookahead filtra stopwords curtas e preserva ordem correta em palavras repetidas."""
    # Cenário A: omissão antes de palavra repetida ("não, não")
    script_rep = ["Ele", "disse", "que", "não,", "não", "sabia", "que", "viria."]
    wb_rep = [
        {"word": "ele", "start": 0.0, "end": 0.3},
        {"word": "disse", "start": 0.3, "end": 0.6},
        # "que" omitido pelo TTS; espaço de 0.1s antes do primeiro "não"
        {"word": "não", "start": 0.7, "end": 1.0},
        {"word": "não", "start": 1.05, "end": 1.35},
        {"word": "sabia", "start": 1.4, "end": 1.8},
        {"word": "que", "start": 1.8, "end": 1.95},
        {"word": "viria", "start": 1.95, "end": 2.4},
    ]
    res_a = align_words_with_timestamps(script_rep, wb_rep, total_duration=2.5)
    assert len(res_a) == len(script_rep)
    # Primeiro "não," deve alinhar no primeiro evento (0.7..1.0), não saltar para o segundo (1.05..1.35)
    assert res_a[3]["start"] == pytest.approx(0.7, abs=1e-3)
    assert res_a[4]["start"] == pytest.approx(1.05, abs=1e-3)
    assert res_a[5]["start"] == pytest.approx(1.4, abs=1e-3)

    # Cenário B: descompasso antes de "que" ambíguo não deve pular "não" nem alinhar com "que viria"
    script_amb = ["Ele", "disse", "que", "não", "sabia", "que", "viria"]
    wb_amb = [
        {"word": "ele", "start": 0.0, "end": 0.3},
        {"word": "ruido", "start": 0.35, "end": 0.45},
        {"word": "sabia", "start": 0.8, "end": 1.2},
        {"word": "que", "start": 1.2, "end": 1.4},
        {"word": "viria", "start": 1.4, "end": 1.9},
    ]
    res_b = align_words_with_timestamps(script_amb, wb_amb, total_duration=2.0)
    assert res_b[4]["start"] == pytest.approx(0.8, abs=1e-3)  # "sabia"
    assert res_b[5]["start"] == pytest.approx(1.2, abs=1e-3)  # "que"
    assert res_b[6]["start"] == pytest.approx(1.4, abs=1e-3)  # "viria"
    # Monotonicidade absoluta preservada
    for i in range(len(res_b)):
        assert res_b[i]["start"] <= res_b[i]["end"]
        if i > 0:
            assert res_b[i - 1]["end"] <= res_b[i]["start"]


def test_align_words_with_timestamps_recovers_after_token_desync():
    """Recupera alinhamento exato após evento espúrio seguido de palavra omitida."""
    script_words = ["Foco", "total", "agora", "mesmo", "sempre."]
    wb = [
        {"word": "foco", "start": 0.1, "end": 0.5},
        {"word": "uhm", "start": 0.55, "end": 0.65},  # evento espúrio antes de "agora" ("total" omitido)
        {"word": "agora", "start": 0.8, "end": 1.2},
        {"word": "mesmo", "start": 1.25, "end": 1.65},
        {"word": "sempre", "start": 1.7, "end": 2.2},
    ]

    aligned = align_words_with_timestamps(script_words, wb, total_duration=2.4)
    assert [w["word"] for w in aligned] == script_words
    assert aligned[2]["start"] == pytest.approx(0.8, abs=1e-3)
    assert aligned[3]["start"] == pytest.approx(1.25, abs=1e-3)
    assert aligned[4]["start"] == pytest.approx(1.7, abs=1e-3)


def test_align_words_with_timestamps_fallback_when_empty_or_none():
    """Aciona estimativa proporcional contígua quando word_timestamps for None ou vazio."""
    script_words = ["Ação", "gera", "resultado."]
    for empty_arg in (None, []):
        aligned = align_words_with_timestamps(script_words, empty_arg, total_duration=3.0)
        assert len(aligned) == 3
        assert aligned[0]["start"] == 0.0
        assert aligned[-1]["end"] == pytest.approx(3.0, abs=1e-3)
        for i in range(len(aligned) - 1):
            assert aligned[i]["end"] == pytest.approx(aligned[i + 1]["start"], abs=1e-3)


def test_align_words_with_timestamps_clamps_to_total_duration():
    """Aplica clamp estrito em [0.0, total_duration] mesmo com timestamps extrapolando o áudio."""
    script_words = ["Comece", "agora."]
    wb = [
        {"word": "comece", "start": -0.2, "end": 1.2},
        {"word": "agora", "start": 1.5, "end": 25.0},
    ]

    aligned = align_words_with_timestamps(script_words, wb, total_duration=2.5)
    assert aligned[0]["start"] == 0.0
    assert aligned[-1]["end"] == 2.5
    assert all(0.0 <= w["start"] <= w["end"] <= 2.5 for w in aligned)


def _parse_ass_time_to_cs(ts: str) -> int:
    hours_s, mins_s, sec_cs = ts.split(":")
    secs_s, cs_s = sec_cs.split(".")
    return ((int(hours_s) * 3600 + int(mins_s) * 60 + int(secs_s)) * 100) + int(cs_s)


def test_word_karaoke_dialogue_events_minimum_50ms_floor_without_overlap():
    """Piso de 50ms estende palavra curta quando há folga, mas respeita start_{i+1} quando < 50ms."""
    yellow = hex_to_ass_color(ZuntoPalette.IMPACT_YELLOW)
    white = hex_to_ass_color(ZuntoPalette.PURE_WHITE)

    # Palavra 1: 20ms falados, mas próxima palavra começa só 30ms depois -> real sync prevalece (end=0.13)
    # Palavra 2: 20ms falados, com folga de 200ms antes da próxima -> piso de 50ms aplicado (end=0.18)
    # Palavra 3: estendida até no máximo total_audio_duration
    cue_words = [
        {"word": "E", "start": 0.10, "end": 0.12},
        {"word": "o", "start": 0.13, "end": 0.15},
        {"word": "foco", "start": 0.35, "end": 0.70},
    ]
    events = generate_word_karaoke_dialogue_events(cue_words, yellow, white, total_audio_duration=1.0)
    # Ev1: E [0.10..0.13] (sem invadir 0.13), Ev2: o [0.13..0.18] (50ms floor), Ev3: neutro [0.18..0.35], Ev4: foco [0.35..0.70]
    bounds = [
        (_parse_ass_time_to_cs(line.split(",")[1]), _parse_ass_time_to_cs(line.split(",")[2]))
        for line in events
    ]
    assert bounds[0] == (10, 13)
    assert bounds[1] == (13, 18)  # piso de 5 centésimos = 50ms
    assert bounds[2] == (18, 35)  # evento neutro mantendo a caixa sem empurrar "foco"
    assert bounds[3] == (35, 70)  # início de "foco" permanece ancorado em 0.35s


def test_word_karaoke_dialogue_events_strict_centisecond_contiguity():
    """Garante contiguidade inteira event[k].end_cs == event[k+1].start_cs (zero gaps/overlaps)."""
    yellow = hex_to_ass_color(ZuntoPalette.IMPACT_YELLOW)
    white = hex_to_ass_color(ZuntoPalette.PURE_WHITE)

    cue_words = [
        {"word": "Você", "start": 0.124, "end": 0.416},
        {"word": "não", "start": 0.489, "end": 0.712},
        {"word": "sabia.", "start": 1.154, "end": 1.886},
    ]
    events = generate_word_karaoke_dialogue_events(cue_words, yellow, white, total_audio_duration=2.0)
    assert len(events) >= 3
    for k in range(len(events) - 1):
        end_k = _parse_ass_time_to_cs(events[k].split(",")[2])
        start_next = _parse_ass_time_to_cs(events[k + 1].split(",")[1])
        assert end_k == start_next, f"Gap/overlap entre evento {k} e {k+1}: {events[k]} vs {events[k+1]}"


def test_pause_handling_short_gap_absorption_vs_long_gap_neutral_event():
    """Pausas <= 120ms são absorvidas na palavra ativa; pausas > 120ms geram evento neutro branco (cor base)."""
    yellow = hex_to_ass_color(ZuntoPalette.IMPACT_YELLOW)
    white = hex_to_ass_color(ZuntoPalette.PURE_WHITE)

    cue_words = [
        {"word": "Primeiro", "start": 0.00, "end": 0.30},
        # gap = 80ms -> absorvido (Primeiro vai de 0.00 até 0.38)
        {"word": "segundo", "start": 0.38, "end": 0.60},
        # gap = 300ms -> pausa longa -> evento neutro de 0.60 até 0.90 todo branco
        {"word": "terceiro", "start": 0.90, "end": 1.40},
    ]
    events = generate_word_karaoke_dialogue_events(cue_words, yellow, white, total_audio_duration=1.5)
    assert len(events) == 4  # Primeiro + segundo + neutro + terceiro

    assert events[0].startswith("Dialogue: 0,0:00:00.00,0:00:00.38,")
    assert events[1].startswith("Dialogue: 0,0:00:00.38,0:00:00.60,")
    assert events[2].startswith("Dialogue: 0,0:00:00.60,0:00:00.90,")
    assert yellow not in events[2]
    assert events[2].endswith(",,Primeiro segundo terceiro")
    assert events[3].startswith("Dialogue: 0,0:00:00.90,0:00:01.40,")


def test_dialogue_events_contain_single_white_word_per_event():
    """Cada evento ativo destaca exclusivamente uma palavra em amarelo e fecha em branco (base)."""
    yellow = hex_to_ass_color(ZuntoPalette.IMPACT_YELLOW)
    white = hex_to_ass_color(ZuntoPalette.PURE_WHITE)

    cue_words = [
        {"word": "Ação", "start": 0.0, "end": 0.4},
        {"word": "gera", "start": 0.45, "end": 0.8},
        {"word": "poder.", "start": 0.85, "end": 1.3},
    ]
    events = generate_word_karaoke_dialogue_events(cue_words, yellow, white, total_audio_duration=1.5)
    assert len(events) == 3

    for idx, (line, active) in enumerate(zip(events, ["Ação", "gera", "poder."])):
        text_part = line.split(",,", 1)[1]
        assert text_part.count(f"\\c{yellow}") == 1, f"Evento {idx} deve conter exatamente 1 amarelo: {line}"
        assert f"{{\\c{yellow}}}{active}{{\\c{white}}}" in text_part
        assert r"\k" not in text_part and r"\kf" not in text_part


def test_generate_subtitles_with_word_timestamps_produces_karaoke_events(tmp_path: Path):
    """generate_subtitles com word_timestamps gera eventos sequenciais sem tags \\k/\\kf."""
    out_file = tmp_path / "karaoke.ass"
    timestamps = [
        {"word": "Você", "start": 0.1, "end": 0.5, "duration": 0.4},
        {"word": "não", "start": 0.55, "end": 0.9, "duration": 0.35},
        {"word": "sabia.", "start": 0.95, "end": 1.6, "duration": 0.65},
    ]
    config = SubtitleJobConfig(
        script_text="Você não sabia.",
        total_duration=2.0,
        output_path=out_file,
        word_timestamps=timestamps,
    )

    result = generate_subtitles(config)
    assert result == out_file and out_file.exists()
    content = out_file.read_text(encoding="utf-8")
    dialogues = [l for l in content.splitlines() if l.startswith("Dialogue:")]
    assert len(dialogues) == 3
    yellow = hex_to_ass_color(ZuntoPalette.MASTER_YELLOW)
    white = hex_to_ass_color(ZuntoPalette.PURE_WHITE)
    for line in dialogues:
        # Padrão 12/12: texto todo na cor do nicho — a palavra ativa abre
        # com amarelo e fecha com amarelo (base); zero branco.
        assert line.count(f"\\c{white}") == 0
        assert line.count(f"\\c{yellow}") == 2
        assert r"\k" not in line and r"\kf" not in line


def test_generate_subtitles_fallback_when_word_timestamps_none(tmp_path: Path):
    """generate_subtitles com word_timestamps=None aciona fallback proporcional válido."""
    out_file = tmp_path / "fallback.ass"
    config = SubtitleJobConfig(
        script_text="Foco constante gera transformação diária real.",
        total_duration=4.0,
        output_path=out_file,
        word_timestamps=None,
    )

    generate_subtitles(config)
    assert out_file.exists()
    content = out_file.read_text(encoding="utf-8")
    dialogues = [l for l in content.splitlines() if l.startswith("Dialogue:")]
    assert len(dialogues) >= 1
    assert r"\k" not in content and r"\kf" not in content


def test_subtitle_service_wiring_and_sidecar_validation(tmp_path: Path):
    """StudioService repassa word_timestamps ao SubtitleJobConfig e rejeita sidecar obsoleto."""
    import hashlib
    import json
    import wave
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from viralpanel.database import Base
    from viralpanel.models import Script, SourceVideo
    from viralpanel.storage import StorageManager
    from viralpanel.studio.avatar import MockAvatarAnimator
    from viralpanel.studio.renderer import StudioRenderRequest
    from viralpanel.studio.service import StudioService
    from viralpanel.studio.voice import BaseVoiceSynthesizer, compute_file_sha256

    def _write_valid_wav(path: Path, seconds: float = 2.0) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(b"\x00\x00" * int(8000 * seconds))

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    class WordBoundarySpyVoice(BaseVoiceSynthesizer):
        def __init__(self, emit_timestamps: bool):
            self.emit_timestamps = emit_timestamps
            self.last_word_timestamps = None

        def synthesize(self, text, output_path, speaker_wav=None):
            _write_valid_wav(output_path, seconds=2.0)
            if self.emit_timestamps:
                self.last_word_timestamps = [
                    {"word": "Foco", "start": 0.1, "end": 0.5, "duration": 0.4},
                    {"word": "total", "start": 0.6, "end": 1.1, "duration": 0.5},
                    {"word": "agora.", "start": 1.2, "end": 1.8, "duration": 0.6},
                ]
            else:
                self.last_word_timestamps = None
            return output_path, 2.0

    class DummyRenderer:
        def render_from_request(self, request: StudioRenderRequest):
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"MP4")
            return request.output_path, 2.0

    with factory() as db:
        src = SourceVideo(url="https://tiktok.com/@z/1", author="z", score=99.0)
        db.add(src)
        db.flush()
        script = Script(source_video_id=src.id, hook="Foco", script_text="Foco total agora.", version=1)
        db.add(script)
        db.commit()

        # Cenário 1: voz com WordBoundary -> 3 eventos karaoke
        storage = StorageManager(tmp_path / "s1")
        svc1 = StudioService(
            voice_synthesizer=WordBoundarySpyVoice(emit_timestamps=True),
            avatar_animator=MockAvatarAnimator(),
            renderer=DummyRenderer(),  # type: ignore[arg-type]
            storage=storage,
        )
        svc1.produce(db=db, run_id="run-ts", script=script)
        ass1 = (tmp_path / "s1" / "runs" / "run-ts" / "assets" / "captions.ass").read_text(encoding="utf-8")
        assert len([l for l in ass1.splitlines() if l.startswith("Dialogue:")]) == 3

        # Cenário 2: sidecar com text_hash de outro roteiro -> rejeitado -> fallback proporcional (1 cue)
        storage2 = StorageManager(tmp_path / "s2")
        bad_run_dir = storage2.get_run_dir("run-bad-sidecar")
        bad_sidecar = bad_run_dir / "narration.words.json"

        class SidecarOnlyVoice(BaseVoiceSynthesizer):
            def synthesize(self, text, output_path, speaker_wav=None):
                _write_valid_wav(output_path, seconds=2.0)
                bad_sidecar.write_text(
                    json.dumps({
                        "schema_version": "1.0",
                        "audio_duration_sec": 2.0,
                        "audio_hash": compute_file_sha256(output_path),
                        "text_hash": hashlib.sha256(b"Outro texto completamente diferente").hexdigest(),
                        "timestamps": [
                            {"word": "Outro", "start": 0.0, "end": 0.5},
                            {"word": "texto", "start": 0.5, "end": 1.0},
                        ],
                    }),
                    encoding="utf-8",
                )
                return output_path, 2.0

        svc2 = StudioService(
            voice_synthesizer=SidecarOnlyVoice(),
            avatar_animator=MockAvatarAnimator(),
            renderer=DummyRenderer(),  # type: ignore[arg-type]
            storage=storage2,
        )
        svc2.produce(db=db, run_id="run-bad-sidecar", script=script)
        ass2 = (bad_run_dir / "captions.ass").read_text(encoding="utf-8")
        # Fallback proporcional de 3 palavras gera 1 bloco estático com destaque heurístico ("agora")
        assert len([l for l in ass2.splitlines() if l.startswith("Dialogue:")]) == 1


def test_ass_header_contains_expected_margins():
    """Valida que build_ass_header emite Alignment=3, MarginL=40, MarginR=360, MarginV=260."""
    header = build_ass_header()
    assert ",3,40,360,260,1" in header


def test_subtitle_job_config_custom_margins(tmp_path: Path):
    """Valida que customizações em margin_l, margin_r e margin_v são refletidas no arquivo .ass."""
    out = tmp_path / "custom_margins.ass"
    config = SubtitleJobConfig(
        script_text="Margens customizadas em produção.",
        total_duration=3.0,
        output_path=out,
        margin_l=96,
        margin_r=440,
        margin_v=435,
    )
    generate_subtitles(config)
    content = out.read_text(encoding="utf-8")
    # Alignment=3 + margens customizadas (96, 440, 435).
    assert ",3,96,440,435,1" in content


def test_build_ass_header_derives_font_name_from_resolved_font(tmp_path: Path):
    """Valida sincronização determinística do Fontname ASS com ResolvedFont e resolve_typography_font()."""
    resolved_default = resolve_typography_font()
    header_default = build_ass_header()
    assert f"Style: Default,{resolved_default.font_name}," in header_default

    # Mesmo passando font_name desacoplado, build_ass_header deriva do resolved_font/resolve_typography_font
    custom_ttf = tmp_path / "DejaVuSans-Bold.ttf"
    custom_ttf.write_bytes(b"DUMMY")
    custom_resolved = ResolvedFont(
        font_path=custom_ttf,
        fonts_dir=tmp_path,
        font_name="DejaVu Sans",
        variant="dejavu_sans",
    )
    cfg = SubtitleJobConfig(
        script_text="Teste de fonte resolvida.",
        total_duration=2.0,
        output_path=tmp_path / "out.ass",
        font_name="Arial",
        resolved_font=custom_resolved,
    )
    assert cfg.font_name == "DejaVu Sans"
    header_custom = build_ass_header(cfg)
    assert "Style: Default,DejaVu Sans," in header_custom

    # Sem resolved_font explícito, string estática arbitrária não prevalece sobre resolve_typography_font()
    cfg_uncoupled = SubtitleJobConfig(
        script_text="Teste sem bypass.",
        total_duration=2.0,
        output_path=tmp_path / "out2.ass",
        font_name="Comic Sans MS",
    )
    header_uncoupled = build_ass_header(cfg_uncoupled)
    assert f"Style: Default,{resolved_default.font_name}," in header_uncoupled
    assert "Comic Sans MS" not in header_uncoupled


def test_font_width_measurer_uses_hmtx_cmap_units_per_em_only(tmp_path: Path):
    """Comprova que FontWidthMeasurer calcula largura via hmtx+cmap+unitsPerEm sem usar OS/2 (usWinAscent/usWinDescent)."""
    import inspect

    src_loader = inspect.getsource(_load_ttf_horizontal_metrics)
    src_measurer = inspect.getsource(FontWidthMeasurer)
    combined_src = src_loader + "\n" + src_measurer
    # Nenhuma leitura de tabela OS/2 ou métricas verticais no código executável
    code_only = "\n".join(
        line for line in combined_src.splitlines()
        if not line.strip().startswith("#") and "Nenhuma métrica vertical" not in line
    )
    assert "OS/2" not in code_only
    assert "usWinAscent" not in code_only
    assert "usWinDescent" not in code_only

    resolved = resolve_typography_font()
    measurer = FontWidthMeasurer(font_path=resolved.font_path)
    assert measurer.uses_ttf_metrics is True
    assert measurer.units_per_em is not None and measurer.units_per_em > 0

    w_64 = measurer.measure_text("seus dentes são", 64)
    w_32 = measurer.measure_text("seus dentes são", 32)
    assert w_64 > 0
    assert w_64 == pytest.approx(2.0 * w_32, rel=1e-6)
    assert measurer.measure_text("constantemente", 64) > measurer.measure_text("são", 64)

    # Fallback seguro para TTF sintético/dummy
    dummy_ttf = tmp_path / "dummy.ttf"
    dummy_ttf.write_bytes(b"TTF-DUMMY")
    fallback_measurer = FontWidthMeasurer(font_path=dummy_ttf)
    assert fallback_measurer.uses_ttf_metrics is False
    assert fallback_measurer.units_per_em is None
    assert fallback_measurer.measure_text("teste", 64) > fallback_measurer.measure_text("teste", 32) > 0


def test_shark_script_reflow_enforces_max_two_lines_at_default_font_size(tmp_path: Path):
    """Roteiro real do tubarão-branco (61 palavras) gera 100% dos blocos em <=2 linhas mantendo Fontsize=44 (padrão v8 da abelha)."""
    import re

    shark_script = (
        "Você sabia que existe um predador capaz de detectar até os sinais elétricos dos músculos de suas presas?\n\n"
        "Esse é o tubarão-branco!\n\n"
        "Ele pode ultrapassar seis metros de comprimento e pesar mais de duas toneladas.\n\n"
        "E tem um detalhe impressionante: seus dentes são constantemente substituídos ao longo da vida.\n\n"
        "Agora imagine encontrar esse gigante cara a cara no fundo do oceano!"
    )
    words = [w.strip() for w in shark_script.replace("\n", " ").split() if w.strip()]
    assert len(words) == 61

    word_ts = [
        {"word": w, "start": round(i * 0.35, 3), "end": round((i + 1) * 0.35 - 0.03, 3)}
        for i, w in enumerate(words)
    ]
    total_dur = 22.8

    # 1. Modo Active Word Highlight (word_timestamp_aligned)
    ass_wb = tmp_path / "shark_wb.ass"
    generate_subtitles(
        SubtitleJobConfig(
            script_text=shark_script,
            total_duration=total_dur,
            output_path=ass_wb,
            word_timestamps=word_ts,
            timing_mode="word_timestamp_aligned",
        )
    )
    content_wb = ass_wb.read_text(encoding="utf-8")
    dialogues_wb = [l for l in content_wb.splitlines() if l.startswith("Dialogue:")]
    assert len(dialogues_wb) == len(words)

    yellow = hex_to_ass_color(ZuntoPalette.MASTER_YELLOW)
    white = hex_to_ass_color(ZuntoPalette.PURE_WHITE)
    highlighted_sequence: list[str] = []
    for line in dialogues_wb:
        text_part = line.split(",", 9)[9]
        assert text_part.count("\\N") <= 1, f"Mais de 2 linhas em evento ASS: {text_part}"
        assert "\\fs" not in text_part, f"Reflow deveria resolver sem reduzir fonte no roteiro do tubarão: {text_part}"
        assert text_part.count(f"\\c{white}") == 0
        assert text_part.count(f"\\c{yellow}") == 2
        assert "\\k" not in text_part and "\\kf" not in text_part
        m = re.search(rf"\{{\\c{re.escape(yellow)}\}}([^\{{\}}]+)\{{\\c{re.escape(yellow)}\}}", text_part)
        assert m is not None
        highlighted_sequence.append(m.group(1))

    # 100% das 61 palavras preservadas na ordem exata (zero corte ou omissão)
    assert highlighted_sequence == words

    # 2. Modo proporcional (sem word_timestamps)
    ass_prop = tmp_path / "shark_prop.ass"
    generate_subtitles(
        SubtitleJobConfig(
            script_text=shark_script,
            total_duration=total_dur,
            output_path=ass_prop,
            word_timestamps=None,
        )
    )
    content_prop = ass_prop.read_text(encoding="utf-8")
    dialogues_prop = [l for l in content_prop.splitlines() if l.startswith("Dialogue:")]
    reconstructed_prop: list[str] = []
    for line in dialogues_prop:
        text_part = line.split(",", 9)[9]
        assert text_part.count("\\N") <= 1
        assert "\\fs" not in text_part
        plain = re.sub(r"\{[^}]*\}", "", text_part).replace("\\N", " ")
        reconstructed_prop.extend(plain.split())
    assert reconstructed_prop == words


def test_extreme_long_word_triggers_controlled_font_size_fallback_without_truncation(tmp_path: Path):
    """Palavra indivisível gigante aciona {\\fsN} controlado apenas no bloco afetado sem cortar nenhuma palavra.

    A palavra extrema fica isolada na própria frase (um cartão por frase), para
    a redução não vazar para os cartões vizinhos.
    """
    import re

    script = "Veja isso agora. Pneumoultramicroscopicossilicovulcanoconiose! Apareceu hoje."
    words = script.split()
    word_ts = [
        {"word": w, "start": round(i * 0.5, 3), "end": round((i + 1) * 0.5 - 0.05, 3)}
        for i, w in enumerate(words)
    ]

    ass_path = tmp_path / "extreme_word.ass"
    generate_subtitles(
        SubtitleJobConfig(
            script_text=script,
            total_duration=5.0,
            output_path=ass_path,
            word_timestamps=word_ts,
            timing_mode="word_timestamp_aligned",
        )
    )
    dialogues = [l for l in ass_path.read_text(encoding="utf-8").splitlines() if l.startswith("Dialogue:")]
    assert len(dialogues) == len(words)

    extreme_events = []
    normal_events = []
    for line in dialogues:
        text_part = line.split(",", 9)[9]
        assert text_part.count("\\N") <= 1
        if "pneumoultramicroscopicossilicovulcanoconiose" in text_part.lower():
            extreme_events.append(text_part)
        else:
            normal_events.append(text_part)

    assert len(extreme_events) >= 1
    assert len(normal_events) >= 1
    # Bloco extremo recebe redução controlada de fonte local {\\fsN} (24 <= N < 44)
    for ev in extreme_events:
        m = re.match(r"^\{\\fs(\d+)\}", ev)
        assert m is not None, f"Esperado fallback {{\\fsN}} no bloco extremo: {ev}"
        fs_val = int(m.group(1))
        assert 24 <= fs_val < ZuntoTypography.SUBTITLE_FONT_SIZE
        assert "pneumoultramicroscopicossilicovulcanoconiose" in re.sub(r"\{[^}]*\}", "", ev).lower()
    # Blocos normais vizinhos mantêm fonte padrão 44px (sem {\\fs})
    for ev in normal_events:
        assert "\\fs" not in ev, f"Redução de fonte não deve vazar para bloco normal: {ev}"


def test_format_ass_dialogue_line_handles_newline_break_before_highlight_selection():
    """Trata \\N como separador antes de select_highlight_word e destaca palavra iniciada em N após \\N sem vazamento (caminho legado de duas cores)."""
    cue = SubtitleCue(
        start=0.0,
        end=2.0,
        text="E um\\NNada simples.",
    )
    line = format_ass_dialogue_line(cue, highlight_color="#FFD400", base_color="#FFFFFF")
    text_part = line.split(",", 9)[9]

    yellow = hex_to_ass_color(ZuntoPalette.MASTER_YELLOW)
    white = hex_to_ass_color(ZuntoPalette.PURE_WHITE)
    assert f"E um\\N{{\\c{yellow}}}Nada{{\\c{white}}} simples." == text_part
    assert text_part.count(f"\\c{white}") == 1
    assert text_part.count(f"\\c{yellow}") == 1

    cue_fs = SubtitleCue(
        start=2.0,
        end=4.0,
        text="Palavra\\Nextrema",
        font_size_override=52,
    )
    line_fs = format_ass_dialogue_line(cue_fs, highlight_color="#FFD400", base_color="#FFFFFF")
    text_fs = line_fs.split(",", 9)[9]
    assert text_fs.startswith("{\\fs52}")
    assert "\\N" in text_fs
    assert text_fs.count(f"\\c{white}") == 1
    assert text_fs.count(f"\\c{yellow}") == 1

    # Padrão 12/12: com base e destaque iguais, a mesma quebra sai em
    # texto puro, sem tags de cor.
    line_plain = format_ass_dialogue_line(cue)
    assert r"\c" not in line_plain
    assert line_plain.split(",", 9)[9] == "E um\\NNada simples."


def test_add_overlay_events_inserts_hook_and_cta():
    """Regra Coragem: gancho no quadro zero (2s) e CTA nos últimos 3s, estilo Overlay no topo."""
    base = build_ass_header()
    hook = "Você sabia que uma abelha pode reconhecer o seu rosto?"
    cta = "E você, reconheceria a mesma abelha se visse ela de novo?"
    augmented = add_overlay_events(base, hook, cta, total_duration=24.0)

    # Estilo Overlay inserido logo após o Default, topo centralizado, amarelo #FFD400.
    assert "Style: Overlay," in augmented
    overlay_line = next(l for l in augmented.splitlines() if l.startswith("Style: Overlay,"))
    assert ",8,120,240,292,1" in overlay_line  # Alignment 8, margens 120, MarginV 292
    assert hex_to_ass_color(ZuntoPalette.MASTER_YELLOW) in overlay_line

    dialogues = [l for l in augmented.splitlines() if l.startswith("Dialogue:")]
    assert len(dialogues) == 2
    hook_line = next(l for l in dialogues if ",Overlay," in l and l.startswith("Dialogue: 0,0:00:00.00,0:00:02.00,"))
    assert "Você sabia que uma abelha" in hook_line
    assert "reconhecer o seu rosto?" in hook_line
    cta_line = next(l for l in dialogues if ",Overlay," in l and l.startswith("Dialogue: 0,0:00:21.00,0:00:24.00,"))
    assert "reconheceria a mesma" in cta_line
    assert "abelha se visse ela de novo?" in cta_line
    # No máximo 2 linhas por overlay (quebra com \N quando necessário).
    for line in dialogues:
        assert line.split(",", 9)[9].count("\\N") <= 1


def test_add_overlay_events_without_hook_or_cta_returns_unchanged():
    """Sem gancho nem CTA, o ASS volta intacto (nenhum estilo/evento extra)."""
    base = build_ass_header()
    assert add_overlay_events(base, None, None, total_duration=20.0) == base
    assert add_overlay_events(base, "   ", "", total_duration=20.0) == base


def test_add_overlay_events_cta_clamped_for_short_videos():
    """CTA em vídeo curto começa em 0 (nunca antes do início)."""
    base = build_ass_header()
    augmented = add_overlay_events(base, None, "Você sabia?", total_duration=2.0)
    assert "Dialogue: 0,0:00:00.00,0:00:02.00,Overlay," in augmented


def test_cat_v7_cards_fit_two_lines_at_58px_with_system_defaults(tmp_path: Path):
    """Regressão do padrão do Zunto (12/12, gato v7): os 8 cartões aprovados
    cabem em no máximo 2 linhas a 58px com os defaults do sistema (caixa
    680px), sem redução de fonte — inclusive o cartão 4, que a 60px não cabe."""
    from viralpanel.studio.subtitles import _is_forbidden_break  # noqa: F401  (garante import do módulo)

    resolved = resolve_typography_font()
    measurer = FontWidthMeasurer(font_path=resolved.font_path)
    cards = [
        "Seu gato não sente gosto doce!",
        "Pode colocar bolo sorvete o que for",
        "pra ele não tem gosto de doce nenhum",
        "Isso porque o gato nasceu sem o receptor do doce na língua",
        "É um defeito no DNA dele de nascença",
        "Por isso ele ignora seu bolo",
        "e fica maluco com um pedacinho de frango",
        "Seu gato já te surpreendeu assim?",
    ]
    assert ZuntoTypography.SUBTITLE_FONT_SIZE == 58
    assert ZuntoTypography.SUBTITLE_MAX_LINES == 2
    for card in cards:
        words = card.split()
        breaks, eff_fs = fit_chunk_to_two_lines(words, measurer)
        assert eff_fs == 58, f"Cartão {card!r} caiu para {eff_fs}px"
        n_lines = 1 if breaks is None else len(breaks) + 1
        assert n_lines <= 2, f"Cartão {card!r} com {n_lines} linhas"

    # Fronteira 58px/60px do cartão 4 (o mais longo): cabe a 58px,
    # não cabe a 60px na caixa de 680px.
    card4 = cards[3].split()
    usable = (SafeZones9x16.WIDTH - SafeZones9x16.SUBTITLE_MARGIN_LEFT
              - SafeZones9x16.SUBTITLE_MARGIN_RIGHT) * 1.0
    assert usable == 680.0
    assert find_balanced_n_line_split(card4, measurer, 58, usable, max_lines=2) is not None
    assert find_balanced_n_line_split(card4, measurer, 60, usable, max_lines=2) is None


def test_line_split_never_breaks_number_and_unit(tmp_path: Path):
    """Padrão v8 da abelha: nenhuma quebra de linha separa número+unidade
    ('385 milhões', 'seis metros', 'oitenta por cento', 'R$ 2.700')."""
    from viralpanel.studio.subtitles import _is_forbidden_break, _is_numeric_token

    assert _is_numeric_token("385") is True
    assert _is_numeric_token("2.700") is True
    assert _is_numeric_token("seis") is True
    assert _is_numeric_token("oitenta") is True
    assert _is_numeric_token("abelha") is False

    words = "O tubarão viveu 385 milhões de anos antes das árvores".split()
    assert _is_forbidden_break(words, 4) is True  # entre '385' e 'milhões'
    assert _is_forbidden_break(words, 5) is False  # entre 'milhões' e 'de'
    assert _is_forbidden_break(words, 3) is False  # entre 'viveu' e '385'

    words_pct = "Elas acertaram em mais de oitenta por cento dos testes".split()
    assert _is_forbidden_break(words_pct, 6) is True  # entre 'oitenta' e 'por'
    assert _is_forbidden_break(words_pct, 7) is True  # entre 'por' e 'cento'

    words_money = "O prêmio foi de R$ 2.700 para o vencedor".split()
    assert _is_forbidden_break(words_money, 5) is True  # entre 'R$' e '2.700'

    # A proibição morde de verdade: em "Ele tem 385 milhões de anos" a
    # quebra mais balanceada seria após "385" (194,2 | 270,6px a 44px), mas
    # ela é proibida. Com largura útil 300px nenhuma divisão legal cabe, e o
    # divisor recusa (None) em vez de separar número+unidade; com 340px ele
    # escolhe a divisão legal "Ele tem 385 milhões" / "de anos".
    resolved = resolve_typography_font()
    measurer = FontWidthMeasurer(font_path=resolved.font_path)
    short_words = "Ele tem 385 milhões de anos".split()
    assert find_balanced_n_line_split(short_words, measurer, 44, 300.0, max_lines=2) is None
    res = find_balanced_n_line_split(short_words, measurer, 44, 340.0, max_lines=2)
    assert res is not None
    breaks, lines = res
    assert breaks == (4,)
    assert lines == ["Ele tem 385 milhões", "de anos"]
    for b in breaks:
        assert _is_forbidden_break(short_words, b) is False


def test_service_produce_does_not_forward_hook_or_cta_to_overlay(tmp_path: Path):
    """Padrão v8 da abelha: o caminho padrão de produção NÃO emite overlay de
    gancho/CTA no topo — mesmo com script.hook e metadata cta definidos, o
    render recebe hook_text=None e cta_text=None (gancho e CTA vivem na
    legenda). O overlay continua disponível via render explícito."""
    import json
    import wave
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from viralpanel.database import Base
    from viralpanel.models import Script, SourceVideo
    from viralpanel.storage import StorageManager
    from viralpanel.studio.avatar import MockAvatarAnimator
    from viralpanel.studio.renderer import StudioRenderRequest
    from viralpanel.studio.service import StudioService
    from viralpanel.studio.voice import BaseVoiceSynthesizer

    def _write_valid_wav(path: Path, seconds: float = 2.0) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(b"\x00\x00" * int(8000 * seconds))

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    class SilentVoice(BaseVoiceSynthesizer):
        def synthesize(self, text, output_path, speaker_wav=None):
            _write_valid_wav(output_path, seconds=2.0)
            return output_path, 2.0

    seen_requests: list[StudioRenderRequest] = []

    class RecordingRenderer:
        def render_from_request(self, request: StudioRenderRequest):
            seen_requests.append(request)
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"MP4")
            return request.output_path, 2.0

    with factory() as db:
        src = SourceVideo(url="https://tiktok.com/@z/1", author="z", score=99.0)
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id,
            hook="Você sabia que uma abelha pode reconhecer o seu rosto?",
            script_text="Você sabia que uma abelha pode reconhecer o seu rosto?",
            version=1,
            metadata_json={"cta": "E você reconheceria a mesma abelha se visse ela de novo?"},
        )
        db.add(script)
        db.commit()

        storage = StorageManager(tmp_path / "s3")
        svc = StudioService(
            voice_synthesizer=SilentVoice(),
            avatar_animator=MockAvatarAnimator(),
            renderer=RecordingRenderer(),  # type: ignore[arg-type]
            storage=storage,
        )
        svc.produce(db=db, run_id="run-v8-no-overlay", script=script)

    assert len(seen_requests) == 1
    assert seen_requests[0].hook_text is None
    assert seen_requests[0].cta_text is None
