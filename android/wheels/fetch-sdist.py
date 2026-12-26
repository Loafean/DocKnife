"""Download and unpack one source release from PyPI; print the folder.

Usage: python fetch-sdist.py NAME VERSION OUTDIR
"""

import json
import sys
import tarfile
import urllib.request
from pathlib import Path

name, version, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json") as response:
    release = json.load(response)
url = next(f["url"] for f in release["urls"] if f["packagetype"] == "sdist")
out.mkdir(parents=True, exist_ok=True)
archive = out / url.rsplit("/", 1)[1]
urllib.request.urlretrieve(url, archive)
with tarfile.open(archive) as tar:
    top = tar.getnames()[0].split("/")[0]
    tar.extractall(out, filter="data")
print(out / top)
