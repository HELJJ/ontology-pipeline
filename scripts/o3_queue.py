"""Serial O3 execution queue with atomic checkpoints, sanitized telemetry, and retry guards.

Strictly offline-safe: caller supplies the httpx transport; no credentials or live send CLI.
"""

import json
import os
import random
import re
import time
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from scripts import o3_candidate as candidate

v = candidate.v
TRANSIENT_HTTP = {429, 500, 502, 503, 504}
PRE_SEND_ERRORS = {"ConnectError", "ConnectTimeout", "PoolTimeout"}
BODY_TRANSPORT_ERRORS = {
    "RemoteProtocolError",
    "ReadError",
    "ReadTimeout",
    "CloseError",
    "ProtocolError",
}
TRACKED_PHASES = {
    "connect_tcp",
    "start_tls",
    "send_request_headers",
    "send_request_body",
    "receive_response_headers",
    "receive_response_body",
}
TRACKED_EVENTS = {"started", "complete", "failed"}
TOKEN_FIELDS = {
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
}
BACKOFF_BASE_SECONDS = (2.0, 6.0)


def atomic_write(path: Path, data: dict) -> None:
    """Atomically replace checkpoint file with fsync before rename."""
    tmp_name = None
    try:
        with NamedTemporaryFile(dir=path.parent, mode="wb", delete=False) as tmp:
            tmp_name = tmp.name
            tmp.write(v.pack(data).encode("utf8"))
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if tmp_name and os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


@contextmanager
def writer_lock(lock_path: Path):
    """Acquire non-blocking exclusive writer lock; OS releases lock on process death."""
    with lock_path.open("a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def parse_retry_after(header: str | None, now: float) -> float | None:
    """Parse HTTP Retry-After header (delta-seconds or HTTP-date); None if absent/invalid."""
    if not header:
        return None
    raw = header.strip()
    if not raw:
        return None
    try:
        if re.fullmatch(r"\d+(?:\.\d+)?", raw):
            return max(0.0, float(raw))
        dt = parsedate_to_datetime(raw)
        return max(0.0, dt.timestamp() - now)
    except (TypeError, ValueError, OverflowError):
        return None


def retry_delay(attempt: int, retry_after: float | None, jitter) -> float:
    """Prefer Retry-After when present; otherwise use 2s / 6s backoff plus small jitter."""
    if retry_after is not None:
        return max(0.0, float(retry_after))
    base = BACKOFF_BASE_SECONDS[min(max(attempt, 1), len(BACKOFF_BASE_SECONDS)) - 1]
    return base + float(jitter())


def exception_chain(exc: BaseException) -> list[str]:
    """Record sanitized exception class names only; never record raw messages or secrets."""
    chain = []
    cur: BaseException | None = exc
    while cur is not None and len(chain) < 5:
        chain.append(type(cur).__name__)
        cur = cur.__cause__ or cur.__context__
    return chain


def _pre_send_phase_only(log: dict) -> bool:
    phases = log.get("phases") or {}
    return (
        bool(phases)
        and not log.get("write_started")
        and all(k.startswith(("connect_tcp.", "start_tls.")) for k in phases)
    )


def delivery_status(log: dict) -> str:
    """Classify transport outcome: not_sent / written_unknown / responded_* / unknown."""
    http = log.get("http")
    if http is not None:
        if 200 <= http < 300:
            if log.get("state") == "success" or "rows" in log:
                return "responded_ok"
            if log.get("error") in BODY_TRANSPORT_ERRORS and "read_at" not in log:
                return "responded_body_truncated"
            return "responded_parse_failed"
        return "responded_http_error"
    if log.get("write_started"):
        return "written_unknown"
    if _pre_send_phase_only(log) or log.get("error") in PRE_SEND_ERRORS:
        return "not_sent"
    return "unknown"


def decide(log: dict, *, max_attempts: int = 3) -> str:
    """Decide next recovery state without ever treating unknown writes as free retries."""
    if "state" in log:
        return log["state"]
    if "rows" in log:
        return "success"
    http = log.get("http")
    if http in TRANSIENT_HTTP:
        return "exhausted" if log["attempt"] >= max_attempts else "retry"
    if http is not None:
        if 200 <= http < 300:
            if log.get("error") in BODY_TRANSPORT_ERRORS and "read_at" not in log:
                return "reconcile"
            return "parse_failed"
        return "terminal"
    if not log.get("write_started") and (
        log.get("error") in PRE_SEND_ERRORS
        or (_pre_send_phase_only(log) and log.get("error"))
    ):
        return "exhausted" if log["attempt"] >= max_attempts else "retry"
    if log.get("write_started") or log.get("error"):
        return "reconcile"
    return "interrupted"


def validate(
    rows, batch: dict, xs: dict[int, dict], *, cand_mod=candidate
) -> dict[str, dict]:
    """Validate returned rows against candidate rules; never raises on business rejections."""
    if not isinstance(rows, list) or any(
        not isinstance(r, dict)
        or type(r.get("n")) is not int
        or r["n"] not in batch["slots"]
        for r in rows
    ):
        raise ValueError("rows")
    by_id = {r["n"]: r for r in rows}
    if len(by_id) != len(rows):
        raise ValueError("duplicate")
    result = {}
    for n in batch["slots"]:
        if n not in by_id:
            result[str(n)] = {"errors": ["missing"]}
            continue
        row = by_id[n]
        checked = cand_mod.check(row, xs[n])
        checked["raw"] = {
            k: row[k]
            for k in ("n", "target", "question", "anchor", "answer")
            if k in row
        }
        if not checked["errors"]:
            checked.update(
                question=row["question"],
                target=row["target"],
                anchor=row["anchor"],
            )
        result[str(n)] = checked
    return result


def attempt(client: httpx.Client, body: dict, log: dict, persist, clock):
    """Execute one streaming attempt with phase trace.

    httpcore emits trace events; a missing trace is unknown, never proof of no write.
    Never logs credentials, raw request headers, or unapproved texts.
    """

    def trace(name: str, _info: dict) -> None:
        parts = name.split(".")
        if len(parts) < 2:
            return
        phase, event = parts[-2], parts[-1]
        if phase not in TRACKED_PHASES or event not in TRACKED_EVENTS:
            return
        log["phases"][f"{phase}.{event}"] = clock()
        if phase.startswith("send_"):
            log["write_started"] = True
        if phase == "send_request_body" and event == "complete":
            log["written"] = True
        persist()

    req = client.build_request("POST", v.URL, json=body, extensions={"trace": trace})
    with client.stream(
        "POST",
        req.url,
        content=req.content,
        headers={"Content-Type": "application/json"},
        extensions={"trace": trace},
    ) as response:
        log.update(http=response.status_code, headers_at=clock())
        req_id = response.headers.get("x-request-id")
        if req_id:
            log["trace_hash"] = v.key(req_id)
        if response.status_code in TRANSIENT_HTTP:
            log["retry_after"] = parse_retry_after(
                response.headers.get("retry-after"), clock()
            )
        persist()
        if not response.is_success:
            return None
        response.read()
        log["read_at"] = clock()
        reply = response.json()
        if not isinstance(reply, dict):
            raise TypeError("reply")
        resp_id = reply.get("id")
        if isinstance(resp_id, str) and re.fullmatch(
            r"(?:chatcmpl-)?[a-fA-F0-9-]{8,64}", resp_id
        ):
            log["id"] = resp_id
        elif resp_id:
            log["id_hash"] = v.key(resp_id)
        model_name = reply.get("model")
        if isinstance(model_name, str) and re.fullmatch(
            r"[A-Za-z0-9._-]{1,64}", model_name
        ):
            log["model"] = model_name
        usage = reply.get("usage")
        if isinstance(usage, dict):
            log["usage"] = {
                k: val
                for k, val in usage.items()
                if k in TOKEN_FIELDS and type(val) is int and val >= 0
            }
        persist()
        choice = reply["choices"][0]
        if choice["finish_reason"] != "stop":
            raise ValueError("partial")
        return json.loads(choice["message"]["content"])["rows"]


def _failure_signature(log: dict) -> str:
    if log.get("state") == "parse_failed":
        return "parse_failed"
    if log.get("http") is not None:
        return str(log["http"])
    return str(log.get("error", "unknown"))


def run(
    directory: Path | str,
    xs: dict[int, dict],
    transport: httpx.BaseTransport,
    *,
    clock=time.time,
    sleep=time.sleep,
    jitter=lambda: random.uniform(0.0, 0.5),
    cand_mod=candidate,
) -> dict:
    """Run the pre-registered 20-batch serial queue against a caller-supplied transport."""
    plan = cand_mod.manifest(xs)
    v.require(plan == v.read(cand_mod.PLAN), "unregistered")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    checkpoint_path = directory / "checkpoint.json"
    max_attempts = plan["attempts"]

    with writer_lock(directory / "writer.lock"):
        state = (
            v.read(checkpoint_path)
            if checkpoint_path.exists()
            else {"key": plan["key"], "logs": [], "results": {}, "pause": None}
        )
        v.require(state["key"] == plan["key"], "checkpoint drift")

        def persist() -> None:
            atomic_write(checkpoint_path, state)

        if state["pause"]:
            return state

        with httpx.Client(transport=transport, timeout=100, trust_env=False) as client:
            for batch in plan["batches"]:
                batch_logs = [
                    entry for entry in state["logs"] if entry["batch"] == batch["batch"]
                ]
                if batch_logs and decide(batch_logs[-1], max_attempts=max_attempts) in {
                    "interrupted",
                    "reconcile",
                }:
                    last = batch_logs[-1]
                    last["state"] = decide(last, max_attempts=max_attempts)
                    last["delivery"] = delivery_status(last)
                    state["pause"] = last["state"]
                    persist()
                    break

                while (
                    not batch_logs
                    or decide(batch_logs[-1], max_attempts=max_attempts) == "retry"
                ):
                    if batch_logs:
                        sleep(max(0.0, batch_logs[-1]["next_at"] - clock()))
                    req_body = cand_mod.body(xs, batch["group"], batch["slots"])
                    v.require(
                        v.key([v.URL, req_body]) == batch["request"], "body drift"
                    )
                    log = {
                        "batch": batch["batch"],
                        "group": batch["group"],
                        "request": batch["request"],
                        "attempt": len(batch_logs) + 1,
                        "started": clock(),
                        "phases": {},
                    }
                    batch_logs.append(log)
                    state["logs"].append(log)
                    persist()

                    try:
                        rows = attempt(client, req_body, log, persist, clock)
                        if log.get("http") is not None and 200 <= log["http"] < 300:
                            answers = validate(rows, batch, xs, cand_mod=cand_mod)
                            v.require(
                                not (state["results"].keys() & answers.keys()),
                                "duplicate result",
                            )
                            state["results"].update(answers)
                            log["state"] = "success"
                    except (
                        httpx.HTTPError,
                        ValueError,
                        KeyError,
                        IndexError,
                        TypeError,
                    ) as exc:
                        log.update(
                            error=type(exc).__name__,
                            chain=exception_chain(exc),
                        )

                    log["state"] = decide(log, max_attempts=max_attempts)
                    log["delivery"] = delivery_status(log)
                    log["ended"] = clock()

                    if log["state"] == "retry":
                        delay = retry_delay(
                            log["attempt"], log.get("retry_after"), jitter
                        )
                        log.update(delay=delay, next_at=clock() + delay)
                    if log["state"] == "reconcile":
                        state["pause"] = "reconcile"
                    if log["state"] != "success":
                        log["failure"] = _failure_signature(log)
                        pause_after = plan["pause_after"]
                        if (
                            state["pause"] is None
                            and len(state["logs"]) >= pause_after
                            and all(
                                entry.get("failure") == log["failure"]
                                for entry in state["logs"][-pause_after:]
                            )
                        ):
                            state["pause"] = "consecutive " + log["failure"]

                    persist()
                    if state["pause"]:
                        return state
        return state


def replay_legacy_logs(call_dir: Path | None = None) -> dict[str, dict]:
    """Read-only offline replay of historical v2 call logs under old and new classifiers."""
    plan = v.read(candidate.rt.PLAN)
    call_dir = call_dir or (candidate.rt.OUT / "calls")
    summary = {}
    for group, req_hash in plan["requests"].items():
        logs = v.read(call_dir / f"{req_hash}.json")
        attempts_detail = []
        for entry in logs:
            attempts_detail.append(
                {
                    "attempt": entry["attempt"],
                    "http": entry.get("http"),
                    "error": entry.get("error"),
                    "delivery": delivery_status(entry),
                    "new_state": decide(entry, max_attempts=3),
                }
            )
        summary[group] = {
            "request": req_hash,
            "attempts": len(logs),
            "legacy_state": candidate.rt.recovery_state(logs),
            "new_final_state": decide(logs[-1], max_attempts=3),
            "final_delivery": delivery_status(logs[-1]),
            "attempt_trace": attempts_detail,
        }
    return summary
