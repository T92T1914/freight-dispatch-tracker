"""The NFR1 load test: 10 signed in users for five minutes, one second between requests.

Load the data first with `python manage.py seed_demo --load-test`, start the
app with debug off, then run this from another window:

    python acceptance/load_test.py http://127.0.0.1:8000 --password "the demo password"

Out of every 10 requests, 7 read a page and 3 save an update. Each response is
timed from sending the request to reading the last byte. It exits with an
error if the 95th percentile is over 2 seconds or any answer was unexpected.
Only the standard library is used.
"""

import argparse
import collections
import http.client
import json
import re
import sys
import threading
import time
import urllib.parse

DISPATCHERS = ["dana_dispatch", "load_dispatcher_02", "load_dispatcher_03"]
DRIVERS = ["drew_driver", "riley_driver", *(f"load_driver_{n:02d}" for n in range(3, 8))]

Sample = collections.namedtuple("Sample", "kind method status seconds")


class User(threading.Thread):
    def __init__(self, base, username, password, finish_at, pause):
        super().__init__(name=username)
        self.site = http.client.HTTPConnection(base.hostname, base.port, timeout=30)
        self.password, self.finish_at, self.pause = password, finish_at, pause
        self.cookies, self.samples, self.problems = {}, [], []
        self.page, self.location, self.saved = "", "", 0

    def send(self, kind, path, form=None):
        """Send one request, read the whole answer and note how long it took."""
        headers = {"Cookie": "; ".join(f"{name}={value}" for name, value in self.cookies.items())}
        body = None
        if form is not None:
            form["csrfmiddlewaretoken"] = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', self.page)[1]
            body = urllib.parse.urlencode(form)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        started = time.perf_counter()
        self.site.request("POST" if form is not None else "GET", path, body, headers)
        response = self.site.getresponse()
        text = response.read().decode()
        self.samples.append(Sample(kind, "POST" if body else "GET", response.status, time.perf_counter() - started))
        for header in response.headers.get_all("Set-Cookie") or []:
            name, value = header.split(";")[0].split("=", 1)
            self.cookies[name] = value
        self.page, self.location = text, response.getheader("Location", "")
        expected = 302 if body else 200
        if response.status != expected:
            self.problems.append(f"{self.name}: {kind} answered {response.status}")
        time.sleep(self.pause)

    def run(self):
        try:
            self.send("sign in page", "/accounts/login/")
            self.send("sign in", "/accounts/login/", {"username": self.name, "password": self.password})
            self.samples.clear()  # Signing in isn't part of the measured mix.
            work = self.dispatcher_round if self.name in DISPATCHERS else self.driver_round
            numbers = own_shipments(self.name)
            turn = 0
            while time.monotonic() < self.finish_at:
                work([f"LOAD-{numbers[(turn * 3 + step) % len(numbers)]:04d}" for step in range(3)])
                turn += 1
        except Exception as exc:  # A dropped connection or a missing form fails the test. It doesn't stop the others.
            self.problems.append(f"{self.name}: {type(exc).__name__}: {exc}")
        finally:
            self.site.close()

    def save(self, kind, number, address, **fields):
        """Save a change with the version and token that the page just opened gave out."""
        for name in ("expected_version", "token"):
            fields[name] = re.findall(rf'name="{name}" value="([^"]+)"', self.page)[-1]
        self.send(kind, f"/shipments/{number}/{address}/", fields)
        self.saved += self.samples[-1].status == 302

    def driver_round(self, numbers):
        """Ten requests, three of them delay reports."""
        self.send("my shipments", "/driver/shipments/")
        for number in numbers:
            self.send("open shipment", f"/shipments/{number}/")
            self.save("delay report", number, "update", action="delay", note="Load test: waiting at the dock.")
            self.send("my shipments", "/driver/shipments/")

    def dispatcher_round(self, numbers):
        """Ten requests, three of them reassignments."""
        self.send("dashboard", "/shipments/")
        for number, search in zip(numbers, ("status=in_transit", "text=cedar", "status=planned&text=LOAD")):
            self.send("open shipment", f"/shipments/{number}/")
            driver = re.search(r'<option value="(\d+)"', self.page)[1]
            self.save("reassign", number, "reassign", driver=driver)
            self.send("dashboard search", f"/shipments/?{search}")


def own_shipments(username):
    """Undelivered shipments that no other test account changes, going by how seed_demo hands them out."""
    undelivered = [n for n in range(6, 500) if n % 6 and n % 4 != 3]
    if username in DRIVERS:
        return [n for n in undelivered if n % 25 == DRIVERS.index(username)]
    not_a_test_driver = [n for n in undelivered if n % 25 >= len(DRIVERS)]
    return not_a_test_driver[DISPATCHERS.index(username) :: len(DISPATCHERS)]


def percentile(values, share):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("base", type=urllib.parse.urlsplit)
    parser.add_argument("--password", required=True)
    parser.add_argument("--seconds", type=int, default=300)
    parser.add_argument("--pause", type=float, default=1.0)
    parser.add_argument("--json", help="also write the results to this file")
    options = parser.parse_args()

    finish_at = time.monotonic() + options.seconds
    users = [User(options.base, name, options.password, finish_at, options.pause) for name in [*DISPATCHERS, *DRIVERS]]
    started = time.monotonic()
    for user in users:
        user.start()
    for user in users:
        user.join()

    samples = [sample for user in users for sample in user.samples]
    problems = [problem for user in users for problem in user.problems]
    kinds = collections.defaultdict(list)
    for sample in samples:
        kinds[sample.kind].append(sample.seconds)
    times = [sample.seconds for sample in samples]
    updates = sum(sample.method == "POST" for sample in samples)
    result = {
        "users": len(users),
        "seconds": round(time.monotonic() - started),
        "requests": len(samples),
        "reads": len(samples) - updates,
        "updates": updates,
        "updates saved": sum(user.saved for user in users),
        "statuses": dict(collections.Counter(sample.status for sample in samples)),
        "p50 ms": round(percentile(times, 0.5) * 1000, 1),
        "p95 ms": round(percentile(times, 0.95) * 1000, 1),
        "slowest ms": round(max(times) * 1000, 1),
        "p95 ms by kind": {kind: round(percentile(values, 0.95) * 1000, 1) for kind, values in sorted(kinds.items())},
        "problems": problems,
    }
    print(json.dumps(result, indent=2))
    if options.json:
        with open(options.json, "w", encoding="utf-8") as file:
            json.dump(result, file, indent=2)
    passed = not problems and len(samples) >= 200 and result["p95 ms"] <= 2000
    print("PASSED" if passed else "FAILED")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
