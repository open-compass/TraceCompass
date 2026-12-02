"""Local cross-process ownership for one job, released by the operating system.

The launcher reserves both locks while preparing a subprocess. Its random token
invalidates children that have not acquired ownership when a newer launch wins.
Workers retain the execution lock until all job writes, including failures, end.
Lock files are permanent: unlinking an in-use lock would create a second owner.
"""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import time
from typing import Iterator
import uuid


LAUNCH_TOKEN_ENV = "TRAJECTORY_LAUNCH_TOKEN"
REFUSED_EXIT_CODE = 75


class ExecutionBusy(RuntimeError):
    """Another launcher or worker owns the job."""


class LaunchSuperseded(RuntimeError):
    """A newer launch replaced this child's pending launch token."""


@dataclass(frozen=True)
class LaunchReservation:
    token: str


@contextmanager
def _file_lock(path: Path, *, wait: bool = False) -> Iterator[None]:
    # Opening does not create the parent directory, and never truncates a lock.
    # Python descriptors are non-inheritable, so children cannot retain a
    # launcher's reservation after that launcher exits.
    with path.open("a+b", buffering=0) as stream:
        if os.name == "nt":
            import msvcrt

            # Windows permits a byte-range lock beyond EOF. Leaving the file
            # empty avoids competing initializers writing into a locked byte.
            stream.seek(0)
            while True:
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                    if not wait:
                        raise ExecutionBusy("This job already has a launcher or worker.") from None
                    time.sleep(0.02)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EAGAIN}:
                    raise
                raise ExecutionBusy("This job already has a launcher or worker.") from None
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def launch_reservation(job_dir: Path) -> Iterator[LaunchReservation]:
    """Reserve an existing workspace before modifying state or calling Popen.

    Pass ``reservation.token`` via ``LAUNCH_TOKEN_ENV`` to the subprocess, then
    leave this context immediately after Popen. The worker will wait for the
    launch lock and acquire execution ownership before it changes any job file.
    """
    job_dir = Path(job_dir)
    with _file_lock(job_dir / ".launch.lock"), _file_lock(job_dir / ".execution.lock"):
        token = uuid.uuid4().hex
        # Every reader also owns .launch.lock, so there are no partial readers.
        # A crash during this write rejects the pending child rather than letting
        # it proceed with a previous launch's credentials or state.
        (job_dir / ".launch-token").write_text(token, encoding="ascii")
        yield LaunchReservation(token)


@contextmanager
def worker_execution(job_dir: Path, launch_token: str | None = None) -> Iterator[None]:
    """Acquire exclusive execution, checking a launch token when supplied."""
    job_dir = Path(job_dir)
    with ExitStack() as ownership:
        with _file_lock(job_dir / ".launch.lock", wait=True):
            if launch_token is not None:
                try:
                    token = (job_dir / ".launch-token").read_text(encoding="ascii")
                except (OSError, UnicodeError):
                    token = None
                if token != launch_token:
                    raise LaunchSuperseded("This worker launch was replaced before it started.")
            ownership.enter_context(_file_lock(job_dir / ".execution.lock"))
        yield


def is_execution_active(job_dir: Path) -> bool:
    """Check an existing workspace without creating directories or changing state."""
    job_dir = Path(job_dir)
    if not job_dir.is_dir():
        return False
    try:
        with _file_lock(job_dir / ".launch.lock"), _file_lock(job_dir / ".execution.lock"):
            return False
    except ExecutionBusy:
        return True


@contextmanager
def execution_snapshot(job_dir: Path) -> Iterator[None]:
    """Keep a terminal workspace stable without invalidating launch tokens."""
    job_dir = Path(job_dir)
    with _file_lock(job_dir / ".launch.lock"), _file_lock(job_dir / ".execution.lock"):
        yield
