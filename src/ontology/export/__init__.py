"""Private staging only. O8 owns any publication and access decisions."""

import os
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from pyoxigraph import DefaultGraph, RdfFormat, Triple, parse, serialize

from ..builds import Builds, matches_identity, validate
from ..contracts import STAGES, Context, Export, ExportFile, Handler, validation_status
from ..release import require
from .graph import VERSION, graph

__all__ = ["VERSION", "make_handler", "verify_export"]

FORMATS = {
    "ontology.owl": RdfFormat.RDF_XML,
    "ontology.ttl": RdfFormat.TURTLE,
    "ontology.jsonld": RdfFormat.JSON_LD,
}


def _check(context):
    require(
        context.stage == context.request.target == "export"
        and tuple(step.stage for step in context.previous) == STAGES[:-1]
        and validation_status(context.previous) == "passed",
        "export requires successful validation",
    )
    require(
        matches_identity(context.build_id, context.request, context.materials),
        "wrong build",
    )
    for index, step in enumerate(context.previous):
        validate(
            context.model_copy(
                update={"stage": step.stage, "previous": context.previous[:index]}
            ),
            step,
        )


def _roundtrip(data, fmt, triples):
    actual = set()
    for quad in parse(data, format=fmt):
        if quad.graph_name != DefaultGraph():
            raise ValueError("unexpected named graph")
        actual.add(Triple(quad.subject, quad.predicate, quad.object))
    if actual != triples:
        raise ValueError("export graph mismatch")


def _manifest(folder, blobs, evidence):
    return Export(
        stage="export",
        schema_version="1.0",
        items=tuple(
            ExportFile(
                id=name,
                media_type=fmt.media_type,
                uri=(folder / name).as_uri(),
                sha256=sha256(blobs[name]).hexdigest(),
                size=len(blobs[name]),
                evidence=evidence,
            )
            for name, fmt in FORMATS.items()
        ),
    )


def _folder(root, key):
    folder = Path(root).resolve() / key
    require(folder.resolve() == folder, "redirected staging directory")
    return folder


def _read(folder, manifest, triples, refs):
    require(folder.resolve(strict=True) == folder, "redirected directory")
    blobs = {}
    for name in FORMATS:
        path = folder / name
        require(path.resolve(strict=True) == path and path.is_file(), "redirected file")
        blobs[name] = path.read_bytes()
    # Verify bytes and controlled URIs before parsing. Never dereference manifest URIs.
    if _manifest(folder, blobs, refs) != manifest:
        raise ValueError("export manifest mismatch")
    for name, data in blobs.items():
        _roundtrip(data, FORMATS[name], triples)
    return blobs


def make_handler(jobs: Builds, root: Path) -> Handler:
    """Register with the same O1 Builds instance and a private staging root."""
    root = Path(root).resolve()

    def handle(context: Context, progress):
        _check(context)
        key = context.build_id
        require(jobs.results(key) == context.previous, "uncommitted input")
        progress(10)
        triples, refs = graph(context)
        ordered = sorted(triples, key=str)
        blobs = {}
        for index, (name, fmt) in enumerate(FORMATS.items()):
            blobs[name] = serialize(ordered, format=fmt)
            _roundtrip(blobs[name], fmt, triples)
            progress(30 + 20 * index)

        folder = _folder(root, key)
        manifest = _manifest(folder, blobs, refs)
        if not folder.exists():
            root.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=root) as tmp:
                for name, data in blobs.items():
                    (Path(tmp) / name).write_bytes(data)
                require(jobs.results(key) == context.previous, "changed build")
                try:
                    os.rename(tmp, folder)
                except FileExistsError:
                    pass  # Concurrent retry must match the same manifest below.
        _read(folder, manifest, triples, refs)
        progress(99)
        return manifest

    return handle


def verify_export(jobs: Builds, root: Path, build_id: str) -> dict[str, bytes]:
    """Return verified bytes from a committed, still released build."""
    state = jobs.status(build_id)
    require(
        state.status == "succeeded" and state.completed == STAGES, "incomplete export"
    )
    outputs = jobs.results(build_id)
    context = Context(
        schema_version="1.0",
        stage="export",
        build_id=build_id,
        request=state.request,
        materials=jobs.materials(build_id),
        previous=outputs[:-1],
    )
    _check(context)
    blobs = _read(_folder(root, build_id), outputs[-1], *graph(context))
    require(jobs.results(build_id) == outputs, "changed build")
    return blobs
