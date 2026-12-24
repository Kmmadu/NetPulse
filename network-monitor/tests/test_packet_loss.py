"""Packet loss reporting. Run from network-monitor/: python -m unittest discover tests"""

import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

with contextlib.redirect_stdout(io.StringIO()):
    from app.core.monitor_engine import MonitoringEngine
    from app.models.device import Device


def ping(loss):
    up = loss < 100
    return {'is_reachable': up, 'latency_ms': 20.0 if up else None,
            'min_latency_ms': None, 'max_latency_ms': None,
            'packet_loss_percent': loss, 'jitter_ms': None}


def run(device, losses):
    with contextlib.redirect_stdout(io.StringIO()):
        for loss in losses:
            r = ping(loss)
            result = device.process_check(r['is_reachable'], r['latency_ms'],
                                          loss_percent=r['packet_loss_percent'])
    return result


class PacketLossTests(unittest.TestCase):
    def device(self, **kwargs):
        return Device('a', 'a', '10.0.0.1', **kwargs)

    def test_partial_loss_degrades(self):
        result = run(self.device(), [200 / 3] * 6)
        self.assertEqual(result['current_status'], 'DEGRADED')
        self.assertAlmostEqual(result['packet_loss_percent'], 200 / 3)

    def test_clean_link_is_up(self):
        self.assertEqual(run(self.device(), [0] * 6)['current_status'], 'UP')

    def test_one_lost_ping_in_window_stays_up(self):
        result = run(self.device(), [0, 0, 100 / 3, 0, 0])
        self.assertEqual(result['current_status'], 'UP')

    def test_recovers_after_loss_stops(self):
        d = self.device()
        run(d, [100 / 3] * 5)
        self.assertEqual(run(d, [0] * 7)['current_status'], 'UP')

    def test_total_loss_is_down(self):
        self.assertEqual(run(self.device(), [100] * 4)['current_status'], 'DOWN')

    def test_threshold_from_environment(self):
        with mock.patch.dict(os.environ, {'PACKET_LOSS_THRESHOLD': '40'}):
            d = self.device()
        self.assertEqual(run(d, [100 / 3] * 6)['current_status'], 'UP')

    def test_engine_passes_and_logs_loss(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            path = os.path.join(tmp, 'x.db')
            engine = MonitoringEngine(db_path=path)
            engine.db.add_device('a', 'a', '10.0.0.1')
            engine.ping = lambda *a, **k: ping(50.0)
            result = engine.check_single_device(self.device())
            with contextlib.closing(sqlite3.connect(path)) as conn:
                row = conn.execute(
                    'SELECT packet_loss_percent, avg_latency_ms FROM logs').fetchone()
        self.assertEqual(result['packet_loss_percent'], 50.0)
        self.assertEqual(row, (50.0, 20.0))


if __name__ == '__main__':
    unittest.main()
