"""Offline only. RPC receipt is not proof of a provider dispatch."""
import hashlib
import json
from pathlib import Path
import sys
import re


def hashed(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))



def check(tx, rx):
    problems = set()
    for rows in (tx, rx):
        if [r["seq"] for r in rows] != list(range(1, len(rows)+1)):
            problems.add("journal_gap")
    expected = ["launch", "started"] + ["intent", "flushed"] * 4 + ["exit"]
    if [r["kind"] for r in tx] != expected:
        problems.add("process_order")
    if [r.get("rpc") for r in tx[2:-1]] != [1, 1, None, None, 2, 2, 3, 3]:
        problems.add("dispatch_count")
    if [r.get("method") for r in tx if r["kind"] == "intent"] != [
            "initialize", "initialized", "thread/start", "turn/start"]:
        problems.add("dispatch_method")
    if any(r["attempt"] != tx[0]["attempt"] for r in tx if r["kind"] == "intent"):
        problems.add("attempt")
    if tx[-1].get("stderr_bytes") != 0:
        problems.add("stderr")
    if not all(hashed(tx[0][k]) for k in ("prompt", "packet", "body")) or not tx[0]["attempt"] or not tx[0]["run"]:
        problems.add("manifest")
    for r in tx:
        if r["kind"] == "intent" and (not hashed(r["sha256"]) or
                r["purpose"] != ("probe" if r["rpc"] == 3 else "control")):
            problems.add("intent")
    if tx[-1].get("code") != 0 or tx[-1].get("timeout") is not False or not tx[-1].get("empty"):
        problems.add("exit")
    acks = [r for r in rx if r["kind"] == "ack"]
    if [r["rpc"] for r in acks] != [1, 2, 3] or not all(r["ok"] for r in acks):
        problems.add("rpc")
    thread = next((r.get("thread") for r in acks if r.get("isolated")), None)
    turn = next((r.get("turn") for r in acks if r.get("rpc") == 3), None)
    if len(acks) == 3 and len(tx) == 11:
        for ack, index in zip(acks, (3, 7, 9)):
            if ack["ns"] < tx[index]["ns"] or (index < 9 and ack["ns"] > tx[index+1]["ns"]):
                problems.add("rpc_order")
    if not hashed(thread) or not hashed(turn):
        problems.add("identity")
    if sum(r["kind"] == "thread/started" for r in rx) != 1:
        problems.add("thread_count")
    active, known, deltas = {}, set(), set()
    first = None
    state, users, replies, retries = 0, 0, [], 0
    for r in rx:
        k = r["kind"]
        if k == "ack":
            continue
        if k == "eof":
            if r is not rx[-1]:
                problems.add("early_eof")
            continue
        if r.get("thread") != thread:
            problems.add("thread")
        if k == "thread/status/changed" and r["status"] not in ("active", "idle"):
            problems.add("thread_status")
        if k in ("thread/started", "thread/status/changed"):
            continue
        if r.get("turn") != turn:
            problems.add("turn")
        if k == "turn/started" and state == 0:
            if len(acks) != 3 or r["seq"] <= acks[-1]["seq"]:
                problems.add("early_turn")
            state = 1
        elif k == "turn/completed" and state == 1 and r["ok"] and not active:
            state = 2
        elif k == "error":
            problems.add("cli_error")
            retries += int(r["retry"])
        elif k == "thread/tokenUsage/updated":
            continue
        elif state != 1 or not k.startswith("item/"):
            problems.add("unexpected_event")
        elif k == "item/started":
            i = r["item"]
            if not hashed(i) or i in known or r["type"] not in ("userMessage", "reasoning", "agentMessage"):
                problems.add("duplicate_or_tool")
            known.add(i)
            active[i] = r["type"]
            if r["type"] == "userMessage":
                users += 1
                if r["input"] != tx[0]["body"]:
                    problems.add("input")
            elif users != 1:
                problems.add("output_before_input")
        elif k == "item/completed":
            paired = active.pop(r["item"], None) == r["type"]
            if not paired:
                problems.add("item_pair")
            if r["type"] == "agentMessage":
                replies.append(r["text"])
                if not r["final"] or not hashed(r["text"]) or r["item"] not in deltas or r["text"] != r["assembled"]:
                    problems.add("text")
                elif paired and first is None:
                    first = r["text"]
            elif r["type"] == "userMessage" and r["input"] != tx[0]["body"]:
                problems.add("input")
        elif k == "item/agentMessage/delta" or k in (
                "item/reasoning/summaryTextDelta", "item/reasoning/summaryPartAdded",
                "item/reasoning/textDelta"):
            if k.endswith("/delta") and r["nonempty"]:
                deltas.add(r["item"])
            if active.get(r["item"]) != ("agentMessage" if k.endswith("/delta") else "reasoning"):
                problems.add("orphan_delta")
        else:
            problems.add("unknown")
    if state != 2 or active or rx[-1]["kind"] != "eof":
        problems.add("incomplete")
    if users != 1 or len(replies) != 1:
        problems.add("cardinality")
    return dict(client_issues=sorted(problems), retry_notices=retries,
                first_complete_sha256=first,
                client_starts=sum(r["kind"] == "started" for r in tx),
                client_flushes=sum(r["kind"] == "flushed" and r["rpc"] == 3 for r in tx),
                client_receipts=sum(r["rpc"] == 3 and r["ok"] for r in acks),
                client_intents=sum(r.get("method") == "turn/start" for r in tx))


def replay(folder):
    result = dict(verified=False, provider_attempts=None, provider_request_ids=None, provider_retries=None, warmup=None, reconnects=None,
                  blocker="no_independent_provider_dispatch_ledger")
    try:
        logs = [(folder / name).read_bytes() for name in ("send.jsonl", "receive.jsonl")]
        result["journal_sha256"] = [hashlib.sha256(b).hexdigest() for b in logs]
        if not all(b.endswith(b"\n") for b in logs):
            raise ValueError()
        result.update(check(*[[json.loads(line) for line in b.splitlines()] for b in logs]))
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, OSError):
        result["client_issues"] = ["invalid_journal"]
    return result


def compare(folder):
    try:
        return json.dumps(replay(folder), sort_keys=True) == json.dumps(json.loads(
            (folder / "summary.json").read_bytes()), sort_keys=True)
    except (ValueError, OSError):
        return False


if __name__ == "__main__":
    path = Path(sys.argv[1])
    match = compare(path)
    print(json.dumps(dict(matches=match, replay=replay(path))))
    raise SystemExit(2 if match else 3)
