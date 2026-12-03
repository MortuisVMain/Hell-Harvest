"""Under the desktop host the service's log records go to sentinel_service.log only; the host also captures stdout, so a console
handler wrote every record twice. Started by hand from a terminal the console handler stays."""
import logging
import os as _os
_os.environ["SENTINEL_NO_BROWSER"] = "1"
import shutil
import tempfile
import unittest
from pathlib import Path

import service_system as ss


class LogHandlers(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="loghandlers_"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.made = []

    def build(self, hosted):
        handlers = ss.build_log_handlers(self.dir / "sentinel_service.log", hosted)
        self.made = handlers
        self.addCleanup(lambda: [h.close() for h in handlers])
        return handlers

    def test_hosted_service_logs_to_the_file_only(self):
        handlers = self.build(hosted=True)
        self.assertEqual(len(handlers), 1)
        self.assertIsInstance(handlers[0], logging.handlers.RotatingFileHandler)

    def test_manual_start_keeps_the_console_handler(self):
        handlers = self.build(hosted=False)
        kinds = {type(h) for h in handlers}
        self.assertEqual(kinds, {logging.StreamHandler, logging.handlers.RotatingFileHandler})

    def test_hosted_flag_comes_from_the_environment(self):
        self.assertTrue(ss.is_hosted({"SENTINEL_HOSTED": "1"}))
        self.assertFalse(ss.is_hosted({"SENTINEL_HOSTED": "0"}))
        self.assertFalse(ss.is_hosted({}))


if __name__ == "__main__":
    unittest.main()
