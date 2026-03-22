import argparse
from pathlib import Path

from app.commands import (
    cmd_cat_file,
    cmd_clone,
    cmd_commit_tree,
    cmd_hash_object,
    cmd_init,
    cmd_ls_tree,
    cmd_write_tree,
    cmd_checkout
)
from app.repository import Repository


def main() -> None:
    working_tree = Path.cwd()
    repo = Repository(working_tree)

    parser = argparse.ArgumentParser(prog="Git", description="Basic git implementation")
    subparsers = parser.add_subparsers(
        dest="command", required=True, title="Available commands"
    )

    # git init
    init_parser = subparsers.add_parser("init", help="initialise a new Git repo")
    init_parser.set_defaults(func=lambda args: cmd_init(repo))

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
    cat_file_parser.set_defaults(
        func=lambda args: cmd_cat_file(
            repo,
            args.object_hash,
            "p" if args.p else "t" if args.t else "s" if args.s else "e",
        )
    )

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
    hash_object_parser.set_defaults(
        func=lambda args: cmd_hash_object(repo, args.file_path, args.w)
    )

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
    ls_tree_parser.set_defaults(
        func=lambda args: cmd_ls_tree(repo, args.tree_hash, args.name_only)
    )

    # git write-tree
    write_tree_parser = subparsers.add_parser(
        "write-tree",
        help="creates a tree object from the current state of the working directory",
    )
    write_tree_parser.set_defaults(func=lambda args: cmd_write_tree(repo))

    # git commit-tree
    commit_tree_parser = subparsers.add_parser(
        "commit-tree", help="Create a commit object from a tree"
    )
    commit_tree_parser.add_argument(
        "c_tree_hash", type=str, help="SHA-1 hash of the tree object to commit"
    )
    commit_tree_parser.add_argument(
        "-p",
        "--parent",
        dest="parent",
        metavar="commit_sha",
        help="Parent commit SHA-1",
    )
    commit_tree_parser.add_argument(
        "-m", "--message", dest="message", required=True, help="Commit message"
    )
    commit_tree_parser.set_defaults(
        func=lambda args: cmd_commit_tree(repo, args.c_tree_hash, args.message, args.parent)
    )
    
    # git checkout
    checkout_parser = subparsers.add_parser(
            "checkout", help="Checkout a commit into the working directory")
    checkout_parser.add_argument(
            "commit_sha", type=str, help="SHA-1 hash of the commit object")
    checkout_parser.set_defaults(
            func= lambda args: cmd_checkout(repo, args.commit_sha)
            )

    # git clone
    clone_parser = subparsers.add_parser(
            "clone", help="Clone a remote repository to your working directory")
    clone_parser.add_argument(
            "repo_url", type=str, help="Remote repository url")
    clone_parser.add_argument(
            "directory", type=str, help="Target directory for the cloned repository")
    clone_parser.set_defaults(
            func= lambda args: cmd_clone(repo, args.repo_url, args.directory))

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
