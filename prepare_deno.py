"""Fetch the pinned Windows x64 runtime for a release build only."""
import hashlib
import io
from pathlib import Path
import tarfile
from urllib.request import urlopen


def prepare():
    dest = Path(__file__).parent / "build" / "deno"
    dest.mkdir(parents=True, exist_ok=True)
    package = "https://registry.npmjs.org/@deno/win32-x64/-/win32-x64-2.9.9.tgz"
    with urlopen(package, timeout=120) as response:
        with tarfile.open(fileobj=io.BytesIO(response.read()), mode="r:gz") as archive:
            binary = archive.extractfile("package/deno.exe").read()
    expected = "0c4af03c7512cd49fb3133539a75d4df13359ea4dc60fbf0029c8303ec061b88"
    if hashlib.sha256(binary).hexdigest() != expected:
        raise ValueError("Unexpected Deno checksum")
    license_url = "https://raw.githubusercontent.com/denoland/deno/v2.9.9/LICENSE.md"
    with urlopen(license_url, timeout=30) as response:
        (dest / "LICENSE.md").write_bytes(response.read())
    (dest / "deno.exe").write_bytes(binary)


if __name__ == "__main__":
    prepare()
