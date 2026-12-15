"""Unit tests for the helper functions, the config file and the package manager backends.

No window is opened. Package managers are replaced by fake commands (see helpers.fake_path),
so the results do not depend on what is installed on the machine.
"""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FAKE_HOME, app_module, fake_path, reset_config

oc = app_module()


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="orphycleaner-unit-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)


class ParserTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(oc.normalize("Code - OSS"), "code---oss")
        self.assertEqual(oc.normalize("org.gnome.Gedit"), "org-gnome-gedit")
        self.assertEqual(oc.normalize("my_app"), "my-app")

    def test_format_size(self):
        self.assertEqual([oc.format_size(n) for n in (0, 500, 2048, 5 * 1024 * 1024)],
                         ["0 B", "500 B", "2.0 KB", "5.0 MB"])

    def test_field_description(self):
        self.assertEqual(oc.parse_field_description("Name : foo\nDescription : A tool\n"), "A tool")
        self.assertIsNone(oc.parse_field_description(""))
        self.assertIsNone(oc.parse_field_description(None))

    def test_field_description_skips_md5_and_continuation_lines(self):
        text = "Package: x\nDescription-md5: abc\n Description: continuation\nDescription: the real one\n"
        self.assertEqual(oc.parse_field_description(text), "the real one")

    def test_field_description_other_field(self):
        self.assertEqual(oc.parse_field_description("Summary      : A summary\n", fields=("summary",)), "A summary")

    def test_pacman_search_output(self):
        text = "extra/htop 3.3-1\n    Interactive process viewer\nextra/htop-extra 1\n    Something else\n"
        self.assertEqual(oc.parse_pacman_ss(text, "htop"), "Interactive process viewer")

    def test_apt_description_uses_the_exact_package_only(self):
        text = "Package: foo\nDescription: wrong\n\nPackage: bar\nDescription-en: right one\n more\n"
        self.assertEqual(oc.DpkgBackend._apt_description(text, "bar"), "right one")
        self.assertIsNone(oc.DpkgBackend._apt_description(text, "baz"))
        self.assertIsNone(oc.DpkgBackend._apt_description("", "bar"))

    def test_dpkg_rejects_names_that_are_not_package_names(self):
        # apt-cache would treat them as regular expressions and return an unrelated package,
        # so no command may even be started for such names
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "a-command-was-started"
            ask = f': > "{marker}"; echo "Package: x\nDescription: unrelated"'
            with fake_path({"dpkg-query": ask, "apt-cache": ask}):
                for name in (".mozilla", "Bash", "x", "", "a b", "foo*"):
                    self.assertIsNone(oc.DpkgBackend().describe(name), name)
                self.assertFalse(marker.exists())
                oc.DpkgBackend().describe("zzpkg")                      # a valid name is looked up
                self.assertTrue(marker.exists())


class DesktopFileTests(TempDirTestCase):
    def write(self, directory, name, text):
        path = Path(directory) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_exec_binary(self):
        cases = {
            "env A=1 B=2 /usr/bin/code --x": "/usr/bin/code",
            '"/opt/my app/run" %U': "/opt/my app/run",
            "VAR=1 prog": "prog",
            "gedit %U": "gedit",
            "": None,
            None: None,
        }
        for line, expected in cases.items():
            self.assertEqual(oc.desktop_exec_binary(line), expected, line)

    def test_tokens_use_file_name_wm_class_and_binary_only(self):
        entry = {"Exec": "gnome-control-center applications", "StartupWMClass": "Gnome-Control-Center"}
        tokens = oc.desktop_tokens("gnome-applications-panel", entry, "gnome-control-center")
        self.assertEqual(tokens, {"gnome-applications-panel", "gnome-control-center"})

    def test_name_and_icon_are_not_used(self):
        # settings panels put generic words in Name= and Icon= (for example Icon=xorg)
        path = self.write(self.tmp, "kcm_x.desktop", "[Desktop Entry]\nName=Apps\nIcon=xorg\nExec=kcmshell6 x\n")
        entry = oc.parse_desktop_entry(path)
        tokens = oc.desktop_tokens("kcm_x", entry, oc.desktop_exec_binary(entry["Exec"]))
        self.assertNotIn("apps", tokens)
        self.assertNotIn("xorg", tokens)
        self.assertIn("kcmshell6", tokens)

    def test_reverse_dns_names_also_give_the_last_part(self):
        self.assertIn("gedit", oc.desktop_tokens("org.gnome.gedit", {}, None))

    def test_generic_launchers_are_not_tokens(self):
        tokens = oc.desktop_tokens("app", {}, "/usr/bin/flatpak")
        self.assertNotIn("flatpak", tokens)

    def test_parse_desktop_entry_reads_only_the_main_group_and_unlocalized_keys(self):
        path = self.write(self.tmp, "a.desktop",
                          "[Desktop Entry]\nName=Real\nExec=prog %U\nExec[cs]=other\nHidden=true\n"
                          "[Desktop Action new]\nExec=second\n")
        entry = oc.parse_desktop_entry(path)
        self.assertEqual(entry.get("Exec"), "prog %U")
        self.assertEqual(entry.get("Hidden"), "true")
        self.assertNotIn("Name", entry)

    def test_index_trusts_system_dirs_but_checks_user_launchers(self):
        system, data_home = self.tmp / "system", self.tmp / "data"
        self.write(system, "system-app.desktop", "[Desktop Entry]\nExec=/nonexistent/prog\n")
        self.write(system, "hidden-app.desktop", "[Desktop Entry]\nHidden=true\nExec=/bin/sh\n")
        self.write(data_home / "applications", "stale-app.desktop", "[Desktop Entry]\nExec=/nonexistent/prog\n")
        self.write(data_home / "applications", "live-app.desktop", "[Desktop Entry]\nExec=/bin/sh\n")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(data_home)}):
            stems, tokens = oc.get_desktop_index([str(system), str(data_home / "applications")])
        self.assertIn("system-app", stems)           # package-owned: trusted without checking
        self.assertIn("live-app", stems)
        self.assertNotIn("stale-app", stems)         # launcher left behind by an uninstalled app
        self.assertNotIn("hidden-app", stems)
        self.assertEqual(tokens["live-app"], "live-app.desktop")

    def test_kde_browser_stub(self):
        stub = "org.kde.plasma.browser_integration.json"
        only_stub = self.tmp / "only-stub"
        (only_stub / "a" / "b").mkdir(parents=True)
        (only_stub / "a" / "b" / stub).symlink_to("/nonexistent/target.json")   # broken link, as in real life
        mixed = self.tmp / "mixed"
        (mixed / "a").mkdir(parents=True)
        (mixed / "a" / stub).write_text("{}")
        (mixed / "a" / "profile.db").write_text("data")
        empty = self.tmp / "empty"
        empty.mkdir()
        self.assertTrue(oc.is_kde_browser_stub(str(only_stub)))
        self.assertFalse(oc.is_kde_browser_stub(str(mixed)))
        self.assertFalse(oc.is_kde_browser_stub(str(empty)))
        self.assertFalse(oc.is_kde_browser_stub(str(self.tmp / "missing")))

    def test_list_dir_names_maps_names_to_paths(self):
        (self.tmp / "Some_App").mkdir()
        (self.tmp / "a-file").write_text("x")
        found = oc.list_dir_names([str(self.tmp), str(self.tmp / "missing")])
        self.assertEqual(found, {"some-app": str(self.tmp / "Some_App")})


class FileSystemHelperTests(TempDirTestCase):
    def test_folder_size_counts_files_and_skips_symlinks(self):
        (self.tmp / "sub").mkdir()
        (self.tmp / "a").write_text("12345")
        (self.tmp / "sub" / "b").write_text("123")
        (self.tmp / "link").symlink_to(self.tmp / "a")
        self.assertEqual(oc.get_folder_size(str(self.tmp)), 8)

    def test_appimages(self):
        apps = FAKE_HOME / "Applications"
        apps.mkdir(exist_ok=True)
        (apps / "Foo_Bar-1.0.AppImage").write_text("x")
        (apps / "notes.txt").write_text("x")
        self.addCleanup(shutil.rmtree, apps, True)
        self.assertEqual(oc.get_appimages(), {"foo-bar-1-0"})

    def test_installed_commands_come_from_path(self):
        (self.tmp / "zzcommand").write_text("x")
        with mock.patch.dict(os.environ, {"PATH": f"{self.tmp}:/nonexistent"}):
            self.assertIn("zzcommand", oc.get_installed_commands())


class ConfigTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        reset_config()
        self.addCleanup(reset_config)

    def test_built_in_defaults(self):
        self.assertEqual(oc.CONFIG.ignored_folders, [])
        self.assertEqual(oc.CONFIG.alias_map[".mozilla"], "mozilla")
        self.assertEqual(oc.CONFIG.alias_map["mozilla"], "firefox")   # Firefox 147+ keeps its profile there

    def test_protected_and_default_ignored_folders(self):
        self.assertTrue(oc.is_ignored(str(FAKE_HOME / ".ssh")))
        self.assertTrue(oc.is_ignored(str(FAKE_HOME / ".gnupg" / "private-keys")))
        self.assertTrue(oc.is_ignored(oc.DEFAULT_IGNORED_FOLDERS[0] + "/sub"))
        self.assertFalse(oc.is_ignored(str(FAKE_HOME / ".config" / "zzfree")))

    def test_protected_folders_cannot_be_switched_off(self):
        oc.CONFIG.disabled_ignores.extend(oc.PROTECTED_FOLDERS)
        oc.CONFIG.rebuild()
        for folder in oc.PROTECTED_FOLDERS:
            self.assertTrue(oc.is_ignored(folder), folder)

    def test_a_built_in_ignore_can_be_switched_off(self):
        folder = oc.DEFAULT_IGNORED_FOLDERS[0]
        oc.CONFIG.disabled_ignores.append(folder)
        oc.CONFIG.rebuild()
        self.assertFalse(oc.is_ignored(folder))

    def test_save_and_load_round_trip(self):
        config = oc.Config()
        config.ignored_folders.append(str(FAKE_HOME / ".config" / "zz"))
        config.aliases["Foo Bar"] = "My.Pkg"
        config.disabled_aliases.append(".audacity-data")
        config.save()
        data = json.loads(Path(oc.CONFIG_FILE).read_text())
        self.assertEqual(data["ignored_folders"], ["~/.config/zz"])            # saved with ~
        self.assertFalse(Path(oc.CONFIG_FILE + ".tmp").exists())
        again = oc.Config()
        self.assertEqual(again.ignored_folders, [str(FAKE_HOME / ".config" / "zz")])
        self.assertEqual(again.alias_map["Foo Bar"], "my-pkg")                 # values are normalized
        self.assertNotIn(".audacity-data", again.alias_map)
        self.assertIn(str(FAKE_HOME / ".config" / "zz"), again.ignored_paths)

    def test_user_alias_overrides_a_built_in_one(self):
        config = oc.Config()
        config.aliases[".mozilla"] = "iceweasel"
        config.rebuild()
        self.assertEqual(config.alias_map[".mozilla"], "iceweasel")

    def test_broken_file_is_moved_aside_and_defaults_are_used(self):
        Path(oc.CONFIG_FILE).parent.mkdir(parents=True, exist_ok=True)
        Path(oc.CONFIG_FILE).write_text("{ this is not json")
        config = oc.Config()
        self.assertTrue(config.load_error)
        self.assertTrue(Path(oc.CONFIG_FILE + ".broken").exists())
        self.assertFalse(Path(oc.CONFIG_FILE).exists())
        self.assertEqual(config.ignored_folders, [])

    def test_wrong_value_types_are_ignored(self):
        Path(oc.CONFIG_FILE).parent.mkdir(parents=True, exist_ok=True)
        Path(oc.CONFIG_FILE).write_text(json.dumps(
            {"ignored_folders": "nope", "aliases": [1, 2], "disabled_ignores": [5, "~/.cache"], "disabled_aliases": None}))
        config = oc.Config()
        self.assertIsNone(config.load_error)
        self.assertEqual(config.ignored_folders, [])
        self.assertEqual(config.aliases, {})
        self.assertEqual(config.disabled_ignores, [str(FAKE_HOME / ".cache")])


class BackendTests(unittest.TestCase):
    def test_dpkg_lists_only_installed_packages(self):
        with fake_path({"dpkg-query": 'printf "installed bash\\nconfig-files oldpkg\\ninstalled python3\\n"'}):
            self.assertEqual(oc.DpkgBackend().list_installed(), {"bash", "python3"})

    def test_dpkg_description_falls_back_to_apt_when_dpkg_only_knows_the_name(self):
        commands = {
            "dpkg-query": 'echo "(no description available)"',
            "apt-cache": 'printf "Package: zzpkg\\nDescription: Real text\\n Long line\\n"',
        }
        with fake_path(commands):
            self.assertEqual(oc.DpkgBackend().describe("zzpkg"), "Real text")

    def test_dpkg_description_of_an_installed_package(self):
        with fake_path({"dpkg-query": 'echo "GNU Bourne Again SHell"'}):
            self.assertEqual(oc.DpkgBackend().describe("bash"), "GNU Bourne Again SHell")

    def test_dpkg_owner(self):
        out = 'printf "diversion by foo from: /x\\nlibc6:amd64, other: /lib/x\\n"'
        with fake_path({"dpkg-query": out}):
            self.assertEqual(oc.DpkgBackend().owner("/lib/x"), "libc6")
        with fake_path({"dpkg-query": "exit 1"}):
            self.assertIsNone(oc.DpkgBackend().owner("/nothing"))
            self.assertFalse(oc.DpkgBackend().owns("/nothing"))

    def test_pacman_owner_and_list(self):
        with fake_path({"pacman": 'case "$1" in -Qq) printf "bash\\nfoo\\n";; -Qqo) echo mypkg;; esac'}):
            self.assertEqual(oc.PacmanBackend().list_installed(), {"bash", "foo"})
            self.assertEqual(oc.PacmanBackend().owner("/usr/bin/x"), "mypkg")
            self.assertTrue(oc.PacmanBackend().owns("/usr/bin/x"))

    def test_rpm_owner(self):
        with fake_path({"rpm": 'echo "file /x is not owned by any package"'}):
            self.assertIsNone(oc.RpmBackend().owner("/x"))
            self.assertFalse(oc.RpmBackend().owns("/x"))
        with fake_path({"rpm": "echo bash"}):
            self.assertEqual(oc.RpmBackend().owner("/usr/bin/bash"), "bash")

    def test_detect_backend(self):
        both = {"pacman": "true", "dpkg-query": "true"}
        with fake_path(both):
            self.assertEqual(oc.detect_backend().name, "pacman")             # pacman is checked first
            self.assertEqual(oc.detect_backend("dpkg").name, "dpkg")         # a usable preference wins
            self.assertEqual(oc.detect_backend("rpm").name, "pacman")        # an unusable one is ignored
        with fake_path({"dpkg-query": "true"}):
            self.assertEqual(oc.detect_backend().name, "dpkg")
        with fake_path({}):
            self.assertEqual(oc.detect_backend().name, "none")

    def test_the_base_backend_knows_nothing(self):
        base = oc.PackageBackend()
        self.assertEqual(base.list_installed(), set())
        self.assertIsNone(base.describe("x"))
        self.assertIsNone(base.owns("/x"))
        self.assertIsNone(base.owner("/x"))


class SnapAndFlatpakTests(unittest.TestCase):
    def tearDown(self):
        oc.reset_flatpak_cache()
        oc._snap_state["failed"] = False

    def test_snap_list(self):
        script = "cat << 'LIST'\nName   Version Rev Tracking Publisher Notes\nbare   1.0 5 latest/stable canonical base\nFire_Fox 1 2 x y -\nLIST"
        with fake_path({"snap": script}):
            self.assertEqual(oc.get_snaps(), {"bare", "fire-fox"})
            self.assertFalse(oc._snap_state["failed"])

    def test_snap_list_that_fails_is_reported(self):
        with fake_path({"snap": "exit 1"}):
            self.assertEqual(oc.get_snaps(), set())
            self.assertTrue(oc._snap_state["failed"])

    def test_no_snap_installed(self):
        with fake_path({}):
            self.assertEqual(oc.get_snaps(), set())
            self.assertFalse(oc._snap_state["failed"])

    def test_flatpak_list(self):
        oc.reset_flatpak_cache()
        with fake_path({"flatpak": 'printf "org.gnome.Gedit\\ncom.valve.Steam\\n"'}):
            self.assertEqual(oc.get_flatpaks(), {"org-gnome-gedit", "com-valve-steam"})
            self.assertFalse(oc._flatpak_state["failed"])

    def test_flatpak_list_that_fails_is_reported(self):
        oc.reset_flatpak_cache()
        with fake_path({"flatpak": "exit 1"}):
            self.assertEqual(oc.get_flatpaks(), set())
            self.assertTrue(oc._flatpak_state["failed"])

    def test_no_flatpak_installed_is_not_a_failure(self):
        oc.reset_flatpak_cache()
        with fake_path({}):
            self.assertEqual(oc.get_flatpaks(), set())
            self.assertFalse(oc._flatpak_state["failed"])


if __name__ == "__main__":
    unittest.main()
