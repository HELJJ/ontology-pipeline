"""SSH-only TEI client for authorized 230 operators. Uses the standard library."""
import base64
import json
import math
from pathlib import Path
import subprocess

_REMOTE = """
import json, subprocess, sys, urllib.request as http
op, body = json.load(sys.stdin)
name, base, path = {
    "embed": ("ontology-bge-m3-tei", "http://10.13.14.230:8090", "/v1/embeddings"),
    "rerank": ("rag-stage2-rerank", "http://127.0.0.1:18091", "/rerank"),
}[op]
env = json.loads(subprocess.check_output(["docker","inspect",name]))[0]["Config"]["Env"]
key = next(x[8:] for x in env if x.startswith("API_KEY="))
class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None
client = http.build_opener(http.ProxyHandler({}), NoRedirect())
def call(route, payload=None):
    req = http.Request(base+route, payload,
        {"Authorization":"Bearer "+key, "Content-Type":"application/json"})
    with client.open(req, timeout=90) as r:
        return r.read()
if body is None:
    call("/health")
    sys.stdout.buffer.write(call("/info"))
else:
    sys.stdout.buffer.write(call(path, json.dumps(body).encode()))
"""


def request(op, body=None):
    code = base64.b64encode(_REMOTE.encode()).decode()
    result = subprocess.run([
        "ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
        "-i", str(Path.home()/".ssh"/"id_ed25519_codex"), "root@10.13.14.230",
        f"""python3 -c "import base64; exec(base64.b64decode('{code}'))" """
    ], input=json.dumps([op, body]).encode(), stdout=subprocess.PIPE, check=True, timeout=110)
    return json.loads(result.stdout)


def embed(texts):
    data = request("embed", {"model": "BAAI/bge-m3", "input": texts})["data"]
    return [row["embedding"] for row in sorted(data, key=lambda x: x["index"])]


def rerank(query, texts):
    return request("rerank", {"query": query, "texts": texts, "truncate": False,
                              "return_text": False, "raw_scores": False})


if __name__ == "__main__":
    for op in ("embed", "rerank"):
        print(request(op))
    query = "如何判断苹果已经成熟？"
    texts = ["地铁早上六点开始运营。", "成熟的苹果果皮转色，散发果香，果肉甜脆。", "苹果树冬季需要修剪枝条。"]
    vectors = embed([query, *texts])
    norms = [math.hypot(*v) for v in vectors]
    assert len(vectors) == 4 and all(len(v) == 1024 for v in vectors)
    scores = [sum(a*b for a, b in zip(vectors[0], v))/(norms[0]*n)
              for v, n in zip(vectors[1:], norms[1:])]
    ranks = rerank(query, texts)
    print("dim", len(vectors[0]), "norm", norms, "cos", scores, "rerank", ranks)
    assert scores.index(max(scores)) == ranks[0]["index"] == 1
