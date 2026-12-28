"""Build and sign the local Android client with JDK 17+ and Android SDK 35."""
from pathlib import Path
import os
import json
import shutil
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile


def package_visuals(apk, root):
    client = root / "local_server"
    for name in ("index.html", "client.js", "modules.js", "scene.js"):
        apk.write(client / name, "assets/web/" + name)
    for file in sorted((client / "art").rglob("*")):
        if file.is_file():
            apk.write(file, "assets/web/" + file.relative_to(client).as_posix())
    login = root / "MuMu-209018/remote/login"
    for file in sorted(login.rglob("*")):
        if file.is_file() and file.suffix in (".jpg", ".png", ".astc", ".json"):
            apk.write(file, "assets/web/remote/login/" + file.relative_to(login).as_posix())

    original = root / "原烈焰觉醒/assets"
    if not original.is_dir():
        raise FileNotFoundError("完整构建需要原烈焰觉醒/assets 下的原版美术和布局")
    builtin = original / "builtin"
    files = json.loads((builtin / "builtinlist.json").read_bytes())["files"]
    for path, entry in sorted(files.items()):
        if path.startswith(("remote/guiimages/", "remote/prefabs/", "remote/map/", "remote/anims/")) and not path.endswith(".js"):
            apk.write(builtin / entry["url"], "assets/cocos/base/" + path)
    for directory, prefix in ((original / "assets", "base/assets"), (original / "splash", "base/splash"),
                              (root / "MuMu-209018/hotupdate-asset/assets", "209018/assets")):
        for file in sorted(directory.rglob("*")):
            if file.is_file() and file.suffix.lower() in (".json", ".png", ".jpg", ".astc"):
                apk.write(file, "assets/cocos/" + prefix + "/" + file.relative_to(directory).as_posix())


def build():
    project = Path(__file__).resolve().parent
    sdk = Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
               or Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk")
    jdk = os.environ.get("JAVA_HOME")
    javac = shutil.which("javac")
    java_bin = (Path(jdk) / "bin" if jdk else Path(javac).parent if javac
                else Path("D:/DevEcoStudio/DevEco Studio/jbr/bin"))
    tools = sdk / "build-tools" / "35.0.0"
    platform = sdk / "platforms" / "android-35" / "android.jar"
    signing_key = Path.home() / ".android" / "lyjx-local-debug.p12"
    output = project.parent / "烈焰觉醒贤良版.apk"

    def run(*command):
        subprocess.run(command, cwd=work, check=True)

    with tempfile.TemporaryDirectory(prefix="lyjx-apk-") as tmp:
        work = Path(tmp)
        shutil.copytree(project / "res", work / "res")
        shutil.copytree(project / "src", work / "src")
        shutil.copyfile(project / "AndroidManifest.xml", work / "AndroidManifest.xml")
        aapt = tools / "aapt2.exe"
        run(aapt, "compile", "--dir", "res", "-o", "resources.zip")
        run(aapt, "link", "-o", "app.apk", "--manifest", "AndroidManifest.xml",
            "-I", platform, "resources.zip")
        (work / "classes").mkdir()
        run(java_bin / "javac.exe", "-encoding", "UTF-8", "-source", "8", "-target", "8",
            "-bootclasspath", platform, "-d", "classes", *(work / "src").rglob("*.java"))
        with ZipFile(work / "classes.jar", "w", ZIP_DEFLATED) as classes:
            for item in (work / "classes").rglob("*.class"):
                classes.write(item, item.relative_to(work / "classes"))
        java = java_bin / "java.exe"
        run(java, "-cp", tools / "lib" / "d8.jar", "com.android.tools.r8.D8",
            "--lib", platform, "--min-api", "24", "--output", ".", "classes.jar")
        with ZipFile(work / "app.apk", "a", ZIP_DEFLATED) as apk:
            apk.write(work / "classes.dex", "classes.dex")
            package_visuals(apk, project.parent)
        run(tools / "zipalign.exe", "-f", "4", "app.apk", "aligned.apk")
        if not signing_key.exists():
            signing_key.parent.mkdir(exist_ok=True, parents=True)
            run(java_bin / "keytool.exe", "-genkeypair", "-keystore", signing_key,
                "-storetype", "PKCS12", "-storepass", "android", "-alias", "localclient",
                "-keyalg", "RSA", "-keysize", "3072", "-validity", "10000",
                "-dname", "CN=Xianliang Local Development")
        signer = tools / "lib" / "apksigner.jar"
        run(java, "-jar", signer, "sign", "--ks", signing_key, "--ks-pass", "pass:android",
            "--ks-key-alias", "localclient", "--out", "signed.apk", "aligned.apk")
        run(java, "-jar", signer, "verify", "--verbose", "signed.apk")
        shutil.copyfile(work / "signed.apk", output)
    print(output)


if __name__ == "__main__":
    build()
