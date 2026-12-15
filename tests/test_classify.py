"""Tests of the classification rules: which category a folder name gets and why.

The window is not created. The rules are methods of the window class, so they are called
with a plain object that holds the same data the scan collects.
"""
import types
import unittest
from types import SimpleNamespace

from helpers import FAKE_HOME, app_module, reset_config

oc = app_module()
Window = oc.OrphyCleanerWindow


class FakeBackend:
    """Answers owns() from a table: True or False for known paths, None when it cannot tell."""
    name = "fake"

    def __init__(self, owned=None, unknown=False):
        self.owned, self.unknown = owned or {}, unknown

    def owns(self, path):
        return None if self.unknown else self.owned.get(path, False)


def state(**overrides):
    """What the window knows after a scan, with everything empty by default."""
    data = dict(installed_pkgs=set(), installed_snaps=set(), installed_cmds=set(), installed_flatpaks=set(),
                appimages=set(), desktop_tokens={}, desktop_apps=set(), system_dirs={}, etc_dirs={},
                backend=FakeBackend(), match_reason={})
    data.update(overrides)
    obj = SimpleNamespace(**data)
    for name in ("_classify_name", "_classify_flatpak_data", "_classify_snap_data"):
        setattr(obj, name, types.MethodType(getattr(Window, name), obj))
    return obj


def classify(name, **overrides):
    return Window._classify_name(state(**overrides), name)


class OrderTests(unittest.TestCase):
    def test_package_match(self):
        self.assertEqual(classify("foo", installed_pkgs={"foo"}), ("Installed", "package 'foo'"))

    def test_nothing_matches(self):
        self.assertEqual(classify("foo"), ("Orphaned", "no match found"))

    def test_package_wins_over_everything_else(self):
        category, why = classify("foo", installed_pkgs={"foo"}, installed_snaps={"foo"}, installed_cmds={"foo"})
        self.assertEqual(why, "package 'foo'")

    def test_snap_before_executable(self):
        self.assertEqual(classify("foo", installed_snaps={"foo"}, installed_cmds={"foo"})[1], "Snap 'foo'")

    def test_executable(self):
        self.assertEqual(classify("foo", installed_cmds={"foo"}), ("Installed", "executable 'foo' in PATH"))

    def test_flatpak_name_part(self):
        self.assertEqual(classify("gedit", installed_flatpaks={"org-gnome-gedit"}),
                         ("Installed", "Flatpak app 'org-gnome-gedit'"))

    def test_appimage_before_desktop_file(self):
        category, why = classify("foo", appimages={"foo-1-0"}, desktop_tokens={"foo": "foo.desktop"})
        self.assertEqual(why, "AppImage 'foo-1-0'")

    def test_desktop_token_is_an_exact_match(self):
        self.assertEqual(classify("foo", desktop_tokens={"foo": "foo.desktop"}),
                         ("Installed", "'foo' found in foo.desktop"))
        self.assertEqual(classify("fo", desktop_tokens={"foo": "foo.desktop"})[0], "Orphaned")

    def test_desktop_file_name_part(self):
        self.assertEqual(classify("foo", desktop_apps={"org-example-foo"}),
                         ("Installed", "part of desktop file 'org-example-foo'"))


class PartialMatchTests(unittest.TestCase):
    def test_partial_package_name_is_only_maybe_installed(self):
        self.assertEqual(classify("zz", installed_pkgs={"libzz-common"}),
                         ("Maybe Installed", "part of package 'libzz-common'"))

    def test_the_shortest_matching_name_is_reported_every_time(self):
        pkgs = {"zz-extra-long", "zz-b", "zz-a", "libzz"}
        for _ in range(5):
            self.assertEqual(classify("zz", installed_pkgs=set(pkgs))[1], "part of package 'zz-a'")

    def test_installed_beats_maybe_installed(self):
        self.assertEqual(classify("zz", installed_pkgs={"zz", "libzz-common"})[0], "Installed")


class SystemDirectoryTests(unittest.TestCase):
    def test_owned_directory_counts(self):
        backend = FakeBackend({"/usr/share/zz": True})
        self.assertEqual(classify("zz", system_dirs={"zz": "/usr/share/zz"}, backend=backend),
                         ("Installed", "/usr/share/zz (owned by a package)"))

    def test_owned_config_directory_counts(self):
        backend = FakeBackend({"/etc/zz": True})
        self.assertEqual(classify("zz", etc_dirs={"zz": "/etc/zz"}, backend=backend)[0], "Installed")

    def test_leftover_of_a_removed_package_does_not_count(self):
        # /usr/share/zz still exists but no package owns it: the app was uninstalled
        category, why = classify("zz", system_dirs={"zz": "/usr/share/zz"}, backend=FakeBackend())
        self.assertEqual(category, "Orphaned")
        self.assertIn("/usr/share/zz", why)
        self.assertIn("leftover", why)

    def test_unowned_directories_in_opt_and_usr_local_are_manual_installs(self):
        for path in ("/opt/zz", "/usr/local/share/zz"):
            category, why = classify("zz", system_dirs={"zz": path}, backend=FakeBackend())
            self.assertEqual(category, "Installed", path)
            self.assertIn("installed manually", why)

    def test_without_ownership_information_usr_is_trusted_but_etc_is_not(self):
        backend = FakeBackend(unknown=True)
        self.assertEqual(classify("zz", system_dirs={"zz": "/usr/share/zz"}, backend=backend)[0], "Installed")
        self.assertEqual(classify("zz", etc_dirs={"zz": "/etc/zz"}, backend=backend)[0], "Orphaned")

    def test_a_partial_package_beats_an_unowned_leftover(self):
        category, why = classify("zz", system_dirs={"zz": "/usr/share/zz"}, installed_pkgs={"zz-data"},
                                 backend=FakeBackend())
        self.assertEqual((category, why), ("Maybe Installed", "part of package 'zz-data'"))


class DataFolderTests(unittest.TestCase):
    def tearDown(self):
        oc._flatpak_state["failed"] = False
        oc._snap_state["failed"] = False

    def test_flatpak_data_needs_that_exact_app(self):
        s = state(installed_flatpaks={"org-gnome-gedit"})
        self.assertEqual(Window._classify_flatpak_data(s, "org-gnome-gedit")[0], "Installed")
        self.assertEqual(Window._classify_flatpak_data(s, "gedit"), ("Orphaned", "this Flatpak app is not installed"))

    def test_flatpak_data_is_never_orphaned_when_flatpak_list_failed(self):
        oc._flatpak_state["failed"] = True
        category, why = Window._classify_flatpak_data(state(), "org-gone-app")
        self.assertEqual(category, "Installed")
        self.assertIn("could not verify", why)

    def test_snap_data_needs_that_snap(self):
        s = state(installed_snaps={"firefox"})
        self.assertEqual(Window._classify_snap_data(s, "firefox")[0], "Installed")
        self.assertEqual(Window._classify_snap_data(s, "oldapp"), ("Orphaned", "this snap is not installed"))

    def test_snap_data_is_never_orphaned_when_snap_list_failed(self):
        oc._snap_state["failed"] = True
        self.assertEqual(Window._classify_snap_data(state(), "oldapp")[0], "Installed")


class FolderTests(unittest.TestCase):
    """_classify works on folder paths: aliases, and the special data folders."""

    def setUp(self):
        reset_config()
        self.addCleanup(reset_config)

    def classify_folder(self, relative, **overrides):
        s = state(**overrides)
        s._classify = types.MethodType(Window._classify, s)
        folder = str(FAKE_HOME / relative)
        category = s._classify(folder)
        return category, s.match_reason[folder]

    def test_alias_changes_the_name_that_is_looked_up(self):
        self.assertEqual(self.classify_folder(".mozilla", installed_cmds={"mozilla"}),
                         ("Installed", "executable 'mozilla' in PATH"))
        self.assertEqual(self.classify_folder(".config/mozilla", installed_cmds={"firefox"}),
                         ("Installed", "executable 'firefox' in PATH"))

    def test_dots_in_the_folder_name_are_ignored(self):
        self.assertEqual(self.classify_folder(".zzapp", installed_pkgs={"zzapp"})[0], "Installed")

    def test_flatpak_data_folder_uses_the_exact_app_id(self):
        self.assertEqual(self.classify_folder(".var/app/org.zz.App", installed_flatpaks={"org-zz-app"})[0], "Installed")
        self.assertEqual(self.classify_folder(".var/app/org.zz.App")[0], "Orphaned")

    def test_snap_data_folder_uses_the_snap_name(self):
        self.assertEqual(self.classify_folder("snap/zzapp", installed_snaps={"zzapp"})[0], "Installed")
        self.assertEqual(self.classify_folder("snap/zzapp")[0], "Orphaned")


if __name__ == "__main__":
    unittest.main()
