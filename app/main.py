import sys
import os
import zlib
import hashlib
import argparse
from pathlib import Path
from typing import List, Tuple, Optional
import time
from datetime import datetime
from zoneinfo import ZoneInfo


class Git:
    OBJECTS_DIR: str = "objects"
    REFS_DIR: str = "refs"
    HEAD_FILE: str = "HEAD"
    HEADS_DIR: str = "heads"

    def __init__(self, git_dir: str = ".git") -> None:
        self.git_dir: str = git_dir

    # ---------- GIT COMMANDS ----------

    # Command: git init
    def init(self, args: Optional[argparse.Namespace] = None) -> None:
        # Create the .git/objects directory
        os.makedirs(os.path.join(self.git_dir, Git.OBJECTS_DIR), exist_ok=True)
        # Create the .git/refs/heads directory
        os.makedirs(
            os.path.join(self.git_dir, Git.REFS_DIR, Git.HEADS_DIR), exist_ok=True
        )

        # Initialize HEAD pointing to refs/heads/main
        head_path = os.path.join(self.git_dir, Git.HEAD_FILE)
        with open(head_path, "w") as f:
            f.write("ref: refs/heads/main\n")
        print("Initialized git directory")

    # Command: git cat-file <flag> <hash>
    def cat_file(self, args: argparse.Namespace) -> None:
        hash_str: str = args.object_hash
        # Build the path to the object file in .git/objects
        obj_path: str = os.path.join(
            self.git_dir, Git.OBJECTS_DIR, hash_str[:2], hash_str[2:]
        )
        content: Optional[Tuple[bytes, bytes]] = self.get_obj_content(obj_path)
        if content is None:
            # For -e flag: do not print anything, just exit with code != 0
            if getattr(args, "e", False):
                sys.exit(1)
            print(f"fatal: Not a valid object name {hash_str}", file=sys.stderr)
            sys.exit(1)

        header, blob = content
        # Header is like b"blob 12" etc.
        parts = header.split(b" ")
        if len(parts) != 2:
            if getattr(args, "e", False):
                sys.exit(1)
            print("fatal: corrupted object", file=sys.stderr)
            sys.exit(1)
        hash_type_b, hash_size_b = parts
        # Implement the different flags for cat-file
        if getattr(args, "p", False):
            # pretty-print: for blobs, print raw bytes
            if hash_type_b == b"blob":
                sys.stdout.buffer.write(blob)
            else:
                # for commit/tree/tag, Git normalmente formata diferente
                # aqui só imprimimos os bytes crus
                sys.stdout.buffer.write(blob)
        elif getattr(args, "t", False):
            # print object type
            print(hash_type_b.decode("utf-8"), end="")
        elif getattr(args, "s", False):
            # print object size
            print(hash_size_b.decode("utf-8"), end="")
        elif getattr(args, "e", False):
            # check if object exists and is valid
            sys.exit(0)
        else:
            print("usage: cat-file (-p|-t|-s|-e) <object>", file=sys.stderr)
            sys.exit(2)

    # Command: git hash-object [-w] <file>
    def hash_object(self, args: argparse.Namespace) -> None:
        file_path: str = args.file_path
        if not os.path.exists(file_path):
            print("fatal: file does not exist", file=sys.stderr)
            sys.exit(1)

        # Compute SHA-1 of the file content (Git blob format)
        sha1: str = self._hash_of_file(file_path)

        if args.w:
            # If -w, write the object to the object store
            self._write_object(Path(file_path))
        print(sha1)

    # Command: git ls-tree [--name-only] <tree-sha>
    def ls_tree(self, args: argparse.Namespace) -> None:
        sha: str = args.tree_hash
        content: bytes = self.get_tree_content(sha)
        entries: List[Tuple[str, str, str, str]] = self.get_tree_entries(content)

        if args.name_only:
            # Only print the names of the entries
            for name in (e[1] for e in entries):
                print(name)
        else:
            # Print detailed information
            for entry in entries:
                mode, name, hash_, typ = entry
                print(f"{mode.zfill(6)} {typ} {hash_}\t{name}")

    # Command: git write-tree
    def write_tree(self, args: argparse.Namespace, dir_path: str = ".") -> str:
        base: Path = Path(dir_path)
        entries: List[bytes] = []

        # Iterate through all files and subdirectories
        for entry in sorted(base.iterdir(), key=lambda p: p.name):
            if entry.name == ".git":
                continue

            if entry.is_file():
                # Create blob object for the file
                blob_obj: bytes = self.create_blob_obj(entry)
                blob_sha_hex: str = hashlib.sha1(blob_obj).hexdigest()

                # Write blob to the object store if it does not already exist
                obj_dir: Path = Path(self.git_dir) / Git.OBJECTS_DIR / blob_sha_hex[:2]
                obj_dir.mkdir(parents=True, exist_ok=True)
                obj_path: Path = obj_dir / blob_sha_hex[2:]
                if not obj_path.exists():
                    obj_path.write_bytes(zlib.compress(blob_obj))

                # Determine file mode (100755 if executable, otherwise 100644)
                mode: bytes = b"100755" if os.access(entry, os.X_OK) else b"100644"
                name: bytes = entry.name.encode("utf-8")
                sha_raw: bytes = bytes.fromhex(blob_sha_hex)
                entries.append(mode + b" " + name + b"\x00" + sha_raw)

            elif entry.is_dir():
                # Recursively build tree objects for directories
                subtree_sha_hex: str = self.write_tree(args, entry.as_posix())

                mode = b"40000"  # mode for a directory (tree)
                name = entry.name.encode("utf-8")
                sha_raw = bytes.fromhex(subtree_sha_hex)
                entries.append(mode + b" " + name + b"\x00" + sha_raw)

        # Concatenate all entries into one tree object body
        body: bytes = b"".join(entries)
        tree_obj: bytes = b"tree " + str(len(body)).encode("ascii") + b"\x00" + body

        # Compute SHA-1 of the tree object
        tree_sha_hex: str = hashlib.sha1(tree_obj).hexdigest()

        # Write tree object into the object store
        obj_dir = Path(self.git_dir) / Git.OBJECTS_DIR / tree_sha_hex[:2]
        obj_dir.mkdir(parents=True, exist_ok=True)
        obj_path = obj_dir / tree_sha_hex[2:]
        if not obj_path.exists():
            obj_path.write_bytes(zlib.compress(tree_obj))

        # Only print the tree hash for the root directory
        if base == Path("."):
            print(tree_sha_hex)
        return tree_sha_hex

    def commit_tree(self, args: argparse.Namespace) -> None:
        tree_sha = args.c_tree_hash
        parent_sha = args.parent  # pode ser None
        message = args.message

        # epoch e offset (America/Sao_Paulo)
        now_seconds = int(time.time())
        tz_offset = datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%z")

        author = f"Pedro Evaldt <pedrofossati067@gmail.com> {now_seconds} {tz_offset}"
        committer = author

        lines = [f"tree {tree_sha}"]
        if parent_sha:
            lines.append(f"parent {parent_sha}")
        lines.append(f"author {author}")
        lines.append(f"committer {committer}")
        lines.append("")
        lines.append(message)
        body = ("\n".join(lines) + "\n").encode("utf-8")

        commit_sha = self.hash_content(body, obj_type="commit")
        print(commit_sha)

    # ---------- Helpers ----------

    def get_obj_content(self, obj_path: str) -> Optional[Tuple[bytes, bytes]]:
        try:
            with open(obj_path, "rb") as f:
                raw: bytes = zlib.decompress(f.read())
        except FileNotFoundError:
            return None
        # Split object into header and body
        header, _, body = raw.partition(b"\x00")
        return header, body

    def hash_content(self, content: str, obj_type: str = "blob") -> str:
        header = f"{obj_type} {len(content)}\x00".encode("utf-8")
        content = header + content
        _hash = hashlib.sha1(content).hexdigest()
        dir_path = Path(self.git_dir) / Path(Git.OBJECTS_DIR) / Path(_hash[:2])
        file_path = dir_path / Path(_hash[2:])

        os.makedirs(dir_path, exist_ok=True)
        if not file_path.exists():
            with open(file_path, "wb") as f:
                f.write(zlib.compress(content))
        return _hash

    def _hash_of_file(self, file_path: str) -> str:
        # Compute Git blob hash (header + content)
        with open(file_path, "rb") as f:
            content_bytes: bytes = f.read()
        header: bytes = f"blob {len(content_bytes)}\x00".encode("utf-8")
        return hashlib.sha1(header + content_bytes).hexdigest()

    def _write_object(self, file_path: Path) -> str:
        # Write file as a blob into the object store
        with open(file_path, "rb") as f:
            content_bytes: bytes = f.read()
        header: bytes = f"blob {len(content_bytes)}\x00".encode("utf-8")
        data: bytes = header + content_bytes
        _hash: str = hashlib.sha1(data).hexdigest()
        dname, fname = _hash[:2], _hash[2:]
        obj_dir: str = os.path.join(self.git_dir, Git.OBJECTS_DIR, dname)
        os.makedirs(obj_dir, exist_ok=True)
        obj_path: str = os.path.join(obj_dir, fname)
        # Only write if the object does not already exist
        if not os.path.exists(obj_path):
            with open(obj_path, "wb") as f:
                f.write(zlib.compress(data))
        return _hash

    def get_tree_content(self, sha: str) -> bytes:
        # Read and decompress a tree object by SHA-1
        dname, fname = sha[:2], sha[2:]
        obj_path: str = os.path.join(self.git_dir, Git.OBJECTS_DIR, dname, fname)
        with open(obj_path, "rb") as f:
            return zlib.decompress(f.read())

    def get_tree_names(self, content: bytes) -> List[Tuple[str, str, str]]:
        # Parse raw tree object content into entries
        header_end_idx: int = content.index(b"\x00")
        entries_data: bytes = content[header_end_idx + 1 :]
        entries: List[Tuple[str, str, str]] = []
        pos: int = 0
        while pos < len(entries_data):
            # Parse mode until space
            space_pos: int = entries_data.index(b" ", pos)
            mode: str = entries_data[pos:space_pos].decode()
            pos = space_pos + 1

            # Parse name until NUL byte
            null_pos: int = entries_data.index(b"\x00", pos)
            name: str = entries_data[pos:null_pos].decode("utf-8")
            pos = null_pos + 1

            # Next 20 bytes are the SHA-1
            sha_bytes: bytes = entries_data[pos : pos + 20]
            sha_hex: str = sha_bytes.hex()
            pos += 20

            entries.append((mode, name, sha_hex))
        # Sort entries by name
        entries.sort(key=lambda x: x[1])
        return entries

    def get_tree_entries(self, content: bytes) -> List[Tuple[str, str, str, str]]:
        # Convert tree entries into [mode, name, sha_hex, type]
        entries = self.get_tree_names(content)
        out: List[Tuple[str, str, str, str]] = []
        for mode, name, sha_hex in entries:
            typ: str = "tree" if mode == "40000" else "blob"
            out.append((mode, name, sha_hex, typ))
        return out

    def create_blob_obj(self, file_path: Path) -> bytes:
        # Build raw blob object (header + content)
        data: bytes = file_path.read_bytes()
        header: bytes = f"blob {len(data)}\x00".encode("ascii")
        return header + data


def main() -> None:
    git = Git()

    parser = argparse.ArgumentParser(prog="Git", description="Basic git implementation")
    subparsers = parser.add_subparsers(
        dest="command", required=True, title="Available commands"
    )

    # git init
    init_parser = subparsers.add_parser("init", help="initialise a new Git repo")
    init_parser.set_defaults(func=git.init)

    # git cat-file
    cat_file_parser = subparsers.add_parser(
        "cat-file", help="print the content of a Git object"
    )
    group = cat_file_parser.add_mutually_exclusive_group(required=True)
    group.add_argument("-p", action="store_true", help="pretty print <object> content")
    group.add_argument("-t", action="store_true", help="show object type")
    group.add_argument("-s", action="store_true", help="show object size")
    group.add_argument("-e", action="store_true", help="check if <object> exists")
    cat_file_parser.add_argument(
        "object_hash", type=str, help="sha1-hash of the git object to read"
    )
    cat_file_parser.set_defaults(func=git.cat_file)

    # git hash-object
    hash_object_parser = subparsers.add_parser(
        "hash-object",
        help="Compute the sha-1 of a file and optionally write it to the object store",
    )
    hash_object_parser.add_argument(
        "-w", action="store_true", help="Write the object to the database"
    )
    hash_object_parser.add_argument(
        "file_path", help="file path to calculate the sha1-hash of"
    )
    hash_object_parser.set_defaults(func=git.hash_object)

    # git ls-tree
    ls_tree_parser = subparsers.add_parser(
        "ls-tree", help="list the content of a tree object"
    )
    ls_tree_parser.add_argument(
        "tree_hash", type=str, help="SHA-1 hash of the tree object to read"
    )
    ls_tree_parser.add_argument(
        "--name-only", dest="name_only", action="store_true", help="Only print names"
    )
    ls_tree_parser.set_defaults(func=git.ls_tree)

    # git write-tree
    write_tree_parser = subparsers.add_parser(
        "write-tree",
        help="creates a tree object from the current state of the working directory",
    )
    write_tree_parser.set_defaults(func=git.write_tree)

    commit_tree_parser = subparsers.add_parser(
        "commit-tree", help="Create a commit object from a tree"
    )
    commit_tree_parser.add_argument(
        "c_tree_hash", type=str, help="SHA-1 hash o f the tree object to commit"
    )
    commit_tree_parser.add_argument(
        "-p",
        "--parent",
        dest="parent",
        metavar="commit_sha",
        help="Parent commit SHA-1 (can repeat)",
    )
    commit_tree_parser.add_argument(
        "-m", "--message", dest="message", required=True, help="Messa"
    )
    commit_tree_parser.set_defaults(func=git.commit_tree)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
