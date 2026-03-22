from pathlib import Path
from typing import Tuple
from app.store import ObjectStore
from app.objects import parse_tree, parse_commit

class Repository:
    OBJECTS_DIR = "objects"
    REFS_DIR = "refs"
    HEAD_FILE = "HEAD"
    HEADS_DIR = "heads"
    SYMBOLIC = "symbolic"
    DETACHED = "detached"

    def __init__(self, working_tree: Path, git_dir: str = ".git") -> None:
        self.git_dir = working_tree / git_dir
        self.store = ObjectStore(self.git_dir)
        self.working_tree = working_tree 
    
    def init(self) -> None:
        (self.git_dir / self.OBJECTS_DIR).mkdir(parents=True, exist_ok=True)
        (self.git_dir / self.REFS_DIR / self.HEADS_DIR).mkdir(parents=True, exist_ok=True)
        (self.git_dir / self.HEAD_FILE).write_text("ref: refs/heads/main\n")

    def read_head(self) -> str:
        return (self.git_dir / self.HEAD_FILE).read_text().strip()
    
    def parse_head(self) -> Tuple[str, str]:
        content = self.read_head()
        if content.startswith("ref: "):
            ref_name = content.removeprefix("ref: ")
            return (self.SYMBOLIC, ref_name)
        return (self.DETACHED, content)

    def get_ref_path(self, ref_name: str) -> Path:
        return self.git_dir / Path(ref_name)

    def read_ref(self, ref_name: str) -> str:
        ref_abs_path = self.get_ref_path(ref_name)
        if ref_abs_path.exists():
            return ref_abs_path.read_text().strip()
        else:
            raise FileNotFoundError(f"Ref '{ref_name}' not found")

    def write_ref(self, ref_name: str, sha: str) -> None:
        ref_abs_path = self.get_ref_path(ref_name)
        ref_abs_path.parent.mkdir(parents=True, exist_ok=True)
        ref_abs_path.write_text(sha + "\n")
    
    def write_head_ref(self, ref_name: str) -> None:
        content = f"ref: {ref_name}\n"
        (self.git_dir / self.HEAD_FILE).write_text(content)

    def resolve_head(self) -> str:
        head_type, head_value = self.parse_head()
        if head_type == self.SYMBOLIC:
            commit_sha = self.read_ref(head_value)
            return commit_sha
        else:
            return head_value

    def checkout_tree(self, tree_sha: str, target_dir: Path) -> None:
        result = self.store.read(tree_sha)

        if result is None:
            raise ValueError("Tree object not found")
        header, body = result
        header = header.decode("utf-8")         
        h_type, _ = header.split(" ", 1)
        if h_type !=  "tree":
            raise ValueError("Not a tree sha")
        tree_lst = parse_tree(body)

        for mode, name, sha_hex in tree_lst:
            if mode == "40000":
                subdir = target_dir / name
                subdir.mkdir(parents=True, exist_ok=True)
                self.checkout_tree(sha_hex, subdir)
            else:
                file_path = target_dir / name
                result = self.store.read(sha_hex) 
                if result is None:
                    raise ValueError("Tree object not found")
                entry_header, entry_body = result
                entry_header = entry_header.decode("utf-8")
                entry_h_type, _ = entry_header.split(" ", 1)
                if entry_h_type == "blob":
                    file_path.write_bytes(entry_body)
                else:
                    raise ValueError("Not a blob type")

    def checkout_commit(self, commit_sha: str) -> None:
        result = self.store.read(commit_sha)
        if result is None:
            raise ValueError("Tree object not found")
        header, body = result

        header = header.decode("utf-8")
        h_type, _ = header.split(" ", 1)
        if h_type == "commit":
            tree_sha = parse_commit(body)
            self.checkout_tree(tree_sha, self.working_tree)
        else:
            raise ValueError("String is not a commit object")

