"""Tests for the v1.4 benchmark command."""
from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

from nupm import benchmark, commands


class TestBenchmark(unittest.TestCase):
    def setUp(self):
        self.no_color = mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False)
        self.no_color.start()
        self.addCleanup(self.no_color.stop)

    def test_timed_uses_median_ms(self):
        counter = iter([0.0, 0.5, 1.0, 1.5])
        with mock.patch.object(benchmark.time, "perf_counter", side_effect=counter):
            result = benchmark._timed(lambda: None, runs=2)
        self.assertAlmostEqual(result["best_ms"], 500.0)
        self.assertAlmostEqual(result["median_ms"], 500.0)

    def test_startup_latency_spawns_subprocess(self):
        with mock.patch.object(benchmark.subprocess, "run") as run:
            data = benchmark.startup_latency(runs=1)
        self.assertEqual(run.call_count, 1)
        self.assertIn("build_parser", run.call_args.args[0][-1])
        self.assertIn("median_ms", data)

    def test_parser_latency(self):
        data = benchmark.parser_latency(runs=1)
        self.assertGreaterEqual(data["median_ms"], 0)
        self.assertGreater(data["ops_per_s"], 0)

    def test_tool_scan_latency(self):
        with mock.patch("nupm.software.detect_tools", return_value={}) as detect:
            data = benchmark.tool_scan_latency(runs=1)
        detect.assert_called_once()
        self.assertEqual(detect.call_args.kwargs, {"refresh": True})
        self.assertIn("median_ms", data)

    def test_registry_latency_reads_bundled_registry(self):
        data = benchmark.registry_latency(runs=1)
        self.assertIsNotNone(data)
        self.assertIn("median_ms", data)

    def test_registry_latency_missing_index(self):
        with mock.patch.object(benchmark, "Path") as path:
            path.return_value.resolve.return_value.parent.parent.__truediv__.return_value.__truediv__.return_value.is_file.return_value = False
            self.assertIsNone(benchmark.registry_latency())

    def test_install_throughput_extrapolates_eta(self):
        data = benchmark.install_throughput(size_mb=100, runs=1)
        self.assertEqual(data["sample_mb"], 8)
        self.assertEqual(data["size_mb"], 100)
        self.assertGreater(data["mb_per_s"], 0)
        self.assertAlmostEqual(
            data["eta_s"], 100 / data["mb_per_s"], places=1)

    def test_measure_collects_all_sections(self):
        with (mock.patch.object(benchmark, "startup_latency", return_value={"median_ms": 1}),
              mock.patch.object(benchmark, "parser_latency", return_value={"median_ms": 2}),
              mock.patch.object(benchmark, "tool_scan_latency", return_value={"median_ms": 3}),
              mock.patch.object(benchmark, "registry_latency", return_value=None),
              mock.patch.object(benchmark, "install_throughput",
                                return_value={"mb_per_s": 100, "eta_s": 1.5, "size_mb": 150})):
            data = benchmark.measure(runs=2, size_mb=150)
        self.assertEqual(set(data), {"runs", "startup", "parser", "tool_scan",
                                     "registry", "install"})
        self.assertIsNone(data["registry"])

    def test_format_report(self):
        data = {
            "startup": {"median_ms": 12.3},
            "parser": {"median_ms": 1.2, "ops_per_s": 833},
            "tool_scan": {"median_ms": 45.6},
            "registry": None,
            "install": {"mb_per_s": 120, "eta_s": 1.25, "size_mb": 150},
        }
        text = benchmark.format_report(data)
        self.assertIn("cold CLI startup", text)
        self.assertIn("12.3 ms", text)
        self.assertIn("skipped", text)
        self.assertIn("ETA 1.2 s", text)
        # Panel corners are "+" in ASCII fallback, box-drawing in Unicode.
        self.assertTrue("+" in text or "╭" in text)

    def test_cmd_benchmark_json(self):
        data = {"startup": {"median_ms": 1}}
        with (mock.patch.object(benchmark, "measure", return_value=data),
              redirect_stdout(io.StringIO()) as out):
            rc = commands.cmd_benchmark(mock.Mock(runs=1, size=10, json=True))
        self.assertEqual(rc, 0)
        self.assertIn('"startup"', out.getvalue())

    def test_cmd_benchmark_text(self):
        data = {
            "startup": {"median_ms": 1},
            "parser": {"median_ms": 1, "ops_per_s": 1000},
            "tool_scan": {"median_ms": 2},
            "registry": None,
            "install": {"mb_per_s": 200, "eta_s": 0.75, "size_mb": 150},
        }
        with (mock.patch.object(benchmark, "measure", return_value=data),
              redirect_stdout(io.StringIO()) as out):
            rc = commands.cmd_benchmark(mock.Mock(runs=1, size=150, json=False))
        self.assertEqual(rc, 0)
        self.assertIn("Benchmarks", out.getvalue())
        self.assertIn("ETA", out.getvalue())


if __name__ == "__main__":
    unittest.main()
