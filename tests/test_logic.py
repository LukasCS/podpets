"""Walk one pet through its life with logic.decide(), no cluster needed."""
import unittest

from podpets import logic, pet

PET = {"metadata": {"name": "biscuit", "namespace": "default", "uid": "u-1", "generation": 1},
       "spec": {"species": "capybara", "appetiteMiB": 64, "biteMiB": 1}}


def with_status(**status):
    return {**PET, "status": status}


def pod(ready=True, terminated=None, deleting=False, owner="u-1"):
    p = {"metadata": {"name": "pet-biscuit", "ownerReferences": [{"uid": owner}]},
         "status": {"podIP": "10.0.0.5", "conditions": [{"type": "Ready", "status": str(ready)}],
                    "containerStatuses": [{"state": {"terminated": terminated} if terminated else {"running": {}}}]}}
    if deleting:
        p["metadata"]["deletionTimestamp"] = "2026-12-11T00:00:00Z"
    return p


def kinds(actions):
    return [a[0] if a[0] != "event" else "event:" + a[2] for a in actions]


class Decide(unittest.TestCase):
    def test_born(self):
        actions, patch, _ = logic.decide(PET, None, 1000)
        self.assertEqual(kinds(actions), ["create_pod", "event:Born"])
        self.assertEqual(patch["phase"], "Born")

    def test_pod_limit_is_the_stomach(self):
        manifest = logic.desired_pod(PET, "podpets:0.1")
        c = manifest["spec"]["containers"][0]
        self.assertEqual(c["resources"]["limits"]["memory"], "64Mi")
        self.assertEqual(manifest["metadata"]["ownerReferences"][0]["uid"], "u-1")
        self.assertEqual(manifest["spec"]["restartPolicy"], "Never")

    def test_awake_polls(self):
        actions, patch, _ = logic.decide(with_status(phase="Born", podUID="p"), pod(), 1000)
        self.assertEqual(kinds(actions), ["event:Awake", "poll"])
        self.assertEqual(patch["phase"], "Awake")

    def test_feeding(self):
        p = {**with_status(phase="Awake", podUID="p", fedCount=0), "spec": {**PET["spec"], "feedings": 1}}
        actions, _, _ = logic.decide(p, pod(), 1000)
        self.assertIn(("feed", 1), actions)

    def test_killed_pod_faints(self):
        for p in (None, pod(deleting=True)):
            actions, patch, _ = logic.decide(with_status(phase="Awake", podUID="p", faints=2), p, 1000)
            self.assertEqual(patch["phase"], "Fainted")
            self.assertEqual(patch["faints"], 3)
            self.assertIn("deleted", patch["lastFaintReason"])

    def test_starving_faints_and_removes_pod(self):
        actions, patch, _ = logic.decide(with_status(phase="Awake", podUID="p"),
                                         pod(ready=False, terminated={"reason": "OOMKilled", "exitCode": 137}), 1000)
        self.assertTrue(patch["lastFaintReason"].startswith("starved"))
        self.assertIn(("delete_pod", "pet-biscuit"), actions)

    def test_revive_waits(self):
        st = with_status(phase="Fainted", faintedAt=logic.iso(1000), faints=1)
        actions, _, requeue = logic.decide(st, None, 1004)
        self.assertEqual(actions, [])
        self.assertAlmostEqual(requeue, 6, places=3)
        actions, patch, _ = logic.decide(st, None, 1010)
        self.assertEqual(kinds(actions), ["create_pod", "event:Revived"])
        self.assertEqual(patch["revives"], 1)

    def test_foreign_pod_is_left_alone(self):
        actions, patch, _ = logic.decide(PET, pod(owner="someone-else"), 1000)
        self.assertEqual(patch["phase"], "Blocked")
        self.assertNotIn("create_pod", kinds(actions))
        self.assertNotIn("delete_pod", kinds(actions))


class PetProcess(unittest.TestCase):
    def test_mood(self):
        self.assertEqual([pet.mood(p) for p in (10, 60, 80, 95, None)],
                         ["content", "peckish", "hungry", "starving", "unknown"])

    def test_feed_frees_hunger(self):
        p = pet.Pet("t", "cat", 2, 1)
        p.stomach = [bytearray(1) for _ in range(6)]
        self.assertEqual(p.feed(2), 2)
        self.assertEqual(len(p.stomach), 4)
        self.assertEqual(p.feed(), 4)
        self.assertEqual(p.meals, 2)


if __name__ == "__main__":
    unittest.main()
