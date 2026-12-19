"""Tests for the v1.4 boredom-relief commands."""
from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

from nupm import commands, fun, troll


class TestFun(unittest.TestCase):
    def test_pools_are_populated(self):
        for pool in (fun.FORTUNES, fun.FACTS, fun.DAD_JOKES, fun.EIGHT_BALL,
                     fun.ROASTS, fun.BLAMES, fun.EXCUSES):
            self.assertTrue(pool)
            self.assertTrue(all(isinstance(item, str) and item for item in pool))
        self.assertTrue(all(len(pair) == 2 for pair in fun.QUOTES))

    def test_simple_easter_eggs(self):
        self.assertIn(fun.fortune(), fun.FORTUNES)
        self.assertIn(fun.fact(), fun.FACTS)
        self.assertIn(fun.dadjoke(), fun.DAD_JOKES)
        self.assertIn(fun.excuse(), fun.EXCUSES)
        text, author = fun.QUOTES[0]
        with mock.patch.object(fun.random, "choice", return_value=(text, author)):
            result = fun.quote()
        self.assertIn(text, result)
        self.assertIn(author, result)

    def test_eight_ball_and_coinflip(self):
        self.assertIn("Ask me a question", fun.eight_ball("   "))
        answer = fun.eight_ball("will it work?")
        self.assertIn("will it work?", answer)
        self.assertTrue(any(item in answer for item in fun.EIGHT_BALL))
        self.assertIn(fun.coinflip(), ("HEADS", "TAILS"))

    def test_ascii_art(self):
        for name in ("logo", "cat", "shrug", "ship"):
            self.assertTrue(fun.ascii_art(name))
        self.assertEqual(fun.ascii_art("unknown"), fun.ascii_art("logo"))
        self.assertEqual(fun.ascii_art(" CAT "), fun.ascii_art("cat"))

    def test_roast_and_blame(self):
        self.assertIn("nobody", fun.roast("nobody"))
        self.assertIn("nobody", fun.blame("nobody"))
        self.assertIn("you", fun.roast(""))
        self.assertIn("the compiler", fun.blame(""))

    def test_timer_completes_silently(self):
        with (mock.patch.object(fun, "_quiet", return_value=True),
              mock.patch.object(fun.time, "monotonic", side_effect=[0.0, 5.0]),
              mock.patch.object(fun.time, "sleep") as sleep):
            self.assertEqual(fun.timer(5), 0)
        sleep.assert_not_called()

    def test_timer_visible_progress(self):
        with (mock.patch.object(fun, "_quiet", return_value=False),
              mock.patch.object(fun.time, "monotonic", side_effect=[0.0, 0.0, 2.0]),
              mock.patch.object(fun.time, "sleep")):
            self.assertEqual(fun.timer(2), 0)

    def test_pomodoro_and_countdown(self):
        with mock.patch.object(fun, "timer", return_value=0) as timer:
            fun.pomodoro(2)
        timer.assert_called_once_with(120, label="Pomodoro")
        with (mock.patch.object(fun, "_quiet", return_value=True),
              mock.patch.object(fun.time, "sleep")):
            self.assertEqual(fun.countdown(2), 0)

    def test_clock_and_list(self):
        self.assertRegex(fun.clock(), r"\d{2}:\d{2}:\d{2}")
        listing = fun.list_actions()
        self.assertIn("fortune", listing)
        self.assertIn("pomodoro", listing)

    def _args(self, action="fortune", value="", **kwargs):
        base = {"action": action, "value": value, "target": "", "seconds": 0,
                "minutes": 0, "json": False}
        base.update(kwargs)
        return mock.Mock(**base)

    def test_cmd_fun_text_and_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(commands.cmd_fun(self._args("fortune")), 0)
        self.assertIn("nupm fun", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out):
            commands.cmd_fun(self._args("fact", json=True))
        self.assertIn('"action": "fact"', out.getvalue())

    def test_cmd_fun_list(self):
        out = io.StringIO()
        with redirect_stdout(out):
            commands.cmd_fun(self._args("list"))
        self.assertIn("fortune", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            commands.cmd_fun(self._args("list", json=True))
        self.assertIn('"actions"', out.getvalue())

    def test_cmd_fun_toys(self):
        with mock.patch.object(fun, "timer", return_value=0) as timer:
            commands.cmd_fun(self._args("timer", seconds=4))
        timer.assert_called_once_with(4)
        with mock.patch.object(fun, "pomodoro", return_value=0) as pomodoro:
            commands.cmd_fun(self._args("pomodoro", value="2"))
        pomodoro.assert_called_once_with(2)
        with mock.patch.object(fun, "countdown", return_value=0) as countdown:
            commands.cmd_fun(self._args("countdown", seconds=3, json=True))
        countdown.assert_called_once_with(3)

    def test_cmd_fun_rest_and_art(self):
        out = io.StringIO()
        with redirect_stdout(out):
            commands.cmd_fun(self._args("ascii", value="cat"))
        self.assertIn("/\\_/", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            commands.cmd_fun(self._args("roast", value="the CI"))
        self.assertIn("the CI", out.getvalue())

    def test_cmd_fun_unknown_action(self):
        self.assertEqual(commands.cmd_fun(self._args("nope")), 2)

    def test_family_joke_counts_and_clamps(self):
        self.assertIn(fun.joke(), troll._TROLL_JOKES)
        # Count via a stub: the real pool contains multi-line jokes.
        with mock.patch.object(troll, "unique_jokes",
                               side_effect=lambda n: ["joke"] * n) as deal:
            self.assertEqual(len(fun.joke("3").splitlines()), 3)
            self.assertEqual(deal.call_args_list[-1].args[0], 3)
            fun.joke("abc")
            self.assertEqual(deal.call_args_list[-1].args[0], 1)
            fun.joke("0")
            self.assertEqual(deal.call_args_list[-1].args[0], 1)
            fun.joke("-2")
            self.assertEqual(deal.call_args_list[-1].args[0], 1)
            fun.joke("99999")
            self.assertEqual(deal.call_args_list[-1].args[0],
                             len(troll._TROLL_JOKES))

    def test_family_bored_and_cmd_routes(self):
        self.assertIn(fun.bored(), troll.BORED_ACTIVITIES)
        listing = fun.list_actions()
        self.assertIn("joke", listing)
        self.assertIn("bored", listing)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(commands.cmd_fun(self._args("joke", value="2")), 0)
        self.assertIn("nupm fun - joke", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(commands.cmd_fun(self._args("bored")), 0)
        self.assertIn("nupm fun - bored", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            commands.cmd_fun(self._args("joke", value="1", json=True))
        self.assertIn('"action": "joke"', out.getvalue())


if __name__ == "__main__":
    unittest.main()
