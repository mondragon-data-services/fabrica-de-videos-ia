"""Temporary public hosting of a file so that a service can download it (Instagram's `video_url` flow).

Why it exists: Instagram's direct upload processes the video inside the request and gives up after ~30 s, so a long
Reel only goes through when Instagram fetches it from a URL and processes it in the background (docs/instagram.md).

Azure Blob Storage: a private container; each file gets a read-only link (SAS) that expires on its own, and the blob
is removed right after the post. The account's lifecycle rule is the safety net for anything left behind.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import UTC, datetime, timedelta
from pathlib import Path

from kids_story_factory.config import Settings
from kids_story_factory.logging_config import get_logger, register_secrets

logger = get_logger(__name__)


class StagingError(RuntimeError):
    """The file could not be hosted (plain reason, shown to the operator)."""


class Staging(ABC):
    name: str = "staging"

    @abstractmethod
    def stage(self, path: Path, blob_name: str) -> str:
        """Host the file and return a URL anyone can read for a limited time."""

    @abstractmethod
    def remove(self, blob_name: str) -> None:
        """Delete the hosted file (missing is fine)."""


class AzureBlobStaging(Staging):
    name = "azure_blob"

    def __init__(self, connection_string: str, container: str, sas_minutes: int) -> None:
        if not connection_string:
            raise StagingError("armazenamento temporário não configurado (AZURE_STAGING_CONNECTION_STRING)")
        self._connection_string, self.container, self.sas_minutes = connection_string, container, sas_minutes

    def _client(self):  # noqa: ANN202 - azure BlobServiceClient
        from azure.storage.blob import BlobServiceClient

        return BlobServiceClient.from_connection_string(self._connection_string)

    def stage(self, path: Path, blob_name: str) -> str:
        from azure.core.exceptions import AzureError
        from azure.storage.blob import BlobSasPermissions, ContentSettings, generate_blob_sas

        try:
            service = self._client()
            blob = service.get_blob_client(self.container, blob_name)
            with path.open("rb") as handle:
                blob.upload_blob(handle, overwrite=True, max_concurrency=4,
                                 content_settings=ContentSettings(content_type="video/mp4"))
            key = service.credential.account_key
            register_secrets([key])
            sas = generate_blob_sas(account_name=service.account_name, container_name=self.container,
                                    blob_name=blob_name, account_key=key, permission=BlobSasPermissions(read=True),
                                    expiry=datetime.now(UTC) + timedelta(minutes=self.sas_minutes))
        except AzureError as exc:
            raise StagingError(f"não deu para hospedar o arquivo no Azure: {type(exc).__name__}") from exc
        register_secrets([sas])  # the signed link never reaches a log sink
        return f"{blob.url}?{sas}"

    def remove(self, blob_name: str) -> None:
        from azure.core.exceptions import AzureError, ResourceNotFoundError

        try:
            self._client().get_blob_client(self.container, blob_name).delete_blob()
        except ResourceNotFoundError:
            pass
        except AzureError as exc:  # the lifecycle rule removes it within a day
            logger.warning("staged file %s not removed: %s", blob_name, type(exc).__name__)


class MockStaging(Staging):
    """Offline stand-in: remembers what was hosted so tests can check the file was removed."""

    name = "mock"

    def __init__(self) -> None:
        self.files: dict[str, int] = {}
        self.removed: list[str] = []

    def stage(self, path: Path, blob_name: str) -> str:
        if not path.exists():
            raise StagingError(f"arquivo não encontrado: {path}")
        self.files[blob_name] = path.stat().st_size
        return f"https://staging.invalid/{blob_name}?sig=mock"

    def remove(self, blob_name: str) -> None:
        self.files.pop(blob_name, None)
        self.removed.append(blob_name)


def build_staging(settings: Settings) -> Staging | None:
    """The staging configured for Instagram, or None when files go by direct upload."""
    kind = settings.instagram.staging
    if kind == "none":
        return None
    if kind == "mock":
        return MockStaging()
    secret = settings.secrets.azure_staging_connection_string
    return AzureBlobStaging(secret.get_secret_value() if secret else "", settings.instagram.staging_container,
                            settings.instagram.staging_sas_minutes)
