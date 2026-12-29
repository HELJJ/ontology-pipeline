"""Replay the offline OCR and HTML edits on fresh parent objects."""

import re


def transform(middle, view, sha, parent, cover):
    audit = {"parent": parent, "source": sha, "edits": []}
    if cover["pdf"] != sha:
        raise ValueError("cover source")
    audit["cover"] = cover["image"]
    ((points, text, score),) = [
        line
        for line in cover["lines"]
        if line[1].endswith("地方标准") and line[2] > 0.95
    ]
    w, h = cover["size"]
    xs, ys = zip(*points)
    box = [min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h]
    for d in [middle, view]:
        d["metadata"]["producer"]["version"] += "+offline.rapidocr1.4.4"
        d["extensions"]["offline_parent"] = parent
    for i, (mp, sp) in enumerate(zip(middle["pages"], view["pages"], strict=True)):
        ms, ss = mp.get("blocks", []), sp["blocks"]
        for j, (m, s) in enumerate(zip(ms, ss, strict=True)):
            if (
                i == 0
                and s["content"].replace(" ", "").endswith("标准")
                and box[1] < s["bbox"][3]
                and box[3] > s["bbox"][1]
            ):
                audit["edits"].append([i + 1, j, s["content"], text, score, box])
                s["content"] = text
                m["content"] = [{"type": "text", "content": text}]
                m["bbox"] = s["bbox"] = box
            if s["type"] == "table" and s["content"].strip().startswith("|"):
                (body,) = [
                    v["content"] for v in m["content"] if v["type"] == "table_body"
                ]
                if not body.startswith("<table"):
                    raise ValueError("missing table body")
                audit["edits"].append([i + 1, j, "render original HTML"])
                s["content"] = body
        # A rotated appendix with a misplaced introductory sentence before its title.
        for j, s in enumerate(ss):
            if (
                s["type"] == "paragraph_title"
                and re.fullmatch(r"附录\s*[A-Z]", s["content"])
                and j
                and ss[j - 1]["type"] == "text"
                and ss[j - 1]["bbox"][1] > s["bbox"][3]
            ):
                k = j
                while (
                    k < len(ss)
                    and ss[k]["type"] in {"text", "paragraph_title"}
                    and ss[k]["bbox"][3] < ss[j - 1]["bbox"][1]
                ):
                    k += 1
                audit["edits"].append([i + 1, j - 1, "move before", k])
                for blocks in [ms, ss]:
                    blocks.insert(k - 1, blocks.pop(j - 1))
    return audit
