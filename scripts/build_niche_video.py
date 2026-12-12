"""Builder genérico de vídeo por nicho — ViralPanel SaaS (padrão v8).

Uso:
  python scripts/build_niche_video.py --niche animais \
      --scene /caminho/clipe-ou-imagem --facts /home/hatch/workspace/tmp-niches/facts.json \
      --out /home/hatch/workspace/goals/zunto-facebook-page-launch-preparation/files/zunto-saas-animais-v1.mp4

Padrão v8 (tubarão), com a ÚNICA diferença por nicho: a cor de destaque da
legenda (palavra-chave) é a cor do nicho (config/niches.yaml).
- Avatar 262px embaixo à direita, x=678, y=1361, borda #FFD400, fixo.
- Legenda caixa preta embaixo à esquerda, base y=1570, Montserrat Bold 44px,
  texto branco, palavra-chave na cor do nicho, máx. 2 linhas por cartão,
  1 cartão por frase, sem gancho no topo, sem legenda dupla.
- Narração via DirectEdgeTTS (pt-BR-AntonioNeural, +8%); pausas comprimidas.
- Cena: clipe de vídeo (loop) ou imagem (zoom lento). Framing muda a cada 3,5s.

Fatos em facts.json: {"niche": {"fact": ..., "source": ..., "sentences":
[{"text": ..., "keyword": ...}]}}. A palavra-chave aparece 1x na frase.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

WORK_DEFAULT = Path("/home/hatch/workspace/tmp-niches")
AVATAR_IMG = Path("/home/hatch/workspace/goals/zunto-facebook-page-launch-preparation/files/avatar-zunto-circulo.png")

from viralpanel.branding import resolve_typography_font  # noqa: E402
from viralpanel.niches import get_niche  # noqa: E402
from viralpanel.studio.avatar import AudioReactiveAvatarAnimator, AvatarConfig  # noqa: E402
from viralpanel.studio.subtitles import FontWidthMeasurer, sanitize_ass_text  # noqa: E402
from viralpanel.studio.voice import DirectEdgeTTSVoiceSynthesizer, probe_duration  # noqa: E402

FONT_SIZE = 44
MAX_LINE_W = 584.0
MAX_LINES = 2
WHITE = "&H00FFFFFF&"
BLACK = "&H00000000&"


def ass_bgr(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b}{g}{r}&"


def _clean(w: str) -> str:
    return w.lower().strip(".,!?;:\"'()[]")


NUMBER_WORDS = {"um", "dois", "três", "tres", "quatro", "cinco", "seis", "sete",
                "oito", "nove", "dez", "onze", "doze", "treze", "quatorze",
                "quinze", "dezesseis", "dezessete", "dezoito", "dezenove",
                "vinte", "trinta", "quarenta", "cinquenta", "sessenta",
                "setenta", "oitenta", "noventa", "cem", "mil", "milhão", "milhões"}


def _forbidden_after(tokens):
    forb = set()
    for i in range(len(tokens) - 1):
        if _clean(tokens[i]) == "por" and _clean(tokens[i + 1]) == "cento":
            forb.add(i)
        if _clean(tokens[i]) in NUMBER_WORDS and _clean(tokens[i + 1]) == "por":
            forb.add(i)
    return forb


def split_lines(tokens, measurer):
    """Divide os tokens em 2 linhas balanceadas. Falha fechado se não couber."""
    forb = _forbidden_after(tokens)
    n = len(tokens)

    def w(line):
        return measurer.measure_text(line, FONT_SIZE)

    best = None
    best_cost = None

    def rec(start, left, breaks):
        nonlocal best, best_cost
        if left == 1:
            idx = [0] + breaks + [n]
            lines = [" ".join(tokens[idx[k]:idx[k + 1]]) for k in range(len(idx) - 1)]
            widths = [w(ln) for ln in lines]
            if max(widths) > MAX_LINE_W:
                return
            cost = (max(widths), max(widths) - min(widths))
            if best_cost is None or cost < best_cost:
                best_cost = cost
                best = lines
            return
        for k in range(start + 1, n - left + 2):
            if (k - 1) in forb:
                continue
            rec(k, left - 1, breaks + [k])

    rec(0, 2, [])
    if best is None:
        raise AssertionError(f"frase não cabe em 2 linhas a {FONT_SIZE}px: {' '.join(tokens)!r}")
    return best


def fmt_cs(sec):
    cs = max(int(round(sec * 100)), 0)
    return f"{cs // 360000}:{(cs // 6000) % 60:02d}:{(cs // 100) % 60:02d}.{cs % 100:02d}"


def run(cmd, timeout=600):
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if res.returncode != 0:
        raise SystemExit(f"comando falhou ({res.returncode}): {' '.join(map(str, cmd))}\n{res.stderr[-2000:]}")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--niche", required=True)
    ap.add_argument("--scene", required=True, help="clipe mp4 ou imagem")
    ap.add_argument("--facts", default=str(REPO / "config" / "niche_facts.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", default=str(WORK_DEFAULT / "build"))
    args = ap.parse_args()

    niche = get_niche(args.niche)
    highlight = ass_bgr(niche.cor_da_legenda)
    facts = json.loads(Path(args.facts).read_text(encoding="utf-8"))
    entry = facts[args.niche]
    sentences = [(s["text"], s["keyword"]) for s in entry["sentences"]]
    print(f"nicho={niche.id} ({niche.display_name}) cor={niche.cor_da_legenda} "
          f"fato={entry['fact']} fonte={entry['source']}")

    work = Path(args.work) / args.niche
    work.mkdir(parents=True, exist_ok=True)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    # ---------- narração ----------
    text = " ".join(t for t, _ in sentences)
    wav = work / "narration.wav"
    syn = DirectEdgeTTSVoiceSynthesizer(voice="pt-BR-AntonioNeural", rate="+8%")
    _, dur = syn.synthesize(text, wav)
    words = syn.last_word_timestamps
    if not words:
        raise SystemExit("TTS sem word timestamps — não dá para legendar")
    (work / "narration.words.json").write_text(json.dumps({"words": words}, ensure_ascii=False), encoding="utf-8")
    print(f"narração: {dur:.2f}s, {len(words)} palavras")

    # ---------- valida frases contra a narração ----------
    idx = 0
    ranges = []
    for text_s, kw in sentences:
        toks = text_s.split()
        got = [_clean(w["word"]) for w in words[idx:idx + len(toks)]]
        exp = [_clean(t) for t in toks]
        if got != exp:
            raise SystemExit(f"frase divergente: esperado {exp!r} mas TTS disse {got!r} "
                             f"(ajuste o texto em facts.json para o que o TTS fala)")
        if exp.count(_clean(kw)) != 1:
            raise SystemExit(f"palavra-chave {kw!r} != 1 ocorrência em {text_s!r}")
        ranges.append((idx, idx + len(toks) - 1))
        idx += len(toks)
    if idx != len(words):
        raise SystemExit(f"palavras sobrando na narração: {len(words) - idx}")
    print(f"frases validadas: {len(sentences)} cartões, 1 por frase")

    # ---------- ASS ----------
    resolved = resolve_typography_font()
    measurer = FontWidthMeasurer(font_path=resolved.font_path)
    fonts_dir = str(resolved.fonts_dir)
    lines = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920",
             "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             f"Style: Default,Montserrat,{FONT_SIZE},{WHITE},{highlight},{BLACK},{BLACK},-1,0,0,0,100,100,0,0,3,16,0,1,40,440,350,1",
             "", "[Events]",
             "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for ci, ((text_s, kw), (a, b)) in enumerate(zip(sentences, ranges)):
        ws = words[a:b + 1]
        tokens = [sanitize_ass_text(w["word"]) for w in ws]
        kw_idx = next(i for i, t in enumerate(tokens) if _clean(t) == kw.lower())
        parts = []
        for j, tok in enumerate(tokens):
            parts.append(f"{{\\c{highlight}}}{tok}{{\\c{WHITE}}}" if j == kw_idx else tok)
        split = split_lines(tokens, measurer)
        breaks = []
        acc = 0
        for ln in split[:-1]:
            acc += len(ln.split())
            breaks.append(acc)
        out_tokens = []
        for j, p in enumerate(parts):
            out_tokens.append(p)
            if (j + 1) in breaks:
                out_tokens.append("\\N")
        text_ass = " ".join(out_tokens).replace(" \\N ", "\\N")
        start = float(ws[0]["start"]) if ci else 0.0
        end = float(words[ranges[ci + 1][0]]["start"]) if ci + 1 < len(sentences) else dur
        assert end > start, f"cartão {ci} sem duração"
        print(f"card {ci + 1} {start:.2f}-{end:.2f} ({end - start:.2f}s) [{len(split)} linhas] {text_s!r}")
        lines.append(f"Dialogue: 0,{fmt_cs(start)},{fmt_cs(end)},Default,,0,0,0,,{text_ass}")
    ass_path = work / "subs.ass"
    ass_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---------- avatar 262px ----------
    avatar_path = work / "avatar262.mp4"
    if not avatar_path.exists():
        animator = AudioReactiveAvatarAnimator(
            config=AvatarConfig(size=262, avatar_image_path=AVATAR_IMG, border_width=6, border_color="#FFD400"))
        animator.generate_avatar_video(wav, avatar_path)
        print(f"avatar 262px: {avatar_path}")

    # ---------- cena normalizada 1080x1920 ----------
    scene = Path(args.scene)
    scene_mp4 = work / "scene.mp4"
    if scene.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
        run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "24", "-i", str(scene),
             "-vf", "scale=1296:2304,zoompan=z='min(zoom+0.0012,1.25)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps=24",
             "-t", str(dur), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "24", str(scene_mp4)])
    else:
        run(["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1", "-i", str(scene),
             "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1",
             "-t", str(dur), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "24", "-an", str(scene_mp4)])
    print(f"cena: {scene_mp4}")

    # ---------- render v8 ----------
    escaped_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
    filter_complex = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1[bg];"
        "[bg]crop=w='trunc(iw*0.9/2)*2':h='trunc(ih*0.9/2)*2':x='(iw-ow)*mod(floor(t/3.5),3)/2':y='(ih-oh)/2',scale=1080:1920[framed];"
        "[1:v]scale=262:262:force_original_aspect_ratio=decrease,format=rgba[pip];"
        "[framed][pip]overlay=678:1361:shortest=1:format=yuv420:alpha=straight[composed];"
        f"[composed]ass='{escaped_ass}':fontsdir='{fonts_dir}'[vout]"
    )
    run(["ffmpeg", "-y", "-threads", "1",
         "-stream_loop", "-1", "-i", str(scene_mp4),
         "-stream_loop", "-1", "-i", str(avatar_path),
         "-i", str(wav), "-t", str(dur),
         "-filter_complex", filter_complex,
         "-map", "[vout]", "-map", "2:a",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-r", "24",
         "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
         "-shortest", str(out)])
    print(f"OK: {out} dur={probe_duration(out):.2f}s")

    # ---------- QA básico ----------
    frames_dir = work / "frames"
    frames_dir.mkdir(exist_ok=True)
    total = probe_duration(out)
    for t in [0.5, total * 0.25, total * 0.5, total * 0.75, total - 0.5]:
        run(["ffmpeg", "-y", "-v", "error", "-ss", str(round(t, 2)), "-i", str(out),
             "-frames:v", "1", str(frames_dir / f"f{int(t)}.jpg")])
    res = subprocess.run(["ffmpeg", "-i", str(out), "-af", "silencedetect=noise=-40dB:d=0.3",
                          "-f", "null", "-"], capture_output=True, text=True)
    tail_silence = [ln for ln in res.stderr.splitlines() if "silence_end" in ln and float(ln.split("silence_end:")[1].split()[0]) > total - 1.0]
    print(f"QA: frames em {frames_dir} | silêncio no último 1s: {'SIM — CORTAR' if tail_silence else 'não'}")
    meta = {"niche": niche.id, "display_name": niche.display_name, "cor_da_legenda": niche.cor_da_legenda,
            "fact": entry["fact"], "source": entry["source"], "duration": round(total, 2),
            "file": str(out), "frames_dir": str(frames_dir)}
    (work / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False))


if __name__ == "__main__":
    main()
