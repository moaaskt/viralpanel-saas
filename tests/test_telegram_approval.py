import fakeredis
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.config import Settings
from viralpanel.database import Base
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import Asset, PipelineRun, Publication, Script, SourceVideo
from viralpanel.telegram.approval import (
    ApprovalCallback,
    build_approval_inline_keyboard,
    parse_approval_callback_data,
)
from viralpanel.telegram.client import MockTelegramClient
from viralpanel.telegram.service import MAX_PROCESSED_CALLBACKS, SupervisionService

AUTHORIZED_CHAT_ID = "999888777"


def _make_locker() -> IdempotencyManager:
    return IdempotencyManager(client=fakeredis.FakeRedis())


def _make_service(
    client: MockTelegramClient | None = None,
    supervised_mode: bool = True,
    authorized_chat_id: str | None = AUTHORIZED_CHAT_ID,
    locker: IdempotencyManager | None = None,
) -> SupervisionService:
    return SupervisionService(
        client=client or MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID),
        supervised_mode=supervised_mode,
        authorized_chat_id=authorized_chat_id,
        locker=locker or _make_locker(),
    )


def _setup_db_with_produced_video(tmp_path):
    eng = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    video_file = tmp_path / "final_reaction_9x16.mp4"
    video_file.write_bytes(b"MOCKMP4DATA")

    with factory() as db:
        src = SourceVideo(
            url="https://www.tiktok.com/@creator/video/777",
            author="creator",
            score=125.0,
            status="produced",
        )
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id,
            hook="Disciplina vence talento.",
            script_text="Texto completo.",
            version=1,
        )
        db.add(script)
        db.flush()
        asset = Asset(
            script_id=script.id,
            asset_type="final_video",
            file_path=str(video_file),
            duration_seconds=15.0,
        )
        db.add(asset)
        db.flush()
        run = PipelineRun(
            stage="supervision",
            status="running",
            run_metadata={"final_asset_id": asset.id, "selected_video_id": src.id},
        )
        db.add(run)
        db.commit()
        return factory, run.id, asset.id, src.id


def test_build_approval_inline_keyboard_emits_three_granular_rows():
    markup = build_approval_inline_keyboard("run-abc")
    rows = markup["inline_keyboard"]
    assert len(rows) == 3

    assert rows[0] == [
        {"text": "TikTok 🎵", "callback_data": "ap:tt:run-abc"},
        {"text": "Instagram 📸", "callback_data": "ap:ig:run-abc"},
        {"text": "Facebook 📘", "callback_data": "ap:fb:run-abc"},
        {"text": "YouTube ▶️", "callback_data": "ap:yt:run-abc"},
    ]
    assert rows[1] == [
        {"text": "Aprovar Todas ✅", "callback_data": "aa:run-abc"},
    ]
    assert rows[2] == [
        {"text": "Rejeitar ❌", "callback_data": "rj:run-abc"},
    ]


def test_approval_keyboard_fits_64_bytes_with_long_run_id():
    """E2E inteligencia-artificial 12/12: o formato antigo
    (approve_platform:instagram:<run_id>) tinha 68 bytes e o Telegram
    rejeitou o envio com BUTTON_DATA_INVALID. O compacto cabe."""
    run_id = "e2e-saas-inteligencia-artificial-20261212"
    markup = build_approval_inline_keyboard(run_id)
    for row in markup["inline_keyboard"]:
        for button in row:
            assert len(button["callback_data"].encode("utf-8")) <= 64


def test_approval_keyboard_rejects_run_id_over_64_bytes():
    with pytest.raises(ValueError, match="64 bytes"):
        build_approval_inline_keyboard("r" * 60)


def test_parse_approval_callback_data_compact_format():
    c = parse_approval_callback_data("ap:ig:e2e-saas-inteligencia-artificial-20261212")
    assert c == ApprovalCallback(
        action="approve_platform",
        run_id="e2e-saas-inteligencia-artificial-20261212",
        platform="instagram",
    )
    assert parse_approval_callback_data("aa:run-10").action == "approve_all"
    assert parse_approval_callback_data("rj:run-10").action == "reject"
    with pytest.raises(ValueError):
        parse_approval_callback_data("ap:xx:run-10")


def test_parse_approval_callback_data_granular_and_backward_compatible():
    c_tt = parse_approval_callback_data("approve_platform:tiktok:run-10")
    assert c_tt == ApprovalCallback(action="approve_platform", run_id="run-10", platform="tiktok")
    action, run_id, platform = c_tt
    assert (action, run_id, platform) == ("approve_platform", "run-10", "tiktok")

    c_ig = parse_approval_callback_data("approve_platform:instagram:run-10")
    assert c_ig.platform == "instagram"

    c_fb = parse_approval_callback_data("approve_platform:facebook:run-10")
    assert c_fb == ApprovalCallback(
        action="approve_platform", run_id="run-10", platform="facebook"
    )

    c_yt = parse_approval_callback_data("approve_platform:youtube:run-10")
    assert c_yt.platform == "youtube"

    c_all = parse_approval_callback_data("approve_all:run-10")
    assert c_all == ApprovalCallback(action="approve_all", run_id="run-10", platform=None)

    # Backward compatibility for legacy approve:<run_id>
    c_legacy = parse_approval_callback_data("approve:run-10")
    assert c_legacy == ApprovalCallback(action="approve_all", run_id="run-10", platform=None)

    c_rej = parse_approval_callback_data("reject:run-10")
    assert c_rej == ApprovalCallback(action="reject", run_id="run-10", platform=None)

    for invalid in (
        "",
        "approve_all",
        "approve_platform:snapchat:run-10",
        "approve_platform:tiktok:",
        "approve_platform:tiktok:extra:part",
        "unknown:run-10",
        "reject:",
    ):
        with pytest.raises(ValueError):
            parse_approval_callback_data(invalid)


def test_supervised_mode_sends_video_preview_and_handles_granular_approve(tmp_path):
    factory, run_id, asset_id, src_id = _setup_db_with_produced_video(tmp_path)
    client = MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID)
    service = _make_service(client=client, supervised_mode=True)

    published_calls: list[dict] = []

    class RecordingPublishingService:
        def publish_asset(self, db, asset, script, platforms=None):
            published_calls.append({"asset_id": asset.id, "platforms": platforms})
            return []

    pub_service = RecordingPublishingService()

    with factory() as db:
        run = db.get(PipelineRun, run_id)
        asset = db.get(Asset, asset_id)
        status = service.handle_post_production(
            db, run, asset, hook="Disciplina vence talento.", score=125.0
        )
        assert status == "awaiting_approval"
        assert len(client.videos) == 1

        rows = client.videos[0]["reply_markup"]["inline_keyboard"]
        assert len(rows) == 3
        assert rows[0][0]["callback_data"] == f"ap:tt:{run_id}"
        assert rows[0][2]["callback_data"] == f"ap:fb:{run_id}"
        assert rows[1][0]["callback_data"] == f"aa:{run_id}"
        assert rows[2][0]["callback_data"] == f"rj:{run_id}"

        decision_tt = service.process_callback(
            db,
            f"approve_platform:tiktok:{run_id}",
            callback_query_id="cb-tt-1",
            publishing_service=pub_service,
            chat_id=AUTHORIZED_CHAT_ID,
        )
        assert decision_tt == "approved"
        assert published_calls == [{"asset_id": asset_id, "platforms": ["tiktok"]}]
        assert db.get(SourceVideo, src_id).status == "approved"
        meta = db.get(PipelineRun, run_id).run_metadata
        assert meta["approval_status"] == "approved"
        assert meta["approved_asset_id"] == asset_id
        assert meta["approved_platforms"] == ["tiktok"]

        # Granular approval specifically for Facebook
        decision_fb = service.process_callback(
            db,
            f"approve_platform:facebook:{run_id}",
            callback_query_id="cb-fb-2",
            publishing_service=pub_service,
            chat_id=AUTHORIZED_CHAT_ID,
        )
        assert decision_fb == "approved"
        assert published_calls[-1] == {"asset_id": asset_id, "platforms": ["facebook"]}
        assert db.get(PipelineRun, run_id).run_metadata["approved_platforms"] == [
            "tiktok",
            "facebook",
        ]

        # Approve remaining via approve_all -> only remaining platforms dispatched
        decision_rest = service.process_callback(
            db,
            f"approve_all:{run_id}",
            callback_query_id="cb-all-3",
            publishing_service=pub_service,
            chat_id=AUTHORIZED_CHAT_ID,
        )
        assert decision_rest == "approved"
        assert published_calls[-1] == {
            "asset_id": asset_id,
            "platforms": ["instagram", "youtube"],
        }


def test_fail_closed_chat_id_rejection_in_callback_and_update(tmp_path, monkeypatch):
    factory, run_id, _, src_id = _setup_db_with_produced_video(tmp_path)
    client = MockTelegramClient()

    # 1. TELEGRAM_CHAT_ID unset -> fail-closed PermissionError
    monkeypatch.setattr(
        "viralpanel.telegram.service.get_settings",
        lambda: Settings(telegram_chat_id=None, _env_file=None),
    )
    service_unset = SupervisionService(
        client=client, supervised_mode=True, authorized_chat_id=None, locker=_make_locker()
    )

    with factory() as db:
        with pytest.raises(PermissionError, match="TELEGRAM_CHAT_ID"):
            service_unset.process_callback(
                db, f"approve_all:{run_id}", callback_query_id="cb-1", chat_id="12345"
            )
        with pytest.raises(PermissionError, match="TELEGRAM_CHAT_ID"):
            service_unset.process_telegram_update(
                db,
                {
                    "update_id": 100,
                    "callback_query": {
                        "id": "cb-100",
                        "data": f"approve_all:{run_id}",
                        "message": {"chat": {"id": 12345}},
                    },
                },
            )

    # 2. TELEGRAM_CHAT_ID configured, wrong or missing chat_id -> PermissionError
    service_auth = _make_service(client=client, authorized_chat_id=AUTHORIZED_CHAT_ID)
    with factory() as db:
        with pytest.raises(PermissionError):
            service_auth.process_callback(
                db, f"approve_all:{run_id}", callback_query_id="cb-2", chat_id="intruder-999"
            )
        with pytest.raises(PermissionError):
            service_auth.process_callback(
                db, f"approve_all:{run_id}", callback_query_id="cb-3", chat_id=None
            )
        with pytest.raises(PermissionError):
            service_auth.process_telegram_update(
                db,
                {
                    "update_id": 101,
                    "callback_query": {
                        "id": "cb-101",
                        "data": f"approve_all:{run_id}",
                        "message": {"chat": {"id": -100999}},
                    },
                },
            )
        assert db.get(SourceVideo, src_id).status == "produced"


def test_atomic_idempotency_lock_blocks_concurrent_and_duplicate_callbacks(tmp_path):
    factory, run_id, asset_id, _ = _setup_db_with_produced_video(tmp_path)
    shared_redis = fakeredis.FakeRedis()
    locker = IdempotencyManager(client=shared_redis)
    service = _make_service(locker=locker)

    publish_count = {"calls": 0}

    class CountingPubService:
        def publish_asset(self, db, asset, script, platforms=None):
            publish_count["calls"] += 1
            return []

    update_payload = {
        "update_id": 5001,
        "callback_query": {
            "id": "cb-same-5001",
            "data": f"approve_all:{run_id}",
            "message": {"chat": {"id": int(AUTHORIZED_CHAT_ID)}},
        },
    }

    with factory() as db:
        first = service.process_telegram_update(
            db, update_payload, publishing_service=CountingPubService()
        )
        assert first["status"] == "approved"
        assert publish_count["calls"] == 1
        assert shared_redis.get("viralpanel:lock:tg:cb:cb-same-5001") is not None

        # Replay via polling/webhook with exact same update -> duplicate, no re-publish
        second = service.process_telegram_update(
            db, update_payload, publishing_service=CountingPubService()
        )
        assert second["status"] == "duplicate"
        assert publish_count["calls"] == 1

    # Simulate another worker holding Redis lock BEFORE DB processed_callbacks has the key
    factory2, run_id2, _, _ = _setup_db_with_produced_video(tmp_path)
    prelocked_locker = IdempotencyManager(client=shared_redis)
    assert prelocked_locker.acquire_lock("tg:cb:cb-inflight-77", ttl_seconds=86400) is True
    service2 = _make_service(locker=prelocked_locker)

    with factory2() as db2:
        concurrent_res = service2.process_callback(
            db2,
            f"approve_all:{run_id2}",
            callback_query_id="cb-inflight-77",
            publishing_service=CountingPubService(),
            chat_id=AUTHORIZED_CHAT_ID,
        )
        assert concurrent_res == "duplicate"
        assert publish_count["calls"] == 1


def test_processed_callbacks_bounded_retention_window(tmp_path):
    factory, run_id, _, _ = _setup_db_with_produced_video(tmp_path)
    client = MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID)
    service = _make_service(client=client)

    with factory() as db:
        # Reject first, then send 60 distinct stale callbacks to test retention window
        res = service.process_callback(
            db, f"reject:{run_id}", callback_query_id="cb-0", chat_id=AUTHORIZED_CHAT_ID
        )
        assert res == "rejected"

        for idx in range(1, 65):
            stale_res = service.process_callback(
                db,
                f"approve_platform:tiktok:{run_id}",
                callback_query_id=f"cb-{idx}",
                chat_id=AUTHORIZED_CHAT_ID,
            )
            assert stale_res == "ignored"

        meta = db.get(PipelineRun, run_id).run_metadata
        processed = meta["processed_callbacks"]
        assert len(processed) == MAX_PROCESSED_CALLBACKS == 50
        assert processed[0] == "cb-15"
        assert processed[-1] == "cb-64"


def test_precedence_rejected_blocks_subsequent_approve_and_approved_ignores_stale_reject(tmp_path):
    # Case A: reject -> subsequent approve_all / approve_platform must NOT publish
    factory_a, run_a, _, src_a = _setup_db_with_produced_video(tmp_path)
    client_a = MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID)
    service_a = _make_service(client=client_a)
    pub_calls = {"count": 0}

    class SpyPublishing:
        def publish_asset(self, db, asset, script, platforms=None):
            pub_calls["count"] += 1
            return []

    with factory_a() as db:
        assert (
            service_a.process_callback(
                db, f"reject:{run_a}", callback_query_id="rej-1", chat_id=AUTHORIZED_CHAT_ID
            )
            == "rejected"
        )
        after_rej = service_a.process_callback(
            db,
            f"approve_all:{run_a}",
            callback_query_id="app-after-rej",
            publishing_service=SpyPublishing(),
            chat_id=AUTHORIZED_CHAT_ID,
        )
        assert after_rej == "ignored"
        assert pub_calls["count"] == 0
        assert db.get(SourceVideo, src_a).status == "rejected"
        assert db.get(PipelineRun, run_a).run_metadata["approval_status"] == "rejected"
        assert "rejeitado" in client_a.callbacks_answered[-1]["text"].lower()

    # Case B: approve -> subsequent stale reject is ignored
    factory_b, run_b, _, src_b = _setup_db_with_produced_video(tmp_path)
    client_b = MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID)
    service_b = _make_service(client=client_b)

    with factory_b() as db:
        assert (
            service_b.process_callback(
                db,
                f"approve_platform:youtube:{run_b}",
                callback_query_id="app-yt-1",
                publishing_service=SpyPublishing(),
                chat_id=AUTHORIZED_CHAT_ID,
            )
            == "approved"
        )
        assert pub_calls["count"] == 1
        stale_rej = service_b.process_callback(
            db,
            f"reject:{run_b}",
            callback_query_id="rej-after-app",
            chat_id=AUTHORIZED_CHAT_ID,
        )
        assert stale_rej == "ignored"
        assert db.get(SourceVideo, src_b).status == "approved"
        assert "aprovado" in client_b.callbacks_answered[-1]["text"].lower()


def test_final_asset_id_binding_rejects_missing_or_mismatched_asset(tmp_path):
    factory, run_id, asset_id, _ = _setup_db_with_produced_video(tmp_path)
    service = _make_service()

    with factory() as db:
        # Mismatched expected_asset_id raises ValueError
        with pytest.raises(ValueError, match="não corresponde ao final_asset_id"):
            service.process_callback(
                db,
                f"approve_all:{run_id}",
                callback_query_id="cb-mismatch",
                chat_id=AUTHORIZED_CHAT_ID,
                expected_asset_id="wrong-asset-id",
            )

        # Purged asset cannot be approved/published
        asset = db.get(Asset, asset_id)
        asset.status = "purged"
        db.commit()

        with pytest.raises(ValueError, match="purgado"):
            service.process_callback(
                db,
                f"approve_all:{run_id}",
                callback_query_id="cb-purged",
                chat_id=AUTHORIZED_CHAT_ID,
            )

        # Missing final_asset_id in run_metadata raises ValueError
        run = db.get(PipelineRun, run_id)
        run.run_metadata = {"selected_video_id": "some-vid"}
        db.commit()

        with pytest.raises(ValueError, match="final_asset_id"):
            service.process_callback(
                db,
                f"approve_all:{run_id}",
                callback_query_id="cb-no-asset",
                chat_id=AUTHORIZED_CHAT_ID,
            )


def test_unsupervised_mode_auto_approves_without_video_prompt(tmp_path):
    factory, run_id, asset_id, src_id = _setup_db_with_produced_video(tmp_path)
    client = MockTelegramClient()
    service = _make_service(client=client, supervised_mode=False)

    with factory() as db:
        run = db.get(PipelineRun, run_id)
        asset = db.get(Asset, asset_id)
        status = service.handle_post_production(db, run, asset, hook="Auto hook", score=99.0)
        assert status == "approved"
        assert len(client.videos) == 0
        assert db.get(SourceVideo, src_id).status == "approved"


def test_process_callback_rolls_back_on_commit_failure(tmp_path, monkeypatch):
    factory, run_id, _, src_id = _setup_db_with_produced_video(tmp_path)
    client = MockTelegramClient()
    locker = _make_locker()
    service = _make_service(client=client, supervised_mode=True, locker=locker)

    with factory() as db:
        rollback_calls = {"count": 0}
        original_rollback = db.rollback

        def spied_rollback():
            rollback_calls["count"] += 1
            return original_rollback()

        def failing_commit():
            raise RuntimeError("Simulated DB commit failure")

        monkeypatch.setattr(db, "rollback", spied_rollback)
        monkeypatch.setattr(db, "commit", failing_commit)

        with pytest.raises(RuntimeError, match="Simulated DB commit failure"):
            service.process_callback(
                db,
                f"approve:{run_id}",
                callback_query_id="cb-fail",
                chat_id=AUTHORIZED_CHAT_ID,
            )

        assert rollback_calls["count"] >= 1
        # Lock must be released on failure so retry can succeed
        assert locker.acquire_lock("tg:cb:cb-fail") is True
        db.expire_all()
        assert db.get(SourceVideo, src_id).status == "produced"
        assert db.get(PipelineRun, run_id).run_metadata.get("approval_status") is None


def test_process_callback_rolls_back_on_publishing_failure(tmp_path, monkeypatch):
    factory, run_id, _, _ = _setup_db_with_produced_video(tmp_path)
    client = MockTelegramClient()
    service = _make_service(client=client, supervised_mode=True)

    class FailingPublishingService:
        def publish_asset(self, db, asset, script):
            db.add(
                Publication(
                    asset_id=asset.id,
                    platform="tiktok",
                    status="pending",
                )
            )
            db.flush()
            raise RuntimeError("Simulated publishing crash")

    with factory() as db:
        rollback_calls = {"count": 0}
        original_rollback = db.rollback

        def spied_rollback():
            rollback_calls["count"] += 1
            return original_rollback()

        monkeypatch.setattr(db, "rollback", spied_rollback)

        with pytest.raises(RuntimeError, match="Simulated publishing crash"):
            service.process_callback(
                db,
                f"approve:{run_id}",
                callback_query_id="cb-pub-fail",
                publishing_service=FailingPublishingService(),
                chat_id=AUTHORIZED_CHAT_ID,
            )

        assert rollback_calls["count"] >= 1
        assert db.scalars(select(Publication)).all() == []




# =============================================================================
# Preview de aprovação com fatos + fontes (perfil Zunto)
# =============================================================================

def _sample_profile_data() -> dict:
    return {
        "topic": "animais",
        "hook": "Uma vaca tem uma melhor amiga.",
        "promise": "e esse nem é o mais bizarro",
        "facts": [
            {"n": 1, "text": "Vacas escolhem uma melhor amiga no rebanho.", "scene": "[NÚMERO 1]", "source": "Universidade de Northampton"},
            {"n": 2, "text": "Separada da amiga, a vaca produz menos leite.", "scene": "[NÚMERO 2]", "source": "Universidade de Northampton"},
        ],
        "loop_line": "E tudo começa com uma vaca e sua melhor amiga.",
        "full_narration": "Uma vaca tem uma melhor amiga. Vacas escolhem uma melhor amiga no rebanho. Separada da amiga, a vaca produz menos leite. E tudo começa com uma vaca e sua melhor amiga.",
        "metadata": {
            "tiktok": {"caption": "Você sabia?", "hashtags": ["curiosidades"]},
            "youtube": {"title": "5 segredos das vacas", "description": "Fatos sobre vacas.", "hashtags": ["#shorts"]},
            "instagram": {"caption": "Você sabia?", "hashtags": ["curiosidades"], "stories": ["enquete: qual fato?"]},
        },
    }


def test_send_approval_request_with_preview_sends_facts_message_first(tmp_path):
    from viralpanel.telegram.approval import send_approval_request

    video_file = tmp_path / "final.mp4"
    video_file.write_bytes(b"MOCKMP4DATA")
    client = MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID)

    send_approval_request(
        client=client,
        run_id="run-preview-1",
        video_path=video_file,
        hook="Uma vaca tem uma melhor amiga.",
        score=88.0,
        preview="🎬 PAUTA: animais\n\n1. Vacas escolhem uma melhor amiga — fonte: Universidade de Northampton",
    )

    assert len(client.messages) == 1
    assert "PAUTA: animais" in client.messages[0]["text"]
    assert "Universidade de Northampton" in client.messages[0]["text"]
    assert len(client.videos) == 1
    assert "Uma vaca tem uma melhor amiga." in client.videos[0]["caption"]


def test_send_approval_request_without_preview_sends_only_video(tmp_path):
    from viralpanel.telegram.approval import send_approval_request

    video_file = tmp_path / "final.mp4"
    video_file.write_bytes(b"MOCKMP4DATA")
    client = MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID)

    send_approval_request(
        client=client,
        run_id="run-preview-2",
        video_path=video_file,
        hook="Gancho qualquer.",
        score=10.0,
    )

    assert len(client.messages) == 0
    assert len(client.videos) == 1


def test_supervised_mode_sends_facts_preview_when_profile_present(tmp_path):
    factory, run_id, asset_id, src_id = _setup_db_with_produced_video(tmp_path)
    client = MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID)
    service = _make_service(client=client, supervised_mode=True)

    with factory() as db:
        script = db.scalars(select(Script)).first()
        script.metadata_json = {"profile": _sample_profile_data()}
        db.commit()

    with factory() as db:
        run = db.get(PipelineRun, run_id)
        asset = db.get(Asset, asset_id)
        status = service.handle_post_production(
            db, run, asset, hook="Uma vaca tem uma melhor amiga.", score=88.0
        )
        assert status == "awaiting_approval"
        assert len(client.messages) == 1
        assert "PAUTA: animais" in client.messages[0]["text"]
        assert "Universidade de Northampton" in client.messages[0]["text"]
        assert "LOOP:" in client.messages[0]["text"]
        assert len(client.videos) == 1
