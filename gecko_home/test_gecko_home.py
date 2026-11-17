"""Suite: the Firefox home every Gecko launch is pointed at, made, handed on and removed.

Three halves. `make_gecko_home` refuses a root it could not safely make or later remove, making
nothing, and otherwise makes the folders, the three macOS locks among them, before macOS can.
`gecko_home_env` hands on all four redirects, each under the root and each its own, set after
the caller's environment so none of it can undo one. `remove_gecko_home` names every entry of
the tree to `/bin/chmod -h -N` on macOS, never following a symlink, then removes it, and off
macOS removes it with no strip: every case but the last runs both steps through fakes over a
tree made under a temporary root; the last, on macOS, sets such an ACL on folders this suite
made and removes them for real. No case starts a browser.

Entry point assumptions: standalone, or discovered by `unittest discover`. The insert below
reaches the subject beside this file, never the working directory.
"""

from __future__ import annotations

import contextlib
import dataclasses
import inspect
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gecko_home  # noqa: E402 - the subject beside this file, via the insert above
from gecko_home import GeckoHome, GeckoHomeError  # noqa: E402 - as above

#: The strip's command before the paths it is handed: macOS's own chmod, by its full path,
#: changing a symlink itself rather than what it points at, and removing every ACL entry.
_STRIP = ["/bin/chmod", "-h", "-N"]

#: The ACL macOS gives a folder it makes in a home it is pointed at (measured).
_DENY_DELETE = "group:everyone deny delete"

#: Bound on each real command a live case runs.
_TIMEOUT_S = 30.0

#: The four variables, in the order the interface settles.
_FOUR = ("CFFIXED_USER_HOME", "MOZ_APP_DATA", "MOZ_LOCAL_APP_DATA", "TMPDIR")

#: The real `Path.mkdir`, which a refusal's spy calls through to, so that a folder made before
#: the refusal would be made for real and seen.
_REAL_MKDIR = Path.mkdir


def _temporary_base(case: unittest.TestCase) -> Path:
    """A fresh folder under the temporary folder, removed after `case`."""
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    return Path(folder.name)


class MakeGeckoHomeTests(unittest.TestCase):
    """The folders are named and made under the root, or nothing is made and it says why."""

    def setUp(self) -> None:
        self.base = _temporary_base(self)

    def refusal(self, root: Path) -> str:
        """The one-line message `make_gecko_home` refuses `root` with, having made no folder.

        `Path.mkdir` is spied on, each call passed through, so a folder made on the way would
        be both counted and made.
        """
        with mock.patch.object(
            Path, "mkdir", autospec=True, side_effect=_REAL_MKDIR
        ) as mkdir:
            with self.assertRaises(GeckoHomeError) as raised:
                gecko_home.make_gecko_home(root)
        mkdir.assert_not_called()
        message = str(raised.exception)
        self.assertNotIn("\n", message)
        self.assertIn(str(root), message)
        self.assertIn("was not made", message)
        return message

    def test_the_layout_is_named_under_the_root_and_its_folders_made(self) -> None:
        root = self.base / "gecko"
        made = gecko_home.make_gecko_home(root)
        self.assertEqual(
            made,
            GeckoHome(
                root=root,
                home=root / "home",
                app_data=root / "app-data",
                local_app_data=root / "local-app-data",
            ),
        )
        self.assertEqual(
            sorted(entry.name for entry in made.root.iterdir()),
            ["app-data", "home", "local-app-data"],
        )
        self.assertEqual(
            sorted(entry.name for entry in made.home.iterdir()),
            ["Documents", "Downloads", "Library"],
        )
        for folder in (made.app_data, made.local_app_data):
            with self.subTest(folder=folder.name):
                self.assertTrue(folder.is_dir())

    def test_an_existing_empty_root_is_used_and_making_again_changes_nothing(
        self,
    ) -> None:
        root = self.base / "gecko"
        root.mkdir()
        first = gecko_home.make_gecko_home(root)
        (first.home / "Library" / "kept").write_bytes(b"x")
        self.assertEqual(gecko_home.make_gecko_home(root), first)
        self.assertTrue((first.home / "Library" / "kept").is_file())

    def test_a_relative_or_non_folder_root_is_refused_and_nothing_made(self) -> None:
        # Under a file, a path names nothing that can be looked at, which is not the same as
        # naming nothing yet: the system says ENOTDIR, not ENOENT.
        plain = self.base / "plain"
        plain.write_bytes(b"x")
        for root, reason in (
            (Path("gecko"), "is not absolute"),
            (Path("."), "is not absolute"),
            (plain, "is not a folder"),
            (plain / "gecko", "could not be examined"),
        ):
            with self.subTest(root=str(root)):
                self.assertIn(reason, self.refusal(root))

    def test_a_symlinked_root_is_refused_and_its_target_left_alone(self) -> None:
        # Made through the link, the home would land in whatever it points at, or make it.
        outside = self.base / "outside"
        outside.mkdir()
        dangling = self.base / "elsewhere"
        for target in (outside, dangling):
            with self.subTest(target=target.name):
                link = self.base / f"link-to-{target.name}"
                link.symlink_to(target, target_is_directory=True)
                self.assertIn("is a symlink", self.refusal(link))
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse(dangling.exists())

    def test_a_home_is_frozen(self) -> None:
        made = gecko_home.make_gecko_home(self.base / "gecko")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            made.root = self.base  # type: ignore[misc]  # the assignment under test


class GeckoHomeEnvTests(unittest.TestCase):
    """All four redirects are handed on, each its own folder under the root, past `base`."""

    def setUp(self) -> None:
        self.home = gecko_home.make_gecko_home(_temporary_base(self) / "gecko")

    def test_it_carries_all_four_each_its_own_folder_under_the_root(self) -> None:
        self.assertEqual(gecko_home.REDIRECTED, _FOUR)
        env = gecko_home.gecko_home_env({}, self.home)
        self.assertEqual(
            {key: env[key] for key in _FOUR},
            {
                "CFFIXED_USER_HOME": str(self.home.home),
                "MOZ_APP_DATA": str(self.home.app_data),
                "MOZ_LOCAL_APP_DATA": str(self.home.local_app_data),
                "TMPDIR": str(self.home.root),
            },
        )
        values = [Path(env[key]) for key in _FOUR]
        self.assertEqual(len(set(values)), len(_FOUR))
        for value in values:
            with self.subTest(value=str(value)):
                self.assertTrue(
                    value == self.home.root or self.home.root in value.parents
                )

    def test_a_base_value_of_each_cannot_override_it(self) -> None:
        base = {key: f"/elsewhere/{key}" for key in _FOUR}
        env = gecko_home.gecko_home_env(base, self.home)
        for key in _FOUR:
            with self.subTest(key=key):
                self.assertNotEqual(env[key], base[key])
                self.assertTrue(env[key].startswith(str(self.home.root)))

    def test_the_rest_of_base_is_copied_and_base_is_left_alone(self) -> None:
        base = {"PATH": "/usr/bin", "LANG": "C", "TMPDIR": "/elsewhere"}
        env = gecko_home.gecko_home_env(base, self.home)
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertEqual(env["LANG"], "C")
        self.assertEqual(set(env), {"PATH", "LANG", *_FOUR})
        self.assertEqual(
            base, {"PATH": "/usr/bin", "LANG": "C", "TMPDIR": "/elsewhere"}
        )
        self.assertIsNot(env, base)

    def test_firefoxs_own_switches_and_logs_in_the_base_never_reach_it(self) -> None:
        # Each would change what Firefox does, or where it writes: a log file of its own, a
        # crash report's destination, its sandbox off, a profile to open, TLS keys written out.
        bystanders = {
            "PATH": "bin",
            "HOME": "home",
            "LANG": "C",
            "LC_ALL": "C",
            "XMOZ_KEPT": "kept",
        }
        base = {
            **bystanders,
            "MOZ_LOG_FILE": "log",
            "MOZ_CRASHREPORTER_URL": "http://192.0.2.1/",
            "MOZ_DISABLE_CONTENT_SANDBOX": "1",
            "MOZ_FORCE_DISABLE_E10S": "1",
            "MOZ_DISABLE_NONLOCAL_CONNECTIONS": "0",
            "NSPR_LOG_MODULES": "all:5",
            "NSPR_LOG_FILE": "nspr",
            "SSLKEYLOGFILE": "keys",
            "XRE_PROFILE_PATH": "profile",
            "XRE_PROFILE_LOCAL_PATH": "profile-local",
        }
        env = gecko_home.gecko_home_env(base, self.home)
        self.assertEqual(set(env), {*_FOUR, *bystanders})
        # A key merely containing MOZ_ is kept, and every bystander keeps its value.
        self.assertEqual({key: env[key] for key in bystanders}, bystanders)


class FakeSteps:
    """The strip and the removal, recorded: each strip answers as scripted, then the removal."""

    def __init__(self) -> None:
        """Every strip succeeds and the removal too, until a case says otherwise."""
        self.calls: list[tuple[object, ...]] = []
        self.returncode = 0
        self.stderr = ""
        self.run_error: BaseException | None = None
        self.remove_error: OSError | None = None

    def run(
        self, argv: Sequence[str], *, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Record the strip; answer with the scripted exit, or raise the scripted error."""
        self.calls.append(("run", list(argv), timeout))
        if self.run_error is not None:
            raise self.run_error
        return subprocess.CompletedProcess(list(argv), self.returncode, "", self.stderr)

    def remove(self, path: Path) -> None:
        """Record the removal; raise the scripted error, if any."""
        self.calls.append(("remove", path))
        if self.remove_error is not None:
            raise self.remove_error

    def stripped(self) -> list[str]:
        """Every path the strips were handed, in order, their command checked."""
        paths: list[str] = []
        for entry in self.calls:
            if entry[0] == "run":
                argv = entry[1]
                assert isinstance(argv, list)
                assert argv[: len(_STRIP)] == _STRIP, argv
                paths.extend(argv[len(_STRIP) :])
        return paths


class InterfaceTests(unittest.TestCase):
    """The removal's defaults: the bounded runner, a plain tree removal, the running platform."""

    def test_its_defaults_are_the_bounded_runner_a_tree_removal_and_this_platform(
        self,
    ) -> None:
        defaults = inspect.signature(gecko_home.remove_gecko_home).parameters
        self.assertIs(defaults["run"].default, gecko_home.bounded_run.run_bounded)
        self.assertIs(defaults["remove"].default, shutil.rmtree)
        self.assertEqual(defaults["platform"].default, sys.platform)


class RemoveGeckoHomeTests(unittest.TestCase):
    """Every entry is stripped, a symlink never followed, then the tree removed; or it says why."""

    def setUp(self) -> None:
        self.base = _temporary_base(self)
        self.home = gecko_home.make_gecko_home(self.base / "gecko")
        self.steps = FakeSteps()

    def remove(self, root: Path | None = None, *, platform: str = "darwin") -> None:
        """Remove the home, or `root`, through the fakes, as on `platform` (macOS unless said)."""
        gecko_home.remove_gecko_home(
            self.home.root if root is None else root,
            run=self.steps.run,
            remove=self.steps.remove,
            platform=platform,
        )

    def refusal(self, root: Path | None = None, *, platform: str = "darwin") -> str:
        """Remove the home, or `root`, through the fakes, which must fail; its message."""
        with self.assertRaises(GeckoHomeError) as raised:
            self.remove(root, platform=platform)
        message = str(raised.exception)
        self.assertNotIn("\n", message)
        self.assertIn(str(self.home.root if root is None else root), message)
        self.assertIn("was not removed", message)
        return message

    def every_entry(self) -> set[str]:
        """The root and every entry under it, symlinks included and never followed."""
        found = {str(self.home.root)}
        for folder, folders, files in os.walk(self.home.root):
            found.update(os.path.join(folder, name) for name in (*folders, *files))
        return found

    def test_every_entry_is_stripped_once_then_the_tree_removed(self) -> None:
        (self.home.home / "Documents" / "note.txt").write_bytes(b"x")
        self.remove()
        stripped = self.steps.stripped()
        self.assertEqual(sorted(stripped), sorted(self.every_entry()))
        self.assertEqual(stripped[0], str(self.home.root))
        self.assertEqual(self.steps.calls[-1], ("remove", self.home.root))
        self.assertEqual(
            [entry[2] for entry in self.steps.calls if entry[0] == "run"],
            [gecko_home.STRIP_TIMEOUT_SECONDS],
        )

    def test_a_symlink_is_named_itself_and_never_followed(self) -> None:
        # Measured: `chmod -R -N` strips the ACL of a symlink's target outside the tree.
        outside = self.base / "outside"
        (outside / "inner").mkdir(parents=True)
        link = self.home.home / "link-out"
        link.symlink_to(outside, target_is_directory=True)
        self.remove()
        stripped = self.steps.stripped()
        self.assertIn(str(link), stripped)
        self.assertFalse(
            [path for path in stripped if not path.startswith(str(self.home.root))]
        )
        self.assertNotIn(str(link / "inner"), stripped)

    def test_a_large_tree_is_stripped_in_batches_before_the_removal(self) -> None:
        cache = self.home.local_app_data / "cache2"
        cache.mkdir()
        for index in range(gecko_home.PATHS_PER_STRIP):
            (cache / f"entry-{index}").write_bytes(b"")
        self.remove()
        runs = [entry for entry in self.steps.calls if entry[0] == "run"]
        self.assertEqual(len(runs), 2)
        for entry in runs:
            argv = entry[1]
            assert isinstance(argv, list)
            self.assertLessEqual(len(argv) - len(_STRIP), gecko_home.PATHS_PER_STRIP)
        self.assertEqual(sorted(self.steps.stripped()), sorted(self.every_entry()))
        self.assertEqual(self.steps.calls[-1], ("remove", self.home.root))

    def test_a_strip_that_fails_is_reported_and_nothing_removed(self) -> None:
        self.steps.returncode = 1
        failed = "chmod: Failed to clear ACL on file x: Operation not permitted"
        for stderr, said in ((f"{failed}\n", failed), ("", "nothing on stderr")):
            with self.subTest(said=said):
                self.steps.stderr = stderr
                message = self.refusal()
                self.assertIn(f"/bin/chmod exited 1: {said}", message)
                self.assertNotIn("remove", [entry[0] for entry in self.steps.calls])

    def test_a_strip_that_cannot_run_is_reported_and_nothing_removed(self) -> None:
        self.steps.run_error = FileNotFoundError(2, "No such file or directory")
        self.assertIn("/bin/chmod could not run", self.refusal())
        self.assertNotIn("remove", [entry[0] for entry in self.steps.calls])

    def test_a_strip_past_its_timeout_is_reported_and_nothing_removed(self) -> None:
        self.steps.run_error = subprocess.TimeoutExpired("/bin/chmod", 30.0)
        message = self.refusal()
        self.assertIn("/bin/chmod hit its 30 s timeout", message)
        self.assertNotIn("remove", [entry[0] for entry in self.steps.calls])

    def test_a_removal_that_fails_is_reported_on_and_off_macos(self) -> None:
        self.steps.remove_error = PermissionError(13, "Operation not permitted")
        for platform in ("darwin", "linux"):
            with self.subTest(platform=platform):
                self.steps.calls.clear()
                message = self.refusal(platform=platform)
                self.assertIn("Operation not permitted", message)
                self.assertEqual(self.steps.calls[-1], ("remove", self.home.root))

    def test_a_root_that_is_not_a_real_folder_is_refused_and_nothing_run(self) -> None:
        # A relative root is resolved against whatever the working directory is, and a walk
        # from a symlinked one, and each strip, would reach whatever it points at. Off macOS,
        # where nothing is stripped, the removal itself would.
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "kept").write_bytes(b"x")
        plain = self.base / "plain"
        plain.write_bytes(b"x")
        cases = [
            (Path("gecko"), "is not absolute"),
            (Path("."), "is not absolute"),
            (plain, "is not a folder"),
            (self.base / "missing", "could not be examined"),
        ]
        for target in (outside, self.home.root):
            link = self.base / f"link-to-{target.name}"
            link.symlink_to(target, target_is_directory=True)
            cases.append((link, "is a symlink"))
        for platform, (root, reason) in itertools.product(("darwin", "linux"), cases):
            with self.subTest(platform=platform, root=str(root)):
                self.assertIn(reason, self.refusal(root, platform=platform))
                self.assertEqual(self.steps.calls, [])
        self.assertTrue((outside / "kept").is_file())

    @unittest.skipIf(sys.platform == "win32", "Windows cannot make a folder unreadable")
    def test_a_tree_that_cannot_be_walked_is_reported_and_nothing_run(self) -> None:
        self.home.home.chmod(0)
        self.addCleanup(self.home.home.chmod, 0o700)
        self.assertIn("could not be walked", self.refusal())
        self.assertEqual(self.steps.calls, [])

    def test_no_path_can_pass_for_an_option_and_no_option_end_is_passed(self) -> None:
        # After `-N`, macOS's chmod takes `--` for a path in the working directory and exits
        # 1 for want of it (measured), so none is passed: each path is absolute instead.
        (self.home.home / "-R").mkdir()
        self.remove()
        argv = self.steps.calls[0][1]
        assert isinstance(argv, list)
        self.assertNotIn("--", argv)
        stripped = self.steps.stripped()
        self.assertIn(str(self.home.home / "-R"), stripped)
        for path in stripped:
            with self.subTest(path=path):
                self.assertTrue(os.path.isabs(path))
                self.assertFalse(path.startswith("-"))

    def test_off_macos_nothing_is_stripped_and_the_tree_is_removed(self) -> None:
        # The deny-delete ACL is macOS's, and GNU's chmod has no `-N`.
        for platform in ("linux", "win32"):
            with self.subTest(platform=platform):
                self.steps.calls.clear()
                self.remove(platform=platform)
                self.assertEqual(self.steps.calls, [("remove", self.home.root)])


def _acl(path: Path) -> str:
    """The ACL `ls -led` shows for `path` itself, joined on one line; empty when it has none.

    Run through the bounded runner: a capturing `subprocess.run` cannot bound a child whose
    own children hold its pipes.
    """
    listed = gecko_home.bounded_run.run_bounded(
        ["/bin/ls", "-led", str(path)], timeout=_TIMEOUT_S
    )
    if listed.returncode != 0:
        raise AssertionError(f"ls exited {listed.returncode}: {listed.stderr.strip()}")
    return " | ".join(line.strip() for line in listed.stdout.splitlines()[1:])


def _deny_delete(path: Path) -> None:
    """Give `path`, which this suite made, the ACL macOS gives a folder it makes in a home."""
    subprocess.run(
        ["/bin/chmod", "+a", _DENY_DELETE, str(path)], timeout=_TIMEOUT_S, check=True
    )


def _lift(path: Path) -> None:
    """Strip every ACL from `path`, which this suite made, so its cleanup can remove it.

    A path already gone (a passing case removed it) is skipped, so chmod says nothing.
    """
    if not os.path.lexists(path):
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["/bin/chmod", "-N", str(path)], timeout=_TIMEOUT_S, check=False)


@unittest.skipUnless(sys.platform == "darwin", "the ACLs and /bin/chmod -N are macOS's")
class LiveRemoveGeckoHomeTests(unittest.TestCase):
    """For real, on folders this suite made: the locked folders go, and nothing outside changes."""

    def test_a_home_holding_locked_folders_is_removed_and_a_linked_folder_kept(
        self,
    ) -> None:
        # Registered first, so it runs last: after each ACL below is lifted again.
        base = _temporary_base(self)
        made = gecko_home.make_gecko_home(base / "gecko")
        outside = base / "outside"
        outside.mkdir()
        locked = made.home / "Desktop"
        locked.mkdir()
        note = made.home / "Documents" / "note.txt"
        note.write_bytes(b"x")
        for path in (locked, note, outside):
            _deny_delete(path)
            self.addCleanup(_lift, path)
        (made.home / "link-out").symlink_to(outside, target_is_directory=True)
        # The precondition, so a pass is never vacuous: the ACL is there and it refuses.
        self.assertIn("deny delete", _acl(locked))
        with self.assertRaises(PermissionError):
            locked.rmdir()
        gecko_home.remove_gecko_home(made.root)
        self.assertFalse(made.root.exists())
        self.assertIn("deny delete", _acl(outside))


if __name__ == "__main__":
    unittest.main()
