import re
import unicodedata

from .fs_utils import check, digest


def name(row):
    filename = unicodedata.normalize("NFKC", row["文件名"])
    title = row.get("题名或里程") or filename.rsplit(".", 1)[0]
    code = row.get("主号") or row.get("页眉", "")
    report = re.search(
        r"([左右]洞).*?([ZK\d+]+)[~～-]([ZK\d+]+).*?(\d{4}-\d\d-\d\d)", filename
    )
    if report:
        side, a, b, date = report.groups()
        key = f"超前地质预报_{side}_{a}-{b}_{date}"
    elif filename.lower().endswith(".docx"):
        key = "DOCX_" + title
    else:
        code = re.sub(r"^([A-Z]+(?:\d{2,4})?/T|[A-Z]+)(?=\d)", r"\1-", code)
        if code.startswith("CN"):
            code = code.replace("CN-", "CN")
        key = code + "_" + title
    key = unicodedata.normalize("NFKC", key)
    key = re.sub(r"\(\d\)$|\[(发明|实用新型)\]", "", key)
    key = re.sub(r"(?<=[一-龥])\s+(?=[一-龥])", "", key)
    key = re.sub(r"[^\w.+]+", "-", key).strip("._- ")
    check(key, filename)
    if re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", key):
        key = "doc_" + key
    return (
        key
        if len(key) <= 53
        else key[:46].rstrip("._-") + "_" + digest(key.encode())[:6]
    )


def lineage(manifests):
    families = {}
    for m in manifests:
        match = re.fullmatch(r"((?!CN)[A-Z]+[\w.-]*?)-((?:19|20)\d\d)", m["code"])
        if match:
            family, year = match.groups()
            m.update(document_family=family, edition=year)
            families.setdefault(family, []).append(m)
    for group in families.values():
        group.sort(key=lambda m: m["edition"])
        for old, new in zip(group, group[1:]):
            if old["edition"] != new["edition"]:
                new["supersedes"] = old["doc_id"]
                old["superseded_by"] = new["doc_id"]
