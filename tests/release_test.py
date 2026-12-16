"""Exercise the release cycle against disposable paths and fake configuration."""
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import release


class Releases(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        home = Path(fixture.name).resolve()
        self.qa = home / "applyweek-deploy/qa"
        self.prod = home / "prod/published"
        self.old = home / "prod/releases/1.0.10"
        (self.old / "sample").mkdir(parents=True)
        (self.old / "sample/jobs.php").write_text("legacy")
        self.repo = home / "repo"
        for folder in (self.qa, self.prod, self.repo):
            folder.mkdir(parents=True)
        (self.prod / "current").symlink_to(self.old)
        config = {self.qa: home / "applyweek-qa-frontend", self.prod: home / "config"}
        for folder in config.values():
            folder.mkdir()
            for name in release.INI:
                (folder / name).write_text("fixture=true")
        (config[self.qa] / "local.ini").write_text("QA only")
        scope = patch.multiple(release, REPO=self.repo, PROD=self.prod, QA=self.qa,
                               CONFIG=config, PACKAGES=home / "applyweek-packages")
        scope.start()
        self.addCleanup(scope.stop)
        mask = os.umask(0o027)
        self.addCleanup(os.umask, mask)

        # The throwaway repository never sees host credentials or live releases.
        for name in release.sources("1.0.12"):
            target = self.repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        for name in ("sample/host.ini", "sample/index.html", "sample/001-sample.conf",
                     "sample/secret.php", "testRabbitMQ.ini", "sample/assets/test.js"):
            (self.repo / name).write_text("excluded")
        self.git("init", "-q")
        self.git("add", ".")
        self.commit = self.git("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                               "commit-tree", self.git("write-tree"), "-m", "Isolated fixture")
        (self.repo / "sample/jobs.php").write_text("uncommitted change")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, *args], text=True).strip()

    def queue(self, version):
        release.build(version, self.commit)
        line = release.built_line(version)
        release.request(line)
        return line

    def test_dev_is_independent(self):
        dev = self.qa.parent / "dev"
        config = self.qa.parent.parent / "applyweek-dev-frontend"
        config.mkdir()
        for name in release.INI:
            (config / name).write_text("dev")
        with patch.object(release, "DEV", dev), patch.dict(release.CONFIG, {dev: config}):
            for version in ("1.0.12", "1.0.13"):
                release.build(version, self.commit)
                release.stage_dev(release.built_line(version))
            self.assertEqual((dev / "current").resolve().name, "1.0.13")
            self.assertEqual((dev / "previous").resolve().name, "1.0.12")
            self.assertEqual((dev / "current/testRabbitMQ.ini").resolve(), config / "testRabbitMQ.ini")
            self.assertFalse((self.qa / "request").exists())
            self.assertFalse((self.qa / "current").exists())
            self.assertEqual((self.prod / "current").resolve(), self.old)

    def test_preview(self):
        release.build("1.0.12", self.commit)
        home = self.qa.parent.parent
        config = home / "applyweek-dev-frontend"
        config.mkdir()
        for name in release.INI:
            (config / name).write_text("dev fixture")
        real_run = subprocess.run
        checked = []

        def offline_run(command, **kwargs):
            if command[1] != "-S":
                return real_run(command, **kwargs)
            stage = Path(kwargs["cwd"])
            self.assertEqual(command[2], "127.0.0.1:8086")
            self.assertEqual((stage / "host.ini").resolve(), config / "host.ini")
            self.assertTrue((stage / "sample/plan.php").exists())
            checked.append(stage)

        with patch.dict(os.environ, HOME=str(home)), patch.object(subprocess, "run", offline_run):
            release.preview(release.built_line("1.0.12"))
        self.assertFalse(checked[0].exists())
        release.package("1.0.12").write_bytes(b"changed after preview")
        with self.assertRaisesRegex(ValueError, "checksum"):
            release.request(release.built_line("1.0.12"))

    def test_approve_promote_and_return_to_legacy(self):
        line = self.queue("1.0.12")
        with self.assertRaises(FileExistsError):
            release.request(line)
        with self.assertRaises(ValueError):
            release.build("1.0.12", self.commit)
        release.install()
        tree = self.qa / "current"
        self.assertEqual((tree / "SOURCE_COMMIT").read_text().strip(), self.commit)
        self.assertNotEqual((tree / "sample/jobs.php").read_text(), "uncommitted change")
        self.assertFalse((tree / "sample/secret.php").exists())
        self.assertFalse((tree / "sample/host.ini").exists())
        (self.qa / "last-good").write_text("1.0.11 " + "a" * 64)
        with self.assertRaisesRegex(ValueError, "approval"):
            release.production("1.0.12", None)
        release.review("1.0.12", None)
        path = release.package("1.0.12")
        original = path.read_bytes()
        path.write_bytes(original + b"changed")
        with self.assertRaisesRegex(ValueError, "checksum"):
            release.production("1.0.12", None)
        path.write_bytes(original)
        self.assertEqual(release.stage_production("1.0.12"), (line, self.prod / "releases/1.0.12"))
        self.assertEqual((self.prod / "current").resolve(), self.old)
        self.assertFalse((self.prod / "last-installed").exists())
        release.production("1.0.12", None)
        self.assertEqual((self.prod / "last-installed").read_text().strip(), line)
        self.assertTrue((tree / "local.ini").is_symlink())
        self.assertFalse((self.prod / "current/local.ini").is_symlink())
        self.assertNotEqual((tree / "host.ini").resolve(), (self.prod / "current/host.ini").resolve())
        self.assertEqual((self.prod / "current/sample/jobs.php").stat().st_mode & 0o777, 0o640)
        release.production("1.0.12", "practice")
        self.assertEqual((self.prod / "current").resolve(), self.old)
        release.production("1.0.12", None)
        self.queue("1.0.13")
        release.install()
        release.review("1.0.13", None)
        release.production("1.0.13", None)
        release.production("1.0.13", "practice")
        self.assertEqual((self.prod / "last-installed").read_text().strip(), line)
        self.assertEqual((self.prod / "current").resolve(), self.prod / "releases/1.0.12")

    def test_rejection_and_corruption(self):
        # Reproduce the original hand-packed QA layout, including directory entries.
        release.PACKAGES.mkdir()
        path = release.package("1.0.11")
        with tarfile.open(path, "w:gz") as archive:
            for name in ("sample", "sample/assets"):
                directory = tarfile.TarInfo(name)
                directory.type = tarfile.DIRTYPE
                archive.addfile(directory)
            for name in release.sources("1.0.11"):
                archive.add(self.repo / name, arcname=name)
            for name, data in (("SOURCE_COMMIT", self.commit.encode()), ("sample/version.txt", b"1.0.11")):
                member = tarfile.TarInfo(name)
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
        good = "1.0.11 " + hashlib.sha256(path.read_bytes()).hexdigest()
        release.request(good)
        release.install()
        release.review("1.0.11", None)
        self.queue("1.0.12")
        release.install()
        release.review("1.0.12", "test failure")
        self.assertEqual((self.qa / "request").read_text().strip(), good)
        release.install()
        self.assertEqual(release.active_qa("1.0.11"), good)
        self.assertIn("FAIL 1.0.12", (self.qa / "release-history.log").read_text())
        self.queue("1.0.13")
        release.package("1.0.13").write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError, "checksum"):
            release.install()
        self.assertEqual(release.active_qa("1.0.11"), good)
        (self.qa / "current/sample/jobs.php").write_text("changed")
        with self.assertRaisesRegex(ValueError, "Changed"):
            release.review("1.0.11", None)

    @unittest.skipIf(os.geteuid() == 0, "The CLI refuses to run as root")
    def test_installer_wrapper(self):
        self.queue("1.0.12")
        (self.qa / "install.sh").write_bytes((ROOT / "deploy/qa/install.sh").read_bytes())
        shutil.copyfile(ROOT / "deploy/release.py", self.qa.parent / "release.py")
        subprocess.run(["bash", self.qa / "install.sh"], check=True,
                       env=dict(os.environ, HOME=str(self.qa.parent.parent)))
        self.assertEqual((self.qa / "current/sample/version.txt").read_text().strip(), "1.0.12")

    def test_unsafe_or_incomplete(self):
        with self.assertRaises(ValueError):
            release.package("../1.0.12")
        for name in ("../index.php", "sample/jobs.php"):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w:gz") as archive:
                member = tarfile.TarInfo(name)
                member.type = tarfile.SYMTYPE
                member.linkname = "testRabbitMQ.ini"
                archive.addfile(member)
            with self.assertRaises(ValueError):
                release.read_archive(data.getvalue(), {"sample/jobs.php"})
        with self.assertRaises(ValueError):
            release.read_archive(b"\0" * 10240, {"sample/jobs.php"})


if __name__ == "__main__":
    unittest.main()
