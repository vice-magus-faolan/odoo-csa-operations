"""Read-only source/image/browser preflight, inside the isolated test container."""
import hashlib
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen

import odoo.release
import websocket


def source_hash(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(str(path.relative_to(root)).encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def browser_probe():
    chrome = subprocess.Popen([
        "/usr/bin/google-chrome", "--headless", "--no-sandbox", "--disable-dev-shm-usage",
        "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=9222",
        "--remote-allow-origins=http://localhost", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                with urlopen("http://127.0.0.1:9222/json", timeout=2) as response:
                    targets = json.load(response)
                target = next(item for item in targets if item["type"] == "page")
                break
            except (OSError, StopIteration):
                if time.monotonic() >= deadline or chrome.poll() is not None:
                    raise RuntimeError("Isolated Chrome did not become ready")
                time.sleep(0.1)
        with closing(websocket.create_connection(target["webSocketDebuggerUrl"], origin="http://localhost", timeout=10)) as ws:
            ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
                "expression": "document.body.textContent='CSA_PREFLIGHT_OK'; document.body.textContent",
                "returnByValue": True,
            }}))
            while True:
                result = json.loads(ws.recv())
                if result.get("id") == 1:
                    assert result["result"]["result"]["value"] == "CSA_PREFLIGHT_OK"
                    return "CSA_PREFLIGHT_OK"
    finally:
        chrome.terminate()
        chrome.wait(timeout=10)


root = Path("/mnt/extra-addons")
assert root.is_dir()
for manifest in root.glob("*/__manifest__.py"):
    manifest.read_bytes()  # Execute readability check as actual container user.
framework = Path("/usr/lib/python3/dist-packages/odoo")
files = ["tests/loader.py", "tests/result.py", "tests/common.py", "addons/portal/controllers/portal.py"]
print("CSA_PROBE_JSON=" + json.dumps({
    "uid": os.getuid(), "gid": os.getgid(), "groups": os.getgroups(),
    "source_sha256": source_hash(root), "odoo_version": odoo.release.version,
    "framework_sha256": {name: hashlib.sha256((framework / name).read_bytes()).hexdigest() for name in files},
    "chrome_version": subprocess.check_output(["/usr/bin/google-chrome", "--version"], text=True).strip(),
    "chrome_package_sha256": Path("/usr/local/share/csa-test/chrome-package.sha256").read_text().split()[0],
    "websocket_version": websocket.__version__, "browser_signal": browser_probe(),
    "utc_epoch": time.time(),
}, sort_keys=True))
