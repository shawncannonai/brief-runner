import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from brief_runner import Config, Engine, Ledger, gates, run_brief  # noqa: E402
from brief_runner import cli  # noqa: E402

FAKE = str(Path(__file__).with_name("fake_engine.py"))


def eng(name, mode):
    return Engine(name, [sys.executable, FAKE, mode], "stdin")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.brief = self.d / "b.md"
        self.brief.write_text("# do it\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def cfg(self, *engines, **kw):
        kw.setdefault("timeout", 10)
        kw.setdefault("kill_grace", 0.2)
        return Config(engines=list(engines), state_dir=self.d / "state", **kw)


class TestLoadGate(unittest.TestCase):
    def test_limit_parsing(self):
        self.assertIsNone(gates.load_limit(None))
        self.assertIsNone(gates.load_limit("off"))
        self.assertEqual(gates.load_limit(4), 4.0)
        with mock.patch("os.cpu_count", return_value=8):
            self.assertEqual(gates.load_limit("auto"), 12.0)

    def test_waits_then_passes(self):
        readings = iter([20.0, 15.0, 9.0])
        t = [0.0]
        ok, why = gates.wait_for_load(10, 60, 5, getload=lambda: next(readings),
                                      sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0])
        self.assertTrue(ok)
        self.assertEqual(t[0], 10)

    def test_holds_after_wait(self):
        t = [0.0]
        ok, why = gates.wait_for_load(10, 30, 10, getload=lambda: 25.0,
                                      sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0])
        self.assertFalse(ok)
        self.assertIn("above max_load 10", why)

    def test_no_load_average_is_open(self):
        self.assertEqual(gates.wait_for_load(1, 0, 1, getload=lambda: None), (True, ""))


class TestRunnerGates(Base):
    def test_held_load_runs_nothing(self):
        with mock.patch.object(gates, "load1", return_value=99.0):
            r = run_brief(self.brief, self.cfg(eng("a", "ok"), max_load=1, load_wait=0, load_poll=0.1))
        self.assertEqual(r.status, "held_load")
        self.assertEqual(r.attempts, [])
        self.assertEqual(cli.EXIT[r.status], 5)

    def test_quota_closes_lane_and_next_run_skips_it(self):
        cfg = self.cfg(eng("a", "quota"), eng("b", "ok"), lane_cooldown=600)
        r = run_brief(self.brief, cfg)
        self.assertEqual(r.status, "ok")
        self.assertEqual([a.engine for a in r.attempts], ["a", "b"])
        self.assertIsNotNone(gates.lane_closed_until(cfg.state_dir, "a"))
        r2 = run_brief(self.brief, cfg, force=True)
        self.assertEqual([a.engine for a in r2.attempts], ["b"], "closed lane skipped")
        rows = Ledger(cfg.state_dir / "ledger.jsonl").rows()
        self.assertTrue(any(x.get("event") == "lane_closed" for x in rows))

    def test_all_lanes_closed_is_held(self):
        cfg = self.cfg(eng("a", "quota"), lane_cooldown=600)
        self.assertEqual(run_brief(self.brief, cfg).status, "quota")
        r = run_brief(self.brief, cfg, force=True)
        self.assertEqual(r.status, "held_lanes")
        self.assertEqual(cli.EXIT[r.status], 6)

    def test_lane_reopens_after_cooldown_and_by_hand(self):
        st = self.d / "state"
        gates.close_lane(st, "a", 60, now=time.time() - 120)
        self.assertIsNone(gates.lane_closed_until(st, "a"))
        gates.close_lane(st, "a", 600)
        self.assertIsNotNone(gates.lane_closed_until(st, "a"))
        self.assertTrue(gates.open_lane(st, "a"))
        self.assertIsNone(gates.lane_closed_until(st, "a"))

    def test_cooldown_zero_never_closes(self):
        cfg = self.cfg(eng("a", "quota"), eng("b", "ok"), lane_cooldown=0)
        run_brief(self.brief, cfg)
        self.assertIsNone(gates.lane_closed_until(cfg.state_dir, "a"))


if __name__ == "__main__":
    unittest.main()
