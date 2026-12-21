from pathlib import Path
import os, sys, time, subprocess, json, urllib.request, socket

root = Path(__file__).resolve().parent
app = root / "wb-upload"
port = int(os.getenv("WB_API_PORT", "8546"))
url = f"http://127.0.0.1:{port}"
stop = root / "stop.request"
pidfile = root / "service.pid"


def listening():
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def healthy():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            url + "/api/v1/documents?limit=1", timeout=2
        ) as r:
            queue = json.load(r)
        return (
            type(queue.get("total")) is int
            and queue["total"] >= 0
            and isinstance(queue.get("items"), list)
        )
    except Exception:
        return False


if "--stop" in sys.argv:
    if not listening():
        sys.exit(0)
    stop.write_text(pidfile.read_text())
    for i in range(180):
        time.sleep(0.25)
        if not listening():
            sys.exit(0)
    raise SystemExit("Stop timeout")
if not listening():
    p = subprocess.Popen(
        [str(app / "env/Scripts/pythonw.exe"), "-B", str(root / "server.py")],
        cwd=root,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for i in range(180):
        time.sleep(0.25)
        if listening() or p.poll() is not None:
            break
if not healthy():
    raise SystemExit("Startup failed. See service.log")
print(url + "/library")
if "--no-browser" not in sys.argv:
    os.startfile(url + "/library")
