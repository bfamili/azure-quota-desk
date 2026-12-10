from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
import threading
import time
import uuid


CONTEXT = threading.local()


@contextmanager
def command_context(job_id=None, cancel=None, timeout=60):
    previous = vars(CONTEXT).copy()
    CONTEXT.job_id, CONTEXT.cancel, CONTEXT.timeout = job_id, cancel, timeout
    try:
        yield
    finally:
        vars(CONTEXT).clear()
        vars(CONTEXT).update(previous)


def current_context():
    return {"job_id": getattr(CONTEXT, "job_id", None),
            "cancel": getattr(CONTEXT, "cancel", None),
            "timeout": getattr(CONTEXT, "timeout", 60)}


class Activity:
    def __init__(self):
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(4)
        self.active = {}
        self.recent = deque(maxlen=80)

    def call(self, callback, args, cancelled):
        context = current_context()
        write = args[:2] in (("quota", "update"), ("provider", "register"))
        context["cancel"] = context["cancel"] or threading.Event()
        group = " ".join(args[:3] if args[:2] == ("quota", "usage") else args[:2])
        labels = {"quota list": "Reading quota limits", "quota usage list": "Reading quota usage",
                  "provider list": "Discovering providers", "rest --method": "Discovering regions",
                  "account list": "Loading accessible subscriptions", "quota show": "Rechecking current limit",
                  "quota update": "Submitting increase", "provider register": "Registering quota provider",
                  "quota request": "Reading Azure approval status", "resource list": "Listing selected-region resources",
                  "cosmosdb list": "Listing Cosmos DB accounts", "acr show-usage": "Reading registry usage"}
        record = {"id": str(uuid.uuid4()), "jobId": context["job_id"], "phase": labels.get(group, group),
                  "scope": args[args.index("--scope") + 1] if "--scope" in args else "",
                  "subscription": args[args.index("--subscription") + 1] if "--subscription" in args else "",
                  "status": "Queued", "started": datetime.now(timezone.utc).isoformat(),
                  "timeout": context["timeout"], "_clock": time.monotonic(), "message": "",
                  "canCancel": not write, "_cancel": context["cancel"]}
        if args[:2] == ("rest", "--method") and "--url" in args:
            url = args[args.index("--url") + 1]
            record["phase"] = "Discovering regions" if "/locations?api-version=" in url else "Reading service usage API"
        acquired = False
        with self.lock:
            self.active[record["id"]] = record
        try:
            while not acquired:
                with command_context(**context):
                    cancelled()
                acquired = self.slots.acquire(timeout=0.1)
            with command_context(**context):
                cancelled()
            with self.lock:
                record.update(status="Running", _clock=time.monotonic())
            with command_context(**context):
                result = callback(*args)
            record["status"] = "Succeeded"
            return result
        except Exception as error:
            record["status"] = "Cancelled" if context["cancel"] and context["cancel"].is_set() else "Failed"
            record["message"] = str(error)[-2000:]
            raise
        finally:
            with self.lock:
                record["elapsed"] = round(time.monotonic() - record["_clock"], 1)
                self.active.pop(record["id"], None)
                self.recent.appendleft(record)
            if acquired:
                self.slots.release()

    def cancel(self, command_id=None):
        with self.lock:
            records = [r for r in self.active.values()
                       if r["canCancel"] and (command_id is None or r["id"] == command_id)]
            for record in records:
                record["_cancel"].set()
            return [r.get("jobId") for r in records]

    def snapshot(self):
        def clean(record):
            return {k: v for k, v in record.items() if not k.startswith("_")}

        with self.lock:
            running = [{**clean(r), "elapsed": round(time.monotonic() - r["_clock"], 1)}
                       for r in self.active.values()]
            return {"active": running, "recent": [clean(r) for r in self.recent], "concurrency": 4}
