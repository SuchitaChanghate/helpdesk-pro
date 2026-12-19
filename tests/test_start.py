"""Exercise the launcher with a real listener already on the preferred port."""
import socket
import unittest

from app.start import HOST, reserve_port


class LauncherTests(unittest.TestCase):
    def test_busy_port_is_left_alone(self):
        with reserve_port(0) as existing:
            existing.listen()
            busy = existing.getsockname()[1]
            with reserve_port(busy) as fallback:
                self.assertEqual(fallback.getsockname()[0], HOST)
                self.assertNotEqual(fallback.getsockname()[1], busy)
                with socket.create_connection((HOST, busy), timeout=2):
                    existing.accept()[0].close()

    def test_available_port_is_preferred(self):
        with reserve_port(0) as temporary:
            available = temporary.getsockname()[1]
        with reserve_port(available) as chosen:
            self.assertEqual(chosen.getsockname(), (HOST, available))
