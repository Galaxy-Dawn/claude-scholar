"""Regression tests for the webapp-testing launcher. No network required."""

import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


LAUNCHER = Path(__file__).resolve().parents[1] / "skills/webapp-testing/scripts/with_server.py"


class WithServerTest(unittest.TestCase):
    def test_server_output_cannot_fill_an_unread_pipe(self):
        args = [str(LAUNCHER), "--server", "build", "--port", "5173", "--", "test"]
        with patch("builtins.print"), patch.object(sys, "argv", args), patch("socket.create_connection"), \
                patch("subprocess.Popen") as start, patch("subprocess.run") as command:
            command.return_value.returncode = 7
            with self.assertRaises(SystemExit) as exit_code:
                runpy.run_path(str(LAUNCHER), run_name="__main__")

        self.assertEqual(exit_code.exception.code, 7)
        command.assert_called_once_with(["test"])
        for stream in ("stdout", "stderr"):
            self.assertEqual(start.call_args.kwargs[stream], subprocess.DEVNULL)
        start.return_value.terminate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
