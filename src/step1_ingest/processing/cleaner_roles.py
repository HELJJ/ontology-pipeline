"""Cross-page observations. Never rewrite printed_candidates or continuation links."""

import re
from collections import defaultdict

from src.common.schemas import Block, Document

_MARKER = re.compile(r"[（(]?\s*(上接|下转)\s*第\s*(\d+)\s*页\s*[)）]?")
_NUMBER = re.compile(r"[—-]?\s*(\d{1,8})\s*[—-]?")


def _edge(block: Block):
    box = block.evidence.bbox
    if box:
        if box[3] <= 0.13:
            return "top"
        if box[1] >= 0.87:
            return "bottom"
    return None


def roles(doc: Document) -> dict:
    bands = defaultdict(set)
    numbers = defaultdict(set)
    markers = defaultdict(list)
    observations = {}
    for page in doc.pages:
        i = page.page_idx
        for b in page.blocks:
            s = b.content.strip()
            edge = _edge(b)
            key = i, b.evidence.block_idx
            marker = _MARKER.fullmatch(s)
            num = _NUMBER.fullmatch(s)
            if marker:
                markers[i, marker[1]].append(marker[2])
                observations[key] = (
                    "navigation",
                    0.99,
                    {"direction": marker[1], "target": marker[2]},
                )
            elif num and (edge or b.type == "page_number"):
                numbers[i].add(int(num[1]))
                observations[key] = ("isolated_number", 0.4, {"printed": num[1]})
            elif edge and s and len(s) <= 80 and b.type in {"header", "footer", "text"}:
                signature = edge, re.sub(r"\s+", "", s)
                bands[signature].add(i)
                observations[key] = (b.type, 0.8, {"band": signature})
            elif num:
                observations[key] = ("isolated_number", 0.3, {"printed": num[1]})
            else:
                observations[key] = (b.type, 0.8, {})
    for (i, j), (role, confidence, facts) in observations.items():
        b = doc.pages[i].blocks[j]
        if "band" in facts:
            edge, s = facts.pop("band")
            pages = bands[edge, s]
            if len(pages) > 1:
                role, confidence = "repeated_" + edge, 0.97
                facts["page_count"] = len(pages)
        elif role == "isolated_number" and (_edge(b) or b.type == "page_number"):
            value = facts["printed"]
            n = int(value)
            links = [i + k for k in (-1, 1) if n + k in numbers.get(i + k, ())]
            if links:
                role, confidence = "page_chain", 0.98
                facts["adjacent_page_indices"] = links
            else:
                # Paired reciprocal markers on consecutive physical pages can
                # corroborate reversed OCR digits without altering evidence.
                for left in (i - 1, i):
                    down, up = (
                        markers.get((left, "下转"), []),
                        markers.get((left + 1, "上接"), []),
                    )
                    if len(down) == len(up) == 1:
                        pair = [up[0], down[0]]
                        if all(
                            any(
                                str(x) in {v, v[::-1]}
                                for x in numbers.get(left + k, ())
                            )
                            for k, v in enumerate(pair)
                        ):
                            target = pair[i - left]
                            if value in {target, target[::-1]}:
                                role, confidence = "navigation_page_candidate", 0.9
                                facts["suggested_printed"] = target
                                facts["marker_pages"] = [left, left + 1]
                                break
        observations[i, j] = role, confidence, facts
    # A marker-supported suggestion can corroborate an adjacent raw number,
    # but cannot propagate further or create a missing printed page.
    for (i, j), (role, _, facts) in observations.items():
        if role == "isolated_number" and doc.pages[i].blocks[j].type == "page_number":
            linked = [
                p
                for p in (i - 1, i + 1)
                if 0 <= p < len(doc.pages)
                and any(
                    observations[p, b.evidence.block_idx][2].get("suggested_printed")
                    == str(int(facts["printed"]) + p - i)
                    for b in doc.pages[p].blocks
                )
            ]
            if linked:
                facts["adjacent_page_indices"] = linked
                observations[i, j] = "navigation_supported_page", 0.85, facts
    return observations
