"""Minimal multiprocessing spawn reproduction, standard library only."""
import multiprocessing
import sys
import tempfile
import traceback


def child(queue, cancel):
    queue.put({"type": "result"})


def main():
    results = {}
    for label, factory in (
        ("default", multiprocessing.get_context("spawn")),
    ):
        try:
            context = factory
            events = context.Queue()
            cancel = context.Event()
            process = context.Process(target=child, args=(events, cancel), daemon=False)
            process.start()
            results[label] = events.get(timeout=60)
            process.join(30)
        except Exception:
            results[label] = traceback.format_exc()
    print("MIN_RESULT", results)
    print("PYTHON", sys.version)
    print("EXECUTABLE", sys.executable)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
