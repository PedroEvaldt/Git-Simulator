from typing import Tuple
from urllib import request
import zlib
from app.repository import Repository

def read_pkt_line(data: bytes, pos: int = 0) -> Tuple[bytes | None, int]:
    prefix = data[pos : pos + 4]
    if len(prefix) != 4:
        raise ValueError("Incomplete pkt-line header")

    prefix = prefix.decode("utf-8")
    
    length = int(prefix, 16)
    if length == 0:
        return (None, pos + 4)

    end = pos + length
    
    if len(data) < end:
        raise ValueError("Incomplete pkt-line payload")

    payload = data[pos + 4 : end]
    return (payload, end)


def read_pkt_lines(data: bytes) -> list[bytes | None]:
    pkt_lines: list[bytes | None] = []
    pos = 0 
    while pos < len(data):
        payload, next_pos = read_pkt_line(data, pos)
        pos = next_pos
        pkt_lines.append(payload)
    return pkt_lines

def fetch_info_refs(repo_url: str) -> bytes:
    full_url_get = f"{repo_url.rstrip("/")}/info/refs?service=git-upload-pack"
    try:
        req = request.Request(full_url_get, headers={
            "User-Agent": "git/1.0"
            })
        resp = request.urlopen(req)
        data = resp.read()
        return data
    except Exception as e:
        raise ValueError(f"Failed to fetch refs: {e}")

def parse_info_refs(pkt_lines: list[bytes | None]) -> list[bytes]:
    ref_lines = []
    for payload in pkt_lines:
        if payload is None:
            continue
        if payload.startswith(b"# service="):
            continue
        ref_lines.append(payload)
    return ref_lines

def parse_ref_lines(ref_lines: list[bytes]) -> list[Tuple[str, str, list[str] | None]]:
    ref_lines_parsed = []
    for ref_line in ref_lines:
        if b"\x00" in ref_line:
            sha_ref_name, capabilities = ref_line.split(b"\x00", 1)
            sha, ref_name = sha_ref_name.split(b" ", 1)
            capabilities = capabilities.strip().decode().split(" ")
            ref_lines_parsed.append((sha.decode(), ref_name.decode(), capabilities))
        else:
            sha, ref_name = ref_line.split(b" ", 1)
            ref_name = ref_name.strip()
            ref_lines_parsed.append((sha.decode(), ref_name.decode(), None))
    return ref_lines_parsed
        
def discover_refs(repo_url: str) -> list[Tuple[str, str, list[str] | None]]:
    url_data = fetch_info_refs(repo_url)
    pkt_lines = read_pkt_lines(url_data)
    ref_lines = parse_info_refs(pkt_lines)
    refs = parse_ref_lines(ref_lines)
    return refs

def choose_ref(refs: list[Tuple[str, str, list[str] | None]]) -> Tuple[str, str, list[str] | None]:
    chosen_ref = None
    for ref in refs:
        if ref[1] == "refs/heads/main":
            chosen_ref = ref
            return chosen_ref
        elif ref[1] == "refs/heads/master":
            chosen_ref = ref
    if chosen_ref is None:
        raise ValueError("Main ref not found")
    return chosen_ref

def encode_pkt_line(payload: bytes) -> bytes:
    total_len = len(payload) + 4
    prefix = f"{total_len:04x}".encode("utf-8")
    pkt_line = prefix + payload
    return pkt_line

def build_want_request(sha: str) -> bytes:
    payload = f"want {sha}\n".encode("utf-8")
    pkt_line = encode_pkt_line(payload)
    done_line = encode_pkt_line(b"done\n")
    request_body = pkt_line + b"0000" + done_line
    return request_body

def fetch_pack(repo_url: str, body: bytes) -> bytes:
    full_url_post = f"{repo_url.rstrip('/')}/git-upload-pack"
    headers = {    
               "Content-Type": "application/x-git-upload-pack-request",
               "Accept": "application/x-git-upload-pack-result",
               "User-Agent": "git/1.0"
               }
    try:
        req = request.Request(full_url_post, data=body, headers=headers, method="POST")
        resp = request.urlopen(req)
        data = resp.read()
        return data
    except Exception as e:
        raise ValueError(f"Failed to fetch url: {e}")

def request_pack(repo_url: str) -> Tuple[Tuple[str, str, list[str] | None], bytes] :
    refs = discover_refs(repo_url)
    chosen_ref = choose_ref(refs)
    sha = chosen_ref[0]
    body = build_want_request(sha)
    pack_data = fetch_pack(repo_url, body)
    return (chosen_ref, pack_data)

def extract_packfile(data: bytes) -> bytes:
    """Extract raw packfile bytes from a git-upload-pack response.

    Handles three formats:
    - Raw PACK (no framing)
    - NAK pkt-line + raw PACK
    - Sideband-muxed pkt-lines (channel 1 = pack data)
    """
    if data.startswith(b"PACK"):
        return data

    pack_chunks: list[bytes] = []
    pos = 0
    while pos < len(data):
        # Check if the remaining data is raw pack (after NAK or flush)
        if data[pos:pos + 4] == b"PACK":
            pack_chunks.append(data[pos:])
            break

        if len(data) - pos < 4:
            break

        try:
            length = int(data[pos:pos + 4].decode("ascii"), 16)
        except ValueError:
            break

        if length == 0:  # flush packet
            pos += 4
            continue

        payload = data[pos + 4:pos + length]
        pos += length

        if not payload:
            continue

        # Sideband packet: first byte is channel (1=pack, 2=progress, 3=error)
        if payload[0:1] in (b"\x01", b"\x02", b"\x03"):
            if payload[0] == 1:
                pack_chunks.append(payload[1:])
        # Plain pkt-line (e.g. NAK) — skip

    pack_data = b"".join(pack_chunks)
    if not pack_data.startswith(b"PACK"):
        raise ValueError("Could not find PACK in response")
    return pack_data

def parse_pack_header(pack_data: bytes) -> Tuple[int, int]:
    
    if pack_data[:4] != b"PACK":
        raise ValueError("Invalid Packfile header")
    
    if len(pack_data) < 12:
        raise ValueError("Packfile too small")

    version = int.from_bytes(pack_data[4:8], "big")
    num_objects = int.from_bytes(pack_data[8:12], "big")
    return (version, num_objects)


def parse_object_header(data: bytes, pos: int) -> Tuple[int, int, int]:
    if pos >= len(data):
        raise ValueError("Position out of range while parsing object header")

    first_byte = data[pos]

    has_more = (first_byte & 0b10000000) != 0
    obj_type = (first_byte >> 4) & 0b111
    size = first_byte & 0b1111

    current_pos = pos + 1
    shift = 4

    while has_more:
        if current_pos >= len(data):
            raise ValueError("Incomplete object header")

        byte = data[current_pos]
        has_more = (byte & 0b10000000) != 0
        size |= (byte & 0b01111111) << shift

        shift += 7
        current_pos += 1

    return obj_type, size, current_pos

OBJ_COMMIT    = 1
OBJ_TREE      = 2
OBJ_BLOB      = 3
OBJ_TAG       = 4
OBJ_OFS_DELTA = 6
OBJ_REF_DELTA = 7

OBJ_TYPE_NAMES = {1: "commit", 2: "tree", 3: "blob", 4: "tag"}


def _decompress(data: bytes, pos: int) -> Tuple[bytes, int]:
    dec = zlib.decompressobj()
    content = dec.decompress(data[pos:])
    consumed = len(data[pos:]) - len(dec.unused_data)
    return content, pos + consumed


def _read_ofs_offset(data: bytes, pos: int) -> Tuple[int, int]:
    """Read the variable-length negative offset used by OFS_DELTA."""
    byte = data[pos]; pos += 1
    offset = byte & 0x7f
    while byte & 0x80:
        offset += 1
        byte = data[pos]; pos += 1
        offset = (offset << 7) | (byte & 0x7f)
    return offset, pos


def _read_delta_size(data: bytes, pos: int) -> Tuple[int, int]:
    size = shift = 0
    while True:
        byte = data[pos]; pos += 1
        size |= (byte & 0x7f) << shift
        shift += 7
        if not (byte & 0x80):
            break
    return size, pos


def apply_delta(base: bytes, delta: bytes) -> bytes:
    pos = 0
    src_size, pos = _read_delta_size(delta, pos)
    tgt_size, pos = _read_delta_size(delta, pos)
    if src_size != len(base):
        raise ValueError(f"Delta source size mismatch: expected {src_size}, got {len(base)}")
    result = bytearray()
    while pos < len(delta):
        cmd = delta[pos]; pos += 1
        if cmd & 0x80:  # COPY from base
            cp_off = cp_size = 0
            if cmd & 0x01: cp_off  |= delta[pos] << 0;  pos += 1
            if cmd & 0x02: cp_off  |= delta[pos] << 8;  pos += 1
            if cmd & 0x04: cp_off  |= delta[pos] << 16; pos += 1
            if cmd & 0x08: cp_off  |= delta[pos] << 24; pos += 1
            if cmd & 0x10: cp_size |= delta[pos] << 0;  pos += 1
            if cmd & 0x20: cp_size |= delta[pos] << 8;  pos += 1
            if cmd & 0x40: cp_size |= delta[pos] << 16; pos += 1
            if cp_size == 0:
                cp_size = 65536
            result.extend(base[cp_off:cp_off + cp_size])
        elif cmd:  # ADD new literal data
            result.extend(delta[pos:pos + cmd]); pos += cmd
        else:
            raise ValueError("Unexpected zero command in delta")
    if len(result) != tgt_size:
        raise ValueError(f"Delta target size mismatch: expected {tgt_size}, got {len(result)}")
    return bytes(result)


# Raw entry: (pack_start_pos, obj_type, content_or_delta, base_ref)
# base_ref is int (OFS negative offset) | str (REF sha hex) | None
_RawEntry = Tuple[int, int, bytes, "int | str | None"]


def _parse_raw_entries(pack_data: bytes) -> Tuple[list[_RawEntry], int]:
    version, num_objects = parse_pack_header(pack_data)
    if version != 2:
        raise ValueError("Unsupported pack version")
    pos = 12
    entries: list[_RawEntry] = []
    for _ in range(num_objects):
        obj_start = pos
        obj_type, _size, data_pos = parse_object_header(pack_data, pos)
        base_ref: "int | str | None" = None
        if obj_type == OBJ_OFS_DELTA:
            ofs, data_pos = _read_ofs_offset(pack_data, data_pos)
            base_ref = ofs
        elif obj_type == OBJ_REF_DELTA:
            base_ref = pack_data[data_pos:data_pos + 20].hex()
            data_pos += 20
        content, pos = _decompress(pack_data, data_pos)
        entries.append((obj_start, obj_type, content, base_ref))
    return entries, num_objects


def write_object(repo: Repository, obj_type: int, content: bytes) -> str:
    obj_type_str = OBJ_TYPE_NAMES[obj_type]
    return repo.store.write(content, obj_type_str)


def identify_obj_type(obj_type: int) -> str:
    if obj_type in OBJ_TYPE_NAMES:
        return OBJ_TYPE_NAMES[obj_type]
    raise ValueError(f"Unsupported object type: {obj_type}")


def unpack_pack(repo: Repository, pack_data: bytes) -> None:
    entries, _ = _parse_raw_entries(pack_data)

    sha_by_offset: dict[int, str] = {}
    type_by_sha: dict[str, int] = {}

    for obj_start, obj_type, content, base_ref in entries:
        if obj_type in OBJ_TYPE_NAMES:
            sha = write_object(repo, obj_type, content)
            sha_by_offset[obj_start] = sha
            type_by_sha[sha] = obj_type

        elif obj_type == OBJ_OFS_DELTA:
            assert isinstance(base_ref, int)
            base_sha = sha_by_offset[obj_start - base_ref]
            base_type = type_by_sha[base_sha]
            _, base_content = repo.store.read(base_sha)  # type: ignore[misc]
            target = apply_delta(base_content, content)
            sha = write_object(repo, base_type, target)
            sha_by_offset[obj_start] = sha
            type_by_sha[sha] = base_type

        elif obj_type == OBJ_REF_DELTA:
            assert isinstance(base_ref, str)
            result = repo.store.read(base_ref)
            if result is None:
                raise ValueError(f"REF_DELTA base not found: {base_ref}")
            header, base_content = result
            base_type_str = header.split(b" ")[0].decode()
            base_type = {v: k for k, v in OBJ_TYPE_NAMES.items()}[base_type_str]
            target = apply_delta(base_content, content)
            sha = write_object(repo, base_type, target)
            sha_by_offset[obj_start] = sha
            type_by_sha[sha] = base_type

def clone_remote(repo: Repository, repo_url: str):
    repo.init()
    chosen_ref, response_data = request_pack(repo_url)
    pack_data = extract_packfile(response_data)
    unpack_pack(repo, pack_data)

    commit_sha = chosen_ref[0]
    ref_name = chosen_ref[1]

    repo.write_ref(ref_name, commit_sha)
    repo.write_head_ref(ref_name)
    repo.checkout_commit(commit_sha)
