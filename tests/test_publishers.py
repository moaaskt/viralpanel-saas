import io
import json
import stat
import time
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from viralpanel.publishing.base import MockPublisher
from viralpanel.publishing.instagram import InstagramPublisher
from viralpanel.publishing.metadata import MetadataGenerator
from viralpanel.publishing.tiktok import TikTokPublisher
from viralpanel.publishing.youtube import YouTubePublisher


def _create_mock_response(json_payload: bytes | dict):
    raw = (
        json.dumps(json_payload).encode("utf-8")
        if isinstance(json_payload, dict)
        else json_payload
    )
    mock = MagicMock()
    mock.__enter__.return_value = mock
    mock.read.return_value = raw
    return mock


def _http_error(url: str, code: int, reason: str, body: str = "") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url=url,
        code=code,
        msg=reason,
        hdrs=None,
        fp=io.BytesIO(body.encode("utf-8")),
    )


def _headers_lower(req) -> dict[str, str]:
    return {k.lower(): v for k, v in req.header_items()}


def test_mock_publisher_records_and_formats_url(tmp_path):
    dummy_video = tmp_path / "video.mp4"
    dummy_video.write_bytes(b"TESTDATA")

    meta = MetadataGenerator().generate("Foco diário", "tiktok")
    mock_tt = MockPublisher("tiktok")
    res = mock_tt.publish(dummy_video, meta)

    assert res.success is True
    assert res.platform == "tiktok"
    assert "tiktok.com" in res.url
    assert res.status == "published"
    assert len(mock_tt.published_items) == 1

    future = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    res_sched = mock_tt.publish(dummy_video, meta, scheduled_for=future)
    assert res_sched.status == "scheduled"
    assert res_sched.scheduled_for == future


# ---------------------------------------------------------------------------
# TikTokPublisher (Content Posting API v2: init -> chunked PUT -> status poll)
# ---------------------------------------------------------------------------
def test_tiktok_publisher_handles_missing_token_and_chunk_bounds(tmp_path):
    dummy_video = tmp_path / "video.mp4"
    dummy_video.write_bytes(b"TESTDATA")
    meta = MetadataGenerator().generate("Texto", "tiktok")

    pub = TikTokPublisher(
        access_token="",
        refresh_token=None,
        client_key=None,
        client_secret=None,
        poll_interval=0,
    )
    res = pub.publish(dummy_video, meta)
    assert res.success is False
    assert res.status == "failed"
    assert "não configurado" in res.error_message

    with pytest.raises(ValueError, match="chunk_size"):
        TikTokPublisher(
            access_token="tok",
            refresh_token=None,
            client_key=None,
            client_secret=None,
            chunk_size=1024,
        )

    with pytest.raises(ValueError, match="chunk_size"):
        TikTokPublisher(
            access_token="tok",
            refresh_token=None,
            client_key=None,
            client_secret=None,
            chunk_size=65 * 1024 * 1024,
        )


def test_tiktok_publisher_rejects_future_scheduled_for(tmp_path):
    """A Content Posting API não suporta agendamento: scheduled_for futuro é
    recusado (fail-closed) sem tocar na rede, em vez de fingir agendamento
    e publicar imediatamente."""
    dummy_video = tmp_path / "video.mp4"
    dummy_video.write_bytes(b"MP4DATA")
    meta = MetadataGenerator().generate("Curiosidade", "tiktok")
    pub = TikTokPublisher(
        access_token="tt_secret_token",
        refresh_token=None,
        client_key=None,
        client_secret=None,
        poll_interval=0,
    )

    future = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=5)
    with patch("urllib.request.urlopen", side_effect=AssertionError("não deve chamar a API")):
        res = pub.publish(dummy_video, meta, scheduled_for=future)

    assert res.success is False
    assert res.status == "failed"
    assert "não suporta agendamento" in res.error_message
    assert res.scheduled_for == future


def test_tiktok_publisher_single_chunk_and_status_polling(tmp_path):
    dummy_video = tmp_path / "small_video.mp4"
    payload_bytes = b"SMALL_MP4_PAYLOAD"
    dummy_video.write_bytes(payload_bytes)
    meta = MetadataGenerator().generate("Curiosidade rápida", "tiktok")

    pub = TikTokPublisher(
        access_token="tt_secret_token",
        refresh_token=None,
        client_key=None,
        client_secret=None,
        expires_at=time.time() + 7200,  # token válido: não herdar a expiração do .env real
        poll_interval=0,
    )
    captured_reqs = []

    responses = [
        _create_mock_response(
            {
                "data": {
                    "publish_id": "tt_12345",
                    "upload_url": "https://open-upload.tiktokapis.com/upload/tt_12345",
                },
                "error": {"code": "ok", "message": ""},
            }
        ),
        _create_mock_response(b""),
        _create_mock_response(
            {"data": {"status": "PROCESSING_UPLOAD"}, "error": {"code": "ok"}}
        ),
        _create_mock_response(
            {
                "data": {
                    "status": "PUBLISH_COMPLETE",
                    "publicaly_available_post_id": [7499001122],
                },
                "error": {"code": "ok"},
            }
        ),
    ]

    def fake_urlopen(req, timeout=None):
        captured_reqs.append(req)
        return responses.pop(0)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = pub.publish(dummy_video, meta)

    assert res.success is True
    assert res.status == "published"
    assert res.publication_id == "tt_12345"
    assert "tt_12345" in res.url
    assert len(captured_reqs) == 4

    # 1) INIT POST
    init_req = captured_reqs[0]
    assert init_req.get_method() == "POST"
    init_body = json.loads(init_req.data.decode("utf-8"))
    assert init_body["source_info"] == {
        "source": "FILE_UPLOAD",
        "video_size": len(payload_bytes),
        "chunk_size": len(payload_bytes),
        "total_chunk_count": 1,
    }

    # 2) PUT single chunk
    put_req = captured_reqs[1]
    assert put_req.get_method() == "PUT"
    assert put_req.full_url == "https://open-upload.tiktokapis.com/upload/tt_12345"
    put_headers = _headers_lower(put_req)
    assert put_headers["content-type"] == "video/mp4"
    assert put_headers["content-range"] == f"bytes 0-{len(payload_bytes) - 1}/{len(payload_bytes)}"
    assert put_headers["content-length"] == str(len(payload_bytes))
    assert put_req.data == payload_bytes

    # 3 & 4) STATUS POLL POSTs
    for poll_req in captured_reqs[2:]:
        assert poll_req.get_method() == "POST"
        assert poll_req.full_url == TikTokPublisher.STATUS_ENDPOINT
        assert json.loads(poll_req.data.decode("utf-8")) == {"publish_id": "tt_12345"}


def test_tiktok_publisher_multi_chunk_respects_5mb_limit_and_final_chunk(tmp_path):
    """Vídeo de 12 MiB com chunk_size de 5 MiB envia 2 chunks: 5 MiB + chunk final de 7 MiB.

    Regra oficial do TikTok: total_chunk_count = video_size // chunk_size
    (piso); o último chunk absorve o resto e pode ser maior que chunk_size.
    """
    min_chunk = 5 * 1024 * 1024
    total_size = 12 * 1024 * 1024
    video_file = tmp_path / "large_video.mp4"
    first_part = b"A" * min_chunk
    final_part = b"B" * (total_size - min_chunk)
    video_file.write_bytes(first_part + final_part)

    meta = MetadataGenerator().generate("Vídeo longo multi-chunk", "tiktok")
    pub = TikTokPublisher(
        access_token="tt_multi_tok",
        refresh_token=None,
        client_key=None,
        client_secret=None,
        expires_at=time.time() + 7200,  # token válido: não herdar a expiração do .env real
        chunk_size=min_chunk,
        poll_interval=0,
    )

    put_requests = []
    init_requests = []

    def fake_urlopen(req, timeout=None):
        if req.full_url == TikTokPublisher.INIT_ENDPOINT:
            init_requests.append(req)
            return _create_mock_response(
                {
                    "data": {
                        "publish_id": "tt_multi_99",
                        "upload_url": "https://open-upload.tiktokapis.com/upload/multi_99",
                    }
                }
            )
        if req.get_method() == "PUT":
            put_requests.append(req)
            return _create_mock_response(b"")
        return _create_mock_response({"data": {"status": "PUBLISH_COMPLETE"}})

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = pub.publish(video_file, meta)

    assert res.success is True
    init_payload = json.loads(init_requests[0].data.decode("utf-8"))
    assert init_payload["source_info"]["chunk_size"] == min_chunk
    assert init_payload["source_info"]["total_chunk_count"] == 2

    assert len(put_requests) == 2
    h0 = _headers_lower(put_requests[0])
    assert h0["content-range"] == f"bytes 0-{min_chunk - 1}/{total_size}"
    assert h0["content-length"] == str(min_chunk)
    assert len(put_requests[0].data) == min_chunk
    assert put_requests[0].data[:8] == b"AAAAAAAA"

    h1 = _headers_lower(put_requests[1])
    assert h1["content-range"] == f"bytes {min_chunk}-{total_size - 1}/{total_size}"
    assert h1["content-length"] == str(total_size - min_chunk)
    assert len(put_requests[1].data) == total_size - min_chunk
    assert put_requests[1].data[:8] == b"BBBBBBBB"


def test_tiktok_publisher_bee_v8_chunk_plan_regression(tmp_path):
    """Regressão do bug da abelha v8 (11/12 19h): arquivo de 12.783.384 bytes
    (12,19 MiB) com o chunk padrão de 10 MiB. O piso dá total_chunk_count=1,
    mas chunk_size=10 MiB < arquivo — o TikTok rejeitou no init com
    'The chunk size is invalid' (400 invalid_params). Com um único chunk, o
    chunk_size declarado tem que ser o tamanho do arquivo. (Tentar total=2
    também é rejeitado: 'The total chunk count is invalid' — o TikTok
    espera o piso.)"""
    video_file = tmp_path / "abelha_v8.mp4"
    video_file.write_bytes(b"V" * 12783384)
    meta = MetadataGenerator().generate("Abelha v8", "tiktok")
    pub = TikTokPublisher(
        access_token="tt_token_ok",
        refresh_token=None,
        client_key=None,
        client_secret=None,
        expires_at=time.time() + 7200,
        poll_interval=0,
    )
    chunk_size, total, ranges = pub._plan_chunks(12783384)
    assert chunk_size == 12783384
    assert total == 1
    assert ranges == [(0, 12783383)]
    assert sum(end - start + 1 for start, end in ranges) == 12783384


def test_tiktok_publisher_errors_incomplete_failed_rate_limit_and_timeout(tmp_path):
    video_file = tmp_path / "video.mp4"
    video_file.write_bytes(b"MP4DATA")
    meta = MetadataGenerator().generate("Teste de falhas", "tiktok")
    secret_tok = "tt_super_secret_999"
    pub = TikTokPublisher(
        access_token=secret_tok,
        refresh_token=None,
        client_key=None,
        client_secret=None,
        expires_at=time.time() + 7200,  # token válido: não herdar a expiração do .env real
        max_poll_attempts=2,
        poll_interval=0,
    )

    # 1) Missing upload_url in init response -> failed
    with patch(
        "urllib.request.urlopen",
        return_value=_create_mock_response({"data": {"publish_id": "tt_no_url"}}),
    ):
        res_missing_url = pub.publish(video_file, meta)
    assert res_missing_url.success is False
    assert res_missing_url.status == "failed"
    assert "upload_url" in res_missing_url.error_message

    # 2) Terminal FAILED status during polling -> failed
    with patch(
        "urllib.request.urlopen",
        side_effect=[
            _create_mock_response(
                {
                    "data": {
                        "publish_id": "tt_fail_1",
                        "upload_url": "https://open-upload.tiktokapis.com/u/1",
                    }
                }
            ),
            _create_mock_response(b""),
            _create_mock_response(
                {"data": {"status": "FAILED", "fail_reason": "invalid_file_format"}}
            ),
        ],
    ):
        res_failed_poll = pub.publish(video_file, meta)
    assert res_failed_poll.success is False
    assert res_failed_poll.status == "failed"
    assert "invalid_file_format" in res_failed_poll.error_message

    # 3) Polling timeout after chunks uploaded -> pending_reconciliation
    with patch(
        "urllib.request.urlopen",
        side_effect=[
            _create_mock_response(
                {
                    "data": {
                        "publish_id": "tt_timeout_1",
                        "upload_url": "https://open-upload.tiktokapis.com/u/2",
                    }
                }
            ),
            _create_mock_response(b""),
            _create_mock_response({"data": {"status": "PROCESSING_UPLOAD"}}),
            _create_mock_response({"data": {"status": "PROCESSING_UPLOAD"}}),
        ],
    ):
        res_timeout = pub.publish(video_file, meta)
    assert res_timeout.success is False
    assert res_timeout.status == "pending_reconciliation"
    assert res_timeout.publication_id == "tt_timeout_1"

    # 4) HTTP 429 rate limit with token redaction (T-20-04)
    rate_err = _http_error(
        TikTokPublisher.INIT_ENDPOINT,
        429,
        "Too Many Requests",
        f'{{"error":"rate_limit","token_echo":"{secret_tok}"}}',
    )
    with patch("urllib.request.urlopen", side_effect=rate_err):
        res_429 = pub.publish(video_file, meta)
    assert res_429.success is False
    assert res_429.status == "failed"
    assert "HTTP 429" in res_429.error_message
    assert secret_tok not in res_429.error_message


# ---------------------------------------------------------------------------
# InstagramPublisher (Meta Graph API v21.0: resumable + IN_PROGRESS/FINISHED)
# ---------------------------------------------------------------------------
def test_instagram_publisher_resumable_upload_and_polling_success(tmp_path):
    dummy_video = tmp_path / "reel.mp4"
    video_bytes = b"REELS_BINARY_STREAM_DATA"
    dummy_video.write_bytes(video_bytes)
    meta = MetadataGenerator().generate("Curiosidade no Reels", "instagram")

    pub = InstagramPublisher(
        access_token="ig_secret_token",
        account_id="act_123",
        max_poll_attempts=5,
        poll_interval=0,
    )
    captured_reqs = []

    responses = [
        _create_mock_response(
            {
                "id": "container_abc",
                "uri": "https://rupload.facebook.com/ig-api-upload/v21.0/container_abc",
            }
        ),
        _create_mock_response({"success": True}),
        _create_mock_response({"status_code": "IN_PROGRESS"}),
        _create_mock_response({"status_code": "IN_PROGRESS"}),
        _create_mock_response({"status_code": "FINISHED"}),
        _create_mock_response({"id": "reel_xyz"}),
    ]

    def fake_urlopen(req, timeout=None):
        captured_reqs.append(req)
        return responses.pop(0)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = pub.publish(dummy_video, meta)

    assert res.success is True
    assert res.status == "published"
    assert res.publication_id == "reel_xyz"
    assert res.url == "https://www.instagram.com/reel/reel_xyz/"
    assert len(captured_reqs) == 6

    # (a) POST /{account_id}/media with upload_type=resumable
    container_req = captured_reqs[0]
    assert container_req.get_method() == "POST"
    assert container_req.full_url.endswith("/v21.0/act_123/media")
    container_form = dict(urllib.parse.parse_qsl(container_req.data.decode("utf-8")))
    assert container_form["media_type"] == "REELS"
    assert container_form["upload_type"] == "resumable"

    # (b) POST rupload.facebook.com with OAuth, offset, file_size
    rupload_req = captured_reqs[1]
    assert rupload_req.get_method() == "POST"
    assert rupload_req.full_url == "https://rupload.facebook.com/ig-api-upload/v21.0/container_abc"
    rupload_headers = _headers_lower(rupload_req)
    assert rupload_headers["authorization"] == "OAuth ig_secret_token"
    assert rupload_headers["offset"] == "0"
    assert rupload_headers["file_size"] == str(len(video_bytes))
    assert rupload_req.data == video_bytes

    # (c) GET /{creation_id}?fields=status_code
    poll_req = captured_reqs[2]
    assert poll_req.get_method() == "GET"
    assert "/v21.0/container_abc?" in poll_req.full_url
    assert "fields=status_code" in poll_req.full_url

    # (d) POST /{account_id}/media_publish
    pub_req = captured_reqs[5]
    assert pub_req.get_method() == "POST"
    assert pub_req.full_url.endswith("/v21.0/act_123/media_publish")
    pub_form = dict(urllib.parse.parse_qsl(pub_req.data.decode("utf-8")))
    assert pub_form["creation_id"] == "container_abc"


def test_instagram_publisher_scheduled_skips_media_publish(tmp_path):
    """Com scheduled_for, o container é criado com scheduled_publish_time e a
    Meta publica sozinha no horário: media_publish NÃO é chamado (chamá-lo
    publicaria o Reel imediatamente, anulando o agendamento)."""
    dummy_video = tmp_path / "reel.mp4"
    video_bytes = b"REELS_BINARY_STREAM_DATA"
    dummy_video.write_bytes(video_bytes)
    meta = MetadataGenerator().generate("Curiosidade no Reels", "instagram")

    pub = InstagramPublisher(
        access_token="ig_secret_token",
        account_id="act_123",
        max_poll_attempts=5,
        poll_interval=0,
    )
    captured_reqs = []
    future = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=5)

    responses = [
        _create_mock_response(
            {
                "id": "container_sched",
                "uri": "https://rupload.facebook.com/ig-api-upload/v21.0/container_sched",
            }
        ),
        _create_mock_response({"success": True}),
        _create_mock_response({"status_code": "FINISHED"}),
    ]

    def fake_urlopen(req, timeout=None):
        captured_reqs.append(req)
        return responses.pop(0)

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = pub.publish(dummy_video, meta, scheduled_for=future)

    assert res.success is True
    assert res.status == "scheduled"
    assert res.publication_id == "container_sched"
    assert res.url is None
    assert res.scheduled_for == future
    assert not any("media_publish" in r.full_url for r in captured_reqs)

    container_req = captured_reqs[0]
    container_form = dict(urllib.parse.parse_qsl(container_req.data.decode("utf-8")))
    assert container_form["scheduled_publish_time"] == str(int(future.timestamp()))


def test_instagram_publisher_error_status_polling_timeout_incomplete_and_429(tmp_path):
    dummy_video = tmp_path / "reel.mp4"
    dummy_video.write_bytes(b"REELDATA")
    meta = MetadataGenerator().generate("Reels edge cases", "instagram")
    secret_tok = "ig_tok_secret_777"
    pub = InstagramPublisher(
        access_token=secret_tok,
        account_id="act_123",
        max_poll_attempts=2,
        poll_interval=0,
    )

    # 1) status_code == "ERROR" -> fails immediately without calling media_publish
    calls_on_error = []

    def side_effect_error(req, timeout=None):
        calls_on_error.append(req.full_url)
        if req.full_url.endswith("/media"):
            return _create_mock_response(
                {"id": "c_err", "uri": "https://rupload.facebook.com/ig-api-upload/v21.0/c_err"}
            )
        if "rupload.facebook.com" in req.full_url:
            return _create_mock_response({"success": True})
        return _create_mock_response({"status_code": "ERROR"})

    with patch("urllib.request.urlopen", side_effect=side_effect_error):
        res_err = pub.publish(dummy_video, meta)
    assert res_err.success is False
    assert res_err.status == "failed"
    assert "ERROR" in res_err.error_message
    assert not any("media_publish" in u for u in calls_on_error)

    # 2) Polling timeout (stuck in IN_PROGRESS beyond max_poll_attempts) -> fails before media_publish
    with patch(
        "urllib.request.urlopen",
        side_effect=[
            _create_mock_response(
                {"id": "c_slow", "uri": "https://rupload.facebook.com/ig-api-upload/v21.0/c_slow"}
            ),
            _create_mock_response({"success": True}),
            _create_mock_response({"status_code": "IN_PROGRESS"}),
            _create_mock_response({"status_code": "IN_PROGRESS"}),
        ],
    ):
        res_poll_timeout = pub.publish(dummy_video, meta)
    assert res_poll_timeout.success is False
    assert res_poll_timeout.status == "failed"
    assert "IN_PROGRESS" in res_poll_timeout.error_message

    # 3) Uncertain timeout during POST /media_publish -> pending_reconciliation
    with patch(
        "urllib.request.urlopen",
        side_effect=[
            _create_mock_response(
                {"id": "c_pub_to", "uri": "https://rupload.facebook.com/ig-api-upload/v21.0/c_pub_to"}
            ),
            _create_mock_response({"success": True}),
            _create_mock_response({"status_code": "FINISHED"}),
            TimeoutError("Socket timed out waiting for media_publish response"),
        ],
    ):
        res_pub_timeout = pub.publish(dummy_video, meta)
    assert res_pub_timeout.success is False
    assert res_pub_timeout.status == "pending_reconciliation"
    assert res_pub_timeout.publication_id == "c_pub_to"

    # 4) Incomplete container response (missing uri) & HTTP 429 rate limit with token redaction
    with patch("urllib.request.urlopen", return_value=_create_mock_response({"id": "c_no_uri"})):
        res_incomplete = pub.publish(dummy_video, meta)
    assert res_incomplete.success is False
    assert res_incomplete.status == "failed"
    assert "uri" in res_incomplete.error_message

    err_429 = _http_error(
        f"https://graph.facebook.com/v21.0/act_123/media?access_token={secret_tok}",
        429,
        "Too Many Requests",
        f'{{"error":{{"message":"User request limit reached {secret_tok}"}}}}',
    )
    with patch("urllib.request.urlopen", side_effect=err_429):
        res_429 = pub.publish(dummy_video, meta)
    assert res_429.success is False
    assert "HTTP 429" in res_429.error_message
    assert secret_tok not in res_429.error_message


# ---------------------------------------------------------------------------
# YouTubePublisher (OAuth 2.0 refresh_token cache + multipart + 401 retry)
# ---------------------------------------------------------------------------
def test_youtube_publisher_caches_access_token_until_near_expiry(tmp_path):
    dummy_video = tmp_path / "short.mp4"
    dummy_video.write_bytes(b"YT_SHORT_DATA")
    meta = MetadataGenerator().generate("Curiosidade no Shorts", "youtube")

    now = [1000.0]
    pub = YouTubePublisher(
        refresh_token="yt_refresh_tok_secret",
        client_id="yt_client_id_123",
        client_secret="yt_client_secret_xyz",
        clock=lambda: now[0],
    )

    token_calls = []
    upload_calls = []
    token_counter = [0]

    def fake_urlopen(req, timeout=None):
        if req.full_url == YouTubePublisher.TOKEN_ENDPOINT:
            token_calls.append(req)
            token_counter[0] += 1
            return _create_mock_response(
                {
                    "access_token": f"ya29.fresh_access_{token_counter[0]}",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                }
            )
        upload_calls.append(req)
        return _create_mock_response({"id": f"yt_vid_{len(upload_calls)}"})

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        # 1st call: refreshes token + uploads
        r1 = pub.publish(dummy_video, meta)
        assert r1.success is True
        assert r1.publication_id == "yt_vid_1"
        assert len(token_calls) == 1
        assert len(upload_calls) == 1
        assert pub.expires_at == pytest.approx(4600.0)

        # Verify OAuth form fields & multipart Bearer token
        oauth_form = dict(urllib.parse.parse_qsl(token_calls[0].data.decode("utf-8")))
        assert oauth_form == {
            "client_id": "yt_client_id_123",
            "client_secret": "yt_client_secret_xyz",
            "refresh_token": "yt_refresh_tok_secret",
            "grant_type": "refresh_token",
        }
        up1_headers = _headers_lower(upload_calls[0])
        assert up1_headers["authorization"] == "Bearer ya29.fresh_access_1"
        assert up1_headers["content-type"].startswith("multipart/related; boundary=")

        # 2nd call well before expiry (t=2500 < 4600 - 60): reuses cached access_token!
        now[0] = 2500.0
        r2 = pub.publish(dummy_video, meta)
        assert r2.success is True
        assert r2.publication_id == "yt_vid_2"
        assert len(token_calls) == 1
        assert len(upload_calls) == 2

        # 3rd call near expiry (t=4550 >= 4600 - 60): refreshes token!
        now[0] = 4550.0
        r3 = pub.publish(dummy_video, meta)
        assert r3.success is True
        assert r3.publication_id == "yt_vid_3"
        assert len(token_calls) == 2
        assert _headers_lower(upload_calls[2])["authorization"] == "Bearer ya29.fresh_access_2"


def test_youtube_publisher_retries_once_on_http_401_and_handles_errors(tmp_path):
    dummy_video = tmp_path / "short.mp4"
    dummy_video.write_bytes(b"YT_SHORT_DATA")
    meta = MetadataGenerator().generate("Teste 401 retry", "youtube")

    pub = YouTubePublisher(
        access_token="ya29.stale_cached_token",
        refresh_token="yt_refresh_secret_1",
        client_id="yt_cid",
        client_secret="yt_csec_secret_2",
    )

    # 1) Upload returns 401 -> refreshes once -> retries upload once -> succeeds
    events = []

    def side_effect_401_recover(req, timeout=None):
        if req.full_url == YouTubePublisher.TOKEN_ENDPOINT:
            events.append("refresh")
            return _create_mock_response({"access_token": "ya29.recovered_tok", "expires_in": 3600})
        auth = _headers_lower(req)["authorization"]
        events.append(f"upload:{auth}")
        if auth == "Bearer ya29.stale_cached_token":
            raise _http_error(YouTubePublisher.UPLOAD_ENDPOINT, 401, "Unauthorized", "Invalid Credentials")
        return _create_mock_response({"id": "yt_after_401"})

    with patch("urllib.request.urlopen", side_effect=side_effect_401_recover):
        res_ok = pub.publish(dummy_video, meta)

    assert res_ok.success is True
    assert res_ok.publication_id == "yt_after_401"
    assert events == [
        "upload:Bearer ya29.stale_cached_token",
        "refresh",
        "upload:Bearer ya29.recovered_tok",
    ]

    # 2) Persistent 401 -> retries only ONCE (2 uploads + 1 refresh total), then fails without leaking secrets
    persistent_events = []

    def side_effect_persistent_401(req, timeout=None):
        if req.full_url == YouTubePublisher.TOKEN_ENDPOINT:
            persistent_events.append("refresh")
            return _create_mock_response({"access_token": "ya29.still_401_secret", "expires_in": 3600})
        persistent_events.append("upload")
        raise _http_error(
            YouTubePublisher.UPLOAD_ENDPOINT,
            401,
            "Unauthorized",
            "rejected yt_csec_secret_2 yt_refresh_secret_1 ya29.still_401_secret",
        )

    with patch("urllib.request.urlopen", side_effect=side_effect_persistent_401):
        res_401_fail = pub.publish(dummy_video, meta)

    assert res_401_fail.success is False
    assert res_401_fail.status == "failed"
    assert persistent_events == ["upload", "refresh", "upload"]
    assert "HTTP 401" in res_401_fail.error_message
    assert "yt_csec_secret_2" not in res_401_fail.error_message
    assert "yt_refresh_secret_1" not in res_401_fail.error_message
    assert "ya29.still_401_secret" not in res_401_fail.error_message

    # 3) Incomplete upload response ({}) & uncertain upload timeout & HTTP 429
    with patch("urllib.request.urlopen", return_value=_create_mock_response({})):
        res_incomplete = pub.publish(dummy_video, meta)
    assert res_incomplete.success is False
    assert res_incomplete.status == "failed"

    with patch("urllib.request.urlopen", side_effect=TimeoutError("Multipart stream timed out")):
        res_timeout = pub.publish(dummy_video, meta)
    assert res_timeout.success is False
    assert res_timeout.status == "pending_reconciliation"

    with patch(
        "urllib.request.urlopen",
        side_effect=_http_error(YouTubePublisher.UPLOAD_ENDPOINT, 429, "Too Many Requests", "quotaExceeded"),
    ):
        res_429 = pub.publish(dummy_video, meta)
    assert res_429.success is False
    assert res_429.status == "failed"
    assert "HTTP 429" in res_429.error_message


# TikTokPublisher — refresh OAuth2 (access token 2h / refresh token 180 dias)
# ---------------------------------------------------------------------------


def _tiktok_token_response(**overrides):
    payload = {
        "access_token": "tt_new_access",
        "refresh_token": "tt_new_refresh",
        "expires_in": 7200,
        "refresh_expires_in": 15552000,
        "open_id": "open_id_test_1",
        "scope": "user.info.basic,video.upload,video.publish",
        "token_type": "Bearer",
    }
    payload.update(overrides)
    return _create_mock_response(payload)


def _make_tiktok_publisher(tmp_path, **overrides):
    kwargs = dict(
        access_token="tt_old_access",
        refresh_token="tt_old_refresh",
        client_key="tt_client_key_1",
        client_secret="tt_client_secret_1",
        # Token válido por padrão: sem expires_at explícito o publisher herdaria
        # TIKTOK_TOKEN_EXPIRES_AT do .env real — e os testes passariam a
        # depender do token real estar válido (quebrou quando ele expirou).
        expires_at=time.time() + 7200,
        poll_interval=0,
        env_path=tmp_path / ".env",
    )
    kwargs.update(overrides)
    return TikTokPublisher(**kwargs)


def _tiktok_publish_success_responses(publish_id="tt_9"):
    return [
        _create_mock_response(
            {
                "data": {
                    "publish_id": publish_id,
                    "upload_url": f"https://upload.example/{publish_id}",
                },
                "error": {"code": "ok"},
            }
        ),
        _create_mock_response(b""),
        _create_mock_response(
            {
                "data": {
                    "status": "PUBLISH_COMPLETE",
                    "publicaly_available_post_id": [7499001122],
                },
                "error": {"code": "ok"},
            }
        ),
    ]


def test_tiktok_refresh_renews_tokens_and_persists_to_env(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("OTHER_KEY=keep\nTIKTOK_ACCESS_TOKEN=tt_old_access\n")
    pub = _make_tiktok_publisher(tmp_path)
    captured = []

    def fake_urlopen(req, timeout=None):
        captured.append(req)
        return _tiktok_token_response()

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        new_token = pub._refresh_access_token()

    assert new_token == "tt_new_access"
    assert pub.access_token == "tt_new_access"
    assert pub.refresh_token == "tt_new_refresh"
    assert pub.expires_at is not None and pub.expires_at > time.time()
    assert pub.refresh_expires_at is not None and pub.refresh_expires_at > time.time()

    assert len(captured) == 1
    req = captured[0]
    assert req.full_url == TikTokPublisher.TOKEN_ENDPOINT
    assert req.full_url.endswith("/oauth/token/")  # barra final obrigatória
    assert req.get_method() == "POST"
    body = urllib.parse.parse_qs(req.data.decode("utf-8"))
    assert body["grant_type"] == ["refresh_token"]
    assert body["client_key"] == ["tt_client_key_1"]
    assert body["client_secret"] == ["tt_client_secret_1"]
    assert body["refresh_token"] == ["tt_old_refresh"]

    saved = env_file.read_text(encoding="utf-8")
    assert "OTHER_KEY=keep" in saved
    assert "TIKTOK_ACCESS_TOKEN=tt_new_access" in saved
    assert "TIKTOK_REFRESH_TOKEN=tt_new_refresh" in saved
    assert "TIKTOK_TOKEN_EXPIRES_AT=" in saved
    assert "TIKTOK_REFRESH_EXPIRES_AT=" in saved
    assert "TIKTOK_OPEN_ID=open_id_test_1" in saved
    assert "tt_old_access" not in saved
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


def test_tiktok_refresh_without_credentials_raises(tmp_path):
    pub = TikTokPublisher(
        access_token="tok",
        refresh_token=None,
        client_key=None,
        client_secret=None,
        poll_interval=0,
        env_path=tmp_path / ".env",
    )
    with pytest.raises(ValueError, match="Refresh do TikTok indisponível"):
        pub._refresh_access_token()


def test_tiktok_refresh_incomplete_response_raises(tmp_path):
    pub = _make_tiktok_publisher(tmp_path)
    with patch("urllib.request.urlopen", return_value=_create_mock_response({})):
        with pytest.raises(ValueError, match="access_token ausente"):
            pub._refresh_access_token()


def test_tiktok_publish_refreshes_expired_token_before_init(tmp_path):
    dummy_video = tmp_path / "video.mp4"
    dummy_video.write_bytes(b"SMALL")
    meta = MetadataGenerator().generate("Curiosidade", "tiktok")
    pub = _make_tiktok_publisher(tmp_path, expires_at=time.time() - 3600)
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(req)
        if req.full_url == TikTokPublisher.TOKEN_ENDPOINT:
            return _tiktok_token_response()
        if req.full_url == TikTokPublisher.INIT_ENDPOINT:
            return _tiktok_publish_success_responses()[0]
        if req.get_method() == "PUT":
            return _create_mock_response(b"")
        return _create_mock_response(
            {
                "data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [1]},
                "error": {"code": "ok"},
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = pub.publish(dummy_video, meta)

    assert res.success is True
    assert res.status == "published"
    assert calls[0].full_url == TikTokPublisher.TOKEN_ENDPOINT  # refresh antes do init
    init_req = next(r for r in calls if r.full_url == TikTokPublisher.INIT_ENDPOINT)
    assert _headers_lower(init_req)["authorization"] == "Bearer tt_new_access"


def test_tiktok_publish_retries_once_after_401_on_init(tmp_path):
    dummy_video = tmp_path / "video.mp4"
    dummy_video.write_bytes(b"SMALL")
    meta = MetadataGenerator().generate("Curiosidade", "tiktok")
    pub = _make_tiktok_publisher(tmp_path)  # sem expires_at: token considerado válido
    events = []

    def fake_urlopen(req, timeout=None):
        if req.full_url == TikTokPublisher.TOKEN_ENDPOINT:
            events.append("refresh")
            return _tiktok_token_response()
        if req.full_url == TikTokPublisher.INIT_ENDPOINT:
            auth = _headers_lower(req)["authorization"]
            events.append(f"init:{auth}")
            if auth == "Bearer tt_old_access":
                raise _http_error(
                    TikTokPublisher.INIT_ENDPOINT, 401, "Unauthorized", "invalid token"
                )
            return _tiktok_publish_success_responses()[0]
        if req.get_method() == "PUT":
            return _create_mock_response(b"")
        return _create_mock_response(
            {"data": {"status": "PUBLISH_COMPLETE"}, "error": {"code": "ok"}}
        )

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = pub.publish(dummy_video, meta)

    assert res.success is True
    assert events == [
        "init:Bearer tt_old_access",
        "refresh",
        "init:Bearer tt_new_access",
    ]


def test_tiktok_publish_persistent_401_after_refresh_fails_without_leaking(tmp_path):
    dummy_video = tmp_path / "video.mp4"
    dummy_video.write_bytes(b"SMALL")
    meta = MetadataGenerator().generate("Curiosidade", "tiktok")
    pub = _make_tiktok_publisher(tmp_path)
    events = []

    def fake_urlopen(req, timeout=None):
        if req.full_url == TikTokPublisher.TOKEN_ENDPOINT:
            events.append("refresh")
            return _tiktok_token_response()
        if req.full_url == TikTokPublisher.INIT_ENDPOINT:
            events.append("init")
            raise _http_error(
                TikTokPublisher.INIT_ENDPOINT,
                401,
                "Unauthorized",
                "rejected tt_client_secret_1 tt_old_refresh tt_new_access",
            )
        raise AssertionError("não deve chegar ao upload")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        res = pub.publish(dummy_video, meta)

    assert res.success is False
    assert res.status == "failed"
    assert events == ["init", "refresh", "init"]  # retry uma única vez
    assert "HTTP 401" in res.error_message
    assert "tt_client_secret_1" not in res.error_message
    assert "tt_old_refresh" not in res.error_message
    assert "tt_new_access" not in res.error_message


def test_tiktok_publish_refresh_failure_fails_closed(tmp_path):
    dummy_video = tmp_path / "video.mp4"
    dummy_video.write_bytes(b"SMALL")
    meta = MetadataGenerator().generate("Curiosidade", "tiktok")
    pub = _make_tiktok_publisher(tmp_path, expires_at=time.time() - 10)
    with patch("urllib.request.urlopen", return_value=_create_mock_response({})):
        res = pub.publish(dummy_video, meta)
    assert res.success is False
    assert res.status == "failed"
    assert "access_token ausente" in res.error_message
    assert "tt_client_secret_1" not in res.error_message
    assert "tt_old_refresh" not in res.error_message


def test_tiktok_publish_without_token_or_refresh_fails(tmp_path):
    dummy_video = tmp_path / "video.mp4"
    dummy_video.write_bytes(b"SMALL")
    meta = MetadataGenerator().generate("Curiosidade", "tiktok")
    pub = TikTokPublisher(
        access_token="",
        refresh_token=None,
        client_key=None,
        client_secret=None,
        poll_interval=0,
    )
    with patch("urllib.request.urlopen", side_effect=AssertionError("não deve chamar a API")):
        res = pub.publish(dummy_video, meta)
    assert res.success is False
    assert res.status == "failed"
    assert "não configurado" in res.error_message


def test_tiktok_parse_expiry_iso_epoch_and_invalid():
    from viralpanel.publishing.tiktok import _parse_expiry

    assert _parse_expiry("2026-12-11T02:16:00+00:00") == datetime(
        2026, 12, 11, 2, 16, tzinfo=timezone.utc
    ).timestamp()
    assert _parse_expiry("1797000000") == 1797000000.0
    assert _parse_expiry(None) is None
    assert _parse_expiry("") is None
    assert _parse_expiry("não-é-data") is None
