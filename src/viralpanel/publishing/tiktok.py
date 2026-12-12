import json
import logging
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from viralpanel.config import get_settings
from viralpanel.publishing.base import BasePublisher, PublicationResult
from viralpanel.publishing.metadata import PostMetadata

logger = logging.getLogger(__name__)

# Sentinela: argumento omitido lê do .env; None explícito significa "sem valor"
# (sem isso, um teste sem refresh_token leria o refresh REAL do .env).
_UNSET: Any = object()


def _is_timeout_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, urllib.error.URLError) and isinstance(
        exc.reason, (TimeoutError, socket.timeout)
    ):
        return True
    return False


def _sanitize_error_message(exc: BaseException, secrets: list[str | None]) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        body_snippet = ""
        try:
            raw = exc.read()
            if raw:
                body_snippet = raw.decode("utf-8", errors="replace")[:300]
        except Exception:
            body_snippet = ""
        msg = f"HTTP {exc.code}: {exc.reason}"
        if body_snippet:
            msg = f"{msg} - {body_snippet}"
    else:
        msg = str(exc) or exc.__class__.__name__

    for secret in secrets:
        if secret:
            msg = msg.replace(secret, "[REDACTED]")
    return msg


def _is_future(value: datetime) -> bool:
    ref = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return ref > datetime.now(timezone.utc)


def _parse_expiry(value: str | float | None) -> float | None:
    """Converte TIKTOK_*_EXPIRES_AT (ISO 8601 ou epoch) em timestamp Unix."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return float(text)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _resolve_env_path(explicit: Path | None) -> Path | None:
    """Localiza o .env: explícito, cwd ou raiz do repo. None quando não há .env."""
    if explicit is not None:
        return explicit
    cwd_env = Path.cwd() / ".env"
    if cwd_env.exists():
        return cwd_env
    repo_env = Path(__file__).resolve().parents[3] / ".env"
    if repo_env.exists():
        return repo_env
    return None


def _persist_tokens_to_env(env_path: Path, updates: dict[str, str]) -> None:
    """Atualiza chaves no .env preservando as demais linhas (escrita atômica, modo 600).

    Apenas os valores em ``updates`` são tocados; nada é impresso ou logado.
    """
    try:
        original = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    except OSError as exc:
        logger.warning("Não foi possível ler %s para persistir tokens: %s", env_path, exc)
        return
    lines = original.splitlines()
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            out.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}={value}")
    tmp_path = env_path.with_name(env_path.name + ".tmp")
    try:
        tmp_path.write_text("\n".join(out) + "\n", encoding="utf-8")
        os.replace(tmp_path, env_path)
        os.chmod(env_path, 0o600)
    except OSError as exc:
        logger.warning("Não foi possível persistir tokens em %s: %s", env_path, exc)
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


class TikTokPublisher(BasePublisher):
    """Publicador oficial usando TikTok Content Posting API v2 (init + chunked PUT + status poll).

    A API do TikTok NÃO suporta agendamento: todo publish é imediato. Um
    ``scheduled_for`` futuro é recusado (fail-closed) em vez de fingir um
    agendamento e publicar na hora — o agendamento do TikTok precisa do
    TikTok Studio (manual) ou de um disparo no horário do slot.
    """

    platform_name: str = "tiktok"
    INIT_ENDPOINT = "https://open.tiktokapis.com/v2/post/publish/video/init/"
    STATUS_ENDPOINT = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
    # A barra final é obrigatória: sem ela o TikTok responde "Unsupported path(Janus)".
    TOKEN_ENDPOINT = "https://open.tiktokapis.com/v2/oauth/token/"
    TOKEN_EXPIRY_SKEW_SECONDS = 60.0

    MIN_CHUNK_SIZE = 5 * 1024 * 1024  # 5 MiB
    MAX_CHUNK_SIZE = 64 * 1024 * 1024  # 64 MiB
    DEFAULT_CHUNK_SIZE = 10 * 1024 * 1024  # 10 MiB

    TERMINAL_SUCCESS_STATUSES = frozenset({"PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"})
    TERMINAL_FAILURE_STATUSES = frozenset({"FAILED"})
    IN_PROGRESS_STATUSES = frozenset(
        {"PROCESSING_UPLOAD", "PROCESSING_DOWNLOAD", "IN_PROGRESS"}
    )

    def __init__(
        self,
        access_token: str | None = None,
        refresh_token: Any = _UNSET,
        client_key: Any = _UNSET,
        client_secret: Any = _UNSET,
        timeout: int = 60,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        max_poll_attempts: int = 10,
        poll_interval: float = 1.0,
        expires_at: float | str | None = None,
        refresh_expires_at: float | str | None = None,
        clock=None,
        env_path: Path | str | None = None,
    ):
        if chunk_size < self.MIN_CHUNK_SIZE or chunk_size > self.MAX_CHUNK_SIZE:
            raise ValueError(
                f"chunk_size deve estar entre {self.MIN_CHUNK_SIZE} (5MB) e {self.MAX_CHUNK_SIZE} (64MB)."
            )
        if max_poll_attempts < 1:
            raise ValueError("max_poll_attempts deve ser >= 1.")

        settings = get_settings()
        self.access_token = access_token if access_token is not None else settings.tiktok_access_token
        self.refresh_token = (
            refresh_token if refresh_token is not _UNSET else settings.tiktok_refresh_token
        )
        self.client_key = (
            client_key if client_key is not _UNSET else settings.tiktok_client_key
        )
        self.client_secret = (
            client_secret if client_secret is not _UNSET else settings.tiktok_client_secret
        )
        self.expires_at = (
            _parse_expiry(expires_at)
            if expires_at is not None
            else _parse_expiry(settings.tiktok_token_expires_at)
        )
        self.refresh_expires_at = (
            _parse_expiry(refresh_expires_at)
            if refresh_expires_at is not None
            else _parse_expiry(settings.tiktok_refresh_expires_at)
        )
        self._clock = clock or time.time
        self._env_path = Path(env_path) if env_path is not None else None
        # Segredos já rotacionados: continuam sendo redigidos das mensagens de erro.
        self._retired_secrets: list[str] = []
        self.timeout = timeout
        self.chunk_size = chunk_size
        self.max_poll_attempts = max_poll_attempts
        self.poll_interval = poll_interval

    # -- refresh OAuth2 -----------------------------------------------------
    def _is_cached_token_valid(self) -> bool:
        if not self.access_token:
            return False
        if self.expires_at is None:
            return True
        return float(self._clock()) < (self.expires_at - self.TOKEN_EXPIRY_SKEW_SECONDS)

    def _ensure_access_token(self) -> str:
        """Devolve um access token válido, renovando via refresh quando preciso."""
        if self._is_cached_token_valid():
            return str(self.access_token)
        if self.refresh_token:
            return self._refresh_access_token()
        raise ValueError(
            "TIKTOK_ACCESS_TOKEN expirado e refresh indisponível "
            "(TIKTOK_REFRESH_TOKEN não configurado)."
        )

    def _refresh_access_token(self) -> str:
        """Troca o refresh token por um novo par access/refresh e persiste no .env.

        O TikTok rotaciona os dois tokens a cada refresh; os novos valores
        substituem os antigos no .env (modo 600). Nunca loga valores de token.
        """
        if not self.refresh_token or not self.client_key or not self.client_secret:
            raise ValueError(
                "Refresh do TikTok indisponível: TIKTOK_REFRESH_TOKEN, "
                "TIKTOK_CLIENT_KEY e TIKTOK_CLIENT_SECRET são obrigatórios."
            )
        form_data = urllib.parse.urlencode(
            {
                "client_key": self.client_key,
                "client_secret": self.client_secret,
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            self.TOKEN_ENDPOINT,
            data=form_data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw) if raw else {}
        if not isinstance(data, dict) or not data.get("access_token"):
            raise ValueError(
                "Resposta incompleta do TikTok oauth/token: access_token ausente."
            )
        now = float(self._clock())
        new_access = str(data["access_token"])
        new_refresh = data.get("refresh_token")
        for old_secret in (self.access_token, self.refresh_token):
            if old_secret:
                self._retired_secrets.append(str(old_secret))
        self.access_token = new_access
        if isinstance(new_refresh, str) and new_refresh:
            self.refresh_token = new_refresh
        expires_in = data.get("expires_in")
        if isinstance(expires_in, (int, float)) and expires_in > 0:
            self.expires_at = now + float(expires_in)
        refresh_expires_in = data.get("refresh_expires_in")
        if isinstance(refresh_expires_in, (int, float)) and refresh_expires_in > 0:
            self.refresh_expires_at = now + float(refresh_expires_in)

        updates: dict[str, str] = {"TIKTOK_ACCESS_TOKEN": new_access}
        if isinstance(new_refresh, str) and new_refresh:
            updates["TIKTOK_REFRESH_TOKEN"] = new_refresh
        if self.expires_at is not None:
            updates["TIKTOK_TOKEN_EXPIRES_AT"] = datetime.fromtimestamp(
                self.expires_at, tz=timezone.utc
            ).isoformat()
        if self.refresh_expires_at is not None:
            updates["TIKTOK_REFRESH_EXPIRES_AT"] = datetime.fromtimestamp(
                self.refresh_expires_at, tz=timezone.utc
            ).isoformat()
        if isinstance(data.get("open_id"), str) and data["open_id"]:
            updates["TIKTOK_OPEN_ID"] = str(data["open_id"])
        if isinstance(data.get("scope"), str) and data["scope"]:
            updates["TIKTOK_SCOPE"] = str(data["scope"])
        env_path = _resolve_env_path(self._env_path)
        if env_path is not None:
            _persist_tokens_to_env(env_path, updates)
        else:
            logger.warning("Nenhum .env localizado; tokens renovados só em memória.")
        return new_access

    def _request_with_refresh(self, build_request) -> bytes:
        """Executa a requisição; em 401, renova o token uma vez e repete."""
        try:
            with urllib.request.urlopen(
                build_request(), timeout=self.timeout
            ) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code != 401 or not self.refresh_token:
                raise
            self._refresh_access_token()
            with urllib.request.urlopen(
                build_request(), timeout=self.timeout
            ) as resp:
                return resp.read()

    def _plan_chunks(self, video_size: int) -> tuple[int, int, list[tuple[int, int]]]:
        if video_size <= 0:
            raise ValueError("Arquivo de vídeo vazio para upload no TikTok.")

        if video_size < self.MIN_CHUNK_SIZE or video_size <= self.chunk_size:
            return video_size, 1, [(0, video_size - 1)]

        effective_chunk_size = self.chunk_size
        if video_size // effective_chunk_size == 1 and video_size > self.MAX_CHUNK_SIZE:
            effective_chunk_size = max(self.MIN_CHUNK_SIZE, video_size // 2)

        # Regra oficial do TikTok (Media Transfer Guide): total_chunk_count é
        # video_size // chunk_size, arredondado PARA BAIXO; o último chunk
        # absorve o resto e pode ser maior que chunk_size (até 128 MB).
        total_chunk_count = video_size // effective_chunk_size
        if total_chunk_count == 1 and video_size > effective_chunk_size:
            # Único chunk: o TikTok exige chunk_size == video_size, senão o
            # init falha com 400 "The chunk size is invalid". Foi o que
            # derrubou a abelha v8 às 19h (12,19 MiB com chunk de 10 MiB:
            # total=1 declarado, mas o chunk real tinha 12,19 MiB).
            # (Um total=2 aqui também é rejeitado: "The total chunk count
            # is invalid" — o TikTok espera o piso, não o teto.)
            return video_size, 1, [(0, video_size - 1)]

        ranges: list[tuple[int, int]] = []
        for idx in range(total_chunk_count):
            start = idx * effective_chunk_size
            end = (
                video_size - 1
                if idx == total_chunk_count - 1
                else start + effective_chunk_size - 1
            )
            ranges.append((start, end))

        return effective_chunk_size, total_chunk_count, ranges

    def _init_upload(
        self,
        video_size: int,
        chunk_size: int,
        total_chunk_count: int,
        title: str,
    ) -> tuple[str, str]:
        payload = {
            "post_info": {
                "title": title[:2200],
                "privacy_level": "PUBLIC_TO_EVERYONE",
                "disable_duet": False,
                "disable_stitch": False,
                "disable_comment": False,
            },
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": video_size,
                "chunk_size": chunk_size,
                "total_chunk_count": total_chunk_count,
            },
        }
        def _build_init_request() -> urllib.request.Request:
            return urllib.request.Request(
                self.INIT_ENDPOINT,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {self.access_token}",
                    "Content-Type": "application/json; charset=UTF-8",
                },
                method="POST",
            )

        raw = self._request_with_refresh(_build_init_request).decode("utf-8")
        body = json.loads(raw) if raw else {}
        if not isinstance(body, dict):
            raise ValueError("Resposta inválida do TikTok init.")

        err = body.get("error")
        if isinstance(err, dict) and err.get("code") not in (None, "", "ok"):
            raise RuntimeError(
                f"Erro TikTok init ({err.get('code')}): {err.get('message') or 'falha na inicialização'}"
            )

        data = body.get("data")
        if not isinstance(data, dict):
            raise ValueError("Resposta incompleta do TikTok init: bloco data ausente.")

        publish_id = data.get("publish_id")
        upload_url = data.get("upload_url")
        if not publish_id or not isinstance(publish_id, str):
            raise ValueError("Resposta incompleta do TikTok init: publish_id ausente.")
        if not upload_url or not isinstance(upload_url, str):
            raise ValueError("Resposta incompleta do TikTok init: upload_url ausente.")

        return publish_id, upload_url

    def _upload_chunks(
        self,
        video_file: Path,
        upload_url: str,
        video_size: int,
        ranges: list[tuple[int, int]],
    ) -> None:
        with video_file.open("rb") as fh:
            for start, end in ranges:
                expected_len = end - start + 1
                fh.seek(start)
                chunk_bytes = fh.read(expected_len)
                chunk_len = len(chunk_bytes)
                if chunk_len != expected_len:
                    raise ValueError(
                        f"Leitura incompleta de chunk do vídeo: esperado {expected_len}, lido {chunk_len}."
                    )

                put_req = urllib.request.Request(
                    upload_url,
                    data=chunk_bytes,
                    headers={
                        "Content-Type": "video/mp4",
                        "Content-Range": f"bytes {start}-{end}/{video_size}",
                        "Content-Length": str(chunk_len),
                    },
                    method="PUT",
                )
                with urllib.request.urlopen(put_req, timeout=self.timeout) as put_resp:
                    put_resp.read()

    def _poll_publish_status(self, publish_id: str) -> dict:
        payload_bytes = json.dumps({"publish_id": publish_id}).encode("utf-8")
        for attempt in range(self.max_poll_attempts):
            if attempt > 0 and self.poll_interval > 0:
                time.sleep(self.poll_interval)

            def _build_status_request() -> urllib.request.Request:
                return urllib.request.Request(
                    self.STATUS_ENDPOINT,
                    data=payload_bytes,
                    headers={
                        "Authorization": f"Bearer {self.access_token}",
                        "Content-Type": "application/json; charset=UTF-8",
                    },
                    method="POST",
                )

            raw = self._request_with_refresh(_build_status_request).decode("utf-8")
            body = json.loads(raw) if raw else {}
            if not isinstance(body, dict):
                raise ValueError("Resposta inválida do TikTok status/fetch.")

            err = body.get("error")
            if isinstance(err, dict) and err.get("code") not in (None, "", "ok"):
                raise RuntimeError(
                    f"Erro TikTok status/fetch ({err.get('code')}): {err.get('message') or 'falha na consulta'}"
                )

            data = body.get("data")
            if not isinstance(data, dict) or not data.get("status"):
                raise ValueError("Resposta incompleta do TikTok status/fetch: status ausente.")

            status_val = str(data["status"])
            if status_val in self.TERMINAL_SUCCESS_STATUSES:
                return data
            if status_val in self.TERMINAL_FAILURE_STATUSES:
                fail_reason = data.get("fail_reason") or "motivo não informado"
                raise RuntimeError(
                    f"Publicação no TikTok falhou com status={status_val}: {fail_reason}"
                )
            if status_val not in self.IN_PROGRESS_STATUSES:
                raise RuntimeError(f"Status inesperado no TikTok status/fetch: {status_val}")

        raise TimeoutError(
            f"Timeout ao consultar status de publicação no TikTok após {self.max_poll_attempts} tentativas."
        )

    def publish(
        self,
        video_path: Path,
        metadata: PostMetadata,
        scheduled_for: datetime | None = None,
    ) -> PublicationResult:
        if scheduled_for is not None and _is_future(scheduled_for):
            return PublicationResult(
                success=False,
                platform=self.platform_name,
                status="failed",
                error_message=(
                    "TikTok Content Posting API não suporta agendamento: "
                    "a API só publica imediatamente. "
                    "Agende pelo TikTok Studio ou publique no horário do slot."
                ),
                scheduled_for=scheduled_for,
            )

        try:
            self._ensure_access_token()
        except ValueError as exc:
            return PublicationResult(
                success=False,
                platform=self.platform_name,
                status="failed",
                error_message=str(exc),
                scheduled_for=scheduled_for,
            )

        video_file = Path(video_path)
        if not video_file.exists():
            return PublicationResult(
                success=False,
                platform=self.platform_name,
                status="failed",
                error_message=f"Arquivo de vídeo não encontrado: {video_file}",
                scheduled_for=scheduled_for,
            )

        publish_id: str | None = None
        upload_started = False

        try:
            video_size = video_file.stat().st_size
            planned_chunk_size, total_chunk_count, ranges = self._plan_chunks(video_size)
            publish_id, upload_url = self._init_upload(
                video_size=video_size,
                chunk_size=planned_chunk_size,
                total_chunk_count=total_chunk_count,
                title=metadata.formatted_caption,
            )

            upload_started = True
            self._upload_chunks(
                video_file=video_file,
                upload_url=upload_url,
                video_size=video_size,
                ranges=ranges,
            )
            status_data = self._poll_publish_status(publish_id)

            post_ids = (
                status_data.get("publicaly_available_post_id")
                or status_data.get("publicly_available_post_id")
                or []
            )
            if isinstance(post_ids, list) and post_ids:
                url = f"https://www.tiktok.com/publish/{publish_id}?post_id={post_ids[0]}"
            else:
                url = f"https://www.tiktok.com/publish/{publish_id}"

            # A API publica imediatamente: scheduled_for passado (ou ausente)
            # significa "publicar agora". Nunca reporta "scheduled" aqui.
            status = "published"
            return PublicationResult(
                success=True,
                platform=self.platform_name,
                publication_id=publish_id,
                url=url,
                status=status,
                scheduled_for=scheduled_for,
            )
        except Exception as exc:
            sanitized = _sanitize_error_message(
                exc,
                [
                    self.access_token,
                    self.refresh_token,
                    self.client_secret,
                    *self._retired_secrets,
                ],
            )
            result_status = (
                "pending_reconciliation"
                if upload_started and _is_timeout_error(exc)
                else "failed"
            )
            return PublicationResult(
                success=False,
                platform=self.platform_name,
                publication_id=publish_id,
                status=result_status,
                error_message=sanitized,
                scheduled_for=scheduled_for,
            )
