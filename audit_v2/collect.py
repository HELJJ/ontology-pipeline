"""Default app-server stdio only. No raw notifications or free-form errors on disk."""
import hashlib
import json
import os
import time


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Journal:
    def __init__(self, path):
        self.file = path.open("x", encoding="utf-8", newline="\n")
        self.seq = 0

    def put(self, kind, **fields):
        self.seq += 1
        row = dict(seq=self.seq, ns=time.time_ns(), kind=kind, **fields)
        self.file.write(json.dumps(row, sort_keys=True) + "\n")
        self.file.flush()
        os.fsync(self.file.fileno())

    def close(self):
        self.file.close()


def ident(value):
    return digest(value) if isinstance(value, str) and value else None


def project(msg):
    """Strict allowlist. IDs are pseudonymous even for malformed input."""
    if "method" not in msg:
        result = msg.get("result", {})
        key = msg.get("id")
        row = dict(kind="ack", rpc=key if type(key) is int and key in (1, 2, 3) else None,
                   ok="result" in msg and "error" not in msg)
        if key == 2:
            sandbox = result.get("sandbox", {})
            thread = result.get("thread", {})
            row.update(thread=ident(thread.get("id")),
                       isolated=(sandbox.get("type") == "readOnly"
                                 and sandbox.get("networkAccess") is False
                                 and result.get("model") == "gpt-6.3-astra"
                                 and result.get("modelProvider") == "openai"
                                 and result.get("approvalPolicy") == "never"
                                 and thread.get("turns") == []
                                 and thread.get("ephemeral") is True))
        if key == 3:
            row["turn"] = ident(result.get("turn", {}).get("id"))
        return row
    method = msg["method"]
    if "id" in msg:
        return dict(kind="server_request")
    p = msg["params"]
    allowed = {"thread/started", "thread/status/changed", "thread/tokenUsage/updated",
               "turn/started", "turn/completed", "error", "item/started",
               "item/completed", "item/agentMessage/delta",
               "item/reasoning/summaryTextDelta", "item/reasoning/summaryPartAdded",
               "item/reasoning/textDelta"}
    if method not in allowed:
        return dict(kind="unknown", code=ident(method))
    t = p.get("turn", {})
    row = dict(kind=method, thread=ident(p.get("threadId") or p.get("thread", {}).get("id")),
               turn=ident(p.get("turnId") or t.get("id")))
    if method == "thread/status/changed":
        status = p["status"]["type"]
        row["status"] = status if status in ("idle", "active") else "blocked"
    if method == "error":
        info = p["error"].get("codexErrorInfo")
        row["cause"] = next((name for name in ("httpConnectionFailed",
            "responseStreamConnectionFailed", "responseStreamDisconnected", "responseTooManyFailedAttempts")
            if isinstance(info, dict) and name in info), "other")
        row["retry"] = p.get("willRetry") is True
    if method == "turn/completed":
        row["ok"] = t.get("status") == "completed" and t.get("error") is None
    if method.startswith("item/"):
        i = p.get("item", {})
        row["item"] = ident(i.get("id") or p.get("itemId"))
        if method in ("item/started", "item/completed"):
            typ = i["type"]
            row["type"] = typ if typ in ("userMessage", "agentMessage", "reasoning") else "blocked"
            if typ == "userMessage":
                c = i["content"]
                row["input"] = digest(c[0]["text"]) if len(c) == 1 and c[0]["type"] == "text" else None
            if typ == "agentMessage" and method == "item/completed":
                row.update(text=ident(i["text"]), final=i.get("phase") == "final_answer")
        elif method == "item/agentMessage/delta":
            row["nonempty"] = bool(p["delta"])
    return row
