"""Offline unit tests for serial O3 queue, telemetry sanitization, backoff, and legacy log replay."""

import json
from email.utils import formatdate

import httpx
import pytest

from scripts import o3_candidate as cand
from scripts import o3_queue as q

v = cand.v
rt = cand.rt


@pytest.fixture
def cached_inputs(monkeypatch):
    if not (rt.OUT / "all.jsonl").exists() or not (v.OUT / "sample.jsonl").exists():
        pytest.skip("local caches absent")

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected upstream access")

    monkeypatch.setattr(v, "load", forbidden)
    return cand.load_cached_inputs()


def _valid_row(n: int, xs: dict[int, dict]) -> dict:
    """Construct a schema- and rule-valid synthetic candidate row for offline transport tests."""
    x = xs[n]
    m = cand.annotate(x)
    g = x["group"]
    if g == "时效":
        return {
            "n": n,
            "target": m["目标"],
            "question": "规定仰拱衬砌横向施工缝与填充混凝土横向施工缝宜错开设置的标准是否仍然现行？",
            "anchor": "仰拱衬砌横向施工缝",
            "answer": "unknown",
        }
    if n == 54:
        return {
            "n": 54,
            "target": m["目标"],
            "question": "钢筋表面应满足什么状态要求？",
            "anchor": "钢筋表面",
            "answer": "无削弱钢筋截面伤痕、无污染、无锈蚀",
        }
    if n == 59:
        return {
            "n": 59,
            "target": m["目标"],
            "question": "预埋件钢筋应如何防止发生偏位？",
            "anchor": "预埋件钢筋",
            "answer": "预埋准确，固定牢固",
        }
    if n == 58:
        return {
            "n": 58,
            "target": m["目标"],
            "question": "仰拱预留钢筋应与什么连接？",
            "anchor": "仰拱预留钢筋",
            "answer": "拱墙钢筋",
        }
    if n == 76:
        return {
            "n": 76,
            "target": m["目标"],
            "question": "仰拱和底板施工前清除哪些杂物？",
            "anchor": "仰拱和底板",
            "answer": "底面虚渣、积水、淤泥等杂物",
        }
    if n == 114:
        return {
            "n": 114,
            "target": m["目标"],
            "question": "拆除预留洞室模板时防止什么？",
            "anchor": "预留洞室模板",
            "answer": "混凝土损坏",
        }
    if n == 103:
        return {
            "n": 103,
            "target": m["目标"],
            "question": "拱墙衬砌台车宜采用哪些装置？",
            "anchor": "台车",
            "answer": "分仓布料系统、软搭接装置和智能化端头模板",
        }
    if n == 77:
        return {
            "n": 77,
            "target": m["目标"],
            "question": "仰拱混凝土浇筑宜采用什么设备？",
            "anchor": "混凝土浇筑",
            "answer": "自行式液压仰拱栈桥及整体弧形模板",
        }
    if n == 56:
        return {
            "n": 56,
            "target": m["目标"],
            "question": "环向受力钢筋的搭接采用焊接时焊缝应满足哪个规范要求？",
            "anchor": "环向受力钢筋的搭接",
            "answer": "《公路隧道施工技术规范》JTG/T 3660 要求",
        }
    # Use the real v2 or v1 passing question/answer for remaining slots where available,
    # or simple verbatim clause query for equipment slots.
    if n in (45, 46, 79, 115):
        v1_rows = {
            r["n"]: r
            for logs in (
                v.ask("设备", {k: xs[k]["evidence"] for k in xs}, None, v.OUT),
            )
            for r in logs[-1]["rows"]
        }
        return {
            "n": n,
            "target": m["目标"],
            "question": v1_rows[n]["question"],
            "anchor": v1_rows[n]["anchor"],
            "answer": v1_rows[n]["answer"],
        }
    return {
        "n": n,
        "target": m["目标"],
        "question": x["question"],
        "anchor": x["anchor"],
        "answer": x["expected_answer"],
    }


def _ok_response(
    rows: list[dict],
    *,
    resp_id: str = "chatcmpl-1234567890abcdef",
    req_id: str = "secret-req-trace-999",
    finish_reason: str = "stop",
    raw_content: str | None = None,
) -> httpx.Response:
    content = (
        raw_content
        if raw_content is not None
        else json.dumps({"rows": rows}, ensure_ascii=False)
    )
    return httpx.Response(
        200,
        headers={"x-request-id": req_id},
        json={
            "id": resp_id,
            "model": v.MODEL,
            "usage": {
                "prompt_tokens": 200,
                "completion_tokens": 80,
                "total_tokens": 280,
                "prompt_cache_hit_tokens": 128,
                "prompt_cache_miss_tokens": 72,
                "prompt_tokens_details": {"cached_tokens": 128},
            },
            "choices": [
                {"finish_reason": finish_reason, "message": {"content": content}}
            ],
        },
    )


def _fake_clock(start: float = 1000.0):
    t = [start]

    def clock() -> float:
        t[0] += 0.1
        return round(t[0], 3)

    return t, clock


def test_full_20_batch_success_and_idempotent_resume(cached_inputs, tmp_path):
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        payload = json.loads(request.content.decode("utf8"))
        user_data = json.loads(payload["messages"][1]["content"])
        ns = [item["n"] for item in user_data["片段"]]
        return _ok_response([_valid_row(n, cached_inputs) for n in ns])

    _, clock = _fake_clock()
    transport = httpx.MockTransport(handler)
    state = q.run(tmp_path, cached_inputs, transport, clock=clock, sleep=lambda _: None)

    assert len(sent) == 20
    assert state["pause"] is None
    assert len(state["results"]) == 31
    assert all(not item["errors"] for item in state["results"].values())
    assert all(log["delivery"] == "responded_ok" for log in state["logs"])

    # Check telemetry sanitization on disk.
    raw_text = (tmp_path / "checkpoint.json").read_text("utf8")
    assert "secret-req-trace-999" not in raw_text
    assert "Authorization" not in raw_text
    assert "prompt_tokens_details" not in raw_text
    assert all(
        "trace_hash" in log and log["id"] == "chatcmpl-1234567890abcdef"
        for log in state["logs"]
    )

    # Re-running against same checkpoint sends zero requests.
    state2 = q.run(
        tmp_path, cached_inputs, transport, clock=clock, sleep=lambda _: None
    )
    assert len(sent) == 20
    assert state2 == state


def test_retry_backoff_2s_6s_jitter_and_retry_after(cached_inputs, tmp_path):
    now_box, clock = _fake_clock(2000.0)
    sleeps = []

    def fake_sleep(sec: float) -> None:
        sleeps.append(round(sec, 3))
        now_box[0] += sec

    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        payload = json.loads(request.content.decode("utf8"))
        ns = [
            item["n"] for item in json.loads(payload["messages"][1]["content"])["片段"]
        ]
        # Batch 1: 2x HTTP 503 with invalid Retry-After (falls back to 2s+jitter and 6s+jitter), then 200.
        if ns == [44, 77] and calls[0] == 1:
            return httpx.Response(503, headers={"retry-after": "not-a-date"})
        if ns == [44, 77] and calls[0] == 2:
            return httpx.Response(503)
        # Batch 2: HTTP 429 with numeric Retry-After: 9, then HTTP 429 with HTTP-date (+11s), then 200.
        if ns == [43, 60] and calls[0] == 4:
            return httpx.Response(429, headers={"retry-after": "9"})
        if ns == [43, 60] and calls[0] == 5:
            future_date = formatdate(now_box[0] + 11.2, usegmt=True)
            return httpx.Response(429, headers={"retry-after": future_date})
        return _ok_response([_valid_row(n, cached_inputs) for n in ns])

    state = q.run(
        tmp_path,
        cached_inputs,
        httpx.MockTransport(handler),
        clock=clock,
        sleep=fake_sleep,
        jitter=lambda: 0.25,
    )
    assert state["pause"] is None
    assert len(state["results"]) == 31
    # Verify 2s+0.25, 6s+0.25 for batch 1; 9s and ~11s HTTP-date for batch 2.
    assert sleeps[0] == pytest.approx(2.25, abs=0.2)
    assert sleeps[1] == pytest.approx(6.25, abs=0.2)
    assert sleeps[2] == pytest.approx(9.0, abs=0.2)
    assert 9.5 <= sleeps[3] <= 12.0
    # Malformed retry-after must be recorded as None, not silently zeroed.
    assert state["logs"][0]["retry_after"] is None
    assert state["logs"][3]["retry_after"] == 9.0


def test_exhausted_and_consecutive_failure_pause(cached_inputs, tmp_path):
    calls = [0]

    def handler(_request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        return httpx.Response(503)

    _, clock = _fake_clock()
    transport = httpx.MockTransport(handler)
    state = q.run(
        tmp_path,
        cached_inputs,
        transport,
        clock=clock,
        sleep=lambda _: None,
        jitter=lambda: 0.1,
    )

    assert calls[0] == 3
    assert [log["state"] for log in state["logs"]] == ["retry", "retry", "exhausted"]
    assert state["pause"] == "consecutive 503"
    # Re-running while paused sends zero requests and preserves original key.
    state2 = q.run(
        tmp_path, cached_inputs, transport, clock=clock, sleep=lambda _: None
    )
    assert calls[0] == 3
    assert state2["key"] == state["key"]


def test_interrupted_and_reconcile_pause_without_new_key(cached_inputs, tmp_path):
    plan = cand.manifest(cached_inputs)
    # 1) Simulate process crash right after pre-send atomic persist -> interrupted.
    interrupted_dir = tmp_path / "interrupted"
    interrupted_dir.mkdir()
    q.atomic_write(
        interrupted_dir / "checkpoint.json",
        {
            "key": plan["key"],
            "logs": [
                {
                    "batch": 1,
                    "group": "工序",
                    "request": plan["batches"][0]["request"],
                    "attempt": 1,
                    "started": 1000.0,
                    "phases": {},
                }
            ],
            "results": {},
            "pause": None,
        },
    )
    calls = [0]

    def fail_if_called(_request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        raise AssertionError("must not send when interrupted")

    state = q.run(interrupted_dir, cached_inputs, httpx.MockTransport(fail_if_called))
    assert calls[0] == 0
    assert state["pause"] == "interrupted"
    assert state["logs"][0]["delivery"] == "unknown"
    assert state["key"] == plan["key"]

    # 2) Simulate write_started + RemoteProtocolError -> written_unknown + reconcile pause.
    reconcile_dir = tmp_path / "reconcile"

    def drop_after_write(request: httpx.Request) -> httpx.Response:
        trace = request.extensions.get("trace")
        if trace:
            trace("http11.connect_tcp.complete", {})
            trace("http11.send_request_body.started", {})
        raise httpx.RemoteProtocolError("server disconnected with secret=xyz")

    _, clock = _fake_clock()
    state_r = q.run(
        reconcile_dir,
        cached_inputs,
        httpx.MockTransport(drop_after_write),
        clock=clock,
        sleep=lambda _: None,
    )
    assert len(state_r["logs"]) == 1
    log0 = state_r["logs"][0]
    assert log0["state"] == "reconcile"
    assert log0["delivery"] == "written_unknown"
    assert log0["chain"] == ["RemoteProtocolError"]
    assert state_r["pause"] == "reconcile"
    assert "secret=xyz" not in (reconcile_dir / "checkpoint.json").read_text("utf8")

    # Resuming a reconcile-paused queue must send zero requests.
    q.run(reconcile_dir, cached_inputs, httpx.MockTransport(fail_if_called))
    assert calls[0] == 0


def test_pre_send_connect_error_retries_and_parse_or_validation_never_retries(
    cached_inputs, tmp_path
):
    calls = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls[0] += 1
        payload = json.loads(request.content.decode("utf8"))
        ns = [
            item["n"] for item in json.loads(payload["messages"][1]["content"])["片段"]
        ]
        if ns == [44, 77] and calls[0] == 1:
            trace = request.extensions.get("trace")
            if trace:
                trace("http11.connect_tcp.started", {})
                trace("http11.connect_tcp.failed", {})
            raise httpx.ConnectError("refused")
        if ns == [43, 60]:
            # HTTP 200 with truncated output -> parse_failed, no retry.
            return _ok_response([], finish_reason="length")
        if ns == [76]:
            # Valid JSON but business rejection (added modality 应) -> success, no retry.
            return _ok_response(
                [
                    {
                        "n": 76,
                        "target": "仰拱和底板",
                        "question": "仰拱和底板施工前应清除哪些杂物？",
                        "anchor": "仰拱和底板",
                        "answer": "底面虚渣、积水、淤泥等杂物",
                    }
                ]
            )
        return _ok_response([_valid_row(n, cached_inputs) for n in ns])

    _, clock = _fake_clock()
    state = q.run(
        tmp_path,
        cached_inputs,
        httpx.MockTransport(handler),
        clock=clock,
        sleep=lambda _: None,
        jitter=lambda: 0.1,
    )
    # 20 batches + 1 ConnectError retry = 21 total calls (0 retries on parse_failed or modality reject).
    assert calls[0] == 21
    b1_logs = [entry for entry in state["logs"] if entry["batch"] == 1]
    assert [entry["delivery"] for entry in b1_logs] == ["not_sent", "responded_ok"]
    assert [entry["state"] for entry in b1_logs] == ["retry", "success"]

    b2_logs = [entry for entry in state["logs"] if entry["batch"] == 2]
    assert len(b2_logs) == 1
    assert b2_logs[0]["delivery"] == "responded_parse_failed"
    assert b2_logs[0]["state"] == "parse_failed"

    b20_logs = [entry for entry in state["logs"] if entry["batch"] == 20]
    assert len(b20_logs) == 1
    assert b20_logs[0]["state"] == "success"
    assert "modality" in state["results"]["76"]["errors"]


def test_checkpoint_key_drift_rejected(cached_inputs, tmp_path):
    q.atomic_write(
        tmp_path / "checkpoint.json",
        {"key": "wrong-key", "logs": [], "results": {}, "pause": None},
    )
    with pytest.raises(ValueError, match="checkpoint drift"):
        q.run(
            tmp_path, cached_inputs, httpx.MockTransport(lambda _: httpx.Response(200))
        )


def test_replay_real_v2_legacy_logs(cached_inputs):
    replayed = q.replay_legacy_logs()
    assert len(replayed) == 7
    assert replayed["设备"]["legacy_state"] == "exhausted"
    assert replayed["设备"]["final_delivery"] == "unknown"
    assert replayed["设备"]["new_final_state"] == "reconcile"
    assert replayed["设备"]["attempts"] == 3
    for group in ("工序", "材料", "风险", "条件限值", "来源时效", "时效"):
        assert replayed[group]["legacy_state"] == "completed"
        assert replayed[group]["new_final_state"] == "success"
        assert replayed[group]["final_delivery"] == "responded_ok"
    # Earlier disconnect attempts in 工序/材料 without trace show unknown delivery -> reconcile.
    assert replayed["工序"]["attempt_trace"][0]["delivery"] == "unknown"
    assert replayed["材料"]["attempt_trace"][0]["delivery"] == "unknown"


def test_http_200_mid_body_remote_protocol_error_triggers_reconcile(
    cached_inputs, tmp_path
):
    """Post-HTTP-200 body stream drop must be classified as responded_body_truncated + reconcile."""

    class DroppingStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b'{"choices":[{"message":{"content":"partial'
            raise httpx.RemoteProtocolError("peer closed mid body")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=DroppingStream())

    _, clock = _fake_clock()
    state = q.run(
        tmp_path,
        cached_inputs,
        httpx.MockTransport(handler),
        clock=clock,
        sleep=lambda _: None,
    )
    assert len(state["logs"]) == 1
    log0 = state["logs"][0]
    assert log0["http"] == 200
    assert log0["delivery"] == "responded_body_truncated"
    assert log0["state"] == "reconcile"
    assert state["pause"] == "reconcile"
