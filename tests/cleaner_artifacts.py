"""Find complete saved processing runs without inferring the mode from warnings."""

import json


def saved_roots(base):
    roots = [
        root
        for root in (base, base / "v2")
        if any((root / stage).exists() for stage in ("m5", "m6", "m7"))
    ]
    if not roots:
        raise FileNotFoundError(f"Missing saved M5–M7 under {base}")
    return roots


def saved_mode(m5, keys):
    # Before mode isolation, V2 could also be stored at the flat legacy path.
    modes = set()
    for key in keys:
        log = json.loads((m5 / key / "cleaning_log.json").read_bytes())
        modes.add(log.get("cleaner_version", "legacy"))
    if len(modes) != 1 or not modes <= {"legacy", "v2"}:
        raise ValueError(f"Inconsistent or unknown cleaner versions at {m5}: {modes}")
    mode = modes.pop()
    if m5.parent.name == "v2" and mode != "v2":
        raise ValueError(f"Wrong cleaner version at {m5}")
    return mode
