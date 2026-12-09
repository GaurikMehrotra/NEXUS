"""Job worker: claims jobs, runs their handlers, renews leases, records the outcome."""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from uuid import UUID, uuid4

from app.core.logging import get_logger
from app.db.engine import SessionFactory
from app.jobs.queue import ClaimedJob, JobQueue

_log = get_logger("nexus.worker")


class JobError(Exception):
    """A handler failure with a safe, content-free code (stored in ``jobs.last_error``)."""

    def __init__(self, code: str, message: str = "", *, retryable: bool = True) -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class JobContext:
    job: ClaimedJob
    sessions: SessionFactory
    worker_id: str

    @property
    def org_id(self) -> UUID:
        if self.job.org_id is None:
            raise JobError("missing_org", "the job has no organization", retryable=False)
        return self.job.org_id


Handler = Callable[[JobContext], Awaitable[None]]


def new_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex[:6]}"


class Worker:
    def __init__(
        self,
        queue: JobQueue,
        sessions: SessionFactory,
        handlers: Mapping[str, Handler],
        *,
        worker_id: str | None = None,
        lease_seconds: int = 120,
        poll_interval: float = 2.0,
    ) -> None:
        self._queue = queue
        self._sessions = sessions
        self._handlers = dict(handlers)
        self.worker_id = worker_id or new_worker_id()
        self._lease = lease_seconds
        self._poll = poll_interval

    async def run_once(self) -> bool:
        """Claim and run one job. Returns False when nothing was runnable."""
        job = await self._queue.claim(
            self.worker_id, lease_seconds=self._lease, kinds=list(self._handlers)
        )
        if job is None:
            return False
        handler = self._handlers[job.kind]
        heartbeat = asyncio.create_task(self._keep_lease(job))
        try:
            await handler(JobContext(job, self._sessions, self.worker_id))
        except JobError as error:
            status = await self._queue.fail(
                job,
                self.worker_id,
                code=error.code,
                message=error.message,
                retryable=error.retryable,
            )
            _log.warning(
                "job_failed", job_id=str(job.id), kind=job.kind, code=error.code, status=status
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001  # handlers are arbitrary; never crash the loop
            # Only the exception type is stored: messages can contain document content.
            status = await self._queue.fail(
                job, self.worker_id, code="internal_error", message=type(error).__name__
            )
            _log.exception("job_crashed", job_id=str(job.id), kind=job.kind, status=status)
        else:
            if not await self._queue.complete(job.id, self.worker_id):
                _log.warning("job_lease_lost_on_complete", job_id=str(job.id))
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat
        return True

    async def drain(self, limit: int = 100) -> int:
        """Run jobs until none are runnable (or ``limit``); returns how many ran."""
        ran = 0
        while ran < limit and await self.run_once():
            ran += 1
        return ran

    async def run_forever(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                worked = await self.run_once()
            except Exception:  # noqa: BLE001  # the loop must survive anything
                _log.exception("worker_loop_error")
                worked = False
            if not worked:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=self._poll)

    async def _keep_lease(self, job: ClaimedJob) -> None:
        while True:
            await asyncio.sleep(self._lease / 3)
            try:
                if not await self._queue.heartbeat(
                    job.id, self.worker_id, lease_seconds=self._lease
                ):
                    _log.warning("job_lease_lost", job_id=str(job.id))
                    return
            except Exception:  # noqa: BLE001  # a failed heartbeat must not kill the job
                _log.exception("heartbeat_failed", job_id=str(job.id))
