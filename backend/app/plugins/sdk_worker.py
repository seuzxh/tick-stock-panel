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

from app.data_providers.base import ProviderRequestError

_Result = TypeVar("_Result")
REQUEST_TIMEOUT = 30.0
PROCESS_NAME = "open-data-sdk"


class SDKRequestError(ProviderRequestError):
    """Only known status codes can cross the process boundary."""

    def __init__(self, status: int | None = None):
        self.status_code = status
        super().__init__({
            401: "认证失败 (401)", 403: "没有访问权限 (403)", 429: "请求限流 (429)",
            408: "数据源请求超时",
        }.get(status, "数据源查询失败，请检查依赖和服务状态"))


def _execute(sender, func, args, kwargs):
    # SDK diagnostics can include full request URLs and parameters.
    logging.disable(logging.CRITICAL)
    with sender, open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        try:
            sender.send((True, func(*args, **kwargs)))
        except Exception as exc:  # noqa: BLE001 — never serialize third-party exceptions
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status is None:
                status = getattr(exc, "status_code", None)
            if type(exc).__name__ in {"RateLimitError", "Push2RateLimitError"}:
                status = 429
            if isinstance(exc, TimeoutError) or type(exc).__name__ in {"Timeout", "ReadTimeout", "ConnectTimeout"}:
                status = 408
            sender.send((False, status if type(status) is int and status in (401, 403, 408, 429) else None))


def run_isolated(
    func: Callable[..., _Result],
    *args: object,
    timeout: float = REQUEST_TIMEOUT,
    cancel: Event | None = None,
    **kwargs: object,
) -> _Result:
    """Call a module-level function. Only its picklable result crosses back."""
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
                    raise SDKRequestError(408)
                if response.done():
                    break
                wait((response,), timeout=min(0.1, remaining))
            success, result = response.result()
            process.join(timeout=min(0.1, remaining))
            if not success:
                raise SDKRequestError(result)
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
