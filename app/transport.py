"""Git smart-HTTP transport: ref discovery, pack fetching, and unpacking.

This module implements the client side of the Git smart-HTTP protocol
(``git-upload-pack``) to support ``git clone``.  The high-level flow is:

1. **Ref discovery** — ``GET /info/refs?service=git-upload-pack`` returns all
   refs advertised by the server along with its capability list.
2. **Pack negotiation** — ``POST /git-upload-pack`` with a ``want`` line and
   ``done`` tells the server which objects we need; it replies with a
   pack-file.
3. **Pack extraction** — the response is demultiplexed (the server may use
   sideband framing) and the raw PACK bytes are isolated.
4. **Unpacking** — all objects (including OFS_DELTA and REF_DELTA) are
   resolved and written to the local object store.

References:
    https://git-scm.com/docs/http-protocol
    https://git-scm.com/docs/pack-protocol
    https://git-scm.com/docs/pack-format
"""

from urllib import request
from urllib.error import URLError
import zlib
from app.repository import Repository

# ---------------------------------------------------------------------------
# Pack-file object type constants (pack-format §3)
# ---------------------------------------------------------------------------

OBJ_COMMIT    = 1
OBJ_TREE      = 2
OBJ_BLOB      = 3
OBJ_TAG       = 4
OBJ_OFS_DELTA = 6  # delta relative to an earlier object in the same pack
OBJ_REF_DELTA = 7  # delta relative to an object identified by its SHA-1

#: Maps numeric pack type → Git object type string.
OBJ_TYPE_NAMES: dict[int, str] = {
    OBJ_COMMIT: "commit",
    OBJ_TREE:   "tree",
    OBJ_BLOB:   "blob",
    OBJ_TAG:    "tag",
}

# SHA-1 binary digest length in bytes.
_SHA1_BYTES = 20

# Length of a pkt-line length prefix in bytes.
_PKT_LEN_PREFIX = 4

# ---------------------------------------------------------------------------
# pkt-line helpers
# ---------------------------------------------------------------------------


def read_pkt_line(data: bytes, pos: int = 0) -> tuple[bytes | None, int]:
    """Parse one pkt-line from *data* starting at *pos*.

    A pkt-line is encoded as a 4-byte hex length prefix followed by the
    payload.  A length of ``0000`` is a *flush packet* (no payload).

    Args:
        data: Raw bytes containing one or more pkt-lines.
        pos: Starting offset within *data*.

    Returns:
        ``(payload, next_pos)`` where *payload* is ``None`` for a flush
        packet, or the raw payload bytes otherwise.  *next_pos* is the offset
        of the first byte after this pkt-line.

    Raises:
        ValueError: If the header is truncated or the payload is incomplete.
    """
    prefix = data[pos : pos + _PKT_LEN_PREFIX]
    if len(prefix) != _PKT_LEN_PREFIX:
        raise ValueError("Incomplete pkt-line header")

    length = int(prefix.decode("ascii"), 16)
    if length == 0:
        return (None, pos + _PKT_LEN_PREFIX)

    end = pos + length
    if len(data) < end:
        raise ValueError("Incomplete pkt-line payload")

    return (data[pos + _PKT_LEN_PREFIX : end], end)


def read_pkt_lines(data: bytes) -> list[bytes | None]:
    """Parse all pkt-lines from *data* and return their payloads.

    Args:
        data: Raw bytes containing a sequence of pkt-lines.

    Returns:
        List of payloads.  Flush-packet entries are represented as ``None``.
    """
    pkt_lines: list[bytes | None] = []
    pos = 0
    while pos < len(data):
        payload, pos = read_pkt_line(data, pos)
        pkt_lines.append(payload)
    return pkt_lines


def encode_pkt_line(payload: bytes) -> bytes:
    """Encode *payload* as a pkt-line (4-byte hex length prefix + payload).

    Args:
        payload: Raw bytes to encode.

    Returns:
        The encoded pkt-line bytes.
    """
    total_len = len(payload) + _PKT_LEN_PREFIX
    return f"{total_len:04x}".encode("ascii") + payload

# ---------------------------------------------------------------------------
# Ref discovery
# ---------------------------------------------------------------------------


def fetch_info_refs(repo_url: str) -> bytes:
    """Perform the ``GET /info/refs?service=git-upload-pack`` request.

    Args:
        repo_url: Base HTTPS URL of the repository (without a trailing slash).

    Returns:
        Raw response body as bytes.

    Raises:
        ValueError: On network or HTTP errors.
    """
    url = f"{repo_url.rstrip('/')}/info/refs?service=git-upload-pack"
    try:
        req = request.Request(url, headers={"User-Agent": "git/1.0"})
        with request.urlopen(req) as resp:
            return resp.read()
    except URLError as e:
        raise ValueError(f"Failed to fetch refs from '{repo_url}': {e}") from e


def parse_info_refs(pkt_lines: list[bytes | None]) -> list[bytes]:
    """Filter pkt-line payloads down to the actual ref lines.

    Drops flush packets (``None``) and the service-announcement line
    (``# service=git-upload-pack``).

    Args:
        pkt_lines: Output of :func:`read_pkt_lines` applied to a
            ``/info/refs`` response.

    Returns:
        List of raw ref-line bytes.
    """
    return [
        p for p in pkt_lines
        if p is not None and not p.startswith(b"# service=")
    ]


def parse_ref_lines(
    ref_lines: list[bytes],
) -> list[tuple[str, str, list[str] | None]]:
    """Parse raw ref lines into structured ``(sha, ref_name, capabilities)`` tuples.

    The first ref line may contain a NUL-separated capability list after the
    ref name; subsequent lines contain only ``<sha> <ref_name>``.

    Args:
        ref_lines: List of raw ref-line bytes from :func:`parse_info_refs`.

    Returns:
        A list of ``(sha, ref_name, capabilities)`` tuples.
        *capabilities* is a list of strings for the first line, or ``None``
        for all other lines.
    """
    parsed: list[tuple[str, str, list[str] | None]] = []
    for line in ref_lines:
        if b"\x00" in line:
            sha_ref, caps_raw = line.split(b"\x00", 1)
            sha_bytes, ref_bytes = sha_ref.split(b" ", 1)
            caps = caps_raw.strip().decode().split(" ")
            parsed.append((sha_bytes.decode(), ref_bytes.decode(), caps))
        else:
            sha_bytes, ref_bytes = line.split(b" ", 1)
            parsed.append((sha_bytes.decode(), ref_bytes.strip().decode(), None))
    return parsed


def discover_refs(
    repo_url: str,
) -> list[tuple[str, str, list[str] | None]]:
    """Discover all refs advertised by the remote at *repo_url*.

    Combines :func:`fetch_info_refs`, :func:`read_pkt_lines`,
    :func:`parse_info_refs`, and :func:`parse_ref_lines` into a single call.

    Args:
        repo_url: Base HTTPS URL of the repository.

    Returns:
        A list of ``(sha, ref_name, capabilities)`` tuples.
    """
    raw = fetch_info_refs(repo_url)
    pkt_lines = read_pkt_lines(raw)
    ref_lines = parse_info_refs(pkt_lines)
    return parse_ref_lines(ref_lines)


def choose_ref(
    refs: list[tuple[str, str, list[str] | None]],
) -> tuple[str, str, list[str] | None]:
    """Select the default branch ref from *refs*.

    Prefers ``refs/heads/main``; falls back to ``refs/heads/master``.

    Args:
        refs: Output of :func:`discover_refs`.

    Returns:
        The chosen ``(sha, ref_name, capabilities)`` tuple.

    Raises:
        ValueError: If neither ``main`` nor ``master`` is found.
    """
    master_ref = None
    for ref in refs:
        if ref[1] == "refs/heads/main":
            return ref
        if ref[1] == "refs/heads/master":
            master_ref = ref
    if master_ref is None:
        raise ValueError("No default branch (main or master) found in remote refs")
    return master_ref

# ---------------------------------------------------------------------------
# Pack negotiation
# ---------------------------------------------------------------------------


def build_want_request(sha: str) -> bytes:
    """Build the ``git-upload-pack`` POST body requesting a single object.

    Sends a minimal negotiation: one ``want`` line, a flush, and ``done``.
    This is sufficient for a full clone (no local objects to exclude).

    Args:
        sha: SHA-1 hex of the commit (or any object) we want.

    Returns:
        Raw bytes suitable as the POST body.
    """
    want_line = encode_pkt_line(f"want {sha}\n".encode("utf-8"))
    done_line = encode_pkt_line(b"done\n")
    return want_line + b"0000" + done_line


def fetch_pack(repo_url: str, body: bytes) -> bytes:
    """POST *body* to ``/git-upload-pack`` and return the raw response.

    Args:
        repo_url: Base HTTPS URL of the repository.
        body: Request body built by :func:`build_want_request`.

    Returns:
        Raw response bytes (may be sideband-muxed or plain).

    Raises:
        ValueError: On network or HTTP errors.
    """
    url = f"{repo_url.rstrip('/')}/git-upload-pack"
    headers = {
        "Content-Type": "application/x-git-upload-pack-request",
        "Accept":       "application/x-git-upload-pack-result",
        "User-Agent":   "git/1.0",
    }
    try:
        req = request.Request(url, data=body, headers=headers, method="POST")
        with request.urlopen(req) as resp:
            return resp.read()
    except URLError as e:
        raise ValueError(f"Failed to fetch pack from '{repo_url}': {e}") from e


def request_pack(
    repo_url: str,
) -> tuple[tuple[str, str, list[str] | None], bytes]:
    """Discover refs and fetch a complete pack-file from *repo_url*.

    Args:
        repo_url: Base HTTPS URL of the repository.

    Returns:
        ``(chosen_ref, raw_response)`` where *chosen_ref* is the tuple
        returned by :func:`choose_ref` and *raw_response* is the server
        reply to the ``git-upload-pack`` POST.
    """
    refs = discover_refs(repo_url)
    chosen_ref = choose_ref(refs)
    body = build_want_request(chosen_ref[0])
    raw_response = fetch_pack(repo_url, body)
    return (chosen_ref, raw_response)

# ---------------------------------------------------------------------------
# Pack extraction
# ---------------------------------------------------------------------------


def extract_packfile(data: bytes) -> bytes:
    """Extract raw pack-file bytes from a ``git-upload-pack`` response.

    The server response can arrive in three formats:

    * **Raw PACK** — the response body starts directly with ``PACK``.
    * **NAK + raw PACK** — a ``0008NAK\\n`` pkt-line precedes the raw PACK.
    * **Sideband-muxed** — each pkt-line carries a one-byte channel prefix:
      ``\\x01`` = pack data, ``\\x02`` = progress, ``\\x03`` = fatal error.

    Args:
        data: Raw bytes from :func:`fetch_pack`.

    Returns:
        The raw pack-file bytes starting with ``PACK``.

    Raises:
        ValueError: If no valid PACK signature is found in the response.
    """
    # Fast path: server sent a bare pack (no framing at all).
    if data.startswith(b"PACK"):
        return data

    pack_chunks: list[bytes] = []
    pos = 0

    while pos < len(data):
        # After pkt-line framing, the server may switch to raw PACK bytes.
        if data[pos : pos + 4] == b"PACK":
            pack_chunks.append(data[pos:])
            break

        if len(data) - pos < _PKT_LEN_PREFIX:
            break

        try:
            length = int(data[pos : pos + _PKT_LEN_PREFIX].decode("ascii"), 16)
        except ValueError:
            break

        if length == 0:  # flush packet
            pos += _PKT_LEN_PREFIX
            continue

        payload = data[pos + _PKT_LEN_PREFIX : pos + length]
        pos += length

        if not payload:
            continue

        # Sideband framing: first byte is the channel number.
        if payload[0:1] in (b"\x01", b"\x02", b"\x03"):
            if payload[0] == 1:  # channel 1 = pack-file data
                pack_chunks.append(payload[1:])
            # channel 2 = progress, channel 3 = error — both are ignored here
        # Plain pkt-line (e.g. NAK/ACK) — skip

    pack_data = b"".join(pack_chunks)
    if not pack_data.startswith(b"PACK"):
        raise ValueError("Could not find a valid PACK header in the server response")
    return pack_data

# ---------------------------------------------------------------------------
# Pack-file parsing
# ---------------------------------------------------------------------------


def parse_pack_header(pack_data: bytes) -> tuple[int, int]:
    """Parse the 12-byte pack-file header.

    The header is: ``PACK`` (4 bytes) + version (4 bytes, big-endian uint32)
    + number of objects (4 bytes, big-endian uint32).

    Args:
        pack_data: Raw pack-file bytes starting with ``PACK``.

    Returns:
        ``(version, num_objects)``.

    Raises:
        ValueError: If the header is missing or the pack is too small.
    """
    if pack_data[:4] != b"PACK":
        raise ValueError("Invalid pack-file: missing PACK signature")
    if len(pack_data) < 12:
        raise ValueError("Invalid pack-file: header truncated")

    version = int.from_bytes(pack_data[4:8], "big")
    num_objects = int.from_bytes(pack_data[8:12], "big")
    return (version, num_objects)


def parse_object_header(data: bytes, pos: int) -> tuple[int, int, int]:
    """Parse a variable-length object header within a pack-file.

    The first byte encodes the object type (bits 6-4) and the low 4 bits
    of the uncompressed size.  Subsequent bytes (if the MSB is set) extend
    the size in 7-bit chunks.

    Args:
        data: Pack-file bytes.
        pos: Offset of the first byte of the object header.

    Returns:
        ``(obj_type, uncompressed_size, data_pos)`` where *data_pos* is the
        offset of the first compressed byte.

    Raises:
        ValueError: If *pos* is out of range or the header is truncated.
    """
    if pos >= len(data):
        raise ValueError(f"Position {pos} is out of range (pack size {len(data)})")

    first_byte = data[pos]
    has_more = bool(first_byte & 0x80)
    obj_type  = (first_byte >> 4) & 0b111
    size      = first_byte & 0b1111

    current_pos = pos + 1
    shift = 4

    while has_more:
        if current_pos >= len(data):
            raise ValueError("Truncated pack object header")
        byte = data[current_pos]
        has_more = bool(byte & 0x80)
        size |= (byte & 0x7F) << shift
        shift += 7
        current_pos += 1

    return obj_type, size, current_pos

# ---------------------------------------------------------------------------
# Delta helpers
# ---------------------------------------------------------------------------


def _decompress(data: bytes, pos: int) -> tuple[bytes, int]:
    """Decompress one zlib stream from *data* starting at *pos*.

    Uses ``zlib.decompressobj`` so that only the bytes belonging to this
    stream are consumed; any trailing bytes (the next object) are left in
    ``unused_data``.

    Args:
        data: Pack-file bytes.
        pos: Offset of the first zlib byte.

    Returns:
        ``(content, next_pos)`` where *next_pos* is the offset of the first
        byte after the zlib stream.
    """
    dec = zlib.decompressobj()
    content = dec.decompress(data[pos:])
    consumed = len(data[pos:]) - len(dec.unused_data)
    return content, pos + consumed


def _read_ofs_offset(data: bytes, pos: int) -> tuple[int, int]:
    """Decode the variable-length negative offset for an OFS_DELTA object.

    The encoding stores the offset in 7-bit groups (MSB = more bytes follow)
    with an implicit ``+1`` added for each continuation byte to avoid
    redundant representations.

    Args:
        data: Pack-file bytes.
        pos: Offset of the first byte of the encoded offset.

    Returns:
        ``(offset, next_pos)`` where *offset* is the *positive* distance to
        subtract from the current object's start position to reach the base.
    """
    byte = data[pos]; pos += 1
    offset = byte & 0x7F
    while byte & 0x80:
        offset += 1
        byte = data[pos]; pos += 1
        offset = (offset << 7) | (byte & 0x7F)
    return offset, pos


def _read_delta_size(data: bytes, pos: int) -> tuple[int, int]:
    """Decode a variable-length size field from delta instruction data.

    Used to read the source and target sizes at the beginning of a delta
    stream.

    Args:
        data: Delta instruction bytes.
        pos: Starting offset.

    Returns:
        ``(size, next_pos)``.
    """
    size = shift = 0
    while True:
        byte = data[pos]; pos += 1
        size |= (byte & 0x7F) << shift
        shift += 7
        if not (byte & 0x80):
            break
    return size, pos


def apply_delta(base: bytes, delta: bytes) -> bytes:
    """Apply binary delta instructions to *base* to reconstruct the target.

    The delta format consists of a source-size, a target-size, and then a
    sequence of instructions:

    * **COPY** (bit 7 set): copy a range from *base* into the output.
    * **ADD** (bit 7 clear, value > 0): append literal bytes to the output.

    Args:
        base: The raw (header-stripped) content of the base object.
        delta: Decompressed delta instruction bytes.

    Returns:
        The reconstructed target object content.

    Raises:
        ValueError: If the source size mismatches *base*, if a zero command
            byte is encountered, or if the reconstructed size mismatches the
            declared target size.
    """
    pos = 0
    src_size, pos = _read_delta_size(delta, pos)
    tgt_size, pos = _read_delta_size(delta, pos)

    if src_size != len(base):
        raise ValueError(
            f"Delta source size mismatch: expected {src_size}, got {len(base)}"
        )

    result = bytearray()
    while pos < len(delta):
        cmd = delta[pos]; pos += 1
        if cmd & 0x80:  # COPY instruction
            cp_off = cp_size = 0
            if cmd & 0x01: cp_off  |= delta[pos] << 0;  pos += 1
            if cmd & 0x02: cp_off  |= delta[pos] << 8;  pos += 1
            if cmd & 0x04: cp_off  |= delta[pos] << 16; pos += 1
            if cmd & 0x08: cp_off  |= delta[pos] << 24; pos += 1
            if cmd & 0x10: cp_size |= delta[pos] << 0;  pos += 1
            if cmd & 0x20: cp_size |= delta[pos] << 8;  pos += 1
            if cmd & 0x40: cp_size |= delta[pos] << 16; pos += 1
            if cp_size == 0:
                cp_size = 65536  # special case per git pack-format spec
            result.extend(base[cp_off : cp_off + cp_size])
        elif cmd:  # ADD instruction — literal bytes follow
            result.extend(delta[pos : pos + cmd])
            pos += cmd
        else:
            raise ValueError("Unexpected zero command byte in delta stream")

    if len(result) != tgt_size:
        raise ValueError(
            f"Delta target size mismatch: expected {tgt_size}, got {len(result)}"
        )
    return bytes(result)

# ---------------------------------------------------------------------------
# Pack unpacking
# ---------------------------------------------------------------------------

# Internal type for a parsed raw pack entry:
# (pack_start_pos, obj_type, content_or_delta_bytes, base_ref_or_None)
_RawEntry = tuple[int, int, bytes, int | str | None]


def _parse_raw_entries(pack_data: bytes) -> list[_RawEntry]:
    """Parse every object entry from *pack_data* into raw tuples.

    For base objects (types 1–4) *base_ref* is ``None`` and *content* is
    the decompressed object body.  For delta objects:

    * **OFS_DELTA** — *base_ref* is the positive integer offset to subtract
      from the object's start position to find the base.
    * **REF_DELTA** — *base_ref* is the 40-character hex SHA-1 of the base.

    Args:
        pack_data: Raw pack-file bytes.

    Returns:
        A list of ``_RawEntry`` tuples in pack order.

    Raises:
        ValueError: If the pack version is not 2, or on parse errors.
    """
    version, num_objects = parse_pack_header(pack_data)
    if version != 2:
        raise ValueError(f"Unsupported pack version {version} (only version 2 is supported)")

    pos = 12  # skip the 12-byte pack header
    entries: list[_RawEntry] = []

    for _ in range(num_objects):
        obj_start = pos
        obj_type, _size, data_pos = parse_object_header(pack_data, pos)
        base_ref: int | str | None = None

        if obj_type == OBJ_OFS_DELTA:
            ofs, data_pos = _read_ofs_offset(pack_data, data_pos)
            base_ref = ofs
        elif obj_type == OBJ_REF_DELTA:
            base_ref = pack_data[data_pos : data_pos + _SHA1_BYTES].hex()
            data_pos += _SHA1_BYTES

        content, pos = _decompress(pack_data, data_pos)
        entries.append((obj_start, obj_type, content, base_ref))

    return entries


def write_object(repo: Repository, obj_type: int, content: bytes) -> str:
    """Write a single object to the repository's object store.

    Args:
        repo: Target repository.
        obj_type: Numeric pack object type (must be in :data:`OBJ_TYPE_NAMES`).
        content: Raw (header-stripped) object content.

    Returns:
        40-character hex SHA-1 of the stored object.
    """
    return repo.store.write(content, OBJ_TYPE_NAMES[obj_type])


def identify_obj_type(obj_type: int) -> str:
    """Return the Git object type string for a numeric pack type.

    Args:
        obj_type: Numeric type from :data:`OBJ_TYPE_NAMES`.

    Returns:
        One of ``"commit"``, ``"tree"``, ``"blob"``, or ``"tag"``.

    Raises:
        ValueError: For unknown or delta type numbers.
    """
    if obj_type in OBJ_TYPE_NAMES:
        return OBJ_TYPE_NAMES[obj_type]
    raise ValueError(f"Unsupported object type: {obj_type}")


def unpack_pack(repo: Repository, pack_data: bytes) -> None:
    """Unpack all objects from *pack_data* into *repo*'s object store.

    Processes objects in pack order.  Base objects (commit, tree, blob, tag)
    are written immediately.  Delta objects (OFS_DELTA and REF_DELTA) are
    resolved against their base and the resulting object is written.

    Args:
        repo: Target repository — must already be initialised.
        pack_data: Raw pack-file bytes.

    Raises:
        ValueError: If a delta base is not found, or on any pack parse error.
    """
    entries = _parse_raw_entries(pack_data)

    # Maps pack byte-offset → SHA-1 (for OFS_DELTA resolution).
    sha_by_offset: dict[int, str] = {}
    # Maps SHA-1 → numeric object type (for delta inheritance).
    type_by_sha: dict[str, int] = {}

    for obj_start, obj_type, content, base_ref in entries:

        if obj_type in OBJ_TYPE_NAMES:
            sha = write_object(repo, obj_type, content)
            sha_by_offset[obj_start] = sha
            type_by_sha[sha] = obj_type

        elif obj_type == OBJ_OFS_DELTA:
            if not isinstance(base_ref, int):
                raise ValueError("OFS_DELTA entry has no integer offset")
            base_offset = obj_start - base_ref
            base_sha = sha_by_offset.get(base_offset)
            if base_sha is None:
                raise ValueError(
                    f"OFS_DELTA base not found at pack offset {base_offset}"
                )
            base_result = repo.store.read(base_sha)
            if base_result is None:
                raise ValueError(f"OFS_DELTA base object missing from store: {base_sha}")
            _, base_content = base_result
            base_type = type_by_sha[base_sha]
            target = apply_delta(base_content, content)
            sha = write_object(repo, base_type, target)
            sha_by_offset[obj_start] = sha
            type_by_sha[sha] = base_type

        elif obj_type == OBJ_REF_DELTA:
            if not isinstance(base_ref, str):
                raise ValueError("REF_DELTA entry has no SHA-1 base reference")
            base_result = repo.store.read(base_ref)
            if base_result is None:
                raise ValueError(f"REF_DELTA base object not found in store: {base_ref}")
            base_header, base_content = base_result
            base_type_str = base_header.split(b" ")[0].decode()
            base_type = {v: k for k, v in OBJ_TYPE_NAMES.items()}[base_type_str]
            target = apply_delta(base_content, content)
            sha = write_object(repo, base_type, target)
            sha_by_offset[obj_start] = sha
            type_by_sha[sha] = base_type

# ---------------------------------------------------------------------------
# Public clone entry-point
# ---------------------------------------------------------------------------


def clone_remote(repo: Repository, repo_url: str) -> None:
    """Clone *repo_url* into the already-created *repo* directory.

    Steps:
    1. Initialise the ``.git`` structure via :meth:`Repository.init`.
    2. Fetch the default branch pack-file from the remote.
    3. Unpack all objects into the local object store.
    4. Write the branch ref and point HEAD to it.
    5. Check out the working tree.

    Args:
        repo: An uninitialised :class:`Repository` whose :attr:`working_tree`
            already exists on disk.
        repo_url: Base HTTPS URL of the remote repository.
    """
    repo.init()
    chosen_ref, response_data = request_pack(repo_url)
    pack_data = extract_packfile(response_data)
    unpack_pack(repo, pack_data)

    commit_sha, ref_name = chosen_ref[0], chosen_ref[1]
    repo.write_ref(ref_name, commit_sha)
    repo.write_head_ref(ref_name)
    repo.checkout_commit(commit_sha)
