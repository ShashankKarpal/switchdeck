"""Unit tests for the pure functions in switchdeck.py.

Run from the repo root with the package venv, which provides rumps:

    ~/.switchdeck-venv/bin/python -m unittest discover -s tests -v

No engine, no network, no menu bar: everything here feeds hand-built
payloads shaped like cswap's --json output (schemaVersion 1, 0.25.0,
0.26.0, 0.29.0 and 1.2.0 fields) into the formatting and contract
functions. Cswap120Fixture runs the app's own engine calls against
FakeCswap120, a stand-in for _run that prints what cswap 1.2.0 prints;
Cswap160Fixture does the same for 1.6.0.
"""
import copy
import json
import os
import stat
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import switchdeck as sd  # noqa: E402


class EngineContract(unittest.TestCase):
    def setUp(self):
        self._saved = sd._ENGINE_VERSION

    def tearDown(self):
        sd._ENGINE_VERSION = self._saved

    def test_validated_engine_and_schema_pass(self):
        sd._ENGINE_VERSION = sd.VALIDATED_ENGINE
        self.assertIsNone(sd.engine_warning({"schemaVersion": sd.VALIDATED_SCHEMA_VERSION}))

    def test_version_drift_warns(self):
        sd._ENGINE_VERSION = "0.99.0"
        warn = sd.engine_warning({"schemaVersion": sd.VALIDATED_SCHEMA_VERSION})
        self.assertIn("0.99.0", warn)
        self.assertIn(sd.VALIDATED_ENGINE, warn)

    def test_schema_drift_warns(self):
        sd._ENGINE_VERSION = sd.VALIDATED_ENGINE
        warn = sd.engine_warning({"schemaVersion": 2})
        self.assertIn("schema 2", warn)

    def test_unknown_engine_version_is_not_a_warning(self):
        # A missing engine is the retry row's job, not the warning row's.
        # The probe is stubbed to fail: with only the cache cleared,
        # engine_version() asks the installed cswap, and this test then
        # passed or failed with whatever engine the Mac had.
        sd._ENGINE_VERSION = None
        with mock.patch.object(sd, "_run", return_value=(1, "", "no engine")):
            self.assertIsNone(sd.engine_warning(None))

    def test_1_2_0_payload_is_validated_and_renders_as_before(self):
        # The pin tripwire: this literal moves with VALIDATED_ENGINE, after
        # the round trip (0.29.0 on 2026-11-01, 1.2.0 in the decision log).
        # 0.27 to 0.29 add optional row fields (loginExpiresAt, threshold,
        # usageError, usageRetryAt) and 1.2.0 the row field plan, all in the
        # rich rows below; schemaVersion stays 1 and the row reads exactly
        # as the base shape does. 1.2.0's null-pct windows are covered in
        # Cswap120Fixture; usage.rejected is not read yet (decision log
        # 2026-11-30).
        sd._ENGINE_VERSION = "1.2.0"
        payload = {"schemaVersion": 1, "activeAccountNumber": 1, "accounts": []}
        self.assertIsNone(sd.engine_warning(payload))
        base = {"usage": {"fiveHour": {"pct": 44.0}}, "usageAgeSeconds": 12}
        rich = dict(base, loginExpiresAt="2027-01-01T00:00:00Z", threshold=85,
                    plan=copy.deepcopy(LIST_1_2_0["accounts"][0]["plan"]))
        self.assertEqual(sd.usage_line(rich), sd.usage_line(base))
        stale = {"usage": None, "usageStatus": "unavailable",
                 "lastGoodUsage": {"fiveHour": {"pct": 44.0}},
                 "lastGoodAgeSeconds": 60}
        stale_rich = dict(stale, usageError="http-429",
                          usageRetryAt="2026-11-01T17:00:00Z")
        self.assertEqual(sd.usage_line(stale_rich), sd.usage_line(stale))


class FormatUsage(unittest.TestCase):
    def test_fixed_order_and_labels(self):
        u = {"sevenDay": {"pct": 40.4}, "fiveHour": {"pct": 91.6}, "spend": {"pct": 10}}
        self.assertEqual(sd.fmt_usage(u), "5h 92% - 7d 40% - spend 10%")

    def test_scoped_windows_render_by_name_after_7d_and_unknown_dict_last(self):
        # 0.26.0 sends scoped as a list of per-model weekly windows carrying
        # a name; they render after 7d under that name. An unknown dict
        # window still renders under its raw key, last.
        u = {"fiveHour": {"pct": 5}, "spend": {"pct": 1},
             "scoped": [{"pct": 50, "name": "Fable"}, {"pct": 3}],
             "later": {"pct": 7}}
        self.assertEqual(sd.fmt_usage(u), "5h 5% - Fable 50% - scoped 3% - spend 1% - later 7%")

    def test_empty_or_wrong_type(self):
        self.assertEqual(sd.fmt_usage(None), "usage n/a")
        self.assertEqual(sd.fmt_usage({}), "usage n/a")


class RichUsage(unittest.TestCase):
    LIVE = {"fiveHour": {"pct": 25.0, "clock": "15:30", "countdown": "4h 27m"},
            "sevenDay": {"pct": 23.0, "clock": "Sep 7 17:30", "aheadOfPace": False,
                         "willLastToReset": True},
            "scoped": [{"pct": 45.0, "name": "Fable", "clock": "Sep 7 17:30",
                        "aheadOfPace": False, "willLastToReset": True}]}

    def test_reset_clock_follows_the_tightest_window(self):
        self.assertEqual(sd.fmt_usage_rich(self.LIVE),
                         "5h 25% - 7d 23% - Fable 45% (resets Sep 7 17:30) - on pace")

    def test_reset_clock_omitted_when_engine_gives_none(self):
        u = {"fiveHour": {"pct": 60}, "sevenDay": {"pct": 10}}
        self.assertEqual(sd.fmt_usage_rich(u), "5h 60% - 7d 10%")

    def test_pace_chip_states(self):
        self.assertIsNone(sd.pace_chip({"fiveHour": {"pct": 1}}))
        self.assertEqual(sd.pace_chip({"sevenDay": {"pct": 1, "aheadOfPace": False,
                                                    "willLastToReset": True}}), "on pace")
        self.assertEqual(sd.pace_chip({"sevenDay": {"pct": 1, "aheadOfPace": True,
                                                    "willLastToReset": True}}), "ahead of pace")
        # Any weekly window that will not last to its reset wins.
        self.assertEqual(sd.pace_chip({"sevenDay": {"pct": 1, "aheadOfPace": False,
                                                    "willLastToReset": True},
                                       "scoped": [{"pct": 90, "name": "Fable",
                                                   "aheadOfPace": True,
                                                   "willLastToReset": False}]}),
                         "will cap early")
        # 0.25.0 shape: no pace fields at all, no chip.
        self.assertIsNone(sd.pace_chip({"sevenDay": {"pct": 40}}))

    def test_usage_line_uses_rich_form_for_live_and_plain_for_last_good(self):
        acc = {"usage": self.LIVE, "usageAgeSeconds": 12}
        self.assertTrue(sd.usage_line(acc).endswith("(resets Sep 7 17:30) - on pace"))
        stale = {"usage": None, "usageStatus": "unavailable",
                 "lastGoodUsage": self.LIVE, "lastGoodAgeSeconds": 4000}
        self.assertEqual(sd.usage_line(stale),
                         "5h 25% - 7d 23% - Fable 45% (stale <1d, unavailable)")


class UsageLine(unittest.TestCase):
    def test_fresh_usage_has_no_marker(self):
        acc = {"usage": {"fiveHour": {"pct": 12}}, "usageAgeSeconds": 39.4}
        self.assertEqual(sd.usage_line(acc), "5h 12%")

    def test_old_usage_gets_age_marker(self):
        acc = {"usage": {"fiveHour": {"pct": 12}}, "usageAgeSeconds": 900}
        self.assertEqual(sd.usage_line(acc), "5h 12% (15m old)")
        acc["usageAgeSeconds"] = 7200
        self.assertEqual(sd.usage_line(acc), "5h 12% (2h old)")

    def test_missing_age_field_is_treated_as_fresh(self):
        # 0.25.0 rows have no usageAgeSeconds at all.
        acc = {"usage": {"fiveHour": {"pct": 12}}}
        self.assertEqual(sd.usage_line(acc), "5h 12%")

    def test_null_usage_falls_back_to_last_good_with_staleness(self):
        acc = {"usage": None, "usageStatus": "relogin_required",
               "lastGoodUsage": {"fiveHour": {"pct": 3}, "sevenDay": {"pct": 30}},
               "lastGoodAgeSeconds": 3 * 86400 + 5}
        self.assertEqual(sd.usage_line(acc), "5h 3% - 7d 30% (stale 3d, relogin required)")

    def test_null_usage_without_last_good(self):
        self.assertEqual(sd.usage_line({"usage": None, "usageStatus": "token_expired"}),
                         "usage n/a")


class SessionActivity(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.saved = sd.CLAUDE_PROJECTS_DIR
        sd.CLAUDE_PROJECTS_DIR = self.root

    def tearDown(self):
        sd.CLAUDE_PROJECTS_DIR = self.saved
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def _transcript(self, cwd, sid, age_seconds):
        d = os.path.join(self.root, sd.encode_project_dir(cwd))
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, sid + ".jsonl")
        with open(p, "w") as f:
            f.write("{}\n")
        import time
        t = time.time() - age_seconds
        os.utime(p, (t, t))
        return p

    def test_project_dir_encoding_matches_claude_code(self):
        self.assertEqual(sd.encode_project_dir("/Users/me/.local"), "-Users-me--local")
        self.assertEqual(sd.encode_project_dir("/Users/me/Desktop/Codex"),
                         "-Users-me-Desktop-Codex")

    def test_busy_when_transcript_written_recently(self):
        self._transcript("/Users/me/proj-a", "aaa", 2)
        self._transcript("/Users/me/proj-b", "bbb", 120)
        sessions = [{"pid": 1, "cwd": "/Users/me/proj-a", "sessionId": "aaa"},
                    {"pid": 2, "cwd": "/Users/me/proj-b", "sessionId": "bbb"},
                    {"pid": 3, "cwd": "/Users/me/proj-c", "sessionId": "ccc"}]  # no transcript
        act = sd.session_activity(sessions)
        self.assertEqual(act, {"live": 3, "busy": 1})

    def test_transcripts_are_never_opened(self):
        import builtins
        self._transcript("/Users/me/proj-a", "aaa", 1)
        real_open = builtins.open

        def guard(path, *a, **kw):
            if str(path).endswith(".jsonl"):
                raise AssertionError("transcript opened: %s" % path)
            return real_open(path, *a, **kw)

        builtins.open = guard
        try:
            act = sd.session_activity([{"pid": 1, "cwd": "/Users/me/proj-a",
                                        "sessionId": "aaa"}])
        finally:
            builtins.open = real_open
        self.assertEqual(act["busy"], 1)

    def test_malformed_session_entries_degrade_to_count_only(self):
        act = sd.session_activity([{"pid": 1}, "junk", None])
        self.assertEqual(act, {"live": 3, "busy": 0})

    def test_live_sessions_line(self):
        self.assertIsNone(sd.live_sessions_line({"live": 0, "busy": 0}))
        self.assertEqual(sd.live_sessions_line({"live": 2, "busy": 0}),
                         "2 live CLI session(s), idle: switch applies in ~30s, not mid-reply")
        self.assertEqual(sd.live_sessions_line({"live": 2, "busy": 1}),
                         "2 live CLI session(s), 1 busy: switch applies in ~30s, not mid-reply")


class TitleText(unittest.TestCase):
    DATA = {"activeAccountNumber": 2, "accounts": [
        {"number": 1, "active": False, "usage": {"fiveHour": {"pct": 80}}},
        {"number": 2, "active": True, "usage": {"fiveHour": {"pct": 25.4},
                                                "sevenDay": {"pct": 23},
                                                "scoped": [{"pct": 45.2, "name": "Fable"}]}}]}

    def setUp(self):
        self.saved = (sd.SHORT_LABELS, sd.TITLE_USAGE)
        sd.SHORT_LABELS = {1: "1", 2: "2"}
        sd.TITLE_USAGE = True

    def tearDown(self):
        sd.SHORT_LABELS, sd.TITLE_USAGE = self.saved

    def test_title_carries_tightest_window_of_the_active_slot(self):
        self.assertEqual(sd.title_text(self.DATA), u"⇄ 2 45%")

    def test_title_without_live_usage_is_label_only(self):
        data = {"activeAccountNumber": 2, "accounts": [
            {"number": 2, "active": True, "usage": None,
             "lastGoodUsage": {"fiveHour": {"pct": 90}}}]}
        self.assertEqual(sd.title_text(data), u"⇄ 2")

    def test_title_without_engine_data(self):
        self.assertEqual(sd.title_text(None), u"⇄ ?")
        self.assertEqual(sd.title_text({"accounts": []}), u"⇄ ?")

    def test_title_usage_can_be_switched_off_locally(self):
        sd.TITLE_USAGE = False
        self.assertEqual(sd.title_text(self.DATA), u"⇄ 2")

    def test_title_carries_pending_count_for_the_active_slot_only(self):
        self.assertEqual(sd.title_text(self.DATA, badge={1: 4, 2: 3}), u"⇄ 2 45% [3]")
        self.assertEqual(sd.title_text(self.DATA, badge={1: 4, 2: 0}), u"⇄ 2 45%")
        self.assertEqual(sd.title_text(self.DATA, badge=None), u"⇄ 2 45%")


class BadgeCounts(unittest.TestCase):
    def setUp(self):
        self.saved = (sd.BADGE_CMD, sd.BADGE_SLOT_KEYS, sd._run)
        sd.BADGE_SLOT_KEYS = {1: "account 1", 2: "account 2"}

    def tearDown(self):
        sd.BADGE_CMD, sd.BADGE_SLOT_KEYS, sd._run = self.saved

    def test_parse_maps_account_keys_to_slots(self):
        out = '{"schemaVersion": 1, "accounts": {"account 1": 4, "account 2": 3}}'
        self.assertEqual(sd.parse_badge(out), {1: 4, 2: 3})

    def test_unknown_schema_or_error_or_junk_is_none(self):
        self.assertIsNone(sd.parse_badge('{"schemaVersion": 2, "accounts": {"account 1": 1}}'))
        self.assertIsNone(sd.parse_badge('{"schemaVersion": 1, "error": "BridgeRootMissing"}'))
        self.assertIsNone(sd.parse_badge("not json"))
        self.assertIsNone(sd.parse_badge(""))

    def test_counts_are_non_negative_ints_only(self):
        out = '{"schemaVersion": 1, "accounts": {"account 1": "4", "account 2": -1, "account 3": 7}}'
        self.assertEqual(sd.parse_badge(out), {})

    def test_badge_off_by_default_and_runs_command_when_set(self):
        sd.BADGE_CMD = None
        self.assertIsNone(sd.badge_counts())
        sd.BADGE_CMD = ["fake-badge"]
        seen = {}

        def fake_run(cmd, timeout=30):
            seen["cmd"], seen["timeout"] = cmd, timeout
            return 0, '{"schemaVersion": 1, "accounts": {"account 1": 0, "account 2": 2}}', ""

        sd._run = fake_run
        self.assertEqual(sd.badge_counts(), {1: 0, 2: 2})
        self.assertEqual(seen["cmd"], ["fake-badge"])
        self.assertLessEqual(seen["timeout"], 10)

    def test_failed_command_is_none(self):
        sd.BADGE_CMD = ["fake-badge"]
        sd._run = lambda cmd, timeout=30: (1, '{"schemaVersion": 1, "error": "X"}', "")
        self.assertIsNone(sd.badge_counts())

    def test_row_and_title_suffixes(self):
        self.assertEqual(sd.badge_suffix({1: 4, 2: 0}, 1), " - 4 pending")
        self.assertEqual(sd.badge_suffix({1: 4, 2: 0}, 2), "")
        self.assertEqual(sd.badge_suffix(None, 1), "")
        self.assertEqual(sd.badge_suffix({1: 1}, 1), " - 1 pending")


class DrivingWindow(unittest.TestCase):
    def test_picks_window_over_threshold(self):
        poll = {"threshold": 90, "windowsPct": {"1": {"fiveHour": 91, "sevenDay": 95}}}
        self.assertEqual(sd.driving_window(poll, 1), ("sevenDay", 95))

    def test_no_windows(self):
        self.assertEqual(sd.driving_window({"windowsPct": {}}, 1), (None, None))
        self.assertEqual(sd.driving_window(None, 1), (None, None))

    def test_highest_window_when_none_is_over_the_threshold(self):
        """The fallback: nothing at or over the threshold, or no threshold
        in the poll, names the slot's highest window."""
        wins = {"windowsPct": {"1": {"fiveHour": 85, "sevenDay": 40}}}
        for poll in (dict(wins, threshold=90), wins):
            with self.subTest(threshold=poll.get("threshold")):
                self.assertEqual(sd.driving_window(poll, 1), ("fiveHour", 85))

    def test_threshold_filter_keeps_a_nan_window_out(self):
        """NaN met first while a finite window is over the threshold: the
        finite window is named. Kept from 2026-11-03; since the non-finite
        fix the NaN is skipped before the threshold filter runs, so this
        pins the result, no longer the filter itself."""
        poll = {"threshold": 90,
                "windowsPct": {"1": {"fiveHour": float("nan"), "sevenDay": 95}}}
        self.assertEqual(sd.driving_window(poll, 1), ("sevenDay", 95))

    def test_nan_met_first_with_nothing_over_the_threshold_is_skipped(self):
        """A NaN window is skipped like a missing one, with nothing over the
        threshold and with no threshold at all; before the fix max() kept
        the NaN it met first and narration_outcome's round() raised."""
        wins = {"windowsPct": {"1": {"fiveHour": float("nan"), "sevenDay": 40}}}
        for poll in (dict(wins, threshold=90), wins):
            with self.subTest(threshold=poll.get("threshold")):
                self.assertEqual(sd.driving_window(poll, 1), ("sevenDay", 40))

    def test_infinity_window_is_skipped(self):
        poll = {"threshold": 90,
                "windowsPct": {"1": {"fiveHour": float("inf"), "sevenDay": 40}}}
        self.assertEqual(sd.driving_window(poll, 1), ("sevenDay", 40))

    def test_negative_infinity_window_is_skipped(self):
        poll = {"windowsPct": {"1": {"fiveHour": float("-inf")}}}
        self.assertEqual(sd.driving_window(poll, 1), (None, None))

    def test_bool_window_is_skipped(self):
        """True is an int in Python and would read as 1 percent."""
        poll = {"windowsPct": {"1": {"fiveHour": True, "sevenDay": 0}}}
        self.assertEqual(sd.driving_window(poll, 1), ("sevenDay", 0))
        poll = {"windowsPct": {"1": {"fiveHour": True}}}
        self.assertEqual(sd.driving_window(poll, 1), (None, None))

    def test_int_too_large_for_a_float_stays_usable(self):
        """Review round 1: math.isfinite raises OverflowError on an int too
        large for a float; any non-bool int is finite, so it must pass."""
        big = 10 ** 400
        poll = {"threshold": 90, "windowsPct": {"1": {"fiveHour": big}}}
        self.assertEqual(sd.driving_window(poll, 1)[0], "fiveHour")
        # No crash is the contract here, not this exact (absurd) text.
        self.assertTrue(sd.fmt_usage({"fiveHour": {"pct": big}}).startswith("5h "))

    def test_unusable_window_never_reaches_round_in_the_menu_text(self):
        """The same values in a usage window's pct are skipped like a window
        without a pct, so the slot row and the title render the rest."""
        saved = (sd.SHORT_LABELS, sd.TITLE_USAGE)
        self.addCleanup(lambda: (setattr(sd, "SHORT_LABELS", saved[0]),
                                 setattr(sd, "TITLE_USAGE", saved[1])))
        sd.SHORT_LABELS, sd.TITLE_USAGE = {1: "1"}, True
        for bad in (float("nan"), float("inf"), float("-inf"), True, "50"):
            with self.subTest(pct=bad):
                u = {"fiveHour": {"pct": bad}, "sevenDay": {"pct": 20}}
                self.assertEqual(sd.fmt_usage(u), "7d 20%")
                self.assertEqual(sd.fmt_usage_rich(u), "7d 20%")
                data = {"accounts": [{"active": True, "number": 1, "usage": u}]}
                self.assertEqual(sd.title_text(data), u"⇄ 1 20%")


class ClickLogMode(unittest.TestCase):
    def test_existing_world_readable_log_is_tightened(self):
        saved = sd.CLICK_LOG
        fd, path = tempfile.mkstemp()
        os.close(fd)
        try:
            os.chmod(path, 0o644)
            sd.CLICK_LOG = path
            sd.log_click("test line")
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o600)
            with open(path) as f:
                self.assertIn("test line", f.read())
        finally:
            sd.CLICK_LOG = saved
            os.unlink(path)

    def test_new_log_is_created_0600(self):
        saved = sd.CLICK_LOG
        d = tempfile.mkdtemp()
        path = os.path.join(d, "clicks.log")
        try:
            sd.CLICK_LOG = path
            sd.log_click("first")
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        finally:
            sd.CLICK_LOG = saved
            os.unlink(path)
            os.rmdir(d)


class ActiveSlotRow(unittest.TestCase):
    """The active slot's row has a do-nothing callback, so macOS draws it in
    normal text (callback=None greys a menu item out), and clicking it never
    switches or calls the engine. The real _render runs on a stand-in self
    with rumps.MenuItem recorded, so no menu bar is needed."""

    class _Item:
        def __init__(self, title, callback=None):
            self.title, self.callback = title, callback

    def test_active_row_is_clickable_and_does_nothing(self):
        import types
        noop = getattr(sd.SwitchDeck, "_active_row_click", None)
        self.assertIsNotNone(noop, "SwitchDeck._active_row_click is missing")
        added = []
        menu = types.SimpleNamespace(clear=lambda: added.clear(), add=added.append)
        switch_cb = object()
        fake = types.SimpleNamespace(menu=menu, title=None, codex_line="",
                                     refresh=None, refresh_all=None, _quit=None,
                                     _open_codex=None, _make_open_desktop=None)
        fake._make_switch = mock.Mock(return_value=switch_cb)
        fake._active_row_click = types.MethodType(noop, fake)
        data = {"accounts": [
            {"number": 1, "active": False, "usage": {"fiveHour": {"pct": 4}}},
            {"number": 2, "active": True, "usage": {"fiveHour": {"pct": 21}}}]}
        with mock.patch.object(sd.rumps, "MenuItem", self._Item), \
                mock.patch.object(sd, "_run", side_effect=AssertionError("engine called")):
            sd.SwitchDeck._render(fake, data, None, None, "org", {"live": 0, "busy": 0})
            # the slot rows are the first two items, in slot-number order;
            # a list, so two slots sharing one label stay two rows
            slot_rows = added[:2]
            self.assertTrue(all(isinstance(it, self._Item) for it in slot_rows))
            active = [it for it in slot_rows if it.title.startswith(u"✓")]
            self.assertEqual(active, [slot_rows[1]])
            self.assertIsNotNone(active[0].callback)
            self.assertIsNot(active[0].callback, switch_cb)
            self.assertIsNone(active[0].callback(active[0]))
        fake._make_switch.assert_called_once()
        self.assertEqual(fake._make_switch.call_args[0][0], 1)
        self.assertIs(slot_rows[0].callback, switch_cb)


class NarrationOutcome(unittest.TestCase):
    POLL = {"event": "poll", "threshold": 90,
            "windowsPct": {"1": {"fiveHour": 91, "sevenDay": 40}}}

    def test_new_would_switch_notifies_and_sets_key(self):
        events = [self.POLL, {"event": "switch", "from": {"number": 1}, "to": {"number": 2}}]
        out = sd.narration_outcome(0, events, None)
        self.assertEqual(out.key, (1, 2, "fiveHour"))
        self.assertIn("would-switch 1->2 fiveHour at 91%", out.log_line)
        self.assertNotIn("deduped", out.log_line)
        self.assertIn("Would switch slot 1 to slot 2", out.notify_message)
        self.assertIsNone(out.menu_row)

    def test_same_condition_is_deduped_but_still_logged(self):
        events = [self.POLL, {"event": "switch", "from": {"number": 1}, "to": {"number": 2}}]
        out = sd.narration_outcome(0, events, (1, 2, "fiveHour"))
        self.assertEqual(out.key, (1, 2, "fiveHour"))
        self.assertIn("(deduped)", out.log_line)
        self.assertIsNone(out.notify_message)

    def test_no_switch_clears_key_silently(self):
        out = sd.narration_outcome(2, [self.POLL, {"event": "no-switch", "reason": "below"}],
                                   (1, 2, "fiveHour"))
        self.assertIsNone(out.key)
        self.assertIsNone(out.log_line)
        self.assertIsNone(out.notify_message)
        self.assertIsNone(out.menu_row)

    def test_error_logs_and_returns_menu_row_without_notification(self):
        out = sd.narration_outcome(1, [{"event": "error", "error": "engine down"}], None)
        self.assertIn("auto-dryrun error rc=1 engine down", out.log_line)
        self.assertIsNone(out.notify_message)
        self.assertTrue(out.menu_row.startswith("auto dry-run error: engine down"))
        self.assertIsNone(out.key)

    def test_blocked_by_exit_code(self):
        out = sd.narration_outcome(3, [], None)
        self.assertIn("blocked rc=3", out.log_line)
        self.assertTrue(out.menu_row.startswith("auto dry-run blocked"))


class RefreshPumpBehaviour(unittest.TestCase):
    def test_result_is_parked_once_and_taken_once(self):
        pump = sd.RefreshPump()
        self.assertTrue(pump.start(lambda: {"n": 1}))
        pump.join(5)
        self.assertEqual(pump.take(), {"n": 1})
        self.assertIsNone(pump.take())
        self.assertFalse(pump.busy)

    def test_overlapping_start_is_refused_while_in_flight(self):
        import threading
        gate = threading.Event()

        def slow():
            gate.wait(5)
            return "done"

        pump = sd.RefreshPump()
        self.assertTrue(pump.start(slow))
        self.assertTrue(pump.busy)
        self.assertFalse(pump.start(slow))
        gate.set()
        pump.join(5)
        self.assertEqual(pump.take(), "done")
        self.assertFalse(pump.busy)

    def test_exception_clears_in_flight_and_parks_error(self):
        def boom():
            raise RuntimeError("engine exploded")

        pump = sd.RefreshPump()
        self.assertTrue(pump.start(boom))
        pump.join(5)
        self.assertFalse(pump.busy)
        result = pump.take()
        self.assertIsInstance(result, sd.CollectError)
        self.assertIn("engine exploded", str(result))
        self.assertTrue(pump.start(lambda: 1))
        pump.join(5)


class CollectSnapshot(unittest.TestCase):
    def test_snapshot_uses_engine_functions_and_carries_all_fields(self):
        saved = (sd.cswap_list, sd.cswap_auto_dryrun, sd.active_org,
                 sd.live_claude_sessions, sd._ENGINE_VERSION, sd.AUTO_NARRATE)
        try:
            sd._ENGINE_VERSION = sd.VALIDATED_ENGINE
            sd.AUTO_NARRATE = True
            sd.cswap_list = lambda: {"schemaVersion": 1, "activeAccountNumber": 2,
                                     "accounts": [{"number": 2, "active": True,
                                                   "usage": {"fiveHour": {"pct": 9}}}]}
            sd.cswap_auto_dryrun = lambda: (2, [{"event": "no-switch"}])
            sd.active_org = lambda: ("Org", "abcd1234")
            sd.live_claude_sessions = lambda: [{"pid": 1}]
            snap = sd.collect_snapshot()
            self.assertEqual(snap["data"]["activeAccountNumber"], 2)
            self.assertIsNone(snap["warn"])
            self.assertEqual(snap["auto"], (2, [{"event": "no-switch"}]))
            self.assertEqual(snap["org"], "Org")
            self.assertEqual(snap["live"], 1)
            self.assertEqual(snap["busy"], 0)  # pid 1 has no transcript
            self.assertIsInstance(snap["desktop"], list)
        finally:
            (sd.cswap_list, sd.cswap_auto_dryrun, sd.active_org,
             sd.live_claude_sessions, sd._ENGINE_VERSION, sd.AUTO_NARRATE) = saved

    def test_desktop_status_never_raises(self):
        saved = sd._desktop

        class Boom(object):
            @staticmethod
            def status():
                raise RuntimeError("shim exploded")

        try:
            sd._desktop = Boom
            self.assertEqual(sd.desktop_status(), [])
            sd._desktop = None
            self.assertEqual(sd.desktop_status(), [])
        finally:
            sd._desktop = saved

    def test_narration_off_skips_the_dry_run(self):
        saved = (sd.cswap_list, sd.cswap_auto_dryrun, sd.active_org,
                 sd.live_claude_sessions, sd.AUTO_NARRATE)
        calls = []
        try:
            sd.AUTO_NARRATE = False
            sd.cswap_list = lambda: None
            sd.cswap_auto_dryrun = lambda: calls.append("dryrun")
            sd.active_org = lambda: ("?", "?")
            sd.live_claude_sessions = lambda: []
            snap = sd.collect_snapshot()
            self.assertIsNone(snap["auto"])
            self.assertEqual(calls, [])
        finally:
            (sd.cswap_list, sd.cswap_auto_dryrun, sd.active_org,
             sd.live_claude_sessions, sd.AUTO_NARRATE) = saved


# cswap 1.2.0 fake (2026-11-28). Shapes as the 1.2.0 source prints them
# (claude_swap json_output.py, autoswitch.py, switcher.py and cli.py, read
# in the installed engine): `--version` prints "cswap 1.2.0"; `list --json`
# and `switch N --json` print json.dumps(payload, indent=2), and a failure
# prints the error envelope and exits 1; `auto --once --dry-run --json`
# prints one compact JSON event per line and exits 0 on a would-switch, 2
# on no action. New for this app in 1.2.0: the optional row field "plan",
# and a window may carry "pct": null (it keeps its reset strings; the
# poll's windowsPct leaves it out). Placeholder identities only. Clocks
# and countdowns read as the engine prints them at 2026-11-28 07:01 UTC
# on a Mac at UTC+4.
PLAN_1_2_0 = {"label": "Team", "tier": "team", "expired": False,
              "fetchedAt": "2026-11-28T04:00:00Z"}


def _row_1_2_0(number, active, usage):
    """One list --json row in 1.2.0 field order, with live usage."""
    return {"number": number, "email": "slot%d@example.com" % number,
            "organizationName": "Example Org",
            "organizationUuid": "00000000-0000-4000-8000-00000000000%d" % number,
            "isOrganization": True, "active": active, "usageStatus": "ok",
            "usage": usage, "plan": dict(PLAN_1_2_0),
            "usageFetchedAt": "2026-11-28T07:00:48Z", "usageAgeSeconds": 12.0}


LIST_1_2_0 = {"schemaVersion": 1, "activeAccountNumber": 2, "accounts": [
    _row_1_2_0(1, False, {
        "fiveHour": {"pct": 80.0, "resetsAt": "2026-11-28T09:00:00+00:00",
                     "countdown": "1h 59m", "clock": "13:00"},
        "sevenDay": {"pct": 31.0, "resetsAt": "2026-12-02T08:00:00+00:00",
                     "countdown": "4d 0h", "clock": "Dec 2 12:00",
                     "expectedPct": 42.3, "aheadOfPace": False,
                     "willLastToReset": True}}),
    _row_1_2_0(2, True, {
        "fiveHour": {"pct": None, "resetsAt": "2026-11-28T09:56:00+00:00",
                     "countdown": "2h 55m", "clock": "13:56"},
        "sevenDay": {"pct": 23.0, "resetsAt": "2026-12-03T05:00:00+00:00",
                     "countdown": "4d 21h", "clock": "Dec 3 09:00",
                     "expectedPct": 29.8, "aheadOfPace": False,
                     "willLastToReset": True}})]}

SLOT1_REF = {"number": 1, "email": "slot1@example.com"}
SLOT2_REF = {"number": 2, "email": "slot2@example.com"}
EVENT_HEAD = {"schemaVersion": 1, "ts": "2026-11-28T07:01:00Z"}

# (exit code, events): the default tick, nothing to do.
AUTO_QUIET_1_2_0 = (2, [
    dict(EVENT_HEAD, event="poll", active=SLOT2_REF,
         headroomPct={"1": 20.0, "2": 77.0}, threshold=90.0,
         windowsPct={"1": {"5h": 80.0, "7d": 31.0}, "2": {"7d": 23.0}}),
    dict(EVENT_HEAD, event="no-switch", reason="below-threshold",
         detail="7d 23% < 90%")])


def _poll_slot2_over_the_line():
    """The poll of a tick where slot 2's 7d window is over the line."""
    return dict(EVENT_HEAD, event="poll", active=dict(SLOT2_REF),
                headroomPct={"1": 69.0, "2": 8.0}, threshold=90.0,
                windowsPct={"1": {"5h": 12.0, "7d": 31.0}, "2": {"7d": 92.0}})


# A dry-run would-switch.
AUTO_WOULD_SWITCH_1_2_0 = (0, [
    _poll_slot2_over_the_line(),
    dict(EVENT_HEAD, event="switch", trigger="proactive",
         warnings=[], dryRun=True, **{"from": SLOT2_REF, "to": SLOT1_REF})])

# A blocked tick: every candidate was skipped, so none is viable (a dry run
# stops at the decision and never freshens a target, autoswitch.py 1606 in
# 1.2.0). 1.2.0 ends it with a no-switch event and exit 3; there is no
# "blocked" event kind. The commoner dry-run reasons (no-comparison,
# no-candidates) end the same way.
AUTO_BLOCKED_1_2_0 = (3, [
    _poll_slot2_over_the_line(),
    dict(EVENT_HEAD, event="no-switch", reason="no-viable-target", detail="")])

ERROR_1_2_0 = {"schemaVersion": 1,
               "error": {"type": "ClaudeSwitchError", "message": "example failure"}}


def switch_payload_1_2_0(to_number, switched=True,
                         from_number=LIST_1_2_0["activeAccountNumber"]):
    """switch N --json: from is the slot that was active and differs from
    to when it switched; a no-op says from == to and reason
    "already-active". from_number defaults to the fixture's active slot, so
    a switched payload to that slot must name another from_number."""
    if switched and from_number == to_number:
        raise ValueError("a switched payload needs from_number != to_number")
    to = {"number": to_number, "email": "slot%d@example.com" % to_number}
    if switched:
        frm = {"number": from_number, "email": "slot%d@example.com" % from_number}
        reason, message = "switched", "Switched to Account-%d (%s)"
    else:
        frm = dict(to)
        reason, message = "already-active", "Already on Account-%d (%s)"
    return {"schemaVersion": 1, "switched": switched, "from": frm, "to": to,
            "strategy": "direct", "reason": reason,
            "message": message % (to_number, to["email"]), "warnings": []}


class FakeCswap120(object):
    """Stands in for switchdeck._run and answers the four commands the app
    sends, as cswap 1.2.0 prints them. Any other command, or a binary other
    than CSWAP_BIN, fails the test: nothing here starts the real engine."""

    def __init__(self):
        self.calls = []
        self.version = "1.2.0"  # what --version prints after "cswap "
        self.list_payload = LIST_1_2_0
        self.auto = AUTO_QUIET_1_2_0
        self.switch = None  # (exit code, payload); None is a clean switch

    def __setattr__(self, name, value):
        # Every payload handed in is copied, so a test that edits one in
        # place cannot change the shared constants or another test.
        object.__setattr__(self, name, copy.deepcopy(value))

    def __call__(self, cmd, timeout=30):
        self.calls.append(list(cmd))
        if not cmd or cmd[0] != sd.CSWAP_BIN:
            raise AssertionError("not the engine binary: %r" % (cmd,))
        args = list(cmd[1:])
        if args == ["--version"]:
            return 0, "cswap %s\n" % self.version, ""
        if args == ["list", "--json"]:
            return 0, json.dumps(self.list_payload, indent=2) + "\n", ""
        if args == ["auto", "--once", "--dry-run", "--json"]:
            rc, events = self.auto
            return rc, "".join(json.dumps(e) + "\n" for e in events), ""
        if len(args) == 3 and args[0] == "switch" and args[2] == "--json":
            rc, payload = self.switch or (0, self._default_switch(int(args[1])))
            return rc, json.dumps(payload, indent=2) + "\n", ""
        raise AssertionError("not a command this app sends: %r" % (cmd,))

    def _default_switch(self, to_number):
        # As 1.2.0 answers: from is the slot this fake's list calls active;
        # a click on that slot itself is the already-active no-op.
        active = self.list_payload["activeAccountNumber"]
        if to_number == active:
            return switch_payload_1_2_0(to_number, switched=False)
        return switch_payload_1_2_0(to_number, from_number=active)


class _CswapFixture(unittest.TestCase):
    """Shared setup for the engine fixtures below; holds no test itself.
    FAKE replaces _run, so the real engine is never started. Local settings,
    the active org, sessions, the click log and banners are stubbed, so
    nothing on this Mac is read or written."""

    FAKE = None  # the fake engine class, set by each fixture

    class _Item:
        def __init__(self, title, callback=None):
            self.title, self.callback = title, callback

    def setUp(self):
        stubs = {
            # never the real engine, even if _run were not replaced
            "CSWAP_BIN": "/nonexistent/cswap-fake",
            # local_settings.py may set these; pin the repo defaults
            "SLOT_LABELS": {1: "primary", 2: "secondary"},
            "SHORT_LABELS": {1: "1", 2: "2"},
            "TITLE_USAGE": True, "AUTO_NARRATE": True,
            "BADGE_CMD": None, "CODEX_USAGE_CMD": None,
            "_ENGINE_VERSION": None,  # so --version is asked of the fake
            "active_org": lambda: ("Example Org", "00000000"),
            "live_claude_sessions": lambda: [],
            "desktop_status": lambda: [],
            "last_project": lambda: None,
            "log_click": mock.Mock(),
            "_notify": mock.Mock(),
            "_run": self.FAKE(),
        }
        for name, value in stubs.items():
            patcher = mock.patch.object(sd, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fake, self.notify, self.log_click = sd._run, sd._notify, sd.log_click


class Cswap120Fixture(_CswapFixture):
    """cswap 1.2.0 through the app's own engine calls (2026-11-28, upgrade
    prep): cswap_list, engine_version, cswap_auto_dryrun and the switch click
    parse what FakeCswap120 prints. The pin moved to 1.2.0 after the live
    menu round trip."""

    FAKE = FakeCswap120

    def test_list_parses_with_plan_ignored_and_a_null_window_without_figure(self):
        data = sd.cswap_list()
        self.assertEqual(self.fake.calls, [[sd.CSWAP_BIN, "list", "--json"]])
        # the payload really carries the two 1.2.0 additions
        self.assertEqual(data["accounts"][0]["plan"]["label"], "Team")
        self.assertIsNone(data["accounts"][1]["usage"]["fiveHour"]["pct"])
        rows = [sd.usage_line(acc) for acc in data["accounts"]]
        self.assertEqual(rows, ["5h 80% (resets 13:00) - 7d 31% - on pace",
                                "7d 23% (resets Dec 3 09:00) - on pace"])
        # the null 5h window shows no figure and lends no reset clock (13:56)
        self.assertNotIn("5h", rows[1])
        self.assertNotIn("13:56", rows[1])
        self.assertEqual(sd.title_text(data), u"⇄ 2 23%")
        # "plan" changes nothing: the same rows and title without it
        bare = copy.deepcopy(data)
        for acc in bare["accounts"]:
            del acc["plan"]
        self.assertEqual([sd.usage_line(acc) for acc in bare["accounts"]], rows)
        self.assertEqual(sd.title_text(bare), sd.title_text(data))
        # no window with a figure at all: "usage n/a" and a bare title, never
        # a made-up 0% or 100%
        for acc in data["accounts"]:
            for win in acc["usage"].values():
                win["pct"] = None
        self.assertEqual([sd.usage_line(acc) for acc in data["accounts"]],
                         ["usage n/a", "usage n/a"])
        self.assertEqual(sd.title_text(data), u"⇄ 2")

    def test_engine_row_is_gone_once_the_pin_is_1_2_0(self):
        # Tripwire: moved with the pin, after the live menu round trip.
        self.assertEqual(sd.VALIDATED_ENGINE, "1.2.0")
        snap = sd.collect_snapshot()
        self.assertEqual(self.fake.calls, [
            [sd.CSWAP_BIN, "list", "--json"],
            [sd.CSWAP_BIN, "--version"],
            [sd.CSWAP_BIN, "auto", "--once", "--dry-run", "--json"]])
        self.assertIsNone(snap["warn"])
        rc, events = snap["auto"]
        auto_row = sd.narration_outcome(rc, events, None).menu_row
        self.assertIsNone(auto_row)
        added = []
        app = types.SimpleNamespace(
            menu=types.SimpleNamespace(clear=added.clear, add=added.append),
            title=None, codex_line="", refresh=None, refresh_all=None,
            _quit=None, _open_codex=None, _make_open_desktop=None,
            _active_row_click=object(),
            _make_switch=lambda n, label: "switch %s" % n)
        with mock.patch.object(sd.rumps, "MenuItem", self._Item):
            sd.SwitchDeck._render(app, snap["data"], snap["warn"], auto_row,
                                  snap["org"], {"live": 0, "busy": 0})
        self.assertEqual([it.title for it in added[:2]], [
            u"     primary  -  5h 80% (resets 13:00) - 7d 31% - on pace",
            u"✓ secondary  -  7d 23% (resets Dec 3 09:00) - on pace"])
        self.assertIs(added[2], sd.rumps.separator)
        self.assertFalse([it for it in added
                          if "unvalidated" in (getattr(it, "title", None) or "")])
        self.assertEqual(app.title, u"⇄ 2 23%")

    def test_engine_row_shows_through_render_for_an_unpinned_engine(self):
        # The tripwire end to end (review 2026-11-30): an engine version the
        # pin does not name reaches the menu as one row after the slot rows,
        # before the separator, that does nothing when clicked.
        self.fake.version = "9.9.9"
        snap = sd.collect_snapshot()
        warn = "engine 9.9.9 unvalidated (validated: %s)" % sd.VALIDATED_ENGINE
        self.assertEqual(snap["warn"], warn)
        rc, events = snap["auto"]
        auto_row = sd.narration_outcome(rc, events, None).menu_row
        self.assertIsNone(auto_row)
        added = []
        app = types.SimpleNamespace(
            menu=types.SimpleNamespace(clear=added.clear, add=added.append),
            title=None, codex_line="", refresh=None, refresh_all=None,
            _quit=None, _open_codex=None, _make_open_desktop=None,
            _active_row_click=object(),
            _make_switch=lambda n, label: "switch %s" % n)
        with mock.patch.object(sd.rumps, "MenuItem", self._Item):
            sd.SwitchDeck._render(app, snap["data"], snap["warn"], auto_row,
                                  snap["org"], {"live": 0, "busy": 0})
        self.assertEqual([it.title for it in added[:3]], [
            u"     primary  -  5h 80% (resets 13:00) - 7d 31% - on pace",
            u"✓ secondary  -  7d 23% (resets Dec 3 09:00) - on pace",
            warn])
        self.assertIsNone(added[2].callback)
        self.assertIs(added[3], sd.rumps.separator)

    def test_switch_click_accepts_the_1_2_0_switch_payload(self):
        app = types.SimpleNamespace(refresh=mock.Mock())
        sd.SwitchDeck._make_switch(app, 1, "primary")(None)
        self.assertEqual(self.fake.calls, [[sd.CSWAP_BIN, "switch", "1", "--json"]])
        self.notify.assert_called_once_with(
            sd.APP_NAME, "Switched to primary", "Active org: Example Org (00000000...)")
        self.log_click.assert_called_once_with(
            "menubar switch-to 1 (primary) live_cli=0 busy=0 project=-")
        app.refresh.assert_called_once_with(None)

    def test_switch_click_never_reports_a_1_2_0_no_op_or_error_as_a_switch(self):
        # "switched": false with exit 0 means the slot was already active
        # (a menu up to 300 s stale). Today that shows "Switch failed"; the
        # wording is not pinned here (decision log 2026-11-28), only that no
        # switch is claimed or logged. The error envelope is a failure.
        cases = (("already-active, exit 0",
                  (0, switch_payload_1_2_0(1, switched=False)), None),
                 ("error envelope, exit 1", (1, ERROR_1_2_0), "Switch failed"))
        for name, answer, title in cases:
            with self.subTest(case=name):
                self.notify.reset_mock()
                self.log_click.reset_mock()
                self.fake.switch = answer
                app = types.SimpleNamespace(refresh=mock.Mock())
                sd.SwitchDeck._make_switch(app, 1, "primary")(None)
                shown = [c[0][1] for c in self.notify.call_args_list]
                self.assertFalse([s for s in shown if s.startswith("Switched to")], shown)
                if title:
                    self.assertEqual(shown, [title])
                self.log_click.assert_not_called()
                app.refresh.assert_called_once_with(None)

    def test_auto_dry_run_1_2_0_events_narrate(self):
        rc, events = sd.cswap_auto_dryrun()
        self.assertEqual((rc, [e["event"] for e in events]), (2, ["poll", "no-switch"]))
        quiet = sd.narration_outcome(rc, events, None)
        self.assertEqual((quiet.log_line, quiet.notify_message, quiet.key, quiet.menu_row),
                         (None, None, None, None))
        self.fake.auto = AUTO_WOULD_SWITCH_1_2_0
        rc, events = sd.cswap_auto_dryrun()
        self.assertEqual((rc, [e["event"] for e in events]), (0, ["poll", "switch"]))
        out = sd.narration_outcome(rc, events, None)
        self.assertEqual(out.key, (2, 1, "7d"))
        self.assertEqual(out.log_line, "auto-dryrun would-switch 2->1 7d at 92%")
        self.assertEqual(out.notify_message,
                         "Would switch slot 2 to slot 1, 7d at 92%. No switch performed.")
        self.assertIsNone(out.menu_row)
        # the blocked tick parses and narrating it does not raise; what it
        # should show is the next test, so only that sits under its mark
        self.fake.auto = AUTO_BLOCKED_1_2_0
        rc, events = sd.cswap_auto_dryrun()
        self.assertEqual((rc, [e.get("reason") for e in events]),
                         (3, [None, "no-viable-target"]))
        self.assertIsInstance(sd.narration_outcome(rc, events, None), sd.NarrationOutcome)
        self.assertEqual(self.fake.calls,
                         [[sd.CSWAP_BIN, "auto", "--once", "--dry-run", "--json"]] * 3)

    @unittest.expectedFailure
    def test_auto_dry_run_1_2_0_blocked_tick_shows_the_blocked_row(self):
        # Known gap, the same in 0.29.0 (decision log 2026-11-28): a blocked
        # tick ends with a no-switch event and exit 3, and narration_outcome
        # returns on no-switch before it checks exit 3, so no row and no log
        # line. The call path runs unmarked in the test above, so only these
        # two assertions are expected to fail. The round that fixes it removes
        # the expectedFailure mark.
        self.fake.auto = AUTO_BLOCKED_1_2_0
        out = sd.narration_outcome(*sd.cswap_auto_dryrun(), None)
        # from the engine's own event, not the event-less exit-3 path
        self.assertIn("blocked rc=3 no-viable-target", out.log_line or "")
        self.assertTrue((out.menu_row or "").startswith("auto dry-run blocked"))


# cswap 1.6.0 fake (2026-12-15). Read in the 1.6.0 wheel, compared with
# 1.2.0's: schemaVersion stays 1, and `list --json` gains one optional row
# field, "usableAt", on an account at its limit: the resetsAt of the last full
# window to reset (json_output.py). `auto` gains the no-switch reasons
# active-usage-stale, active-usage-refreshed and no-verified-target (exit 2)
# and the switch trigger active-stale, for an active account whose usage
# refresh is refused with a 429 (autoswitch.py). The command line this app
# uses and the switch payload are as in 1.2.0.
def _list_1_6_0():
    data = copy.deepcopy(LIST_1_2_0)
    full = data["accounts"][0]
    full["usage"]["fiveHour"]["pct"] = 100.0
    full["usableAt"] = full["usage"]["fiveHour"]["resetsAt"]
    return data


LIST_1_6_0 = _list_1_6_0()


def _blind_tick_1_6_0(*last):
    """A tick whose active slot 2 reads 63%, below the line, 22 minutes old."""
    return [dict(EVENT_HEAD, event="poll", active=dict(SLOT2_REF),
                 headroomPct={"1": 69.0, "2": 37.0}, threshold=90.0,
                 windowsPct={"1": {"5h": 12.0, "7d": 31.0}, "2": {"7d": 63.0}}),
            dict(EVENT_HEAD, **dict(last))]


class FakeCswap160(FakeCswap120):
    """The same four commands, as cswap 1.6.0 answers them."""

    def __init__(self):
        super().__init__()
        self.version = "1.6.0"
        self.list_payload = LIST_1_6_0


class Cswap160Fixture(_CswapFixture):
    """cswap 1.6.0 through the app's own engine calls (2026-12-15, upgrade
    prep). The pin stays at 1.2.0 until a round trip through the menu on
    1.6.0; the engine row test below moves with it."""

    FAKE = FakeCswap160

    def test_usable_at_on_a_slot_at_its_limit_changes_no_row_or_title(self):
        data = sd.cswap_list()
        self.assertEqual(data["accounts"][0]["usableAt"], "2026-11-28T09:00:00+00:00")
        self.assertEqual(data["schemaVersion"], sd.VALIDATED_SCHEMA_VERSION)
        rows = [sd.usage_line(acc) for acc in data["accounts"]]
        self.assertEqual(rows, ["5h 100% (resets 13:00) - 7d 31% - on pace",
                                "7d 23% (resets Dec 3 09:00) - on pace"])
        self.assertEqual(sd.title_text(data), u"⇄ 2 23%")
        # the same with the full slot as the active one
        data["activeAccountNumber"] = 1
        for acc in data["accounts"]:
            acc["active"] = acc["number"] == 1
        self.assertEqual(sd.title_text(data), u"⇄ 1 100%")
        del data["accounts"][0]["usableAt"]
        self.assertEqual([sd.usage_line(acc) for acc in data["accounts"]], rows)
        self.assertEqual(sd.title_text(data), u"⇄ 1 100%")

    def test_engine_row_reads_1_6_0_unvalidated_while_the_pin_is_1_2_0(self):
        # Tripwire: moves with the pin, after the live menu round trip.
        self.assertEqual(sd.VALIDATED_ENGINE, "1.2.0")
        snap = sd.collect_snapshot()
        self.assertEqual(self.fake.calls, [
            [sd.CSWAP_BIN, "list", "--json"],
            [sd.CSWAP_BIN, "--version"],
            [sd.CSWAP_BIN, "auto", "--once", "--dry-run", "--json"]])
        self.assertEqual(snap["warn"], "engine 1.6.0 unvalidated (validated: 1.2.0)")

    def test_auto_dry_run_1_6_0_new_reasons_stay_quiet_and_new_trigger_narrates(self):
        for reason in ("active-usage-stale", "active-usage-refreshed",
                       "no-verified-target"):
            with self.subTest(reason=reason):
                self.fake.auto = (2, _blind_tick_1_6_0(
                    ("event", "no-switch"), ("reason", reason),
                    ("detail", "7d 63% read 22m ago, usage refresh rate-limited")))
                rc, events = sd.cswap_auto_dryrun()
                self.assertEqual((rc, events[-1]["reason"]), (2, reason))
                out = sd.narration_outcome(rc, events, None)
                self.assertEqual((out.log_line, out.notify_message, out.key, out.menu_row),
                                 (None, None, None, None))
        # the move away from the unreadable slot: below its line, so the
        # driving window is simply its highest one
        self.fake.auto = (0, _blind_tick_1_6_0(
            ("event", "switch"), ("trigger", "active-stale"), ("from", SLOT2_REF),
            ("to", SLOT1_REF), ("warnings", []), ("dryRun", True)))
        out = sd.narration_outcome(*sd.cswap_auto_dryrun(), None)
        self.assertEqual(out.key, (2, 1, "7d"))
        self.assertEqual(out.log_line, "auto-dryrun would-switch 2->1 7d at 63%")
        self.assertEqual(out.notify_message,
                         "Would switch slot 2 to slot 1, 7d at 63%. No switch performed.")
        self.assertIsNone(out.menu_row)


if __name__ == "__main__":
    unittest.main()
