"""File exchange for isolated single-question sessions. No model or network access."""

import argparse
from copy import deepcopy
from pathlib import Path

from stage4.answer import digest, read, save, validate


def exchange(blind, folder, raw=None):
    packets = read(blind)
    if raw is None:
        folder.mkdir(parents=True, exist_ok=False)
    answers = []
    for i, packet in enumerate(packets, 1):
        if set(packet) != {"question", "top5"} or any(
            set(b) != {"id", "text", "file", "location"} for b in packet["top5"]
        ):
            raise ValueError("unexpected input fields")
        path = folder / f"{i:04}.json"
        if raw is None:
            save(path, packet)
        else:
            if read(path) != packet:
                raise ValueError("input changed")
            answer = read(folder / (digest(path) + ".answer.json"))
            validate(packet, deepcopy(answer))
            answers.append(answer)
    if raw is not None:
        save(raw, answers)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("blind", type=Path)
    p.add_argument("folder", type=Path)
    p.add_argument("--raw", type=Path)
    exchange(**vars(p.parse_args()))
