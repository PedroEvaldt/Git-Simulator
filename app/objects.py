"""Pure parsing and serialization for Git objects — no I/O."""


def parse_tree(raw_body: bytes) -> list[tuple[str, str, str]]:
    """Parse raw tree object body bytes into a list of entries.

    Each tree entry is encoded as: ``<mode> <name>\\x00<20-byte-SHA>``.

    Args:
        raw_body: The raw (decompressed, header-stripped) bytes of a tree object.

    Returns:
        A list of ``(mode, name, sha_hex)`` tuples sorted alphabetically by name.
        ``mode`` is a string such as ``"100644"``, ``"100755"``, or ``"40000"``.
        ``sha_hex`` is the 40-character lowercase hex SHA-1 of the entry.
    """
    entries: list[tuple[str, str, str]] = []
    pos = 0
    while pos < len(raw_body):
        space = raw_body.index(b" ", pos)
        mode = raw_body[pos:space].decode()
        pos = space + 1

        null = raw_body.index(b"\x00", pos)
        name = raw_body[pos:null].decode("utf-8")
        pos = null + 1

        sha_hex = raw_body[pos : pos + 20].hex()
        pos += 20

        entries.append((mode, name, sha_hex))

    entries.sort(key=lambda e: e[1])
    return entries


def serialize_commit(
    tree_sha: str,
    author: str,
    message: str,
    parent_sha: str | None = None,
) -> bytes:
    """Serialize a commit object body (without the Git envelope header).

    Produces the raw content that will be stored inside the Git object store,
    following the standard commit format::

        tree <sha>
        [parent <sha>]
        author <identity> <timestamp> <tz>
        committer <identity> <timestamp> <tz>

        <message>

    Args:
        tree_sha: SHA-1 hex of the root tree object.
        author: Full author/committer string, e.g. ``"Name <email> 1700000000 -0300"``.
        message: Commit message.
        parent_sha: Optional SHA-1 hex of the parent commit.

    Returns:
        UTF-8 encoded bytes of the commit body.
    """
    lines = [f"tree {tree_sha}"]
    if parent_sha:
        lines.append(f"parent {parent_sha}")
    lines.append(f"author {author}")
    lines.append(f"committer {author}")
    lines.append("")
    lines.append(message)
    return ("\n".join(lines) + "\n").encode("utf-8")


def parse_commit(body: bytes) -> str:
    """Extract the tree SHA-1 from a commit object body.

    Args:
        body: The raw (decompressed, header-stripped) bytes of a commit object.

    Returns:
        The 40-character hex SHA-1 of the commit's root tree.

    Raises:
        ValueError: If the commit body does not contain a ``tree`` line.
    """
    for line in body.decode("utf-8").split("\n"):
        if line.startswith("tree "):
            _, sha = line.split(" ", 1)
            return sha

    raise ValueError("Invalid commit: missing tree")
