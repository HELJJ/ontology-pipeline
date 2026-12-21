"""Copy only registered PDF evidence into an independent runtime."""

from pathlib import Path
import json, shutil, sys
from hashlib import sha256

app, src, bench = (Path(p).resolve() for p in sys.argv[1:4])
names = set()
for trial in src.glob("*/m1.json"):
    root = trial.parent
    rows = []
    for d in json.loads(trial.read_bytes())["documents"]:
        k = d["sha256"]
        if not (root / "m3" / k / "result.zip").is_file():
            continue
        pdf = next(
            Path(s["path"])
            for s in d["sources"]
            if Path(s["path"]).is_file()
            and sha256(Path(s["path"]).read_bytes()).hexdigest() == k
        )
        names.add(pdf.name)
        dest = app / "trials" / root.name
        for folder in ["m3", "v2/m5", "v2/m6", "v2/m7"]:
            if (root / folder / k).is_dir():
                shutil.copytree(
                    root / folder / k, dest / folder / k, dirs_exist_ok=True
                )
        to = dest / "pdf" / pdf.name
        to.parent.mkdir(exist_ok=True)
        shutil.copy2(pdf, to)
        d["sources"] = [dict(d["sources"][0], path=str(to))]
        rows.append(d)
    if rows:
        (dest / "m1.json").write_text(json.dumps(dict(documents=rows)))
for p in bench.glob("runs/*/docling/meta.json"):
    if json.loads(p.read_bytes()).get("file_name") not in names:
        continue
    for f in [
        "docling/meta.json",
        "docling/output.json",
        "mineru/meta.json",
        "mineru/structured_content.json",
        "mineru/middle_json.json",
    ]:
        a = p.parent.parent / f
        if a.exists():
            target = app / "bench" / a.relative_to(bench)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(a, target)
