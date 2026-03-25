# My Own Git

A Git implementation built from scratch in Python as part of the
[CodeCrafters "Build Your Own Git"](https://app.codecrafters.io/courses/git/overview) challenge.

The project replicates core Git internals — object storage, tree/commit
serialisation, and the smart-HTTP transport protocol — using **only the Python
standard library**.

---

## Features

| Command | Description |
|---|---|
| `init` | Initialise a new repository (`.git/` skeleton) |
| `cat-file` | Inspect a Git object by SHA-1 (`-p`, `-t`, `-s`, `-e`) |
| `hash-object` | Hash a file as a blob; optionally write it to the object store (`-w`) |
| `ls-tree` | List the entries of a tree object (`--name-only`) |
| `write-tree` | Snapshot the working directory as tree and blob objects |
| `commit-tree` | Create a commit object from a tree SHA-1 |
| `checkout` | Check out a commit's tree into the working directory |
| `clone` | Clone a remote repository over HTTPS (full pack-file with delta resolution) |

### Internals implemented

- **Git object store** — loose objects stored as zlib-compressed files under
  `.git/objects/<xx>/<38-char-rest>`.
- **Object types** — blob, tree, commit (full serialisation and parsing).
- **Pack-file parsing** — version 2 pack files including **OFS_DELTA** and
  **REF_DELTA** objects with full delta resolution.
- **Git smart-HTTP protocol** — ref discovery (`/info/refs`), pack negotiation
  (`/git-upload-pack`), and sideband demultiplexing.
- **Ref and HEAD management** — symbolic and detached HEAD, branch refs.

---

## Requirements

- Python **3.12** or later.
- No third-party dependencies — standard library only.

---

## Getting started

### 1. Clone this repository

```bash
git clone https://github.com/<your-username>/my-own-git.git
cd my-own-git
```

### 2. Make the wrapper script executable

```bash
chmod +x your_program.sh
```

### 3. Set up a shell alias (recommended)

```bash
alias mygit='/absolute/path/to/your_program.sh'
```

> **Important:** never run commands inside this repository's root directory —
> it will corrupt the `.git` folder. Always test in a separate directory.

```bash
mkdir -p /tmp/mygit-test && cd /tmp/mygit-test
mygit init
```

---

## Usage reference

### `init`

Initialise a new Git repository in the current directory.

```bash
mygit init
```

Creates `.git/objects/`, `.git/refs/heads/`, and `.git/HEAD`.

---

### `cat-file`

Inspect a Git object stored in the object store.

```bash
mygit cat-file (-p | -t | -s | -e) <object-sha>
```

| Flag | Behaviour |
|---|---|
| `-p` | Pretty-print the object content |
| `-t` | Print the object type (`blob`, `tree`, `commit`) |
| `-s` | Print the uncompressed object size in bytes |
| `-e` | Exit 0 if the object exists, 1 otherwise (no output) |

```bash
mygit cat-file -p 9eed377bbfb776d5b988b8adb85b6f1b32fcdc5b
mygit cat-file -t 9eed377bbfb776d5b988b8adb85b6f1b32fcdc5b
```

---

### `hash-object`

Compute the SHA-1 of a file as a blob object.

```bash
mygit hash-object [-w] <file>
```

Without `-w`, only prints the SHA-1. With `-w`, the blob is also written to
the object store.

```bash
echo "hello world" > hello.txt
mygit hash-object -w hello.txt
```

---

### `ls-tree`

List the entries of a tree object.

```bash
mygit ls-tree [--name-only] <tree-sha>
```

Without `--name-only`, each line is printed as `<mode> <type> <sha>\t<name>`.

```bash
mygit ls-tree --name-only 4b825dc642cb6eb9a060e54bf8d69288fbee4904
```

---

### `write-tree`

Snapshot the current working directory as tree and blob objects.

```bash
mygit write-tree
```

Recursively hashes all files (ignoring `.git/`) and prints the SHA-1 of the
root tree object.

---

### `commit-tree`

Create a commit object and print its SHA-1.

```bash
mygit commit-tree <tree-sha> -m <message> [-p <parent-sha>]
```

Use `-p` to attach a parent commit (for all commits except the first).

```bash
tree=$(mygit write-tree)
mygit commit-tree "$tree" -m "Initial commit"

# With a parent:
mygit commit-tree "$tree" -p "$prev_commit" -m "Second commit"
```

---

### `checkout`

Check out a commit's working tree into the current directory.

```bash
mygit checkout <commit-sha>
```

Writes all files from the commit's tree into the working directory.
Existing files are overwritten.

```bash
mygit checkout 3b18e512dba79e4c8300dd08aeb37f8e728b8dad
```

---

### `clone`

Clone a remote HTTPS repository into a local directory.

```bash
mygit clone <url> <directory>
```

What happens internally:

1. Queries `/info/refs?service=git-upload-pack` to discover the default branch (`main` or `master`).
2. POSTs a `want`/`done` negotiation to `/git-upload-pack`.
3. Demultiplexes the response (handles plain, NAK+raw, and sideband formats).
4. Parses the pack-file version 2, resolving all delta objects (OFS_DELTA and REF_DELTA).
5. Writes all objects to the local store, sets HEAD, and checks out the working tree.

```bash
cd /tmp
mygit clone https://github.com/codecrafters-io/git-sample-1 my-repo
ls my-repo/
```

---

## Project structure

```
.
├── app/
│   ├── main.py          # CLI entry-point (argparse wiring)
│   ├── commands.py      # One function per git sub-command
│   ├── repository.py    # Repository state: init, refs, HEAD, checkout
│   ├── store.py         # Low-level object store (read / write / hash)
│   ├── objects.py       # Pure parsing and serialisation — no I/O
│   └── transport.py     # Git smart-HTTP protocol and pack-file unpacking
├── your_program.sh      # Local runner: PYTHONPATH=. python3 -m app.main "$@"
└── .codecrafters/
    └── run.sh           # Entrypoint used by the CodeCrafters test runner
```

---

## Running the CodeCrafters tests

Push to `origin/master` to trigger the automated test suite on the
CodeCrafters platform:

```bash
git push origin master
```

---

## Limitations

- Only HTTPS remotes are supported (no SSH or `git://` protocol).
- Only the default branch (`main` / `master`) is cloned.
- Shallow clones and multi-ref fetches are not implemented.
- Tags are parsed from pack-files but not checked out.
