from pathlib import Path
import os, sys, time, subprocess, json, urllib.request, socket
from datetime import datetime

root = Path(__file__).resolve().parent
app = root / "wb-upload"
port = int(os.getenv("WB_API_PORT", "8546"))
url = f"http://127.0.0.1:{port}"
stop = root / "stop.request"
pidfile = root / "service.pid"


def log(message):
    with (root / "launcher.log").open("a", encoding="utf-8") as out:
        print(
            datetime.now().isoformat(timespec="seconds"),
            os.getpid(),
            port,
            message,
            file=out,
        )


def listening():
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def healthy():
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url + "/library", timeout=3) as r:
            if r.status != 200 or b'id="app"' not in r.read():
                return False
        with opener.open(url + "/api/v1/documents?limit=1", timeout=5) as r:
            queue = json.load(r)
        return (
            type(queue.get("total")) is int
            and queue["total"] >= 0
            and isinstance(queue.get("items"), list)
        )
    except Exception as exc:
        log(f"Health check failed: {exc}")
        return False


if "--stop" in sys.argv:
    if not listening():
        sys.exit(0)
    pid = pidfile.read_text().strip()
    log(f"Requesting stop of server {pid}")
    stop.write_text(pid)
    for i in range(180):
        time.sleep(0.25)
        if not listening():
            sys.exit(0)
    raise SystemExit("Stop timeout")
if not listening():
    # DETACHED_PROCESS separates consoles only. A terminal job may still
    # terminate the entire process tree when its owner closes.
    try:
        p = subprocess.Popen(
            # The Windows venv redirector creates another job and waits on
            # its child. Start the venv's base interpreter directly instead.
            [
                str(Path(sys.base_prefix) / "pythonw.exe"),
                "-I",
                "-S",
                "-B",
                str(root / "server.py"),
            ],
            cwd=root,
            creationflags=subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.CREATE_BREAKAWAY_FROM_JOB,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        log(f"Launch failed: {exc}")
        raise SystemExit(
            "Cannot start independently. Open the start .cmd from Explorer. See launcher.log."
        ) from exc
    log(f"Started independent server {p.pid}")
    for i in range(180):
        time.sleep(0.25)
        if listening():
            break
        if p.poll() is not None:
            log(f"Server launcher exited early with code {p.returncode}")
            break
if not healthy():
    log("Startup failed")
    raise SystemExit("Startup failed. See launcher.log and service.log")
log(f"Ready, server {pidfile.read_text().strip()}")
print(url + "/library")
if "--no-browser" not in sys.argv:
    os.startfile(url + "/library")
