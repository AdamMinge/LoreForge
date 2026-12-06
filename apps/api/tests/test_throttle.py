import threading

from loreforge_api.identity.throttle import SlidingWindowLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_acquire_is_atomic_under_concurrency() -> None:
    limiter = SlidingWindowLimiter(5, 60)
    barrier = threading.Barrier(50)
    results: list[bool] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        granted = limiter.acquire("k")
        with lock:
            results.append(granted)

    threads = [threading.Thread(target=worker) for _ in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 5


def test_window_slides_and_refund_returns_capacity() -> None:
    clock = FakeClock()
    limiter = SlidingWindowLimiter(2, 60, clock=clock)
    assert limiter.acquire("k") and limiter.acquire("k")
    assert not limiter.acquire("k")
    limiter.refund("k")
    assert limiter.acquire("k")
    clock.now += 61
    assert limiter.acquire("k")
    assert limiter.acquire("other")
