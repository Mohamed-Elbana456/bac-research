"""A fair queue in front of the key pool.

Requests arrive from many students at once; one student's twelve-section run
must not push another student's single section to the back. So the queue is
per student and the workers take turns: round-robin, one call at a time per
student, in the order the students asked.
"""
import collections
import threading
import time


class Job:
    __slots__ = ("student_id", "messages", "max_tokens", "tag", "event", "result", "error", "created", "started", "done", "on_attempt")

    def __init__(self, student_id, messages, max_tokens, tag=""):
        self.student_id = student_id
        self.messages = messages
        self.max_tokens = max_tokens
        self.tag = tag
        self.event = threading.Event()
        self.result = None
        self.error = None
        self.created = time.time()
        self.started = None
        self.done = None
        self.on_attempt = None


class FairQueue:
    def __init__(self, pool, workers=3):
        self.pool = pool
        self.lock = threading.Condition()
        self.lanes = collections.OrderedDict()   # student_id -> deque[Job]
        self.running = 0
        self.workers = []
        for i in range(max(1, workers)):
            thread = threading.Thread(target=self._work, name="gen-%d" % i, daemon=True)
            thread.start()
            self.workers.append(thread)

    # ---- producer ------------------------------------------------------
    def submit(self, job, timeout=200):
        with self.lock:
            self.lanes.setdefault(job.student_id, collections.deque()).append(job)
            self.lock.notify()
        if not job.event.wait(timeout):
            with self.lock:
                lane = self.lanes.get(job.student_id)
                if lane and job in lane:
                    lane.remove(job)
                    if not lane:
                        self.lanes.pop(job.student_id, None)
            raise TimeoutError("queue timeout")
        if job.error:
            raise job.error
        return job.result

    # ---- consumer ------------------------------------------------------
    def _next(self):
        with self.lock:
            while True:
                for student_id in list(self.lanes.keys()):
                    lane = self.lanes[student_id]
                    if lane:
                        job = lane.popleft()
                        # rotate this student to the back so the next turn is someone else's
                        self.lanes.move_to_end(student_id)
                        if not lane:
                            self.lanes.pop(student_id, None)
                        self.running += 1
                        return job
                self.lock.wait(timeout=5)

    def _work(self):
        while True:
            job = self._next()
            job.started = time.time()
            try:
                job.result = self.pool.generate(job.messages, job.max_tokens, job.on_attempt)
            except Exception as err:  # noqa: BLE001 - handed to the waiting request
                job.error = err
            finally:
                job.done = time.time()
                with self.lock:
                    self.running -= 1
                job.event.set()

    # ---- observability -------------------------------------------------
    def depth(self):
        with self.lock:
            return sum(len(lane) for lane in self.lanes.values())

    def snapshot(self):
        return {"queued": self.depth(), "running": self.running, "workers": len(self.workers)}
