"""High-level repository operations: init, refs, HEAD, and checkout."""

from pathlib import Path
from app.store import ObjectStore
from app.objects import parse_tree, parse_commit


class Repository:
    """Represents a single Git repository rooted at *working_tree*.

    Encapsulates all state related to the ``.git`` directory — the object
    store, refs, and HEAD — and provides the checkout logic that materialises
    commit trees onto the filesystem.

    Attributes:
        working_tree: Absolute path to the root of the working directory.
        git_dir: Absolute path to the ``.git`` directory.
        store: The :class:`ObjectStore` for this repository.
    """

    # .git sub-paths
    OBJECTS_DIR = "objects"
    REFS_DIR = "refs"
    HEADS_DIR = "heads"
    HEAD_FILE = "HEAD"

    # HEAD modes returned by parse_head()
    SYMBOLIC = "symbolic"
    DETACHED = "detached"

    def __init__(self, working_tree: Path, git_dir: str = ".git") -> None:
        self.git_dir = working_tree / git_dir
        self.store = ObjectStore(self.git_dir)
        self.working_tree = working_tree

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------

    def init(self) -> None:
        """Create the ``.git`` skeleton (objects/, refs/heads/, HEAD).

        Safe to call on an already-initialised repository; existing files are
        left untouched (``exist_ok=True``).
        """
        (self.git_dir / self.OBJECTS_DIR).mkdir(parents=True, exist_ok=True)
        (self.git_dir / self.REFS_DIR / self.HEADS_DIR).mkdir(parents=True, exist_ok=True)
        (self.git_dir / self.HEAD_FILE).write_text("ref: refs/heads/main\n")

    # ------------------------------------------------------------------
    # HEAD helpers
    # ------------------------------------------------------------------

    def read_head(self) -> str:
        """Return the raw text content of ``.git/HEAD`` (stripped)."""
        return (self.git_dir / self.HEAD_FILE).read_text().strip()

    def parse_head(self) -> tuple[str, str]:
        """Parse ``.git/HEAD`` and return ``(mode, value)``.

        Returns:
            A tuple where *mode* is either :attr:`SYMBOLIC` or
            :attr:`DETACHED`.  For a symbolic HEAD the *value* is the ref
            name (e.g. ``"refs/heads/main"``); for a detached HEAD it is the
            commit SHA-1.
        """
        content = self.read_head()
        if content.startswith("ref: "):
            return (self.SYMBOLIC, content.removeprefix("ref: "))
        return (self.DETACHED, content)

    def resolve_head(self) -> str:
        """Resolve HEAD to a commit SHA-1.

        For a symbolic HEAD this reads the pointed-to ref; for a detached
        HEAD the SHA-1 is returned directly.

        Returns:
            40-character hex SHA-1 of the current commit.
        """
        head_type, head_value = self.parse_head()
        if head_type == self.SYMBOLIC:
            return self.read_ref(head_value)
        return head_value

    def write_head_ref(self, ref_name: str) -> None:
        """Point HEAD to *ref_name* as a symbolic ref.

        Args:
            ref_name: Full ref name, e.g. ``"refs/heads/main"``.
        """
        (self.git_dir / self.HEAD_FILE).write_text(f"ref: {ref_name}\n")

    # ------------------------------------------------------------------
    # Ref helpers
    # ------------------------------------------------------------------

    def get_ref_path(self, ref_name: str) -> Path:
        """Resolve *ref_name* to an absolute filesystem path under ``.git/``.

        Args:
            ref_name: Ref name relative to ``.git/``, e.g.
                ``"refs/heads/main"``.
        """
        return self.git_dir / Path(ref_name)

    def read_ref(self, ref_name: str) -> str:
        """Read the SHA-1 stored in *ref_name*.

        Args:
            ref_name: Ref name relative to ``.git/``.

        Returns:
            40-character hex SHA-1.

        Raises:
            FileNotFoundError: If the ref file does not exist.
        """
        ref_path = self.get_ref_path(ref_name)
        if not ref_path.exists():
            raise FileNotFoundError(f"Ref '{ref_name}' not found")
        return ref_path.read_text().strip()

    def write_ref(self, ref_name: str, sha: str) -> None:
        """Write *sha* to *ref_name*, creating parent directories as needed.

        Args:
            ref_name: Ref name relative to ``.git/``.
            sha: 40-character hex SHA-1 to store.
        """
        ref_path = self.get_ref_path(ref_name)
        ref_path.parent.mkdir(parents=True, exist_ok=True)
        ref_path.write_text(sha + "\n")

    # ------------------------------------------------------------------
    # Checkout
    # ------------------------------------------------------------------

    def checkout_tree(self, tree_sha: str, target_dir: Path) -> None:
        """Recursively materialise a tree object onto *target_dir*.

        For each entry in the tree:
        - Directories (mode ``40000``) are created recursively.
        - Files (all other modes) are written as raw bytes.

        Args:
            tree_sha: SHA-1 hex of the tree object to check out.
            target_dir: Filesystem directory to write entries into.

        Raises:
            ValueError: If *tree_sha* does not refer to a tree object, or if
                a file entry does not refer to a blob object.
        """
        result = self.store.read(tree_sha)
        if result is None:
            raise ValueError(f"Tree object not found: {tree_sha}")

        header, body = result
        h_type = header.decode("utf-8").split(" ", 1)[0]
        if h_type != "tree":
            raise ValueError(f"Expected tree object, got '{h_type}': {tree_sha}")

        for mode, name, sha_hex in parse_tree(body):
            if mode == "40000":
                subdir = target_dir / name
                subdir.mkdir(parents=True, exist_ok=True)
                self.checkout_tree(sha_hex, subdir)
            else:
                blob = self.store.read(sha_hex)
                if blob is None:
                    raise ValueError(f"Blob object not found: {sha_hex}")
                blob_header, blob_body = blob
                blob_type = blob_header.decode("utf-8").split(" ", 1)[0]
                if blob_type != "blob":
                    raise ValueError(f"Expected blob object, got '{blob_type}': {sha_hex}")
                (target_dir / name).write_bytes(blob_body)

    def checkout_commit(self, commit_sha: str) -> None:
        """Check out the working tree for the given commit.

        Reads the commit object, resolves its root tree, and delegates to
        :meth:`checkout_tree` to write all files into :attr:`working_tree`.

        Args:
            commit_sha: SHA-1 hex of the commit to check out.

        Raises:
            ValueError: If *commit_sha* does not refer to a commit object.
        """
        result = self.store.read(commit_sha)
        if result is None:
            raise ValueError(f"Commit object not found: {commit_sha}")

        header, body = result
        h_type = header.decode("utf-8").split(" ", 1)[0]
        if h_type != "commit":
            raise ValueError(f"Expected commit object, got '{h_type}': {commit_sha}")

        tree_sha = parse_commit(body)
        self.checkout_tree(tree_sha, self.working_tree)
