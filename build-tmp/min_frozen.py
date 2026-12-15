"""Test multiprocessing spawn inside the frozen executable's own environment."""
import multiprocessing
import sys


def child(queue):
    queue.put({"type": "result"})


def main():
    print("FROZEN", bool(getattr(sys, "frozen", False)), "EXEC", sys.executable, flush=True)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
