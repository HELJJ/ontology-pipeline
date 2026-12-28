"""Exercise snapshot rejection on disposable SQLite files without operator data."""

import sqlite3
from contextlib import closing

import pytest

from scripts import phase3_snapshot as snap


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "original"
    root.mkdir()
    for name in snap.LAUNCH:
        (root / name).write_text(name, encoding="utf8")
    for name in snap.DBS:
        p = root / name
        p.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(p)) as db:
            if name == snap.LEDGER:
                db.executescript("""
                create table parse_tasks(status);
                create table jobs(job);
                create table preparations(status, artifacts, checksum);
                create table events(seq,batch,event);
                create table assets(pdf_path,document_id);
                create table candidates(archive_path,result_sha256);
                create table active_results(id);
                create table heads(id);
                create table batches(id);
                """)
            elif name == snap.BUILDS:
                db.execute("create table builds(id,snapshot)")
            else:
                db.execute("vacuum")
    return root


def test_offline_capture(source, tmp_path):
    dest = tmp_path / "dest"
    snap.capture(source, dest)
    with pytest.raises(FileExistsError):
        snap.capture(source, dest)
    (dest / "server.py").write_text("changed")
    with pytest.raises(ValueError, match="content changed"):
        snap.verify(dest)


def test_commit_during_copy(source, tmp_path, monkeypatch):
    copy = snap.shutil.copyfile

    def concurrent(src, dst):
        if src == source / "server.py":
            with closing(sqlite3.connect(source / snap.LEDGER)) as db, db:
                db.execute("insert into batches values(1)")
        return copy(src, dst)

    monkeypatch.setattr(snap.shutil, "copyfile", concurrent)
    dest = tmp_path / "dest"
    with pytest.raises(ValueError, match="concurrent commit"):
        snap.capture(source, dest)
    assert not (dest / "snapshot.json").exists()


def test_secret_and_running_task(source, tmp_path):
    with closing(sqlite3.connect(source / snap.LEDGER)) as db, db:
        db.execute("insert into parse_tasks values ('running')")
    with pytest.raises(ValueError, match="parse in progress"):
        snap.capture(source, tmp_path / "busy")
    (source / snap.APP / "unexpected.KEY").touch()
    with pytest.raises(ValueError, match="credential"):
        snap.capture(source, tmp_path / "key")
