import ctypes
import unittest
from bench import RusageV2, deltas, metric


def row(agents):
    return {"agents": agents, "agents_error": None, "device": None, "device_error": None}


def process(read, write=12, start=100):
    return dict(name="sentineld", start=start, read_bytes=read, write_bytes=write,
                cpu_ns=read * 8, footprint_bytes=96)


class BenchTests(unittest.TestCase):
    def test_xnu_v2_abi_offsets(self):
        self.assertEqual(ctypes.sizeof(RusageV2), 160)
        self.assertEqual(RusageV2.read_bytes.offset, 144)
        self.assertEqual(RusageV2.write_bytes.offset, 152)

    def test_counters_separate_i_o_and_settle(self):
        first = deltas(row({1: process(4)}), row({1: process(24, 14)}))
        tail = deltas(row({1: process(24, 14)}), row({1: process(30, 14)}))
        report = dict(immediate=first, tail=tail, tail_seconds=1)
        self.assertEqual(metric(report, "sentineld", "read_bytes"), 26)
        self.assertEqual(metric(report, "sentineld", "write_bytes"), 2)

    def test_restart_and_denied_not_zero(self):
        for end in (row({}), row({1: process(100, start=101)}),
                    row({1: {"name": "sentineld", "error": "permission denied"}})):
            self.assertIsNone(deltas(row({1: process(4)}), end)["sentineld"])

    def test_no_work_is_zero(self):
        d = deltas(row({1: process(4)}), row({1: process(4)}))
        self.assertEqual(d["sentineld"]["read_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
