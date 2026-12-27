"""Build and sign the local Android client with JDK 17+ and Android SDK 35."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile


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
