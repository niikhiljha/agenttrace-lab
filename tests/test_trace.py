import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
import trace as T

class TestAnalyse(unittest.TestCase):
    def test_healthy_sample(self):
        r = T.analyse(T.SAMPLES["healthy"])
        self.assertEqual(r["summary"]["steps"], 6)
        self.assertEqual(r["summary"]["wall_ms"], 4200)
        self.assertGreater(r["summary"]["parallelism"], 1)  # parallel searches
        self.assertGreater(r["summary"]["cost_usd"], 0)
        self.assertEqual(r["critical_path"]["path"][0], "research-agent")

    def test_looping_detected(self):
        r = T.analyse(T.SAMPLES["looping"])
        titles = " ".join(f["title"] for f in r["findings"])
        self.assertIn("Possible loop", titles)
        self.assertIn("Context ballooning", titles)
        self.assertLess(r["score"], 70)

    def test_failing_retries(self):
        r = T.analyse(T.SAMPLES["failing"])
        self.assertEqual(r["summary"]["errors"], 2)
        self.assertTrue(any("retried" in f["title"] for f in r["findings"]))

    def test_otel_spans(self):
        spans = {"spans": [
            {"spanId": "a", "name": "chat gpt-4o", "startTimeUnixNano": "1700000000000000000",
             "endTimeUnixNano": "1700000002000000000",
             "attributes": {"gen_ai.request.model": "gpt-4o",
                            "gen_ai.usage.input_tokens": 1000,
                            "gen_ai.usage.output_tokens": 200}},
        ]}
        r = T.analyse(spans)
        self.assertEqual(r["summary"]["wall_ms"], 2000)
        self.assertEqual(r["steps"][0]["start_ms"], 0)
        self.assertAlmostEqual(r["summary"]["cost_usd"], (1000*2.5 + 200*10)/1e6, places=6)

    def test_langsmith_style_and_pricing_override(self):
        r = T.analyse({"runs": [{"name": "llm", "run_type": "llm", "duration_ms": 100,
                                 "model": "mystery", "usage": {"input_tokens": 1_000_000,
                                                               "output_tokens": 0}}]},
                      pricing_override={"input_per_m": 5, "output_per_m": 5})
        self.assertAlmostEqual(r["summary"]["cost_usd"], 5.0)

    def test_compare(self):
        c = T.compare(T.SAMPLES["looping"], T.SAMPLES["healthy"])
        self.assertLess(c["deltas"]["wall_ms"]["b"], c["deltas"]["wall_ms"]["a"])
        self.assertIn("verdict", c)

    def test_bad_input(self):
        for bad in ([], {}, [{"name": "x"}, "nope"], "not json"):
            with self.assertRaises(Exception):
                T.analyse(bad)

    def test_handle_sample_and_errors(self):
        self.assertIn("report", T.handle({"sample": "looping"}))
        with self.assertRaises(ValueError):
            T.handle({"sample": "nope"})
        with self.assertRaises(ValueError):
            T.handle({})

if __name__ == "__main__":
    unittest.main()
