"""Offline tests for the ForeverPulse companion parser.

Run from Companion\\app:
    python -m unittest test_companion -v
"""

import os
import tempfile
import unittest

import foreverpulse_sync as sync


FIXTURE = """
ForeverPulseDB = {
\t["scale"] = 1,
\t["economy"] = {
\t\t["activeRealmKey"] = "us-normal-alliance",
\t\t["realms"] = {
\t\t\t["us-normal-alliance"] = {
\t\t\t\t["lastScan"] = 1796746685,
\t\t\t\t["latestTimestamp"] = 1796746685,
\t\t\t\t["items"] = {
\t\t\t\t\t["10261:0:0:0"] = {
\t\t\t\t\t\t["n"] = "Bold Letter",
\t\t\t\t\t\t["h"] = {
\t\t\t\t\t\t\t{ ["t"] = 1796746685, ["p"] = 2500, ["q"] = 4 },
\t\t\t\t\t\t\t{ ["t"] = 1796743085, ["p"] = 2400, ["q"] = 2 },
\t\t\t\t\t\t},
\t\t\t\t\t},
\t\t\t\t},
\t\t\t},
\t\t\t["eu-normal-horde"] = {
\t\t\t\t["lastScan"] = 1796740000,
\t\t\t\t["latestTimestamp"] = 1796740000,
\t\t\t\t["items"] = {
\t\t\t\t\t["2589"] = {
\t\t\t\t\t\t["h"] = {
\t\t\t\t\t\t\t{ ["t"] = 1796740000, ["p"] = 120, ["q"] = 20 },
\t\t\t\t\t\t},
\t\t\t\t\t},
\t\t\t\t},
\t\t\t},
\t\t},
\t\t["errors"] = {
\t\t\t{
\t\t\t\t["t"] = 1796746000,
\t\t\t\t["kind"] = "lua",
\t\t\t\t["msg"] = "Interface\\\\AddOns\\\\ForeverPulse\\\\Modules\\\\X.lua:12: bad",
\t\t\t\t["stack"] = "stack line",
\t\t\t\t["ver"] = "1.0.0",
\t\t\t\t["char"] = "Tester",
\t\t\t\t["realm"] = "Testrealm",
\t\t\t\t["loc"] = "Stormwind",
\t\t\t},
\t\t\t{
\t\t\t\t["t"] = 1796746100,
\t\t\t\t["kind"] = "lua",
\t\t\t\t["msg"] = "second error",
\t\t\t\t["stack"] = "",
\t\t\t\t["ver"] = "1.0.0",
\t\t\t\t["char"] = "Tester",
\t\t\t\t["realm"] = "Testrealm",
\t\t\t\t["loc"] = "Stormwind",
\t\t\t},
\t\t},
\t},
}
ProcPulseDB = { ["extra"] = {} }
"""


class ParserTest(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False, encoding="utf-8")
        handle.write(FIXTURE)
        handle.close()
        self.path = handle.name

    def tearDown(self):
        os.unlink(self.path)

    def test_realms_and_snapshots(self):
        payloads, active = sync.parse_realms(self.path)
        self.assertEqual(active, "us-normal-alliance")
        self.assertEqual(len(payloads), 2)
        by_key = {row["realmKey"]: row for row in payloads}
        self.assertIn("us-normal-alliance", by_key)
        self.assertEqual(by_key["us-normal-alliance"]["latestTimestamp"], 1796746685)
        self.assertEqual(len(by_key["us-normal-alliance"]["snapshots"]), 2)
        ids = {row["id"] for row in by_key["us-normal-alliance"]["snapshots"]}
        self.assertEqual(ids, {10261})
        self.assertEqual(by_key["eu-normal-horde"]["snapshots"][0]["p"], 120)

    def test_errors_and_dedupe(self):
        entries = sync.saved_errors(self.path, set())
        self.assertEqual(len(entries), 2)
        self.assertIn("ForeverPulse", entries[0]["msg"])
        self.assertEqual(entries[0]["stack"], "stack line")
        sent = {entries[0]["hash"]}
        fresh = sync.saved_errors(self.path, sent)
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0]["msg"], "second error")

    def test_cloud_target_is_in_the_addon(self):
        self.assertEqual(sync.CLOUD_FILE, os.path.join("Modules", "Economy", "CloudData.lua"))

    def test_split_keeps_order(self):
        rows = [{"id": 1, "t": 100, "p": 10, "q": 1}, {"id": 1, "t": 200, "p": 11, "q": 1}]
        parts = sync.split_payload({"realmKey": "us-normal-alliance", "latestTimestamp": 200, "snapshots": rows})
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["latestTimestamp"], 200)

    def test_cloud_lua_rename(self):
        body = b'FlipForever_CloudData={r="us-normal-alliance",t=1,i={}}\n'
        out = sync.cloud_lua_for_addon(body)
        self.assertTrue(out.startswith(b"ForeverPulse_CloudData="))


if __name__ == "__main__":
    unittest.main()
