"""Which app is in front, from both lsappinfo formats and a fake window list."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import Quartz
import relay_mac

BEFORE_27 = b'"pid"=903\n'
# As printed by macOS 27.3.1.
MACOS_27 = (b'[ NULL ]  [ NULL ]  \n    bundleID=[ NULL ] \n    bundle path=[ NULL ] \n    executable path=[ NULL ] \n'
            b'    pid = 903 !cgsConnection !signalled type=[ NULL ]  flavor=[ NULL ]  Version=[ NULL ]  Arch=!!none \n')


class FrontAppTests(unittest.IsolatedAsyncioTestCase):
    async def front(self, info, owner=903):
        async def output(*command):
            return info if "info" in command else b"ASN:0x0-0x3a03a:\n"
        windows = [dict(kCGWindowLayer=24, kCGWindowAlpha=1.0, kCGWindowOwnerPID=435),
                   dict(kCGWindowLayer=0, kCGWindowAlpha=1.0, kCGWindowOwnerPID=owner)]
        with patch.object(relay_mac, "_output", output), \
             patch.object(Quartz, "CGWindowListCopyWindowInfo", return_value=windows):
            return await relay_mac.front_pid_with_window()

    async def test_both_output_formats_name_the_front_app(self):
        for name, info in (("before macOS 27", BEFORE_27), ("macOS 27", MACOS_27)):
            with self.subTest(name):
                self.assertEqual(await self.front(info), 903)

    async def test_an_app_without_the_top_window_is_not_in_front(self):
        self.assertIsNone(await self.front(MACOS_27, owner=3254))

    async def test_no_answer_is_not_a_front_app(self):
        self.assertIsNone(await self.front(b""))


if __name__ == "__main__":
    unittest.main()