"""Low-level Git object store: read, write, and hash objects on disk."""

import hashlib
import zlib
from pathlib import Path


class ObjectStore:
    """Manages the loose-object store under ``.git/objects/``.

    Objects are stored at ``.git/objects/<xx>/<38-char-rest>`` where ``<xx>``
    is the first two hex digits of the SHA-1.  Each file contains the
    zlib-compressed concatenation of a header and the raw object content::

        <type> <size>\\x00<content>

    This class handles all compression, decompression, and path resolution so
    that higher-level code can work purely with raw bytes and hex SHAs.
    """

    def __init__(self, git_dir: Path) -> None:
        self.git_dir = git_dir
        self.objects_dir = git_dir / "objects"

    def object_path(self, sha: str) -> Path:
        """Return the filesystem path for the object identified by *sha*.

        Args:
            sha: 40-character hex SHA-1 of the object.

        Returns:
            Absolute ``Path`` to the loose object file (may not exist yet).
        """
        return self.objects_dir / sha[:2] / sha[2:]

    def read(self, sha: str) -> tuple[bytes, bytes] | None:
        """Read and decompress a loose object by its SHA-1.

        Args:
            sha: 40-character hex SHA-1 of the object to read.

        Returns:
            A ``(header, body)`` tuple where *header* is the raw header bytes
            (e.g. ``b"blob 42"``) and *body* is the raw object content.
            Returns ``None`` if the object does not exist in the store.
        """
        try:
            raw = zlib.decompress(self.object_path(sha).read_bytes())
        except FileNotFoundError:
            return None
        header, _, body = raw.partition(b"\x00")
        return header, body

    def write(self, data: bytes, obj_type: str = "blob") -> str:
        """Wrap *data* in a Git object envelope, compress, and persist to disk.

        If an object with the same SHA-1 already exists, the write is skipped
        (idempotent).

        Args:
            data: Raw object content (without header).
            obj_type: Git object type string — ``"blob"``, ``"tree"``,
                ``"commit"``, or ``"tag"``.

        Returns:
            40-character hex SHA-1 of the stored object.
        """
        header = f"{obj_type} {len(data)}\x00".encode()
        full = header + data
        sha = hashlib.sha1(full).hexdigest()
        path = self.object_path(sha)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(zlib.compress(full))
        return sha

    def hash(self, data: bytes, obj_type: str = "blob") -> str:
        """Compute the SHA-1 of an object without writing it to disk.

        Args:
            data: Raw object content (without header).
            obj_type: Git object type string.

        Returns:
            40-character hex SHA-1 of the object.
        """
        header = f"{obj_type} {len(data)}\x00".encode()
        return hashlib.sha1(header + data).hexdigest()
