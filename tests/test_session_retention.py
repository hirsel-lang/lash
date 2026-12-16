import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from run_fleet_openwebui import ADMISSION_SECONDS, LocalFleet, ROOT


class Deployment(unittest.TestCase):
    def setUp(self):
        self.fleet = LocalFleet.__new__(LocalFleet)
        self.fleet.work = Path("work")
        self.fleet.package_store = Path("packages")
        self.fleet.http = "127.0.0.1:18083"
        self.fleet.backend = "cranelift"
        self.fleet.admission_seconds = ADMISSION_SECONDS[self.fleet.backend]
        self.fleet.command = Mock(side_effect=[b"a" * 64, b"b" * 64])
        self.recipes = self.fleet.build()
        self.args = self.fleet.deployment(self.recipes)

    def test_build_and_deploy_bind_the_same_members_and_store(self):
        calls = self.fleet.command.call_args_list
        self.assertEqual([call.args[:2] for call in calls], [("build", "lash_session"), ("build", "lash_hub")])
        for args in [call.args for call in calls] + [self.args]:
            self.assertEqual(args[args.index("--package-store") + 1], self.fleet.package_store)
            self.assertEqual(args[args.index("--code-store") + 1], self.fleet.work / "image/code")
        self.assertEqual(self.args[:2], ["deploy", ROOT / "app.hirsel"])
        self.assertEqual({self.args[i + 1] for i, flag in enumerate(self.args) if flag == "--recipe"},
                         {"lash-hub=" + "b" * 64, "lash-session=" + "a" * 64})
        self.assertIn('deploy.arguments.lash-hub=["--model","scripted"]', self.args)
        self.assertNotIn("--offline", self.args)

    def test_offline_preflight_requires_complete_local_verification(self):
        child = dict(param="sessions", room="Process", fork=True, code={"pinned": "a" * 64},
                     children="256", memory_bytes="1073741824", retire="keep")
        create = dict(places=[child], memory_bytes="2147483648", listen=self.fleet.http,
                      args=["--origin", "{origin}", "--model", "scripted"])
        root = dict(group="lash-hub", recipe_resolved=True, recipe="b" * 64, create=create)
        result = dict(mode="offline", unchecked=[], unresolved=[], roots=[root])
        self.fleet.receipt = Mock(return_value=dict(outcome=dict(kind="Planned"), result=result))
        self.assertEqual(self.fleet.check_plan(self.recipes), self.args)
        self.fleet.receipt.assert_called_once_with("offline-plan", *self.args, "--offline")
        for change in (dict(mode="live"), dict(unchecked=["lash-hub"]), dict(unresolved=["lash-session"]),
                       dict(roots=[dict(group="elsewhere")]), dict(roots=[dict(root, recipe="a" * 64)]),
                       dict(roots=[dict(root, create=dict(create, args=["--model", "live"]))]),
                       dict(roots=[dict(root, create=dict(create, memory_bytes="0"))]),
                       dict(roots=[dict(root, create=dict(create, places=[dict(child, fork=False)]))]),
                       dict(roots=[dict(root, create=dict(create, places=[dict(child, children="1")]))]),
                       dict(roots=[dict(root, create=dict(create, places=[dict(child, code={"pinned": "b" * 64})]))])):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                self.fleet.receipt.return_value["result"] = {**result, **change}
                self.fleet.check_plan(self.recipes)


class HistoryPolicy(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.fleet = LocalFleet.__new__(LocalFleet)
        self.fleet.work = Path(work.name)
        request = str(2**64 - 1)
        self.expected = ["fleet", "class-history", "--context", "local", "--group", "lash-hub@8",
                         "--class", "sessions@1", "--days", 1, "--request-id", request]
        self.result = dict(group="lash-hub", group_incarnation="8", **{"class": "sessions"},
                           class_incarnation="1", incarnation_source="pinned_catalog_snapshot",
                           request_id=request, days=1, revision="1", revision_request="87",
                           prefix=[dict(request="87", days=1)], no_op=True)
        self.reply = dict(outcome=dict(kind="HorizonPolicyDecided", effect="committed"),
                          operation=dict(request_id=request), result=self.result)
        self.fleet.receipt = Mock(return_value=self.reply)

    @patch("run_fleet_openwebui.secrets.randbits", return_value=2**64 - 1)
    def test_exact_pins_and_id_on_noop_and_retry(self, _bits):
        self.fleet.decide_history("8")
        self.assertEqual((self.fleet.work / "session-history-request").read_text(), self.expected[-1])
        self.assertEqual([list(call.args[1:]) for call in self.fleet.receipt.call_args_list],
                         [self.expected, self.expected])

    @patch("run_fleet_openwebui.secrets.randbits", return_value=2**64 - 1)
    def test_rejects_mismatched_policy(self, _bits):
        for change in (dict(group_incarnation="9"), dict(class_incarnation="2"),
                       dict(request_id="87"), dict(days=2), dict(prefix=[]),
                       dict(revision_request="1"), dict(no_op=False)):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                self.fleet.receipt.return_value = dict(self.reply, result={**self.result, **change})
                self.fleet.decide_history("8")

    @patch("run_fleet_openwebui.secrets.randbits", return_value=2**64 - 1)
    def test_rejects_changed_replay(self, _bits):
        self.fleet.receipt.side_effect = [self.reply, dict(self.reply, result={**self.result, "revision": "2"})]
        with self.assertRaisesRegex(AssertionError, "retry"):
            self.fleet.decide_history("8")


if __name__ == "__main__":
    unittest.main()
