#!/usr/bin/env python3
"""Business demo for one joint listen archived by two exhibition cases.

The demo uses the same real temporary HTTP services and independent site
databases as the regression fixture.  It deliberately releases an offer while
its beat position and audio still match, then sends the stale play command.
"""
import contextlib
import io
import json
import sys
import unittest

from joint_fixture import JointFixture


class OneSoundTwoCasesDemo(JointFixture):
    def test_demo_payload(self):
        (a, script_a), (b, script_b) = self.prepare(("B", "A"), ("A",))
        first = self.advance(a)

        request_body = self.offer_body(a, b, "share", a_sequence=2)
        offer = self.request(self.b, "POST", "/joint/offer", request_body)

        # B goes offline; A still adjudicates from the original offer.
        self.stop_b()
        play_status, first_play_reply = self.site.request(
            "POST", "/joint/resolve", {"offer": offer, "action": "play"}
        )
        self.assertEqual(play_status, 200, first_play_reply)

        # The HTTP reply is lost.  Reopen A and recover the original outcome.
        self.reopen_site()
        outcome = self.request(self.site, "GET", "/joint/outcome/share")
        self.assertEqual(outcome, first_play_reply)

        self.start_b()
        self.assertEqual(self.settle(outcome), outcome)
        finished = self.request(self.b, "POST", "/advance", {"session_id": b})
        self.assertEqual(finished["status"], "finished")

        a_record = self.close_at(self.site, a)
        b_record = self.close_at(self.b, b)
        a_readback = self.lookup(self.site, a_record)
        b_readback = self.lookup(self.b, b_record)
        self.assertEqual(a_readback, a_record)
        self.assertEqual(b_readback, b_record)

        a_joint_row = a_record["beats"][1]
        b_joint_row = b_record["beats"][0]
        receipt = outcome["receipt"]
        self.assertEqual(a_joint_row["joint_receipt"], receipt)
        self.assertEqual(b_joint_row["joint_receipt"], receipt)
        self.assertTrue(a_joint_row["performed_here"])
        self.assertFalse(b_joint_row["performed_here"])

        self.demo_result = {
            "scenario": "one_sound_two_cases",
            "first_normal_a_beat": first["beat"],
            "offer_request": request_body,
            "offer": offer,
            "recovered_outcome_after_lost_reply": outcome,
            "a_case": {
                "record_id": a_record["record_id"],
                "session_id": a,
                "script_id": script_a,
                "beats": a_record["beats"],
                "lookup_matches_close": a_readback == a_record,
            },
            "b_case": {
                "record_id": b_record["record_id"],
                "session_id": b,
                "script_id": script_b,
                "beats": b_record["beats"],
                "lookup_matches_close": b_readback == b_record,
            },
            "shared_receipt": receipt,
            "same_receipt_in_both_cases": (
                a_joint_row["joint_receipt"] == b_joint_row["joint_receipt"] == receipt
            ),
            "origins_keep_local_sources": {
                "a": a_joint_row["origin"],
                "b": b_joint_row["origin"],
            },
        }


class ReleaseThenStalePlayDemo(JointFixture):
    def test_demo_payload(self):
        (a, _), (b, _) = self.prepare(("A",), ("A",))
        body = self.offer_body(a, b, "old")
        offer = self.request(self.b, "POST", "/joint/offer", body)

        # Release while A is still at sequence 1 and the audio still matches.
        release = self.resolve(offer, "release")
        self.assertEqual((release["status"], release["receipt"]), ("released", None))
        self.settle(release)

        # The old play command arrives after the terminal release decision.
        stale_status, stale_body = self.site.request(
            "POST", "/joint/resolve", {"offer": offer, "action": "play"}
        )
        self.assertEqual(stale_status, 409, stale_body)

        # After B verifies the release, the same beat may be played locally.
        local_play = self.request(self.b, "POST", "/advance", {"session_id": b})
        self.assertEqual(local_play["status"], "played")
        self.assertNotIn("joint_receipt", local_play["beat"])

        self.demo_result = {
            "scenario": "release_then_old_command_arrives",
            "offer": offer,
            "release_outcome": release,
            "stale_play_after_release": {
                "http_status": stale_status,
                "response": stale_body,
            },
            "b_local_play_after_release_settlement": local_play,
            "a_played_count_remains": self.heard(a)["played_count"],
        }


def _run_case(case):
    runner_output = io.StringIO()
    runner = unittest.TextTestRunner(stream=runner_output, verbosity=2)
    # The demo payload is returned on the case object; suppress test noise.
    with contextlib.redirect_stdout(io.StringIO()):
        result = runner.run(unittest.TestSuite([case]))
    if not result.wasSuccessful():
        sys.stderr.write(runner_output.getvalue())
        for _test, traceback in result.failures + result.errors:
            sys.stderr.write(traceback + "\n")
        return None
    return case.demo_result


def main():
    one_sound = _run_case(OneSoundTwoCasesDemo("test_demo_payload"))
    if one_sound is None:
        return 1
    stale = _run_case(ReleaseThenStalePlayDemo("test_demo_payload"))
    if stale is None:
        return 1

    demo = {
        "demo": "yuwan.joint_listen",
        "title": "榆湾口述史展：一声两案，以及放弃成立后旧播放命令被退回",
        "one_sound_two_cases": one_sound,
        "release_then_old_command": stale,
    }
    print(json.dumps(demo, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
