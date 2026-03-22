"""Pure parsing and serialization for Git objects — no I/O."""


def parse_tree(raw_body: bytes) -> list[tuple[str, str, str]]:
    """Parses raw tree body bytes into a sorted list of (mode, name, sha_hex)."""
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
    """Builds the raw body of a commit object (without the Git envelope header)."""
    lines = [f"tree {tree_sha}"]
    if parent_sha:
        lines.append(f"parent {parent_sha}")
    lines.append(f"author {author}")
    lines.append(f"committer {author}")
    lines.append("")
    lines.append(message)
    return ("\n".join(lines) + "\n").encode("utf-8")

def parse_commit(body: bytes) -> str:
    body_str = body.decode("utf-8")
    for line in body_str.split("\n"):
        if line.startswith("tree "):
            line_to_find = line
            _, sha = line_to_find.split(" ", 1)
            return sha
    
    raise ValueError("Invalid commit: missing tree")

