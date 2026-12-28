"""Serve version-matched Cocos manifests and their indexed assets."""

import hashlib
import json
import mimetypes
import re
import threading
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

from art_validation import runtime_animation


# UUID or Cocos packed import ID, followed by optional subassets and the content revision.
ASSET_KEY = re.compile(
    r"(?:remote|assets)/([^/]+)/((?:import|native)/([0-9a-f]{2})/"
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{9})"
    r"(?:@[0-9a-f]{5})*\.([0-9a-f]{5})(?:\.[\w-]+|/[\w.-]+))"
)


def cache_key(source):
    path = urlsplit(source).path
    if not path.startswith("remote/"):
        if "/remote/" not in path:
            return None
        path = "remote/" + path.rsplit("/remote/", 1)[1]
    if path == "remote/bundle.manifest" or any(p in ("", ".", "..") for p in path.split("/")):
        return None
    return path


class CacheSource:
    """An exported Cocos cache directory or its ZIP, indexed on first use."""
    def __init__(self, path):
        self.path = path
        self.zipped = path.is_file()
        self.archive = None
        self.index = None
        self.lock = threading.RLock()

    def entries(self):
        with self.lock:
            if self.index is not None:
                return self.index
            archive = None
            prefix = ""
            try:
                if self.zipped:
                    archive = ZipFile(self.path)
                    indexes = [p for p in ("gamecaches/cacheList.json", "MuMu-209018/gamecaches/cacheList.json",
                                           "cacheList.json") if p in archive.NameToInfo]
                    if len(indexes) != 1:
                        raise ValueError(f"缓存 ZIP 应当有一份已知位置的 cacheList.json: {self.path}")
                    prefix = indexes[0].removesuffix("cacheList.json")
                    files = json.loads(archive.read(indexes[0]))["files"]
                else:
                    files = json.loads((self.path / "cacheList.json").read_bytes())["files"]
                entries = {}
                for source, row in files.items():
                    key, member = cache_key(source), row["url"]
                    if (not key or any(c in member for c in ("\\", ":", "\x00"))
                            or any(p in ("", ".", "..") for p in member.split("/"))):
                        continue
                    name = prefix + member
                    if archive and name not in archive.NameToInfo:
                        continue
                    if key not in entries:
                        entries[key] = name
                    elif name != entries[key]:
                        # A timestamp or CDN prefix can produce another record of the same URI.
                        prev = entries[key]
                        names = (prev,) if isinstance(prev, str) else prev
                        entries[key] = tuple(sorted(set(names) | {name}))
                self.index, self.archive = entries, archive
            except Exception:
                if archive:
                    archive.close()
                raise
            return self.index

    def _file(self, name):
        file = (self.path / name).resolve()
        return file if file.is_relative_to(self.path) else None

    def read(self, key):
        entry = self.entries().get(key)
        if entry is None:
            return None
        variants = []
        for name in (entry,) if isinstance(entry, str) else entry:
            if self.zipped:
                with self.lock:
                    data = self.archive.read(name)
            else:
                file = self._file(name)
                if file is None:
                    continue
                try:
                    data = file.read_bytes()
                except FileNotFoundError:
                    continue
            if isinstance(entry, str):
                return data
            if data not in variants:
                variants.append(data)
        if len(variants) == 1:
            return variants[0]
        # A pair of query variants may normalize to one remote path. Use a
        # unique matching content hash when possible, never insertion order.
        match = ASSET_KEY.fullmatch(key)
        if match:
            eligible = [d for d in variants if hashlib.md5(d, usedforsecurity=False).hexdigest().startswith(match[5])]
            if len(eligible) == 1:
                return eligible[0]
        return None

    def available(self):
        entries = self.entries()
        actual = None if self.zipped else {
            p.relative_to(self.path).as_posix() for p in self.path.rglob("*") if p.is_file()
            and p.resolve().is_relative_to(self.path)
        }
        for key, members in entries.items():
            if isinstance(members, str):
                if actual is None or members in actual:
                    yield key
            elif self.read(key) is not None:
                yield key

    def close(self):
        with self.lock:
            if self.archive:
                self.archive.close()


class Resources:
    def __init__(self, root: Path, *, packaged=False, cache_directory=None, startup_root=None,
                 native_209018=False, builtin_root=None, extra_caches=()):
        self.root = root.resolve()
        self.hot = self.root if packaged else self.root / "hotupdate-asset"
        self.project = json.loads((self.hot / "project.manifest").read_bytes())
        self.cache = {}
        self.archive = None
        self.lock = threading.Lock()
        self.builtin = {}
        self.exported = {}
        self.export_root = None
        self.startup = {}
        self.compat_assets = {}
        self.base_prefix = None
        self.recovered_files = {}
        self.bundle_versions = None
        self.caches = []
        self.asset_files = {}
        if native_209018 and packaged:
            raise ValueError("209018 热更新与基础 APK 资源模式不能同时启用")
        if packaged:
            directory = self.root / "builtin"
            index = json.loads((directory / "builtinlist.json").read_bytes())
            for path, entry in index["files"].items():
                key = path.partition("?")[0]
                file = (directory / entry["url"]).resolve()
                if key.startswith("remote/") and file.is_relative_to(directory):
                    self.builtin[key] = file
            self.bundle = self.builtin["remote/bundle.manifest"].read_bytes()
            if cache_directory is not None:
                source = Path(cache_directory).resolve()
                if source.suffix.lower() == ".zip" and source.is_file():
                    self.caches.append(CacheSource(source))
                else:
                    self._load_exported_cache(source)
                    backup = source.parent / "gamecaches-209018.zip"
                    if backup.is_file():
                        self.caches.append(CacheSource(backup))
            if startup_root is not None:
                self._add_startup_bundles(startup_root)
            self.local_files = set()
            return
        self.bundle = (self.root / "remote/bundle.manifest").read_bytes()
        base = json.loads(self.bundle)["base_bundles"]["dirname"]
        self.base_prefix = f"/{base}/remote/"

        self.local_files = {
            file.relative_to(self.root).as_posix()
            for file in (self.root / "remote").rglob("*") if file.is_file()
        }
        if native_209018:
            self._load_209018(cache_directory, builtin_root, extra_caches)
            return
        archive = self.root / "gamecaches-209018.zip"
        if archive.is_file():
            self.archive = ZipFile(archive)
            index = json.loads(self.archive.read("gamecaches/cacheList.json"))
            self.cache = {
                key: "gamecaches/" + info["url"]
                for key, info in index["files"].items()
                if key.startswith("remote/") and "?" not in key
            }

    def _load_209018(self, cache_directory, builtin_root, extra_caches):
        """Bind the native client to the recovered hot update and exact cache keys."""
        manifest = json.loads(self.bundle)
        if self.project["version"] != "1.0.209018.1022" or manifest["version"] != "209018":
            raise ValueError("请提供版本 1.0.209018.1022 的完整 MuMu 资源目录")
        source = Path(builtin_root).resolve() if builtin_root is not None else None
        for key, spec in self.project["assets"].items():
            if not key or any(p in ("", ".", "..") for p in key.split("/")) or any(c in key for c in "\\:\x00"):
                raise ValueError(f"热更新清单路径无效: {key}")
            for directory in (self.hot, source):
                if directory is None:
                    continue
                file = (directory / key).resolve()
                if (file.is_relative_to(directory) and file.is_file() and file.stat().st_size == spec["size"]
                        and hashlib.md5(file.read_bytes(), usedforsecurity=False).hexdigest() == spec["md5"]):
                    self.recovered_files[key] = file
                    break
            else:
                raise ValueError(f"缺少与 209018 清单相符的文件: {key}")
        settings, = (f for k, f in self.recovered_files.items() if re.fullmatch(r"src/settings\.[^/]+\.json", k))
        asset_settings = json.loads(settings.read_bytes())["assets"]
        current = {entry["bundle"]: entry["ver"] for entry in manifest["bundles"]}
        if current != {name: asset_settings["bundleVers"][name] for name in asset_settings["remoteBundles"]}:
            raise ValueError("热更新 settings 的远程包版本与 bundle.manifest 不匹配")
        self.bundle_versions = {name: {version} for name, version in current.items()}
        for entry in manifest["base_bundles"]["bundles"]:
            self.bundle_versions.setdefault(entry["bundle"], set()).add(entry["ver"])

        # The old APK can supply unchanged native files, never its startup manifest.
        if source is not None:
            directory = source / "builtin"
            index = directory / "builtinlist.json"
            if index.is_file():
                for remote, entry in json.loads(index.read_bytes())["files"].items():
                    key = cache_key(remote)
                    file = (directory / entry["url"]).resolve()
                    if key and file.is_relative_to(directory):
                        self.builtin[key] = file
            for file in sorted((source / "assets").rglob("*")):
                if file.is_file():
                    key = file.relative_to(source).as_posix()
                    if ASSET_KEY.fullmatch(key):
                        self.asset_files[key] = file
        self.asset_files.update((k, f) for k, f in self.recovered_files.items() if ASSET_KEY.fullmatch(k))

        primary = Path(cache_directory).resolve() if cache_directory else self.root / "gamecaches"
        paths = dict.fromkeys([primary, self.root / "gamecaches-209018.zip",
                               *(Path(p).resolve() for p in extra_caches)])
        self.caches = [CacheSource(path) for path in paths if path.is_file() or (path / "cacheList.json").is_file()]

    def _add_startup_bundles(self, remote: Path):
        """Use captured data for bootstrap bundles missing from the packaged client."""
        source = json.loads((remote / "bundle.manifest").read_bytes())
        versions = {entry["bundle"]: entry["ver"] for entry in source["bundles"]}
        manifest = json.loads(self.bundle)
        for entry in manifest["bundles"]:
            name = entry["bundle"]
            if name not in ("cfg", "effects", "login"):
                continue
            version = versions[name]
            directory = remote / name
            # The native engine gets entry filenames from its built-in settings.
            # Prefer the exact supplied entry, including from an exported cache.
            for pattern in ("cc.config.{}.json", "index.{}.js"):
                key = f"remote/{name}/" + pattern.format(entry["ver"])
                self.startup.setdefault(key, directory / pattern.format(version))
            for file in directory.rglob("*"):
                if file.is_file():
                    key = "remote/" + file.relative_to(remote).as_posix()
                    self.startup.setdefault(key, file)
        font = "native/cc/cc29d169-77bd-4937-b616-0bcd18ddafa4.92939/FZLTH_YS_GB18030.ttf"
        font_key = "remote/guiimages/" + font
        packaged_font = self.builtin.get(font_key) or self._exported_file(font_key)
        if packaged_font:
            self.startup.setdefault("remote/login/" + font, packaged_font)
        self._add_chat_rich_text(remote / "login")

    def _add_chat_rich_text(self, login):
        # ChatNewContentItem in the base client mounts overrides on these three
        # prefab-local IDs. Restore that contract using the recovered RichText.
        key = "remote/login/import/3e/3ec1376a-e658-4d17-8694-3edae5eeb010.json"
        if key in self.builtin or self._exported_file(key) is not None:
            return
        pack = json.loads((login / "import/08/084ddb05b.7c4d7.json").read_bytes())
        rich = pack[5][223]
        if rich[0][0] != [23, "RichText"]:
            raise ValueError("Unexpected login prefab")
        node = rich[0][1]
        transform, label = node[3]
        label_class = pack[3][pack[4][label[0]][0]]
        if label_class[0] != "cc.RichText":
            raise ValueError("Unexpected login RichText component")
        label_class[0] = "cd86fAKzdxFtaBzhxGnBxRf"
        transform[2][1] = "f1L84TaAhOoKG92P3covON"
        label[3][1] = "4ezS4GSvtLHJ4D3lOUgY5y"
        node[4][1] = "1fuHHcYb1BxpSyQGPQYE0C"
        self.compat_assets[key] = json.dumps(pack[:5] + rich, separators=(",", ":")).encode()

    def _load_exported_cache(self, directory: Path):
        self.export_root = directory.resolve()
        index = json.loads((self.export_root / "cacheList.json").read_bytes())
        for source, entry in index["files"].items():
            key = cache_key(source)
            if key:
                self.exported[key] = entry["url"]

    def _exported_file(self, key):
        if key in self.exported:
            path = (self.export_root / self.exported[key]).resolve()
            if path.is_relative_to(self.export_root) and path.is_file():
                return path
        return None

    def close(self):
        for cache in self.caches:
            cache.close()
        with self.lock:
            if self.archive is not None:
                self.archive.close()

    def _native_files(self, key, *, check_new=False):
        if key in self.recovered_files:
            yield "热更新", self.recovered_files[key]
        if key in self.asset_files and key not in self.recovered_files:
            yield "APK 内置包", self.asset_files[key]
        parts = key.split("/", 2)
        if key in self.local_files or (check_new and len(parts) == 3
                                      and parts[0] == "remote" and parts[1] in self.bundle_versions):
            file = (self.root / key).resolve()
            if file.is_relative_to(self.root / "remote"):
                yield "远程包目录", file
        if key in self.builtin:
            yield "APK 内置缓存", self.builtin[key]

    def _native_sources(self, key, *, check_new=False):
        for label, file in self._native_files(key, check_new=check_new):
            try:
                yield label, file.read_bytes()
            except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
                continue
        if key.startswith("remote/"):
            for cache in self.caches:
                data = cache.read(key)
                if data is not None:
                    yield str(cache.path), data

    def _shared_keys(self, key):
        match = ASSET_KEY.fullmatch(key)
        if not match or match[1] not in self.bundle_versions or match[3] != match[4][:2]:
            return
        for bundle in self.bundle_versions:
            other = f"remote/{bundle}/{match[2]}"
            if other != key:
                yield other, match[5]
        for bundle in ("main", "resources", "minigame", "internal"):
            other = f"assets/{bundle}/{match[2]}"
            if other in self.asset_files:
                yield other, match[5]

    def _shared_asset(self, key, sources=None):
        found = None
        for candidate, revision in self._shared_keys(key):
            if sources is not None and candidate not in sources:
                continue
            for label, data in self._native_sources(candidate):
                if not hashlib.md5(data, usedforsecurity=False).hexdigest().startswith(revision):
                    continue
                # The Cocos revision is truncated. Two different eligible payloads
                # with the same short revision cannot identify the missing original.
                if found is not None and found[1] != data:
                    return None
                if found is None:
                    found = f"跨包:{label}:{candidate.split('/')[1]}", data
        return found

    def available_sources(self):
        """Snapshot of exact logical keys and existing local sources for a 209018 audit."""
        if self.bundle_versions is None:
            raise ValueError("资源盘点需要 209018 原生模式")
        result = {}
        for cache in reversed(self.caches):
            result.update(dict.fromkeys(cache.available(), str(cache.path)))
        result.update((k, "APK 内置缓存") for k, f in self.builtin.items() if f.is_file())
        result.update((file.relative_to(self.root).as_posix(), "远程包目录")
                      for file in (self.root / "remote").rglob("*")
                      if file.is_file() and file.resolve().is_relative_to(self.root / "remote"))
        result.update(dict.fromkeys(self.asset_files, "APK 内置包"))
        result.update(dict.fromkeys(self.recovered_files, "热更新"))
        return result

    def locate(self, path, sources):
        """Use the same paths and cross-bundle byte checks as get(), given a snapshot."""
        key = self._logical_key(path)
        if key in ("project.manifest", "version.manifest", "remote/bundle.manifest"):
            return "209018 清单"
        if key in sources:
            return sources[key]
        match = self._shared_asset(key, sources)
        return match[0] if match else None

    def _manifest(self, version_only: bool, base: str) -> bytes:
        data = {"version": self.project["version"]} if version_only else self.project.copy()
        data.update(
            packageUrl=base,
            remoteManifestUrl=base + "project.manifest",
            remoteVersionUrl=base + "version.manifest",
        )
        return json.dumps(data, separators=(",", ":")).encode()

    def _logical_key(self, path):
        if not path.startswith("/") or any(part in ("", ".", "..") for part in path[1:].split("/")):
            raise FileNotFoundError(path)
        if any(char in path for char in ("\\", ":", "\x00")):
            raise FileNotFoundError(path)

        # NativeHotUpdate uses data/ under res_url. ResUtil addresses base
        # bundles two levels above res_url, using the manifest's dirname.
        if self.base_prefix and path.startswith(self.base_prefix):
            key = "remote/" + path.removeprefix(self.base_prefix)
        else:
            key = path[1:].removeprefix("2006/android/").removeprefix("data/")
        if self.bundle_versions is not None:
            if (key.startswith("remote/") and key != "remote/bundle.manifest"
                    and key.split("/", 2)[1] not in self.bundle_versions):
                raise FileNotFoundError(path)
            entry = re.fullmatch(r"remote/([^/]+)/(?:cc\.config|index|bundle)\.([^.]+)\.(?:json|js)", key)
            if entry and entry[2] not in self.bundle_versions.get(entry[1], ()):
                raise FileNotFoundError(path)
        return key

    def get(self, path: str, base_url: str) -> tuple[bytes, str]:
        key = self._logical_key(path)
        if key in ("project.manifest", "version.manifest"):
            base = base_url.rstrip("/") + path.removesuffix(key)
            return self._manifest(key == "version.manifest", base), "application/json"
        if key == "remote/bundle.manifest":
            return self.bundle, "application/json"
        mime = mimetypes.guess_type(key)[0] or "application/octet-stream"
        if self.bundle_versions is not None:
            for _, data in self._native_sources(key, check_new=True):
                return runtime_animation(key, data), mime
            match = self._shared_asset(key)
            if match is not None:
                return runtime_animation(key, match[1]), mime
            raise FileNotFoundError(path)
        for file in (self.builtin.get(key), self._exported_file(key)):
            if file is None:
                continue
            try:
                return file.read_bytes(), mime
            except FileNotFoundError:
                pass
        if key in self.project["assets"] or key in self.local_files:
            directory = self.hot if key in self.project["assets"] else self.root
            file = (directory / key).resolve()
            if not file.is_relative_to(directory):
                raise FileNotFoundError(path)
            if file.is_file():
                return file.read_bytes(), mime
        if key in self.cache:
            with self.lock:
                try:
                    return self.archive.read(self.cache[key]), mime
                except KeyError:
                    pass
        if key.startswith("remote/"):
            for cache in self.caches:
                data = cache.read(key)
                if data is not None:
                    return data, mime
        if key in self.startup and self.startup[key].is_file():
            return self.startup[key].read_bytes(), mime
        if key in self.compat_assets:
            return self.compat_assets[key], "application/json"
        raise FileNotFoundError(path)
