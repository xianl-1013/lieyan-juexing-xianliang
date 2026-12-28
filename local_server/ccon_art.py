"""Read and verify an original 209018 CCON animation and its binary siblings."""

import hashlib
import json
import re


_HEADER_PATH = re.compile(
    r"/?(?:2006/android/)?remote/prefabs/import/([0-9a-f]{2})/"
    r"(\1[0-9a-f]{6}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.([0-9a-f]{5})\.json"
)
_CHUNK_SUFFIX = re.compile(r"(?:\.[0-9]+)?\.bin")


def fetch_ccon(path, header_bytes, fetch_func):
    """Return verified (path, bytes) pairs in publish order, with the header last."""
    match = _HEADER_PATH.fullmatch(path)
    if not match:
        raise ValueError(f"无效的 209018 动画索引路径: {path}")
    header = json.loads(header_bytes)
    if not isinstance(header, dict) or type(header.get("version")) is not int or header["version"] != 1:
        raise ValueError(f"无法识别 CCON 索引版本: {path}")
    document = header.get("document")
    if not (isinstance(document, list) and document and isinstance(document[0], dict)
            and document[0].get("__type__") == "cc.AnimationClip"):
        raise ValueError(f"CCON 根对象不是 cc.AnimationClip: {path}")
    chunks = header.get("chunks")
    if (not isinstance(chunks, list)
            or any(not isinstance(ext, str) or not _CHUNK_SUFFIX.fullmatch(ext) for ext in chunks)
            or len(set(chunks)) != len(chunks)):
        raise ValueError(f"无效的 CCON 二进制块后缀列表: {path}")

    digest = hashlib.md5()
    files = []
    for ext in chunks:
        sibling = path.removesuffix(".json") + ext
        contents = fetch_func(sibling)
        digest.update(contents)
        files.append((sibling, contents))
    digest.update(header_bytes)
    if digest.hexdigest()[:5] != match[3]:
        raise ValueError(f"CCON 整组内容与索引版本不匹配: {path}")
    files.append((path, header_bytes))
    return files
