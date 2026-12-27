"""One fixed, unrelated probe per invocation. No resume, no caller-supplied prompts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import threading
import uuid

from collect import Journal, digest, project
from replay import replay

MODEL = "gpt-6.3-astra"
PROMPT = "Without tools, return only the integer number of paper sheets in the box."
PACKET = '{"box":{"paper_sheets":7}}'
BODY = PROMPT + "\n\n" + PACKET
FLAGS = ["app-server", "--stdio", "--strict-config"]
for flag in ("apps plugins browser_use computer_use multi_agent hooks shell_tool unified_exec "
             "memories image_generation view_image shell_snapshot workspace_dependencies").split():
    FLAGS += ["--disable", flag]
for option in ("web_search=disabled", "project_doc_max_bytes=0", "history.persistence=none",
               "include_environment_context=false", "skills.bundled.enabled=false",
               "model_reasoning_effort=medium"):
    FLAGS += ["-c", option]


def capture(folder):
    cli = shutil.which("codex.cmd" if os.name == "nt" else "codex")
    if os.name == "nt":
        # Target the native child directly so timeout cannot leave a wrapper's child running.
        cli = (Path(cli).parent / "node_modules/@openai/codex/node_modules/@openai/"
               "codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe")
    env = {k: v for k, v in os.environ.items()
           if k == "CODEX_HOME" or not k.startswith(("CODEX", "ORCA", "OPENAI", "RUST_LOG"))}
    attempt = str(uuid.uuid4())
    folder.mkdir()
    tx, rx = [Journal(folder / name) for name in ("send.jsonl", "receive.jsonl")]
    files = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
             for name in ("collect.py", "run.py", "replay.py")}
    with tempfile.TemporaryDirectory() as cwd:
        version = subprocess.check_output([cli, "--version"], cwd=cwd, env=env,
                                          stderr=subprocess.DEVNULL).decode().strip()
        if version != "codex-cli 0.177.4":
            raise RuntimeError("Unreviewed CLI version")
        tx.put("launch", run=uuid.uuid4().hex, attempt=attempt, slot="paper", version=version,
               python=platform.python_version(), files=files, flags=FLAGS, model=MODEL,
               effort="medium", prompt=digest(PROMPT), packet=digest(PACKET), body=digest(BODY))
        proc = subprocess.Popen([cli, *FLAGS], cwd=cwd, env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        tx.put("started", pid=proc.pid)
        stderr = []
        def drain():
            with proc.stderr:
                stderr.append(sum(len(b) for b in iter(lambda: proc.stderr.read(8192), b"")))
        reader = threading.Thread(target=drain)
        reader.start()
        timeout = threading.Event()

        def expire():
            timeout.set()
            proc.kill()

        timer = threading.Timer(90, expire)
        timer.start()

        def send(key, method, params):
            req = dict(method=method, params=params)
            if key:
                req["id"] = key
            wire = json.dumps(req, separators=(",", ":")).encode() + b"\n"
            tx.put("intent", rpc=key, method=method, sha256=hashlib.sha256(wire).hexdigest(),
                   attempt=attempt, purpose="probe" if key == 3 else "control")
            if proc.stdin.write(wire) != len(wire):
                raise IOError()
            proc.stdin.flush()
            tx.put("flushed", rpc=key)

        sent = set()
        chunks = {}
        try:
            send(1, "initialize", {"clientInfo": {"name": "paper_audit", "version": "2"}})
            for line in proc.stdout:
                if not line.endswith(b"\n"):
                    rx.put("truncated")
                    break
                msg = json.loads(line)
                row = project(msg)
                if row["kind"] == "item/agentMessage/delta":
                    chunks.setdefault(row["item"], hashlib.sha256()).update(
                        msg["params"]["delta"].encode())
                if row["kind"] == "item/completed" and row.get("type") == "agentMessage":
                    row["assembled"] = chunks.get(row["item"], hashlib.sha256()).hexdigest()
                rx.put(**row)
                if row["kind"] == "ack":
                    key = row["rpc"]
                    if not row["ok"] or key in sent or key not in (1, 2, 3):
                        break
                    sent.add(key)
                    if key == 1:
                        send(None, "initialized", {})
                        send(2, "thread/start", dict(ephemeral=True, sandbox="read-only",
                             approvalPolicy="never", model=MODEL, modelProvider="openai", cwd=cwd))
                    elif key == 2:
                        if not row["isolated"]:
                            break
                        send(3, "turn/start", dict(threadId=msg["result"]["thread"]["id"],
                             clientUserMessageId=attempt, input=[dict(type="text", text=BODY)],
                             model=MODEL, effort="medium"))
                if row["kind"] in ("server_request", "turn/completed") or row.get("type") == "blocked":
                    proc.stdin.close()
            else:
                rx.put("eof")
        except Exception:
            rx.put("collection_error")
        finally:
            try:
                proc.stdin.close()
                proc.stdout.close()
                code = proc.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                code = proc.wait()
                rx.put("forced_stop")
            timer.cancel()
            reader.join()
            tx.put("exit", stderr_bytes=stderr[0] if stderr else None, code=code, timeout=timeout.is_set(), empty=not os.listdir(cwd))
            tx.close()
            rx.close()
    summary = replay(folder)
    with (folder / "summary.json").open("x", encoding="utf-8") as f:
        json.dump(summary, f, sort_keys=True, indent=2)
    print(json.dumps(summary))
    return 0 if summary["verified"] else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("new_folder", type=Path)
    args = parser.parse_args()
    try:
        raise SystemExit(capture(args.new_folder))
    except Exception:
        raise SystemExit("Probe setup or persistence failed. Unverified.")
