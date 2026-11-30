"""Speech to text for etch, done on the owner's Mac by mlem's voice helper (Whisper through MLX, on the Mac's chip).

etch posts a recording (a 16 kHz mono 16-bit WAV) and long-polls for its words; the helper long-polls for the next
recording, fetches it, writes it down, and answers. A recording no helper takes within ``UNCLAIMED_LIMIT`` fails, as
does one a helper took and never answered within ``WORKING_LIMIT``. Recordings are kept as files in a ``.nobackup``
folder under the app's data (the backup leaves it out) and deleted after ``KEEP_RECORDINGS``; the jobs themselves are
held in memory, so a restart of mlem forgets them (etch then hears "failed" and can send again).
"""

import io
import secrets
import threading
import time
import wave
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final, Literal

from imbue.imbue_common.frozen_model import FrozenModel

TranscriptionStatus = Literal["waiting", "working", "done", "failed"]

# The recording etch sends: what Whisper hears best, and what mlem's helper reads.
SAMPLE_RATE: Final[int] = 16000
MAX_RECORDING_BYTES: Final[int] = 10 * 1024 * 1024
MAX_PROMPT_LENGTH: Final[int] = 500
UNCLAIMED_LIMIT: Final[timedelta] = timedelta(minutes=2)
WORKING_LIMIT: Final[timedelta] = timedelta(minutes=5)
KEEP_RECORDINGS: Final[timedelta] = timedelta(days=1)
# A helper that asked for work this recently (it asks again every 25 s or so) is there to take a recording.
HELPER_LIVE_WITHIN: Final[timedelta] = timedelta(seconds=90)
UNCLAIMED_DETAIL: Final[str] = "Your Mac didn't pick this up. Is mlem running on it?"
WORKING_DETAIL: Final[str] = "Your Mac took this but never sent the words back."


class UnreadableRecordingError(Exception):
    """A recording that is not a 16 kHz mono 16-bit WAV; the message says what is wrong, in words for the caller."""


class TranscriptionNotFoundError(Exception):
    """No transcription has that id (or mlem restarted since it was asked for)."""


class TranscriptionJob(FrozenModel):
    """One recording to write down, as mlem keeps it."""

    id: str
    status: TranscriptionStatus
    prompt: str
    created_at: datetime
    claimed_at: datetime | None = None
    claimed_by: str | None = None
    text: str = ""
    detail: str = ""
    language: str | None = None
    duration_seconds: float | None = None


def check_recording(data: bytes) -> float:
    """How long a recording is, in seconds; raises UnreadableRecordingError for anything but a 16 kHz mono 16-bit
    WAV of at most MAX_RECORDING_BYTES."""
    if not data:
        raise UnreadableRecordingError("The recording is empty.")
    if len(data) > MAX_RECORDING_BYTES:
        raise UnreadableRecordingError(f"The recording is over {MAX_RECORDING_BYTES // (1024 * 1024)} MB.")
    try:
        with wave.open(io.BytesIO(data), "rb") as file:
            rate, channels, width, frames = file.getframerate(), file.getnchannels(), file.getsampwidth(), file.getnframes()
    except (wave.Error, EOFError) as error:
        raise UnreadableRecordingError(f"The recording is not a WAV file: {error}") from error
    if (rate, channels, width) != (SAMPLE_RATE, 1, 2):
        raise UnreadableRecordingError(
            f"The recording must be 16 kHz mono 16-bit; this one is {rate} Hz, {channels} channel(s), {width * 8}-bit."
        )
    return frames / SAMPLE_RATE


class Transcriptions:
    """The recordings waiting for, being written down by, or written down by the owner's Mac."""

    def __init__(self, folder: Path, clock: Callable[[], datetime]) -> None:
        self._folder = folder
        self._clock = clock
        self._jobs: dict[str, TranscriptionJob] = {}
        self._changed = threading.Condition()
        self._helper_polled_at: datetime | None = None

    def recording_path(self, job_id: str) -> Path:
        return self._folder / f"{job_id}.wav"

    def add(self, data: bytes, prompt: str) -> TranscriptionJob:
        """Keep a recording (already checked) for the Mac to write down."""
        self._folder.mkdir(parents=True, exist_ok=True)
        self._forget_old_recordings()
        job = TranscriptionJob(
            id=secrets.token_hex(8), status="waiting", prompt=prompt[:MAX_PROMPT_LENGTH], created_at=self._clock()
        )
        self.recording_path(job.id).write_bytes(data)
        with self._changed:
            self._jobs[job.id] = job
            self._changed.notify_all()
        return job

    def is_helper_live(self, helper_reported_at: list[datetime]) -> bool:
        """Whether a helper asked for work, or reported, within HELPER_LIVE_WITHIN."""
        now = self._clock()
        moments = [*helper_reported_at, *([self._helper_polled_at] if self._helper_polled_at else [])]
        return any(now - moment <= HELPER_LIVE_WITHIN for moment in moments)

    def get(self, job_id: str, wait_seconds: float = 0.0) -> TranscriptionJob:
        """A transcription as it stands, waiting up to ``wait_seconds`` for it to be done or fail."""
        with self._changed:
            if wait_seconds > 0:
                self._changed.wait_for(lambda: self._settled(job_id), timeout=wait_seconds)
            self._expire()
            job = self._jobs.get(job_id)
            if job is None:
                raise TranscriptionNotFoundError(f"There is no transcription {job_id} (mlem may have restarted since).")
            return job

    def _settled(self, job_id: str) -> bool:
        self._expire()
        job = self._jobs.get(job_id)
        return job is None or job.status in ("done", "failed")

    def next_job(self, helper: str, wait_seconds: float) -> TranscriptionJob | None:
        """Take the oldest recording waiting, for ``helper``, waiting up to ``wait_seconds`` for one."""
        with self._changed:
            self._helper_polled_at = self._clock()
            if wait_seconds > 0:
                self._changed.wait_for(self._has_waiting, timeout=wait_seconds)
            self._helper_polled_at = self._clock()
            self._expire()
            waiting = sorted((job for job in self._jobs.values() if job.status == "waiting"), key=lambda job: job.created_at)
            if not waiting:
                return None
            job = waiting[0].model_copy(update={"status": "working", "claimed_at": self._clock(), "claimed_by": helper})
            self._jobs[job.id] = job
            self._changed.notify_all()
            return job

    def _has_waiting(self) -> bool:
        self._expire()
        return any(job.status == "waiting" for job in self._jobs.values())

    def finish(self, job_id: str, text: str, language: str | None, duration_seconds: float | None) -> TranscriptionJob:
        return self._settle(job_id, {"status": "done", "text": text.strip(), "language": language, "duration_seconds": duration_seconds})

    def fail(self, job_id: str, detail: str) -> TranscriptionJob:
        return self._settle(job_id, {"status": "failed", "detail": detail.strip() or "Your Mac could not write it down."})

    def _settle(self, job_id: str, update: dict) -> TranscriptionJob:
        with self._changed:
            job = self._jobs.get(job_id)
            if job is None:
                raise TranscriptionNotFoundError(f"There is no transcription {job_id} (mlem may have restarted since).")
            job = job.model_copy(update=update)
            self._jobs[job_id] = job
            self._changed.notify_all()
            return job

    def _expire(self) -> None:
        """Fail what no helper took in time, and what a helper took and never answered."""
        now = self._clock()
        for job in list(self._jobs.values()):
            if job.status == "waiting" and now - job.created_at > UNCLAIMED_LIMIT:
                self._jobs[job.id] = job.model_copy(update={"status": "failed", "detail": UNCLAIMED_DETAIL})
            elif job.status == "working" and job.claimed_at is not None and now - job.claimed_at > WORKING_LIMIT:
                self._jobs[job.id] = job.model_copy(update={"status": "failed", "detail": WORKING_DETAIL})
            elif job.status in ("done", "failed") and now - job.created_at > KEEP_RECORDINGS:
                del self._jobs[job.id]

    def _forget_old_recordings(self) -> None:
        # A file's age is the disk's, so it is read against the wall clock.
        cutoff = time.time() - KEEP_RECORDINGS.total_seconds()
        for path in self._folder.glob("*.wav"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                continue
