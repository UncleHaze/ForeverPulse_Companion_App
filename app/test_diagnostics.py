"""Lua 5.1 mock test for Modules\\Diagnostics.lua.

Run from Companion\\app with lupa installed:
    python -m unittest test_diagnostics -v
"""

import os
import unittest

try:
    from lupa.lua51 import LuaRuntime
except Exception:
    LuaRuntime = None

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODULE = os.path.join(ROOT, "Modules", "Diagnostics.lua")

BOOT = """
ForeverPulseDB = {}
FP = { VERSION = "1.0.0" }
Log = { original = 0 }
function geterrorhandler()
\treturn function() Log.original = Log.original + 1 end
end
function seterrorhandler(handler)
\tLog.handler = handler
end
function CreateFrame()
\treturn {
\t\tRegisterEvent = function() error("event is unknown") end,
\t\tSetScript = function() end,
\t}
end
function time() return 1796746000 end
function UnitName() return "Tester", "Testrealm" end
function GetZoneText() return "Stormwind" end
local chunk = assert(loadfile([[MODULE_PATH]]))
chunk("ForeverPulse", FP)
"""


@unittest.skipIf(LuaRuntime is None, "lupa is not installed")
class DiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.lua.execute(BOOT.replace("MODULE_PATH", MODULE.replace("\\", "/")))

    def call(self, name, *args):
        return self.lua.globals().FP.Diagnostics[name](*args)

    def test_buffer_caps_at_40_and_keeps_newest(self):
        for index in range(1, 46):
            self.call("Capture", "lua", "Interface\\AddOns\\ForeverPulse\\X.lua:%d: boom" % index, "trace")
        self.assertEqual(self.call("Count"), 40)
        newest = self.call("Recent", 1)[1]
        self.assertIn(":45:", newest["msg"])

    def test_text_is_cut(self):
        self.call("Capture", "lua", "A" * 900 + "ForeverPulse", "")
        entry = self.call("Recent", 1)[1]
        self.assertLessEqual(len(entry["msg"]), 400)
        self.assertEqual(entry["char"], "Tester")
        self.assertEqual(entry["loc"], "Stormwind")

    def test_handler_chains_and_filters(self):
        handler = self.lua.eval("Log.handler")
        self.assertTrue(callable(handler))
        handler("SomeOtherAddon.lua:1: not ours")
        self.assertEqual(self.call("Count"), 0)
        handler("Interface\\AddOns\\ForeverPulse\\A.lua:1: ours")
        self.assertEqual(self.call("Count"), 1)
        self.assertEqual(self.lua.eval("Log.original"), 2)

    def test_clear(self):
        self.call("Capture", "lua", "Interface\\AddOns\\ForeverPulse\\A.lua:1: ours", "")
        self.call("Clear")
        self.assertEqual(self.call("Count"), 0)


if __name__ == "__main__":
    unittest.main()
