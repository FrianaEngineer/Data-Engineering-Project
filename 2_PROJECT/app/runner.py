# Pipeline runs in the background, one at a time. A run used to live inside the page that started it, so clicking another
# page (or reloading) while it ran cancelled it without a word: a corrected row was saved but never checked again, and
# stayed held. A job here belongs to the server: it goes on whatever the page does, and any page can follow it.
# streamlit_app.py doesn't reload this module the way it reloads the others, because the jobs live in it.
import itertools
import threading
import time
import traceback

KEEP_SECONDS = 600              # a finished job nobody has seen the result of is kept this long

_ids = itertools.count(1)
_lock = threading.Lock()        # guards _jobs
_turn = threading.Lock()        # held by the job that is running
_jobs = {}
_here = threading.local()


class Job:
    def __init__(self, label, user):
        self.id, self.label, self.user = next(_ids), label, dict(user or {})
        self.done, self.total, self.step = 0, 1, 'Waiting for another run to finish' if _turn.locked() else 'Starting'
        self.finished_at, self.seen = None, False
        self.record = None                  # the pipeline's run record
        self.kind, self.message = 'success', ''
        self.notes = []                     # (kind, text) messages from the code that ran, shown with the result
        self.ask_discharge = False

    @property
    def finished(self):
        return self.finished_at is not None

    @property
    def percent(self):
        """Parts of the run that are done, out of all its parts. 100 only once everything is."""
        return 100 if self.finished else min(99, int(100 * self.done / max(self.total, 1)))

    def progress(self, done, total, step):
        self.done, self.total, self.step = done, total, step


def here():
    """The job this code is running in, or None (a page, a script, a test)."""
    return getattr(_here, 'job', None)


def start(label, user, work):
    """Run work(job) in the background and return its job. It waits its turn when another one is running."""
    job = Job(label, user)
    with _lock:
        for k in [k for k, j in _jobs.items() if j.finished and time.time() - j.finished_at > KEEP_SECONDS]:
            del _jobs[k]
        _jobs[job.id] = job

    def go():
        _here.job = job
        try:
            with _turn:
                work(job)
        except Exception as e:
            traceback.print_exc()
            job.kind = 'error'
            job.message = (f'The pipeline stopped before it finished ({type(e).__name__}). Everything you saved is kept, but it has '
                           'not been checked yet: run the checks again.')
        finally:
            job.finished_at = time.time()
    threading.Thread(target=go, name=f'pipeline-{job.id}', daemon=True).start()
    return job


def get(job_id):
    return _jobs.get(job_id)


def running():
    """The job running now or next in line, or None."""
    with _lock:
        return next((j for j in _jobs.values() if not j.finished), None)


def of_user(username):
    """This person's newest job whose result no page has shown yet: a reloaded page picks it up again."""
    with _lock:
        mine = [j for j in _jobs.values() if j.user.get('username') == username and not j.seen]
    return mine[-1] if mine else None
