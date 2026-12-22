import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))
import kitsune_rufus_ubuntu as app


class FakeResult:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


def fake_runner_factory(system="sda"):
    def runner(cmd, **kw):
        if cmd[0] == "findmnt":
            return FakeResult(stdout=f"/dev/{system}2\n")
        if cmd[0] == "lsblk" and "PKNAME" in cmd:
            return FakeResult(stdout=f"{system}\n")
        if cmd[0] == "lsblk":
            return FakeResult(stdout="sdb\nsdb1\n")
        return FakeResult()
    return runner


class TestGuard(unittest.TestCase):
    def test_requires_yes(self):
        with self.assertRaises(PermissionError):
            app.guard_device("/dev/sdb", yes=False,
                             runner=fake_runner_factory())

    def test_refuses_system_disk(self):
        with self.assertRaises(PermissionError):
            app.guard_device("/dev/sda", yes=True,
                             runner=fake_runner_factory("sda"))

    def test_refuses_system_partition(self):
        with self.assertRaises(PermissionError):
            app.guard_device("/dev/sda1", yes=True,
                             runner=fake_runner_factory("sda"))


class TestList(unittest.TestCase):
    def test_list_marks_usb(self):
        data = {"blockdevices": [
            {"name": "sda", "size": "500G", "tran": "sata", "rm": False,
             "model": "SSD", "type": "disk"},
            {"name": "sdb", "size": "16G", "tran": "usb", "rm": True,
             "model": "USB Flash", "type": "disk"},
        ]}
        devices = app.list_devices(lsblk_json=json.dumps(data),
                                   runner=fake_runner_factory())
        self.assertEqual(len(devices), 2)
        self.assertTrue(devices[1]["is_usb"])


class TestWrite(unittest.TestCase):
    def test_write_to_file_with_progress(self):
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / "test.iso"
            image.write_bytes(b"A" * (3 * 1024 * 1024))
            target = Path(td) / "target.img"
            target.write_bytes(b"")
            seen = []
            done = app.write_image(image, str(target), yes=True,
                                   progress=seen.append,
                                   runner=fake_runner_factory(),
                                   allow_file=True)
            self.assertEqual(done, 3 * 1024 * 1024)
            self.assertEqual(target.read_bytes(), b"A" * (3 * 1024 * 1024))
            self.assertEqual(seen[-1], 100)


class TestFormatMocked(unittest.TestCase):
    def test_format_uses_sfdisk_and_mkfs(self):
        calls = []
        base = fake_runner_factory()

        def runner(cmd, **kw):
            calls.append(cmd)
            if cmd[0] in ("findmnt", "lsblk"):
                return base(cmd, **kw)
            return FakeResult()

        import stat as stat_mod
        fake_stat = mock.Mock(st_mode=stat_mod.S_IFBLK | 0o660)
        with mock.patch.object(Path, "exists", return_value=True), \
                mock.patch.object(Path, "stat", return_value=fake_stat):
            part = app.format_fat32("/dev/sdb", yes=True, runner=runner)
        self.assertEqual(part, "/dev/sdb1")
        flat = [" ".join(c) for c in calls]
        self.assertTrue(any("sfdisk" in c for c in flat))
        self.assertTrue(any("mkfs.vfat" in c for c in flat))

    def test_macos_board_ids(self):
        self.assertEqual(app.MACOS_RECOVERY["sonoma"][0],
                         "Mac-827FAC58A8FDFA22")
        self.assertIn("tahoe", app.MACOS_RECOVERY)


if __name__ == "__main__":
    unittest.main()
