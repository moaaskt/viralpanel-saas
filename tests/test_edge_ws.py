"""Testes do cliente Edge-TTS direto (WebSocket stdlib, sem aiohttp)."""
import base64
import hashlib
import json
import socket
import subprocess
import threading
from pathlib import Path

from viralpanel.studio import edge_ws
from viralpanel.studio.edge_ws import _ws_recv, _ws_send, synthesize_edge_tts
from viralpanel.studio.voice import DirectEdgeTTSVoiceSynthesizer, compute_file_sha256

_WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def test_ws_frame_round_trip_over_socketpair():
    import os as _os
    import struct as _struct

    def raw_frame(payload: bytes, opcode: int, fin: bool) -> bytes:
        mask_key = _os.urandom(4)
        header = bytearray([(0x80 if fin else 0x00) | opcode])
        ln = len(payload)
        if ln < 126:
            header.append(0x80 | ln)
        elif ln < 65536:
            header.append(0x80 | 126)
            header += _struct.pack(">H", ln)
        else:
            header.append(0x80 | 127)
            header += _struct.pack(">Q", ln)
        header += mask_key
        return bytes(header) + bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))

    a, b = socket.socketpair()
    try:
        _ws_send(a, b"ola mundo", opcode=0x1)
        assert _ws_recv(b) == (0x1, b"ola mundo")
        # Mensagem binária fragmentada: FIN=0 + continuação FIN=1.
        a.sendall(raw_frame(b"ID3FAKE", opcode=0x2, fin=False))
        a.sendall(raw_frame(b"MP3DATA", opcode=0x0, fin=True))
        assert _ws_recv(b) == (0x2, b"ID3FAKEMP3DATA")
    finally:
        a.close()
        b.close()


def _fake_edge_server(sock: socket.socket, result: dict):
    """Servidor Edge falso: responde 101 com `Connection: upgrade, close`
    (o header que quebra o aiohttp) e envia metadados + áudio + turn.end."""
    conn, _ = sock.accept()
    conn.settimeout(10)
    try:
        req = b""
        while b"\r\n\r\n" not in req:
            req += conn.recv(4096)
        key = ""
        for line in req.decode(errors="replace").splitlines():
            if line.lower().startswith("sec-websocket-key:"):
                key = line.split(":", 1)[1].strip()
        accept = base64.b64encode(
            hashlib.sha1((key + _WS_MAGIC).encode()).digest()
        ).decode()
        conn.sendall(
            (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: upgrade, close\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode()
        )
        # Lê os 2 frames do cliente (speech.config + SSML) e ignora o conteúdo.
        for _ in range(2):
            _ws_recv(conn)

        def send_frame(payload: bytes, opcode: int):
            header = bytearray([0x80 | opcode])
            ln = len(payload)
            if ln < 126:
                header.append(ln)
            elif ln < 65536:
                header.append(126)
                header += len(payload).to_bytes(2, "big")
            else:
                header.append(127)
                header += len(payload).to_bytes(8, "big")
            conn.sendall(bytes(header) + payload)

        def send_text(payload: bytes):
            send_frame(payload, 0x1)

        def send_binary(payload: bytes):
            send_frame(payload, 0x2)

        meta = json.dumps({
            "Metadata": [
                {"Type": "WordBoundary", "Data": {"Offset": 1_200_000, "Duration": 3_300_000, "text": {"Text": "Você"}}},
                {"Type": "WordBoundary", "Data": {"Offset": 5_000_000, "Duration": 2_500_000, "text": {"Text": "sabia?"}}},
            ]
        }).encode()
        send_text(b"Path:audio.metadata\r\nContent-Type:application/json; charset=utf-8\r\n\r\n" + meta)
        audio_header = b"Path:audio\r\nContent-Type: audio/mpeg\r\n\r\n"
        audio_payload = b"ID3FAKEMP3AUDIO"
        send_binary(len(audio_header).to_bytes(2, "big") + audio_header + audio_payload)
        send_text(b"Path:turn.end\r\n\r\n")
        result["done"] = True
    finally:
        conn.close()


def test_synthesize_edge_tts_against_fake_server_tolerates_upgrade_close():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    result: dict = {}
    thread = threading.Thread(target=_fake_edge_server, args=(srv, result), daemon=True)
    thread.start()
    try:
        audio, timestamps = synthesize_edge_tts(
            "Você sabia?",
            voice="pt-BR-AntonioNeural",
            rate="+0%",
            endpoint=f"ws://127.0.0.1:{port}/edge/v1?TrustedClientToken=x",
            timeout=10,
        )
    finally:
        thread.join(timeout=10)
        srv.close()
    assert result.get("done") is True
    assert audio == b"ID3FAKEMP3AUDIO"
    assert timestamps == [
        {"word": "Você", "start": 0.12, "end": 0.45, "duration": 0.33},
        {"word": "sabia?", "start": 0.5, "end": 0.75, "duration": 0.25},
    ]


def test_direct_edge_tts_synthesizer_writes_wav_and_sidecar(tmp_path, monkeypatch):
    """DirectEdgeTTSVoiceSynthesizer reusa o pós-processo do EdgeTTS (ffmpeg + sidecar)."""
    monkeypatch.setattr(
        edge_ws,
        "synthesize_edge_tts",
        lambda *args, **kwargs: (
            b"ID3FAKEMPP3AUDIO",
            [
                {"word": "Você", "start": 0.12, "end": 0.45, "duration": 0.33},
                {"word": "sabia?", "start": 0.5, "end": 0.75, "duration": 0.25},
            ],
        ),
    )
    monkeypatch.setattr("shutil.which", lambda cmd: "ffmpeg")

    def fake_run(cmd, *args, **kwargs):
        # A compressão de pausas chama silencedetect com saída "-" (não é
        # arquivo); sem o guarda, o teste recriava o arquivo "-" na raiz.
        if cmd[-1] != "-":
            out_path = Path(cmd[-1])
            out_path.write_bytes(b"RIFFFAKEWAVEHEADER_FOR_TEST")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr("viralpanel.studio.voice.probe_duration", lambda p: 1.25)

    out_wav = tmp_path / "narration.wav"
    text = "Você sabia?"
    synth = DirectEdgeTTSVoiceSynthesizer(voice="pt-BR-AntonioNeural", rate="+0%")
    ret_path, ret_dur = synth.synthesize(text, out_wav)

    assert ret_path == out_wav
    assert ret_dur == 1.25
    assert synth.last_word_timestamps == [
        {"word": "Você", "start": 0.12, "end": 0.45, "duration": 0.33},
        {"word": "sabia?", "start": 0.5, "end": 0.75, "duration": 0.25},
    ]
    sidecar_path = out_wav.with_suffix(".words.json")
    assert sidecar_path.exists()
    envelope = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert envelope["audio_hash"] == compute_file_sha256(out_wav)
    assert envelope["word_count"] == 2
