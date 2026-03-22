from pathlib import Path
from typing import Tuple
from app.store import ObjectStore


class Repository:
    OBJECTS_DIR = "objects"
    REFS_DIR = "refs"
    HEAD_FILE = "HEAD"
    HEADS_DIR = "heads"
    SYMBOLIC = "symbolic"
    DETACHED = "detached"

    def __init__(self, working_tree: Path) -> None:
        self.git_dir = working_tree / ".git"
        self.store = ObjectStore(self.git_dir)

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
        return self.git_dir / ref_name


