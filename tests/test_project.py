"""Consistency of the release files: versions, license, app id, icons, packaging.

These tests catch the mistakes that are easy to make when preparing a release.
They only read files; the optional validators run when they are installed.
"""
import re
import shutil
import struct
import subprocess
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_ID = "sk.mayday.OrphyCleaner"


def read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


SCRIPT = read("orphycleaner.py")
METAINFO = ET.parse(ROOT / f"{APP_ID}.metainfo.xml").getroot()
PACKAGING_FILES = (f"{APP_ID}.yml", "build-deb.sh", "build-flatpak.sh", "packaging/aur/PKGBUILD", "README.md")


def script_value(name):
    return re.search(rf'^{name} = "(.+)"', SCRIPT, re.M).group(1)


class VersionTests(unittest.TestCase):
    def test_version_is_in_the_second_line(self):
        # the build scripts read it with sed
        self.assertTrue(SCRIPT.splitlines()[1].startswith('__version__ = "'))

    def test_metainfo_has_a_release_for_this_version(self):
        versions = [r.get("version") for r in METAINFO.iter("release")]
        self.assertIn(script_value("__version__"), versions)

    def test_newest_release_comes_first_and_matches(self):
        first = next(iter(METAINFO.iter("release")))
        self.assertEqual(first.get("version"), script_value("__version__"))

    def test_aur_package_version(self):
        self.assertEqual(re.search(r"^pkgver=(\S+)", read("packaging/aur/PKGBUILD"), re.M).group(1),
                         script_value("__version__"))

    def test_readme_examples_use_the_current_version(self):
        version = script_value("__version__")
        for example in re.findall(r"orphycleaner_(\d[\w.]*)-1_all\.deb|OrphyCleaner-(\d[\w.]*)\.flatpak", read("README.md")):
            for found in example:
                if found:
                    self.assertEqual(found, version)


class LicenseTests(unittest.TestCase):
    SPDX = "AGPL-3.0-or-later"

    def test_script(self):
        self.assertIn(f"# SPDX-License-Identifier: {self.SPDX}", SCRIPT)
        self.assertRegex(SCRIPT, r"Gtk\.License\.AGPL_3_0\b(?!_ONLY)")    # "version 3 or later"
        self.assertNotIn("AGPL_3_0_ONLY", SCRIPT)
        self.assertIn("GNU Affero General Public License", SCRIPT)
        self.assertNotIn("GNU General Public License", SCRIPT)             # the plain GPL notice is wrong

    def test_metainfo(self):
        self.assertEqual(METAINFO.findtext("project_license"), self.SPDX)

    def test_aur_package(self):
        self.assertIn(f"license=('{self.SPDX}')", read("packaging/aur/PKGBUILD"))

    def test_debian_copyright_text(self):
        # AGPL-3+ is Debian's name for "version 3 or later"
        self.assertIn("License: AGPL-3+", read("build-deb.sh"))

    def test_man_page_and_readme(self):
        self.assertIn("version 3 or later", read("orphycleaner.1"))
        self.assertIn(self.SPDX, read("README.md"))

    def test_license_file_is_the_affero_license(self):
        self.assertTrue(read("LICENSE").lstrip().startswith("GNU AFFERO GENERAL PUBLIC LICENSE"))


class AppIdTests(unittest.TestCase):
    def test_everything_uses_the_same_app_id(self):
        self.assertEqual(script_value("APP_ID"), APP_ID)
        self.assertEqual(METAINFO.findtext("id"), APP_ID)
        self.assertEqual(METAINFO.find("launchable").text, f"{APP_ID}.desktop")
        self.assertIn(f"id: {APP_ID}\n", read(f"{APP_ID}.yml"))

    def test_desktop_file(self):
        desktop = read(f"{APP_ID}.desktop")
        self.assertRegex(desktop, rf"(?m)^Icon={re.escape(APP_ID)}$")
        self.assertRegex(desktop, rf"(?m)^StartupWMClass={re.escape(APP_ID)}$")
        self.assertRegex(desktop, r"(?m)^Exec=orphycleaner$")
        main_categories = {"Utility", "System"} & set(re.search(r"(?m)^Categories=(.*)$", desktop).group(1).split(";"))
        self.assertLessEqual(len(main_categories), 1, "two main categories show the app twice in menus")


class IconTests(unittest.TestCase):
    def test_png_sizes_match_their_names(self):
        for png in sorted((ROOT / "icons").glob("[0-9]*x[0-9]*.png")):
            width, height = struct.unpack(">II", png.read_bytes()[16:24])
            self.assertEqual(png.stem, f"{width}x{height}", f"{png.name} is {width}x{height} pixels")

    def test_scalable_icon_exists_and_is_clean(self):
        svg = (ROOT / "icons" / f"{APP_ID}.svg").read_text(encoding="utf-8")
        self.assertIn("<svg", svg)
        self.assertNotIn("data:image", svg)      # no embedded bitmap

    def test_packaging_only_uses_icons_that_exist(self):
        for name in PACKAGING_FILES:
            # source files only: not install destinations such as /app/share/icons/hicolor/...
            for icon in re.findall(r"(?<![\w/])icons/([A-Za-z0-9_.\-]+\.(?:png|svg))", read(name)):
                self.assertTrue((ROOT / "icons" / icon).exists(), f"{name} uses missing icons/{icon}")

    def test_no_file_still_uses_the_old_icon_name(self):
        for name in PACKAGING_FILES:
            self.assertNotIn("128x128", read(name), name)


class PackagingTests(unittest.TestCase):
    def test_flatpak_manifest_permissions(self):
        manifest = read(f"{APP_ID}.yml")
        for permission in ("--filesystem=home:ro", "--filesystem=host-os:ro", "--filesystem=host-etc:ro",
                           "--talk-name=org.freedesktop.Flatpak"):
            self.assertIn(f"- {permission}", manifest)

    def test_flatpak_manifest_parses(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("python-yaml is not installed")
        data = yaml.safe_load(read(f"{APP_ID}.yml"))
        self.assertEqual(data["id"], APP_ID)
        self.assertEqual(data["command"], "orphycleaner")

    def test_debian_dependencies(self):
        deb = read("build-deb.sh")
        self.assertIn("gir1.2-adw-1 (>= 1.5)", deb)
        self.assertIn("libglib2.0-bin", deb)          # gio, so that deleting uses the Trash

    def test_aur_dependencies(self):
        depends = re.search(r"(?s)^depends=\((.*?)\)", read("packaging/aur/PKGBUILD"), re.M).group(1)
        for package in ("python-gobject", "gtk4", "libadwaita", "glib2", "hicolor-icon-theme"):
            self.assertIn(f"'{package}'", depends)

    def test_scripts_have_valid_shell_syntax(self):
        if not shutil.which("bash"):
            self.skipTest("bash is not installed")
        for name in ("build-deb.sh", "build-flatpak.sh", "packaging/aur/PKGBUILD"):
            result = subprocess.run(["bash", "-n", str(ROOT / name)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, f"{name}: {result.stderr}")

    def test_shebang_and_python_version_check(self):
        self.assertEqual(SCRIPT.splitlines()[0], "#!/usr/bin/env python3")
        self.assertIn("sys.version_info < (3, 9)", SCRIPT)

    def test_no_history_comments(self):
        for word in ("Tkinter", "tkinter"):
            self.assertNotIn(word, SCRIPT)


class ValidatorTests(unittest.TestCase):
    """The official validators, when they are installed."""

    def run_tool(self, *command):
        if not shutil.which(command[0]):
            self.skipTest(f"{command[0]} is not installed")
        result = subprocess.run(command, capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_desktop_file(self):
        self.run_tool("desktop-file-validate", f"{APP_ID}.desktop")

    def test_appstream_metadata(self):
        self.run_tool("appstreamcli", "validate", "--no-net", f"{APP_ID}.metainfo.xml")


if __name__ == "__main__":
    unittest.main()
