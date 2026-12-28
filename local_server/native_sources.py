"""Local sources for the original 209018 client, shared by the service and the audit."""

from pathlib import Path


def extra_cache_sources(native_root, project_root, extra_caches=()):
    """Find supplemental exports without mounting the primary cache twice."""
    root = Path(native_root).resolve()
    project = Path(project_root).resolve()
    candidates = [Path(path).resolve() for path in extra_caches]
    for path in candidates:
        if not (path.is_file() or (path / "cacheList.json").is_file()):
            raise FileNotFoundError(f"补充缓存缺少 ZIP 或 cacheList.json: {path}")

    candidates.extend([root / "supplemental-cache", project / "MuMu-209018" / "gamecaches"])
    for parent in dict.fromkeys((root.parent, project)):
        candidates.append(parent / "GitHub-Release" / "209018-20261228-151344" / "cocos-local-cache.zip")

    primary = {(root / "gamecaches").resolve(), (root / "gamecaches-209018.zip").resolve()}
    return tuple(path for path in dict.fromkeys(path.resolve() for path in candidates)
                 if path not in primary and (path.is_file() or (path / "cacheList.json").is_file()))
