import argparse
import json
from pathlib import Path
import unittest

from tests.fixture import ExhibitionCase, Service, section, trace


def discard_reply(service, path, body):
    status, response = service.request("POST", path, body)
    if status != 200:
        raise AssertionError(f"{path} returned {status}: {response}")


class JointFixture(ExhibitionCase):
    def setUp(self):
        super().setUp()
        self.b = None
        self.b_db = Path(self.hall.workspace.name) / "room-b.db"
        self.addCleanup(self.stop_b)
        self.start_b()

    def start_b(self):
        self.b = Service("site", self.b_db)

    def stop_b(self):
        if self.b is not None:
            self.b.stop()
            self.b = None

    def prepare(self, a_values, b_values):
        rooms = []
        for name, site, values in (("a", self.site, a_values), ("b", self.b, b_values)):
            assets = [self.pause() if value is None else self.sound(value) for value in values]
            script = self.install_script(name, [section(name + "-source", assets)])
            self.program([script], program_id=name)
            package = self.open_package(program_id=name)
            self.request(site, "POST", "/intake", package)
            rooms.append((package["session_id"], script))
        self.hall.stop_authoring()
        return rooms

    def offer_body(self, a, b, joint_id, a_sequence=1, b_sequence=1):
        return dict(joint_id=joint_id, a_session_id=a, a_sequence=a_sequence,
                    b_session_id=b, b_sequence=b_sequence)

    def resolve(self, offer, action, status=200):
        return self.request(self.site, "POST", "/joint/resolve", dict(offer=offer, action=action), status=status)

    def settle(self, outcome, status=200):
        return self.request(self.b, "POST", "/joint/settle", dict(outcome=outcome), status=status)

    def close_at(self, site, session_id, status=200):
        return self.request(site, "POST", "/close", dict(session_id=session_id), status=status)

    def lookup(self, site, record):
        return self.request(site, "GET", "/lookup/" + record["record_id"])

    def test_v1_control(self):
        (a, sa), (b, sb) = self.prepare(("A",), ("A",))
        discard_reply(self.site, "/advance", dict(session_id=a))
        self.reopen_site()
        left = self.close_at(self.site, a)
        blocked = self.close_at(self.b, b, status=409)
        self.assertEqual(blocked["error"], "playback_incomplete")
        other = self.request(self.b, "POST", "/advance", dict(session_id=b))
        self.assertEqual(other["status"], "played")
        right = self.close_at(self.b, b)
        self.assertEqual(trace(left["beats"]), [[1, "AAAA", "a-source", 1]])
        self.assertEqual(trace(right["beats"]), [[1, "AAAA", "b-source", 1]])
        self.assertEqual([left["selected_script"], right["selected_script"]], [sa, sb])
        self.assertTrue(all("joint_receipt" not in row["beats"][0] for row in (left, right)))
        print(json.dumps(dict(a=trace(left["beats"]), b=trace(right["beats"]),
                              b_before_local_output=blocked["error"]), ensure_ascii=False))

    def test_offline_play_and_lookup(self):
        (a, sa), (b, sb) = self.prepare(("B", "A"), ("A",))
        self.advance(a)
        body = self.offer_body(a, b, "share", a_sequence=2)
        offer = self.request(self.b, "POST", "/joint/offer", body)
        self.request(self.b, "POST", "/joint/offer", dict(body, a_sequence=1), status=409)
        self.request(self.b, "POST", "/advance", dict(session_id=b), status=409)
        self.close_at(self.b, b, status=409)
        self.stop_b()
        discard_reply(self.site, "/joint/resolve", dict(offer=offer, action="play"))
        self.reopen_site()
        outcome = self.request(self.site, "GET", "/joint/outcome/share")
        self.assertEqual(outcome["status"], "played")
        self.assertEqual(outcome["offer"], offer)
        self.assertEqual(self.resolve(offer, "play"), outcome)
        self.resolve(offer, "release", status=409)
        self.start_b()
        self.assertEqual(self.request(self.b, "POST", "/joint/offer", body), offer)
        self.assertEqual(self.settle(outcome), outcome)
        self.assertEqual(self.settle(outcome), outcome)
        self.assertEqual(self.request(self.b, "POST", "/advance", dict(session_id=b))["status"], "finished")
        left = self.close_at(self.site, a)
        right = self.close_at(self.b, b)
        self.assertEqual(trace(left["beats"]), [[1, "BBBB", "a-source", 1], [2, "AAAA", "a-source", 2]])
        self.assertEqual(trace(right["beats"]), [[1, "AAAA", "b-source", 1]])
        pair = [left["beats"][1], right["beats"][0]]
        receipt = outcome["receipt"]
        self.assertEqual(receipt, dict(joint_id="share", session_id=a, sequence=2,
                                       audio=pair[0]["audio"], origin=pair[0]["origin"]))
        self.assertEqual([row["joint_receipt"] for row in pair], [receipt, receipt])
        self.assertEqual([row["performed_here"] for row in pair], [True, False])
        self.assertEqual([row["origin"]["script_id"] for row in pair], [sa, sb])
        self.assertEqual(self.heard(a)["beats"][1], pair[0])
        heard_b = self.request(self.b, "GET", "/heard/" + b)
        self.assertEqual((heard_b["played_count"], heard_b["beats"]), (1, [pair[1]]))
        self.reopen_site()
        self.stop_b()
        self.start_b()
        self.assertEqual(self.lookup(self.site, left), left)
        self.assertEqual(self.lookup(self.b, right), right)
        print(json.dumps(dict(shared=receipt, a=pair[0], b=pair[1]), ensure_ascii=False))

    def test_release_and_late_play(self):
        (a, _), (b, _) = self.prepare(("A", "A"), ("A",))
        body = self.offer_body(a, b, "old")
        offer = self.request(self.b, "POST", "/joint/offer", body)
        self.advance(a)
        self.resolve(offer, "play", status=409)
        self.assertEqual(self.heard(a)["played_count"], 1)
        self.request(self.b, "POST", "/advance", dict(session_id=b), status=409)
        outcome = self.resolve(offer, "release")
        self.assertEqual((outcome["status"], outcome["receipt"]), ("released", None))
        self.settle(outcome)
        more = self.request(self.b, "POST", "/joint/offer", dict(body, joint_id="new", a_sequence=2))
        self.assertEqual(self.settle(outcome), outcome)
        self.request(self.b, "POST", "/advance", dict(session_id=b), status=409)
        self.resolve(offer, "play", status=409)
        self.settle(self.resolve(more, "release"))
        local = self.request(self.b, "POST", "/advance", dict(session_id=b))
        self.assertEqual(local["status"], "played")
        self.assertEqual(trace([local["beat"]]), [[1, "AAAA", "b-source", 1]])
        late, detail = self.site.request("POST", "/joint/resolve", dict(offer=more, action="play"))
        self.assertEqual(late, 409, detail)
        self.assertEqual(self.heard(a)["played_count"], 1)
        print(json.dumps(dict(released=outcome["status"], late_play=late,
                              b_local=trace([local["beat"]]))))

    def test_pause_and_unequal_audio(self):
        (a, _), (b, _) = self.prepare(("A", None), ("B", None))
        body = self.offer_body(a, b, "unmatched")
        offer = self.request(self.b, "POST", "/joint/offer", body)
        self.resolve(offer, "play", status=409)
        self.assertEqual(self.heard(a)["played_count"], 0)
        self.settle(self.resolve(offer, "release"))
        self.advance(a)
        self.request(self.b, "POST", "/advance", dict(session_id=b))
        next_body = dict(body, joint_id="pause", a_sequence=2, b_sequence=2)
        offer = self.request(self.b, "POST", "/joint/offer", next_body)
        outcome = self.resolve(offer, "play")
        self.assertEqual(outcome["receipt"]["audio"], dict(kind="pause"))
        self.settle(outcome)
        left = self.close_at(self.site, a)
        right = self.close_at(self.b, b)
        self.assertEqual(trace(left["beats"]), [[1, "AAAA", "a-source", 1], [2, "pause", "a-source", 2]])
        self.assertEqual(trace(right["beats"]), [[1, "BBBB", "b-source", 1], [2, "pause", "b-source", 2]])
        self.assertEqual(right["beats"][1]["joint_receipt"], left["beats"][1]["joint_receipt"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("control", "joint"))
    mode = parser.parse_args().mode
    names = ("test_v1_control",) if mode == "control" else (
        "test_offline_play_and_lookup", "test_release_and_late_play", "test_pause_and_unequal_audio")
    suite = unittest.TestSuite(JointFixture(name) for name in names)
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
