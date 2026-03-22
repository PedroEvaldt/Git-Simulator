import zlib
import hashlib
from pathlib import Path


class ObjectStore:
    def __init__(self, git_dir: Path) -> None:
        self.git_dir = git_dir
        self.objects_dir = git_dir / "objects"

    def object_path(self, sha: str) -> Path:
        return self.objects_dir / sha[:2] / sha[2:]

    def read(self, sha: str) -> tuple[bytes, bytes] | None:
        """Returns (header, body) for the object, or None if not found."""
        try:
            raw = zlib.decompress(self.object_path(sha).read_bytes())
        except FileNotFoundError:
            return None
        header, _, body = raw.partition(b"\x00")
        return header, body

    def write(self, data: bytes, obj_type: str = "blob") -> str:
        """Wraps data in a Git object envelope, compresses, stores and returns sha hex."""
        header = f"{obj_type} {len(data)}\x00".encode()
        full = header + data
        sha = hashlib.sha1(full).hexdigest()
        path = self.object_path(sha)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(zlib.compress(full))
        return sha

    def hash(self, data: bytes, obj_type: str = "blob") -> str:
        """Computes sha hex without writing to disk."""
        header = f"{obj_type} {len(data)}\x00".encode()
        return hashlib.sha1(header + data).hexdigest()
