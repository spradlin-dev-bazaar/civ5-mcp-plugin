"""Builds the Message Center's chat tests (chat_room_test.cpp) with the game's compiler, Visual C++ 2008, and runs them.

python -m unittest discover -s tests
"""

import os
import subprocess
import tempfile
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(TESTS), "MCPServer", "src")
VSVARS = os.path.join(os.environ.get("VS90COMNTOOLS", ""), "vsvars32.bat")


@unittest.skipUnless(os.path.isfile(VSVARS), "Visual C++ 2008 was not found")
class ChatRoomTest(unittest.TestCase):
    def test_chat_room(self):
        with tempfile.TemporaryDirectory() as out:
            exe = os.path.join(out, "chat_room_test.exe")
            sources = " ".join(
                '"%s"' % p
                for p in (
                    os.path.join(TESTS, "chat_room_test.cpp"),
                    os.path.join(SRC, "McpChatRoom.cpp"),
                    os.path.join(SRC, "McpFiles.cpp"),
                )
            )
            # A batch file, since cmd and Python quote paths with spaces differently.
            script = os.path.join(out, "build.cmd")
            with open(script, "w") as f:
                f.write(
                    '@echo off\r\ncall "%s" >nul\r\n'
                    'cl /nologo /EHsc /W3 /WX /D_CRT_SECURE_NO_WARNINGS /I "%s" %s /Fo"%s\\\\" /Fe"%s" shell32.lib\r\n'
                    % (VSVARS, SRC, sources, out, exe)
                )
            build = subprocess.run(["cmd", "/c", script], capture_output=True, text=True, check=False)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            run = subprocess.run([exe], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
