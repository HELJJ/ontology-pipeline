#!/usr/bin/env bash
# 230, no network, no credentials. Each invocation uses fresh private output.
set -euo pipefail
umask 077
if [[ ${1:-} != --offline ]]; then
    exec unshare -n bash "$0" --offline
fi
cd "$(dirname "$0")/.."
R=/root/o3-codex-69f4
D=/root/light137-e1329.sAvhlWBT
BASE=/root/o3-fix-81aa
export PATH="$R/env/bin:$PATH"
export O2_TRANSCRIPT="$D" O2_REVIEW="$D/pilot" O2_SNAPSHOT="$D/evidence" O3_LITE="$D" O3_HISTORY="$R"
T=$(mktemp -d "$BASE/recheck.XXXXXXXX")
echo "$T"
C="$BASE/cache-v21"
python -m pytest -q tests/test_o2*.py tests/test_o3*.py | tee "$T/tests.log"
ruff check --target-version py310 src/ontology/o3*.py scripts/o3_*.py tests/test_o3*.py | tee "$T/lint.log"
blocked() {
    local name=$1 code=0
    shift
    python -m scripts.o3_run "$D" "$T/$name" --private "$T/held-$name" --cache "$C" "$@" >"$T/$name.log" 2>&1 || code=$?
    echo "exit=$code" >>"$T/$name.log"
    test "$code" = 2
}
blocked formal
grep -q "missing independently pinned" "$T/formal.log"
blocked unauthorized --isolated --live
grep -q "isolated online forbidden" "$T/unauthorized.log"
for name in guide four repeat; do
    flags=()
    if [[ "$name" != guide ]]; then flags=(--all); fi
    python -m scripts.o3_run "$D" "$T/$name" --private "$T/held-$name" --cache "$C" --isolated --history "$R" "${flags[@]}" >"$T/$name.log"
    python -m scripts.o3_receipt "$T/$name/../$name/isolated" --cache "$C" --private "$T/held-$name/isolated" >"$T/$name.rec"
    sha256sum "$T/$name/isolated/o3_manifest.json"
done
cmp "$T/four/isolated/o3_manifest.json" "$T/repeat/isolated/o3_manifest.json"
python - "$T" <<'PY'
import json,sys
from pathlib import Path
root=Path(sys.argv[1])
for name in ("guide","four"):
    report=json.loads((root/(name+".rec")).read_bytes())
    assert report["failed_batches"]==report["replay_usage"]["responses"]==0
    assert report["reserve_state"]=="not_provided"
    print(name,{k:report[k] for k in ("generated","blocked","passed","failed_batches","gaps","pairs","reserve_state")})
PY
