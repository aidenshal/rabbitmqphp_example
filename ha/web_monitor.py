"""Only the selected web node receives requests through the Apache gateway."""
import fcntl
import http.client
import os
from pathlib import Path
import time


def healthy(port):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/login.php", headers={"Host": "sample.test"})
        result = connection.getresponse()
        return result.status == 200 and b'Login | ApplyWeek' in result.read(32768)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


class Monitor:
    def __init__(self, directory, ports):
        self.route = directory / "routes"
        self.ports = ports
        self.misses = 0
        self.selected = None
        if self.route.exists():
            saved = self.route.read_text().strip()
            if saved in ("active one", "active two"):
                self.selected = saved.split()[1]

    def poll(self):
        # Both partners stay warm. A recovered former primary stays on standby.
        up = {name: healthy(port) for name, port in self.ports.items()}
        if self.selected and up[self.selected]:
            self.misses = 0
            return self.selected
        self.misses += 1
        if self.selected and self.misses < 2:
            return self.selected
        candidate = next((name for name in self.ports if up[name]), None)
        if candidate != self.selected or not self.route.exists():
            tmp = self.route.with_suffix(".tmp")
            tmp.write_text("active " + (candidate or "down") + "\n")
            tmp.chmod(0o644)
            os.replace(tmp, self.route)
            print("Active web node:", candidate or "none", flush=True)
        self.selected = candidate
        self.misses = 0
        return candidate


def run():
    directory = Path("/run/applyweek-route-map")
    with (directory / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        monitor = Monitor(directory, {"one": 9101, "two": 9102})
        while True:
            monitor.poll()
            time.sleep(3)


if __name__ == "__main__":
    run()
