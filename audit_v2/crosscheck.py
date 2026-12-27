"""Independent offline cross-check of the frozen paper01 observation only."""
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(value):
    if not value:
        raise ValueError("inconsistent observation")


def audit():
    folder = ROOT / "paper01"
    summary = json.loads((folder / "summary.json").read_bytes())
    logs = [(folder / name).read_bytes() for name in ("send.jsonl", "receive.jsonl")]
    require(summary["journal_sha256"] == list(map(sha, logs)))
    tx, rx = [[json.loads(line) for line in b.splitlines()] for b in logs]
    for rows, count in ((tx, 11), (rx, 25)):
        require(len(rows) == count and all(r["seq"] == i for i, r in enumerate(rows, 1)))
    for name in ("collect.py", "run.py", "replay.py"):
        require(sha((ROOT / name).read_bytes()) == tx[0]["files"][name])
    require([r["kind"] for r in tx] == ["launch", "started"] + ["intent", "flushed"]*4 + ["exit"])
    require(tx[-1]["code"] == tx[-1]["stderr_bytes"] == 0 and not tx[-1]["timeout"])
    require([r["method"] for r in tx[2:-1:2]] ==
            ["initialize", "initialized", "thread/start", "turn/start"])
    require(tx[8]["attempt"] == tx[0]["attempt"] and tx[8]["purpose"] == "probe")
    require(tx[8]["rpc"] == tx[9]["rpc"] == rx[5]["rpc"] == 3)
    require(tx[8]["ns"] <= tx[9]["ns"] <= rx[5]["ns"])
    require([r["rpc"] for r in rx if r["kind"] == "ack" and r["ok"]] == [1, 2, 3])
    require(rx[2]["isolated"] and rx[2]["thread"] and rx[5]["turn"])
    for r in rx:
        if "thread" in r:
            require(r["thread"] == rx[2]["thread"])
        if r.get("turn") is not None:
            require(r["turn"] == rx[5]["turn"])
    controls = ["remoteControl/status/changed", "mcpServer/startupStatus/updated",
                "mcpServer/startupStatus/updated", "account/updated"] + ["account/rateLimits/updated"]*4
    require([r["code"] for r in rx if r["kind"] == "unknown"] ==
            [sha(name.encode()) for name in controls])
    require([r["kind"] for r in rx if r["kind"] != "unknown"] == [
        "ack", "ack", "thread/started", "ack", "thread/status/changed", "turn/started",
        "item/started", "item/completed", "error", "error", "item/started",
        "item/agentMessage/delta", "item/completed", "thread/tokenUsage/updated",
        "thread/status/changed", "turn/completed", "eof"])
    require(rx[10]["item"] == rx[11]["item"] and rx[10]["input"] == rx[11]["input"] == tx[0]["body"])
    require(all(r["retry"] and r["cause"] == "responseStreamDisconnected" for r in (rx[14], rx[16])))
    require(rx[17]["item"] == rx[18]["item"] == rx[19]["item"] and rx[18]["nonempty"])
    require(rx[19]["final"] and rx[23]["ok"] and rx[19]["type"] == "agentMessage")
    require(rx[19]["text"] == rx[19]["assembled"] == summary["first_complete_sha256"] == sha(b"7"))
    require(all(summary[k] == 1 for k in ("client_intents", "client_starts", "client_flushes", "client_receipts")))
    require(summary["retry_notices"] == 2 and "cli_error" in summary["client_issues"])
    require(summary["verified"] is False and all(summary[k] is None for k in (
        "provider_attempts", "provider_retries", "provider_request_ids", "warmup", "reconnects")))


if __name__ == "__main__":
    try:
        audit()
    except Exception:
        raise SystemExit("Observation mismatch or missing evidence")
    print("paper01 consistent. Provider dispatch remains unverified.")
