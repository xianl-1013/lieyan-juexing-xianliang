"""Serve version-matched Cocos manifests and their indexed assets."""

import json
import mimetypes
import threading
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile


class Resources:
    def __init__(self, root: Path, *, packaged=False, cache_directory=None, startup_root=None):
        self.root = root.resolve()
        self.hot = self.root if packaged else self.root / "hotupdate-asset"
        self.project = json.loads((self.hot / "project.manifest").read_bytes())
        self.cache = {}
        self.archive = None
        self.lock = threading.Lock()
        self.builtin = {}
        self.compat_assets = {}
        self.base_prefix = None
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
                self._load_exported_cache(cache_directory)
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
        archive = self.root / "gamecaches-209018.zip"
        if archive.is_file():
            self.archive = ZipFile(archive)
            index = json.loads(self.archive.read("gamecaches/cacheList.json"))
            self.cache = {
                key: "gamecaches/" + info["url"]
                for key, info in index["files"].items()
                if key.startswith("remote/") and "?" not in key
            }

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
                self.builtin.setdefault(key, directory / pattern.format(version))
            for file in directory.rglob("*"):
                if file.is_file():
                    key = "remote/" + file.relative_to(remote).as_posix()
                    self.builtin.setdefault(key, file)
        font = "native/cc/cc29d169-77bd-4937-b616-0bcd18ddafa4.92939/FZLTH_YS_GB18030.ttf"
        packaged_font = self.builtin.get("remote/guiimages/" + font)
        if packaged_font:
            self.builtin.setdefault("remote/login/" + font, packaged_font)
        self._add_chat_rich_text(remote / "login")

    def _add_chat_rich_text(self, login):
        # ChatNewContentItem in the base client mounts overrides on these three
        # prefab-local IDs. Restore that contract using the recovered RichText.
        key = "remote/login/import/3e/3ec1376a-e658-4d17-8694-3edae5eeb010.json"
        if key in self.builtin:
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
        directory = directory.resolve()
        index = json.loads((directory / "cacheList.json").read_bytes())
        for source, entry in index["files"].items():
            path = urlsplit(source).path
            if path.startswith("remote/"):
                key = path
            elif "/remote/" in path:
                key = "remote/" + path.rsplit("/remote/", 1)[1]
            else:
                continue
            if key == "remote/bundle.manifest" or key in self.builtin:
                continue
            file = (directory / entry["url"]).resolve()
            if file.is_relative_to(directory) and file.is_file():
                self.builtin[key] = file

    def close(self):
        with self.lock:
            if self.archive is not None:
                self.archive.close()

    def _manifest(self, version_only: bool, base: str) -> bytes:
        data = {"version": self.project["version"]} if version_only else self.project.copy()
        data.update(
            packageUrl=base,
            remoteManifestUrl=base + "project.manifest",
            remoteVersionUrl=base + "version.manifest",
        )
        return json.dumps(data, separators=(",", ":")).encode()

    def get(self, path: str, base_url: str) -> tuple[bytes, str]:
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
        if key in ("project.manifest", "version.manifest"):
            base = base_url.rstrip("/") + path.removesuffix(key)
            return self._manifest(key == "version.manifest", base), "application/json"
        if key == "remote/bundle.manifest":
            return self.bundle, "application/json"
        if key in self.compat_assets:
            return self.compat_assets[key], "application/json"
        if key in self.builtin:
            return self.builtin[key].read_bytes(), mimetypes.guess_type(key)[0] or "application/octet-stream"

        if key in self.project["assets"]:
            directory = self.hot
        elif key in self.local_files or key in self.cache:
            directory = self.root
        else:
            raise FileNotFoundError(path)

        file = (directory / key).resolve()
        if not file.is_relative_to(directory):
            raise FileNotFoundError(path)
        if file.is_file():
            body = file.read_bytes()
        elif key in self.cache:
            with self.lock:
                try:
                    body = self.archive.read(self.cache[key])
                except KeyError:
                    raise FileNotFoundError(path) from None
        else:
            raise FileNotFoundError(path)
        mime = mimetypes.guess_type(key)[0] or "application/octet-stream"
        return body, mime
