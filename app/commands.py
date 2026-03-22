import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app import objects
from app.repository import Repository
from app.transport import clone_remote


def cmd_init(repo: Repository) -> None:
    repo.init()


def cmd_cat_file(repo: Repository, sha: str, flag: str) -> None:
    result = repo.store.read(sha)
    if result is None:
        if flag == "e":
            sys.exit(1)
        print(f"fatal: Not a valid object name {sha}", file=sys.stderr)
        sys.exit(1)

    header, body = result
    parts = header.split(b" ")
    if len(parts) != 2:
        if flag == "e":
            sys.exit(1)
        print("fatal: corrupted object", file=sys.stderr)
        sys.exit(1)

    obj_type, obj_size = parts
    if flag == "p":
        sys.stdout.buffer.write(body)
    elif flag == "t":
        print(obj_type.decode(), end="")
    elif flag == "s":
        print(obj_size.decode(), end="")
    elif flag == "e":
        sys.exit(0)
    else:
        print("usage: cat-file (-p|-t|-s|-e) <object>", file=sys.stderr)
        sys.exit(2)


def cmd_hash_object(repo: Repository, file_path: str, write: bool) -> None:
    path = Path(file_path)
    if not path.exists():
        print("fatal: file does not exist", file=sys.stderr)
        sys.exit(1)
    data = path.read_bytes()
    sha = repo.store.write(data) if write else repo.store.hash(data)
    print(sha)


def cmd_ls_tree(repo: Repository, sha: str, name_only: bool) -> None:
    result = repo.store.read(sha)
    if result is None:
        print(f"fatal: Not a valid object name {sha}", file=sys.stderr)
        sys.exit(1)
    _, body = result
    entries = objects.parse_tree(body)
    if name_only:
        for _, name, _ in entries:
            print(name)
    else:
        for mode, name, sha_hex in entries:
            typ = "tree" if mode == "40000" else "blob"
            print(f"{mode.zfill(6)} {typ} {sha_hex}\t{name}")


def cmd_write_tree(repo: Repository, dir_path: Path = Path(".")) -> str:
    entries: list[bytes] = []
    for entry in sorted(dir_path.iterdir(), key=lambda p: p.name):
        if entry.name == ".git":
            continue
        if entry.is_file():
            sha = repo.store.write(entry.read_bytes(), "blob")
            mode = b"100755" if os.access(entry, os.X_OK) else b"100644"
            entries.append(mode + b" " + entry.name.encode() + b"\x00" + bytes.fromhex(sha))
        elif entry.is_dir():
            sha = cmd_write_tree(repo, entry)
            entries.append(b"40000 " + entry.name.encode() + b"\x00" + bytes.fromhex(sha))

    body = b"".join(entries)
    sha = repo.store.write(body, "tree")

    if dir_path == Path("."):
        print(sha)
    return sha


def cmd_commit_tree(
    repo: Repository,
    tree_sha: str,
    message: str,
    parent_sha: str | None = None,
) -> None:
    now = int(time.time())
    tz_offset = datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%z")
    author = f"Pedro Evaldt <pedrofossati067@gmail.com> {now} {tz_offset}"
    body = objects.serialize_commit(tree_sha, author, message, parent_sha)
    sha = repo.store.write(body, "commit")
    print(sha)

def cmd_checkout(repo: Repository, commit_sha: str) -> None:
    repo.checkout_commit(commit_sha)

def cmd_clone(repo: Repository, repo_url: str, directory: str) -> None:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    target_repo = Repository(target)
    clone_remote(target_repo, repo_url)
