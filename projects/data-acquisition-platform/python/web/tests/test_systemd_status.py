import subprocess
import unittest
from unittest.mock import MagicMock, patch

from data_acquisition.web.systemd_status import SYSTEMD_UNITS, SystemdStatusReader


class SystemdStatusReaderTests(unittest.TestCase):
    @patch("data_acquisition.web.systemd_status.subprocess.run")
    def test_reads_only_the_fixed_data_acquisition_unit_list(self, run: MagicMock) -> None:
        run.return_value = subprocess.CompletedProcess(args=[], returncode=0, stdout="active\n", stderr="")

        statuses = SystemdStatusReader().statuses()

        self.assertEqual(tuple(status.name for status in statuses), SYSTEMD_UNITS)
        self.assertTrue(all(status.state == "active" for status in statuses))
        self.assertEqual(run.call_count, len(SYSTEMD_UNITS))

    @patch("data_acquisition.web.systemd_status.subprocess.run", side_effect=FileNotFoundError)
    def test_reports_systemd_unavailable_when_systemctl_is_missing(self, run: MagicMock) -> None:
        statuses = SystemdStatusReader().statuses()

        self.assertTrue(all(status.state == "systemd unavailable" for status in statuses))
        self.assertEqual(run.call_count, len(SYSTEMD_UNITS))

    @patch(
        "data_acquisition.web.systemd_status.subprocess.run",
        side_effect=subprocess.TimeoutExpired("systemctl", 2),
    )
    def test_reports_timeout_per_unit(self, run: MagicMock) -> None:
        statuses = SystemdStatusReader().statuses()

        self.assertTrue(all(status.state == "status check timed out" for status in statuses))
        self.assertEqual(run.call_count, len(SYSTEMD_UNITS))


if __name__ == "__main__":
    unittest.main()
