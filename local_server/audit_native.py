"""Audit physical assets referenced by the original Android 209018 manifests.

Run against the same native assets root used by server.py --native-assets.
Coverage concerns local resource availability, not implemented game systems.
"""
import argparse
import base64
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from uuid import UUID
from zipfile import BadZipFile

from native_sources import extra_cache_sources
from resources import Resources


PROJECT = Path(__file__).resolve().parents[1]
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".pvr", ".pkm", ".astc")
REMOTE = "/2006/android/remote/"
CUSTOM = {"anims", "map", "map2"}


def full_id(raw):
    compact, sep, suffix = raw.partition("@")
    if len(compact) == 22:
        compact = str(UUID(hex=compact[:2] + base64.b64decode(compact[2:], validate=True).hex()))
    return compact + sep + suffix


def versioned_path(prefix, section, raw, version):
    uid = full_id(raw)
    return f"{prefix}/{section}/{uid[:2]}/{uid}.{version}"


def image_exts(fmt):
    # jsb.ImageAsset._deserialize in the APK decodes fmt as index@format.
    extensions = []
    for entry in fmt.split("_"):
        code = entry.partition("@")[0]
        ext = IMAGE_EXTS[int(code)] if code.isdigit() and int(code) < len(IMAGE_EXTS) else code
        if not ext.startswith(".") or "/" in ext:
            raise ValueError(f"Unsupported Cocos image format {entry}")
        extensions.append(ext)
    return extensions


def native_suffix(header, body):
    obj = body[0][0]
    if isinstance(obj, dict) and "fmt" in obj:
        return image_exts(obj["fmt"])
    if isinstance(obj, list):
        mask = header[4][obj[0]]
        fields = header[3][mask[0]][1]
        for offset, value in zip(mask[1:-1], obj[1:]):
            if fields[offset] == "_native" and isinstance(value, str) and value:
                return [value if value.startswith(".") else "/" + value]
    return []


def custom_suffixes(flags):
    # AssetsOverride in index.f2812.js selects one URL from this bitmask at runtime.
    if flags & 8:
        return "native", [".mjson"]
    if flags & 16:
        return "import", [".json"]
    choices = []
    if flags & (1 | 64 | 128 | 256):
        choices.append(".astc")
    if flags & 1024:
        choices.append(".dds")
    for bit, ext in ((2, ".png"), (4, ".jpg"), (32, ".webp")):
        if flags & bit:
            choices.append(ext)
            break
    return "native", choices


class Audit:
    def __init__(self, service, verify_bytes=False):
        self.service = service
        self.sources = service.available_sources()
        self.rows = {}
        self.counts = Counter()
        self.redirects = []
        self.configs = {}
        self.issues = []
        self.lookup = {}
        self.digests = {}
        self.verify_bytes = verify_bytes

    def physical_key(self, path):
        # A base URL and a hot URL can select an identical physical remote key.
        if path.startswith(REMOTE):
            return "/remote/" + path[len(REMOTE):]
        if self.service.base_prefix and path.startswith(self.service.base_prefix):
            return "/remote/" + path[len(self.service.base_prefix):]
        return path

    def record(self, group, bundle, kind, path, logical=""):
        key = self.physical_key(path)
        if key not in self.lookup:
            source = self.service.locate(path, self.sources)
            if source and self.verify_bytes:
                try:
                    data = self.service.get(path, "http://127.0.0.1:18401")[0]
                except (OSError, BadZipFile) as exc:
                    self.issues.append((group, bundle, logical, path, str(exc)))
                    source = None
                else:
                    self.digests[key] = hashlib.sha256(data).hexdigest()
            self.lookup[key] = source
        source = self.lookup[key]
        row_key = (group, bundle, kind, key)
        if row_key in self.rows:
            self.rows[row_key][2] += 1
        else:
            self.rows[row_key] = [path, logical, 1]
        return source

    def read(self, group, bundle, kind, path, logical=""):
        if self.record(group, bundle, kind, path, logical):
            return json.loads(self.service.get(path, "")[0])
        return None

    def record_ccon(self, group, bundle, path, uid, revision):
        if not self.record(group, bundle, "ccon-json", path, uid):
            self.counts["missing_ccon_headers_chunk_list_unknown"] += 1
            return
        header = self.service.get(path, "")[0]
        paths = [path]
        try:
            doc = json.loads(header)
            if (not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1
                    or not isinstance(doc.get("document"), list) or not doc["document"]):
                raise ValueError("invalid CCON v1 document")
            if bundle == "prefabs" and not (isinstance(doc["document"][0], dict)
                                            and doc["document"][0].get("__type__") == "cc.AnimationClip"):
                raise ValueError("unexpected 209018 prefabs CCON type")
            chunks = doc["chunks"]
            if not isinstance(chunks, list) or any(
                    not isinstance(ext, str) or not re.fullmatch(r"(?:\.\d+)?\.bin", ext) for ext in chunks
            ) or len(set(chunks)) != len(chunks):
                raise ValueError("invalid chunk list")
        except (KeyError, TypeError, ValueError):
            self.counts["missing_ccon_headers_chunk_list_unknown"] += 1
            failure = "invalid-ccon-header"
        else:
            failure = None
            for ext in chunks:
                chunk = path.removesuffix(".json") + ext
                paths.append(chunk)
                if not self.record(group, bundle, "ccon-chunk", chunk, uid):
                    failure = "ccon-required-chunk-missing"
            if not failure and self.verify_bytes:
                digest = hashlib.md5()
                for chunk in paths[1:]:
                    digest.update(self.service.get(chunk, "")[0])
                digest.update(header)
                if digest.hexdigest().startswith(revision):
                    self.counts["ccon_groups_version_verified"] += 1
                else:
                    failure = "ccon-group-version-mismatch"
        if failure:
            self.issues.append((group, bundle, uid, path, failure))
            # publish/recover a CCON as a group. A readable file can be unusable.
            for member in paths:
                self.lookup[self.physical_key(member)] = None

    def cocos(self, bundle, version):
        prefix = REMOTE + bundle
        group = "iOS" if bundle == "iosmj" else "Android"
        c = self.read(group, bundle, "cc.config", f"{prefix}/cc.config.{version}.json")
        self.record(group, bundle, "script", f"{prefix}/index.{version}.js")
        if not c:
            return
        self.configs[bundle] = set(c["uuids"])
        remap = dict(zip(c["redirect"][::2], c["redirect"][1::2], strict=True))
        for slot, dep in remap.items():
            self.redirects.append((bundle, c["uuids"][slot], c["deps"][int(dep)]))
        self.counts["redirect_refs"] += len(remap)
        imports = dict(zip(*[iter(c["versions"]["import"])] * 2, strict=True))
        natives = dict(zip(*[iter(c["versions"]["native"])] * 2, strict=True))
        ccons = set(c["extensionMap"].get(".ccon", []))
        native_metadata = {}
        for slot, revision in imports.items():
            uid = c["uuids"][slot]
            stem = versioned_path(prefix, c["importBase"], uid, revision)
            kind = "import-pack" if uid in c["packs"] else "import"
            path = stem + ".json"
            if slot in remap:
                continue
            if slot in ccons:
                self.record_ccon(group, bundle, path, uid, revision)
                continue
            if uid in c["packs"]:
                doc = self.read(group, bundle, kind, path, uid)
                ids = c["packs"][uid]
                self.counts["pack_members"] += len(ids)
                if doc and isinstance(doc, list):
                    for member, entry in zip(ids, doc[5], strict=True):
                        if member in natives:
                            native_metadata[member] = native_suffix(doc, entry)
            elif slot in natives:
                doc = self.read(group, bundle, kind, path, uid)
                if doc:
                    native_metadata[slot] = native_suffix(doc, doc[5:])
            else:
                self.record(group, bundle, kind, path, uid)
        for slot, revision in natives.items():
            if slot in remap:
                continue
            uid = c["uuids"][slot]
            stem = versioned_path(prefix, c["nativeBase"], uid, revision)
            logical = c["paths"].get(str(slot), [uid])[0]
            exts = native_metadata.get(slot, [])
            if not exts:
                self.issues.append((group, bundle, logical, stem, "native-metadata-unavailable"))
            for ext in exts:
                self.record(group, bundle, "native", stem + ext, logical)

    def run(self):
        for name in self.service.recovered_files:
            self.record("Android", "hotupdate", "manifest-entry", "/2006/android/data/" + name)
        self.record("Android", "hotupdate", "version-manifest", "/2006/android/data/version.manifest")
        self.record("Android", "hotupdate", "project-manifest", "/2006/android/data/project.manifest")
        manifest = self.read("Android", "remote", "bundle-manifest", REMOTE + "bundle.manifest")
        for path in self.service.recovered_files:
            if path.startswith("assets/") and Path(path).name.startswith("cc.config."):
                config = json.loads(self.service.recovered_files[path].read_bytes())
                self.configs[config["name"]] = set(config["uuids"])
        hot_custom = {}
        for entry in manifest["bundles"]:
            name, version = entry["bundle"], entry["ver"]
            if name in CUSTOM:
                hot_custom[name] = self.read("Android", name, "custom-manifest", f"{REMOTE}{name}/bundle.{version}.json") or {}
            else:
                self.cocos(name, version)
        for bundle, uid, dep in self.redirects:
            if uid not in self.configs.get(dep, set()):
                self.issues.append(("Android", bundle, uid, dep, "redirect-target-not-indexed"))
        for entry in manifest["base_bundles"]["bundles"]:
            name, version = entry["bundle"], entry["ver"]
            prefix = self.service.base_prefix + name
            base = self.read("Android-base", name, "custom-manifest", f"{prefix}/bundle.{version}.json") or {}
            current = hot_custom.get(name, {})
            for logical, spec in base.items():
                if logical in current:
                    self.counts["overridden_base_records"] += 1
                    continue
                self.custom("Android-base", name, prefix, logical, spec)
        for name, items in hot_custom.items():
            for logical, spec in items.items():
                self.custom("Android", name, REMOTE + name, logical, spec)

    def custom(self, group, bundle, prefix, logical, spec):
        uid, revision, flags = spec
        kind, exts = custom_suffixes(flags)
        if not exts:
            self.counts["custom_records_without_runtime_format"] += 1
            self.issues.append((group, bundle, logical, uid, "custom-no-runtime-format"))
            return
        for i, ext in enumerate(exts):
            category = "custom-" + kind if i == 0 else "custom-device-fallback"
            self.record(group, bundle, category, versioned_path(prefix, kind, uid, revision) + ext, logical)

    def write(self, output):
        output.mkdir(parents=True, exist_ok=True)
        groups = defaultdict(Counter)
        with (output / "assets.csv").open("w", newline="", encoding="utf-8-sig") as full, (output / "missing.csv").open("w", newline="", encoding="utf-8-sig") as missing:
            all_writer, miss_writer = csv.writer(full), csv.writer(missing)
            header = ["platform_layer", "bundle", "kind", "request_path", "logical_name", "references", "source", "local_sha256"]
            all_writer.writerow(header)
            miss_writer.writerow(header)
            for (group, bundle, kind, key), (path, name, refs) in sorted(self.rows.items()):
                source = self.lookup[key] or ""
                row = [group, bundle, kind, path, name, refs, source, self.digests.get(key, "")]
                all_writer.writerow(row)
                if not source:
                    miss_writer.writerow(row)
                groups[(group, bundle, kind)]["available" if source else "missing"] += 1
        with (output / "unresolved.csv").open("w", newline="", encoding="utf-8-sig") as unresolved:
            writer = csv.writer(unresolved)
            writer.writerow(["platform_layer", "bundle", "logical_name", "identity", "reason"])
            writer.writerows(self.issues)
        android = {key for layer, _, kind, key in self.rows
                   if layer != "iOS" and kind != "custom-device-fallback"}
        android_hits = sum(bool(self.lookup[key]) for key in android)
        summary = {"version": self.service.project["version"], "local_source_keys": len(self.sources),
                   "sha256_read": len(self.digests),
                   "android_astc_keys": len(android), "android_astc_available": android_hits,
                   "android_astc_missing": len(android) - android_hits,
                   "unique_physical_keys": len(self.lookup), "available": sum(bool(v) for v in self.lookup.values()),
                   "missing": sum(not v for v in self.lookup.values()), "notes": self.counts,
                   "unresolved": dict(Counter(row[-1] for row in self.issues)),
                   "groups": [dict(layer=g, bundle=b, kind=k, **counts) for (g, b, k), counts in sorted(groups.items())]}
        (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        android_bundles = defaultdict(Counter)
        for (layer, bundle, kind), counts in groups.items():
            if layer != "iOS" and kind != "custom-device-fallback":
                android_bundles[(layer, bundle)].update(counts)
        lines = ["# 209018 客户端资源复用核对", "",
                 f"按 MuMu 的 ASTC 渲染路径，清单中可确定的请求键去重后有 {len(android):,} 个，"
                 f"本地命中 {android_hits:,} 个，缺 {len(android) - android_hits:,} 个。"
                 f"本轮实际读取并记录 SHA-256 的文件或响应有 {len(self.digests):,} 个。", "",
                 "| 清单层 | 资源包 | 命中 | 缺件 |", "| --- | --- | ---: | ---: |"]
        for (layer, bundle), counts in sorted(android_bundles.items()):
            lines.append(f"| {layer} | {bundle} | {counts['available']:,} | {counts['missing']:,} |")
        lines.extend(["", "[全部请求](assets.csv) · [逐条缺件](missing.csv) · "
                      "[未能形成请求的声明](unresolved.csv) · [分类计数](summary.json)", "",
                      "## 核对口径", "",
                      "- 源文件来自 REA 已识别的 MuMu 客户端和 APK 提取物。"
                      "清单内 84 项热更新由资源服务逐一按大小及 MD5 检查。"
                      "用本地 Python 补充解析 Cocos 的压缩 UUID、资源包、重定向和设备纹理格式。",
                      "- 每条记录对应版本化文件请求；同一物理请求可由多个预制体、图标或代码模块共用。"
                      "资源包成员按对应的导入包统计。重定向按目标包 UUID 核对。"
                      "仅在 CCON 头声明了数据块时，按声明生成字节块请求；缺头时无法穷举其后续请求。"
                      "启用 --verify-bytes 会按声明顺序将块内容和原始 JSON 依次输入 MD5，核对文件名中的组版本号。"
                      "缺块或组版本错误时，将索引与已知分块全部列入缺件，保留本地读出字节的 SHA-256 用于复查。",
                      "- 地图和动画使用原客户端 AssetBundleDownload 的热更新覆盖基础清单规则。"
                      "仅其他设备格式时才会选用的请求单列为 custom-device-fallback。iOS 专用入口单列为 iOS。",
                      "- source 表示普通盘点时找到的索引和实物来源。使用 --verify-bytes 后，local_sha256 "
                      "记录经过本地资源服务实际读出的字节摘要，便于比较两次采集。短版本号与内容摘要的关系按原格式处理。",
                      "- 本次覆盖已取得的清单和能解码的资源头。动态生成且未列入清单的 URL、"
                      "未取得的配置和未知数据块仍需运行时核对。此表计量文件可用性，业务开关及账号进度另由服务端决定。"])
        (output / "复用核对.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--extra-cache", type=Path, action="append", default=[])
    parser.add_argument("--verify-bytes", action="store_true",
                        help="通过本地服务读取全部命中项，逐项记录本次返回内容的 SHA-256")
    args = parser.parse_args()
    extra = extra_cache_sources(args.native_assets, PROJECT, args.extra_cache)
    with closing(Resources(args.native_assets, native_209018=True, builtin_root=PROJECT / "原烈焰觉醒/assets",
                           extra_caches=extra)) as service:
        audit = Audit(service, args.verify_bytes)
        audit.run()
        summary = audit.write(args.output)
        print({key: val for key, val in summary.items() if key != "groups"})
