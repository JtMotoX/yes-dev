"""The real relay process takes orders from the tray over its stdin."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import relay_mac


class RelayOrderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.status = Path(folder.name) / "status.json"
        self.relay = subprocess.Popen(
            [sys.executable, str(ROOT / "relay_mac.py"), "--profile", folder.name, "--port", str(self.free_port()),
             "--status-path", str(self.status), "--log-path", str(Path(folder.name) / "relay.log"), "--hold"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.relay.stdin.close)
        self.addCleanup(self.relay.wait, 5)
        self.addCleanup(self.relay.kill)
        self.until(lambda: self.report().get("state") == "listening")

    @staticmethod
    def free_port():
        import socket
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            return probe.getsockname()[1]

    def report(self):
        try:
            return json.loads(self.status.read_text())
        except (OSError, ValueError):
            return {}

    def until(self, condition):
        deadline = time.monotonic() + 8
        while not condition():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.02)

    def test_orders_and_a_closed_pipe_leave_it_running_and_it_still_stops_at_once(self):
        self.relay.stdin.write(b"first-click on\nnonsense\nfirst-click off\n")
        self.relay.stdin.flush()
        self.relay.stdin.close()
        time.sleep(.3)
        self.assertIsNone(self.relay.poll())
        asked = time.monotonic()
        self.relay.terminate()
        self.assertEqual(self.relay.wait(5), 0)
        self.assertLess(time.monotonic() - asked, 2)


class ReadOrdersTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_line_is_an_order(self):
        import os
        from unittest.mock import patch
        reading, writing = os.pipe()
        heard = []
        with os.fdopen(reading) as stdin, patch.object(relay_mac.sys, "stdin", stdin):
            listening = await relay_mac.read_orders(heard.append)
            os.write(writing, b"first-click on\nfirst-")
            await asyncio.sleep(.05)
            os.write(writing, b"click off\n")
            os.close(writing)
            await asyncio.wait_for(listening, 2)
        self.assertEqual(heard, ["first-click on", "first-click off"])

    async def test_without_a_pipe_there_is_nothing_to_read(self):
        from unittest.mock import patch
        with open("/dev/null") as stdin, patch.object(relay_mac.sys, "stdin", stdin):
            self.assertIsNone(await relay_mac.read_orders(self.fail))


if __name__ == "__main__":
    unittest.main()
