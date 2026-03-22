from pathlib import Path

from app.store import ObjectStore


class Repository:
    OBJECTS_DIR = "objects"
    REFS_DIR = "refs"
    HEAD_FILE = "HEAD"
    HEADS_DIR = "heads"

    def __init__(self, git_dir: Path = Path(".git")) -> None:
        self.git_dir = git_dir
        self.store = ObjectStore(git_dir)

    def init(self) -> None:
        (self.git_dir / self.OBJECTS_DIR).mkdir(parents=True, exist_ok=True)
        (self.git_dir / self.REFS_DIR / self.HEADS_DIR).mkdir(parents=True, exist_ok=True)
        (self.git_dir / self.HEAD_FILE).write_text("ref: refs/heads/main\n")
        print("Initialized git directory")

    def head(self) -> str:
        return (self.git_dir / self.HEAD_FILE).read_text()
