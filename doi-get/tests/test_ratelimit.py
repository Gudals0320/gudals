import random

import pytest

from doi_get.fetch.ratelimit import RateLimiter, host_of


class FakeClock:
    def __init__(self):
        self.now = 100.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s


def limiter(clock, interval=(3.0, 5.0), seed=0):
    return RateLimiter(interval, clock=clock, sleep=clock.sleep, rng=random.Random(seed))


def test_host_of():
    assert host_of("https://WWW.Example.org:443/a?b") == "www.example.org"
    assert host_of("example.org") == "example.org"
    assert host_of("example.org:8080/x") == "example.org"
    with pytest.raises(ValueError):
        host_of("")


def test_first_request_does_not_wait():
    c = FakeClock()
    assert limiter(c).wait("https://a.org/x") == 0.0
    assert c.sleeps == []


def test_second_request_waits_within_range():
    c = FakeClock()
    rl = limiter(c)
    rl.wait("https://a.org/1")
    waited = rl.wait("https://a.org/2")
    assert 3.0 <= waited <= 5.0
    assert c.sleeps == [waited]


def test_elapsed_time_counts():
    c = FakeClock()
    rl = limiter(c, interval=(4.0, 4.0))
    rl.wait("a.org")
    c.now += 3.0
    assert rl.wait("a.org") == pytest.approx(1.0)
    c.now += 10.0
    assert rl.wait("a.org") == 0.0


def test_hosts_are_independent():
    c = FakeClock()
    rl = limiter(c)
    rl.wait("https://a.org")
    assert rl.wait("https://b.org") == 0.0


def test_random_gap_varies():
    c = FakeClock()
    rl = limiter(c)
    rl.wait("a.org")
    gaps = {round(rl.wait("a.org"), 6) for _ in range(5)}
    assert len(gaps) > 1 and all(3.0 <= g <= 5.0 for g in gaps)


def test_slot_measures_from_end():
    c = FakeClock()
    rl = limiter(c, interval=(3.0, 3.0))
    with rl.slot("https://a.org/big.pdf"):
        c.now += 60.0  # 긴 요청
    assert rl.wait("https://a.org/next") == pytest.approx(3.0)


@pytest.mark.parametrize("interval", [(5.0, 3.0), (-1.0, 2.0)])
def test_bad_interval(interval):
    with pytest.raises(ValueError):
        RateLimiter(interval)
