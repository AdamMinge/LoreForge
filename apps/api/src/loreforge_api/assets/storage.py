"""Private on-disk asset storage, keyed by campaign and asset UUIDs (no user input in paths)."""

import os
import uuid
from pathlib import Path


class AssetStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, campaign_id: uuid.UUID, asset_id: uuid.UUID) -> Path:
        # UUID objects only: their str() cannot contain separators or "..".
        return self.root / str(uuid.UUID(str(campaign_id))) / str(uuid.UUID(str(asset_id)))

    def write(self, campaign_id: uuid.UUID, asset_id: uuid.UUID, data: bytes) -> None:
        """Atomically writes a new file readable only by the service user."""
        path = self._path(campaign_id, asset_id)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def read(self, campaign_id: uuid.UUID, asset_id: uuid.UUID) -> bytes:
        return self._path(campaign_id, asset_id).read_bytes()

    def delete(self, campaign_id: uuid.UUID, asset_id: uuid.UUID) -> None:
        self._path(campaign_id, asset_id).unlink(missing_ok=True)
