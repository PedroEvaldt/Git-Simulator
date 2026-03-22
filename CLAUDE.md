# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a [CodeCrafters](https://codecrafters.io/) challenge: building a Git implementation from scratch in Python. The goal is to replicate core Git internals (object store, plumbing commands) using only the Python standard library.

## Running the Program

```bash
# Run any git command via the wrapper script
./your_program.sh init
./your_program.sh cat-file -p <hash>
./your_program.sh hash-object -w <file>
./your_program.sh ls-tree [--name-only] <hash>
./your_program.sh write-tree
./your_program.sh commit-tree <tree-hash> [-p <parent-hash>] -m "message"
```

**Important:** Never run test commands inside this repository root — it will corrupt the `.git` folder. Always test in a separate directory:
```bash
mkdir -p /tmp/testing && cd /tmp/testing
/path/to/your_program.sh init
```

## Architecture

All implementation lives in `app/main.py`. The `Git` class encapsulates all commands and state.

### Git Object Store

Objects are stored in `.git/objects/XX/YYYYYY...` (first 2 hex chars = subdirectory). All objects are zlib-compressed with a header: `<type> <size>\x00<content>`.

**Key methods:**
- `get_obj_content(sha)` — reads and decompresses any object by hash
- `hash_content(content, write)` — SHA-1 hashes content, optionally writes to store
- `_write_object(path)` — creates a blob from a file path

### Supported Commands

| Command | Description |
|---|---|
| `init` | Creates `.git/objects/`, `.git/refs/heads/`, and `HEAD` |
| `cat-file` | Reads objects with flags `-p`, `-t`, `-s`, `-e` |
| `hash-object` | Hashes a file as a blob; `-w` stores it |
| `ls-tree` | Parses and lists tree object entries |
| `write-tree` | Recursively creates tree/blob objects from working directory |
| `commit-tree` | Creates a commit object from a tree hash |

### Tree Parsing

Trees are binary: each entry is `<mode> <name>\x00<20-byte-SHA>`. The `get_tree_names()` and `get_tree_entries()` methods handle parsing this format.

### Commit Objects

`commit-tree` generates author/committer timestamps using `America/Sao_Paulo` timezone. Commits follow standard Git format with `tree`, optional `parent`, `author`, `committer`, and blank-line-separated message.

## CodeCrafters Integration

- Pushing to `origin/master` triggers automated tests on the CodeCrafters platform
- `.codecrafters/run.sh` is the entrypoint used by the test runner (mirrors `your_program.sh`)
- `codecrafters.yml` specifies Python 3.13
