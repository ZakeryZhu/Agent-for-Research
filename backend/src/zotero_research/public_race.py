"""Overlap independent, cookie-free reads. Keep all task state on the caller thread."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import threading


class Expired(Exception):
    pass


class PublicRace:
    """Two concurrent public requests at most. Workers return detached results."""

    def __init__(self):
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="afr-public")
        self._stop = threading.Event()
        self.pending = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def submit(self, key, read):
        def check():
            if self._stop.is_set():
                raise Expired

        def run():
            try:
                check()
                result = read(check)
                check()
                return result
            except Expired:
                return None

        self.pending[self._pool.submit(run)] = key

    def take(self, check, *, timeout: float = 0):
        """Poll once, or wait for any completion while checking the live turn."""
        if not self.pending:
            return None
        check()
        ready, _ = wait(self.pending, timeout=timeout, return_when=FIRST_COMPLETED)
        check()
        for future in tuple(self.pending):
            if future not in ready:
                continue
            key = self.pending.pop(future)
            result = future.result()
            if result is not None:
                self._stop.set()
                return key, result
        return None
