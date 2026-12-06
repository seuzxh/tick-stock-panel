"""Run one blocking SDK request in a disposable process with a wall-clock limit."""

import logging
import multiprocessing
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import redirect_stderr, redirect_stdout
from threading import Event
from time import monotonic
from typing import TypeVar

_Result = TypeVar("_Result")
REQUEST_TIMEOUT = 30.0
PROCESS_NAME = "open-data-sdk"


def _execute(sender, func, args, kwargs):
    # SDK diagnostics can include full request URLs and parameters.
    logging.disable(logging.CRITICAL)
    with sender, open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        try:
            sender.send((True, func(*args, **kwargs)))
        except Exception:  # noqa: BLE001 — never serialize third-party exceptions
            sender.send((False, None))


def run_isolated(
    func: Callable[..., _Result],
    *args: object,
    timeout: float = REQUEST_TIMEOUT,
    cancel: Event | None = None,
    **kwargs: object,
) -> _Result:
    """Call a module-level function. Only its picklable result crosses back."""
    from app.data_providers.base import ProviderRequestError

    deadline = monotonic() + timeout
    if cancel is not None and cancel.is_set():
        raise ProviderRequestError("数据源请求已取消")
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        name=PROCESS_NAME, target=_execute, args=(sender, func, args, kwargs), daemon=True
    )
    with receiver, sender, ThreadPoolExecutor(max_workers=1) as reader:
        try:
            process.start()
            sender.close()
            # poll() can report a frame header while recv() still blocks on its body.
            # Killing the only writer in finally releases the reader before shutdown.
            response = reader.submit(receiver.recv)
            while True:
                if cancel is not None and cancel.is_set():
                    raise ProviderRequestError("数据源请求已取消")
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise ProviderRequestError("数据源请求超时")
                if response.done():
                    break
                wait((response,), timeout=min(0.1, remaining))
            success, result = response.result()
            process.join(timeout=min(0.1, remaining))
            if not success:
                raise ProviderRequestError("数据源查询失败，请检查依赖和服务状态")
            return result
        except ProviderRequestError:
            raise
        except Exception:  # noqa: BLE001 — startup, serialization or unexpected child exit
            raise ProviderRequestError("数据源工作进程异常") from None
        finally:
            if process.pid is not None:
                if process.is_alive():
                    process.kill()
                process.join()
            process.close()
