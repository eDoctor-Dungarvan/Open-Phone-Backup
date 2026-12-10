from __future__ import annotations

from pathlib import Path

from openphonebackup.backends.fake import FakePhone
from openphonebackup.core.job import Job, JobOptions
from openphonebackup.core.transfer import Control, JobPaused, TransferEvents


class Recorder(TransferEvents):
    def __init__(self) -> None:
        self.issues: list[str] = []
        self.copied: list[int] = []
        self.last = None

    def progress(self, p) -> None:
        self.last = p

    def issue(self, text: str) -> None:
        self.issues.append(text)

    def file_copied(self, fid: int, dest_path: str) -> None:
        self.copied.append(fid)


def new_job(phone: FakePhone, out: Path, rules, options: JobOptions | None = None) -> Job:
    be = phone.open()
    job = Job.create(out, be.info(), be.kind, rules, ticket="1", customer="Test Customer")
    job.scan(be)
    job.start(options or JobOptions())
    return job


def run_to_end(job: Job, phone: FakePhone, max_pauses: int = 20, exiftool=None,
               stall_seconds: float = 0.5, on_pause=None) -> list[JobPaused]:
    """Run the transfer; on every pause, replug the phone and continue."""
    pauses: list[JobPaused] = []
    events = Recorder()
    while True:
        if not phone.connected:
            phone.replug()
        be = phone.open()
        try:
            job.transfer(be, Control(), events, exiftool=exiftool, stall_seconds=stall_seconds,
                         reconnect=phone.open)
            return pauses
        except JobPaused as p:
            pauses.append(p)
            if on_pause:
                on_pause(p)
            if len(pauses) > max_pauses:
                raise
        finally:
            be.close()


def manifest(job: Job) -> list[tuple]:
    rows = job.store.query(
        "SELECT storage, remote_path, status, dest_relpath, sha256 FROM file "
        "WHERE status != 'excluded' ORDER BY storage, remote_path")
    return [tuple(r) for r in rows]


def assert_all_done(job: Job) -> None:
    counts = job.store.count_by_status()
    assert counts.get("pending", 0) == 0, counts
    assert counts.get("copying", 0) == 0, counts
    assert counts.get("copied", 0) == 0, counts
    for r in job.store.query("SELECT dest_relpath, sha256, size FROM file WHERE status = 'verified'"):
        p = job.folder / Path(*r["dest_relpath"].split("/"))
        assert p.exists(), p
        assert p.stat().st_size == r["size"]
