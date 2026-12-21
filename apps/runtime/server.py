from pathlib import Path
import os, sys, threading, time, traceback, msvcrt

root = Path(__file__).resolve().parent
app = root / "wb-upload"
port = int(os.getenv("WB_API_PORT", "8546"))
lock = open(root / "server.lock", "a+b")
msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
os.chdir(app)
tmp = root / "temp"
tmp.mkdir(exist_ok=True)
sys.stdout = sys.stderr = open(root / "service.log", "a", encoding="utf-8", buffering=1)
for key, folder in [("WB_TRIALS", "trials"), ("WB_BENCH", "bench")]:
    os.environ.pop(key, None)
    if (app / folder).is_dir():
        os.environ[key] = str(app / folder)
os.environ.update(
    WB_HOME=str(app / "storage"),
    WB_DB=str(app / "demo.sqlite"),
    WB_API_PORT=str(port),
    TEMP=str(tmp),
    TMP=str(tmp),
)
try:
    sys.path.insert(0, str(app / "apps/workbench-api"))
    from main import app as api
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import FileResponse
    import uvicorn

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
    (root / "service.pid").write_text(pid)
    stop = root / "stop.request"
    stop.unlink(missing_ok=True)

    def monitor():
        while True:
            time.sleep(0.25)
            if stop.exists() and stop.read_text() == pid:
                server.should_exit = True
                return

    threading.Thread(target=monitor, daemon=True).start()
    server.run()
except BaseException:
    traceback.print_exc()
    raise
