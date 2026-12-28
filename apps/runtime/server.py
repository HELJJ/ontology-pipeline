import msvcrt
import os
import sys
import threading
import time
import traceback
from pathlib import Path

root = Path(__file__).resolve().parent
sys.stdout = sys.stderr = open(root / "service.log", "a", encoding="utf-8", buffering=1)
print(
    time.strftime("%Y-%m-%d %H:%M:%S"),
    "Starting workbench",
    os.getpid(),
    "parent",
    os.getppid(),
)
app = root / "wb-upload"
port = int(os.getenv("WB_API_PORT", "8546"))
lock = open(root / "server.lock", "a+b")
msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
os.chdir(app)
tmp = root / "temp"
tmp.mkdir(exist_ok=True)
runtime = app
if root.name == "release" and root.parent.name.startswith("workbench-"):
    if Path(os.getenv("WB_PHASE3_ROOT", ".")) != root.parent:
        raise RuntimeError("Missing or mismatched WB_PHASE3_ROOT")
if os.getenv("WB_PHASE3_ROOT"):
    import json

    base = Path(os.environ["WB_PHASE3_ROOT"])
    runtime = base / "wb"
    os.environ["WB_SAMOD"] = str(runtime / "apps/workbench-api/samod_batch1")
    os.environ["ONTOLOGY_DATA_ROOT"] = str(base / "ontology-data")
    os.environ["STORAGE_READ_MODE"] = json.loads((base / "phase3.json").read_bytes())
for key, folder in [("WB_TRIALS", "trials"), ("WB_BENCH", "bench")]:
    os.environ.pop(key, None)
    if (runtime / folder).is_dir():
        os.environ[key] = str(runtime / folder)
os.environ.update(
    WB_HOME=str(runtime / "storage"),
    WB_DB=str(
        app / "demo.sqlite"
        if runtime == app
        else (
            base / "ontology-data/operations/workbench.sqlite"
            if os.environ["STORAGE_READ_MODE"] == "v2"
            else runtime / "rollback.sqlite"
        )
    ),
    WB_API_PORT=str(port),
    TEMP=str(tmp),
    TMP=str(tmp),
)
try:
    # -I -S excludes user/global packages. Load the release's dependencies.
    import site

    site.addsitedir(str(app / "env/Lib/site-packages"))
    sys.path.insert(0, str(app / "apps/workbench-api"))
    import uvicorn
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles
    from main import app as api

    dist = app / "apps/workbench-web/dist"

    @api.get("/library", include_in_schema=False)
    @api.get("/library/{rest:path}", include_in_schema=False)
    @api.get("/tasks", include_in_schema=False)
    @api.get("/review/{id}", include_in_schema=False)
    @api.get("/review", include_in_schema=False)
    @api.get("/rag", include_in_schema=False)
    @api.get("/ontology", include_in_schema=False)
    def shell():
        return FileResponse(dist / "index.html")

    api.mount("/", StaticFiles(directory=dist, html=True))
    server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=port))
    pid = str(os.getpid())
    pidfile = root / "service.pid"
    pidfile.write_text(pid)
    stop = root / "stop.request"
    stop.unlink(missing_ok=True)

    def monitor():
        while True:
            time.sleep(0.25)
            try:
                if stop.exists() and stop.read_text() == pid:
                    print(time.strftime("%Y-%m-%d %H:%M:%S"), "Stop requested", pid)
                    server.should_exit = True
                    return
            except OSError:
                continue

    threading.Thread(target=monitor, daemon=True).start()
    try:
        server.run()
    finally:
        print(time.strftime("%Y-%m-%d %H:%M:%S"), "Server exited", pid)
        pidfile.unlink(missing_ok=True)
except BaseException:
    traceback.print_exc()
    raise
