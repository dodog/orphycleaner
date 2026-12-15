"""GUI tests: the real window runs headless in its own process (see scan_driver.py).

They need GTK4/libadwaita and either xvfb-run or a running desktop session.
"""
import copy
import json
import unittest

from helpers import run_scenario

STUB = "org.kde.plasma.browser_integration.json"

SNAP_LIST = """
cat << 'LIST'
Name          Version  Rev  Tracking       Publisher   Notes
core22        20240111 1380 latest/stable  canonical   base
zzsnapapp     1.0      5    latest/stable  someone     -
LIST
"""

BASE = {
    "scenario": "scan",
    "dirs": [
        ".config/zzorphan1", ".local/share/zzorphan2", ".zzhidden",
        ".config/zzcmdapp", ".config/zzpkgapp", ".config/zzpartial",
        ".config/pulse", ".local/share/fonts", ".ssh", ".gnupg",       # default-ignored / protected
        "snap/zzsnapapp",
        ".var/app/org.zz.Gone", ".var/app/org.zz.Here",
        ".var/app/org.zz.Mixed/x",
        ".config/zzkept",
    ],
    "empty_dirs": [".var/app/org.zz.Empty"],
    "files": {
        f".var/app/org.zz.Mixed/x/{STUB}": "{}",
        ".var/app/org.zz.Mixed/x/profile.db": "12345",
        ".local/share/orphycleaner/kept_folders.txt": "{HOME}/.config/zzkept\n",
    },
    "symlinks": {f".var/app/org.zz.Stub/.mozilla/native-messaging-hosts/{STUB}": "/nonexistent/stub.json"},
    "executables": ["zzcmdapp"],
    "packages": ["zzpkgapp", "libzzpartial-common"],
    "commands": {
        "snap": SNAP_LIST,
        "flatpak": 'case "$1" in list) echo org.zz.Here;; *) exit 1;; esac',
    },
}

FIXTURE_FOLDERS = [
    ".config/zzorphan1", ".local/share/zzorphan2", ".zzhidden", ".config/zzcmdapp", ".config/zzpkgapp",
    ".config/zzpartial", ".config/pulse", ".local/share/fonts", ".ssh", ".gnupg", "snap/zzsnapapp",
    ".var/app/org.zz.Gone", ".var/app/org.zz.Here", ".var/app/org.zz.Mixed", ".var/app/org.zz.Empty",
    ".var/app/org.zz.Stub", ".config/zzkept",
]


def spec_with(**changes):
    spec = copy.deepcopy(BASE)
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(spec.get(key), dict):
            spec[key].update(value)
        else:
            spec[key] = value
    return spec


def where(result):
    """{folder: category} for the folders of the fixture."""
    found = {}
    for category, folders in result["categories"].items():
        for folder in folders:
            if folder in FIXTURE_FOLDERS:
                found[folder] = category
    return found


class ScanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_scenario(spec_with())
        cls.found = where(cls.result)

    def test_exactly_four_categories_in_order(self):
        self.assertEqual(self.result["category_order"], ["Installed", "Maybe Installed", "Orphaned", "Kept"])

    def test_installed(self):
        for folder in (".config/zzpkgapp", ".config/zzcmdapp", "snap/zzsnapapp", ".var/app/org.zz.Here"):
            self.assertEqual(self.found.get(folder), "Installed", folder)

    def test_maybe_installed_is_a_partial_package_name(self):
        self.assertEqual(self.found.get(".config/zzpartial"), "Maybe Installed")
        self.assertIn("libzzpartial-common", self.result["reasons"][".config/zzpartial"])

    def test_orphaned(self):
        for folder in (".config/zzorphan1", ".local/share/zzorphan2", ".zzhidden",
                       ".var/app/org.zz.Gone", ".var/app/org.zz.Empty", ".var/app/org.zz.Mixed"):
            self.assertEqual(self.found.get(folder), "Orphaned", folder)

    def test_kept(self):
        self.assertEqual(self.found.get(".config/zzkept"), "Kept")

    def test_ignored_and_protected_folders_are_not_listed(self):
        for folder in (".config/pulse", ".local/share/fonts", ".ssh", ".gnupg"):
            self.assertNotIn(folder, self.found)

    def test_kde_browser_stub_is_not_listed(self):
        self.assertNotIn(".var/app/org.zz.Stub", self.found)

    def test_every_classified_folder_has_a_reason(self):
        # kept folders come from the kept file and are not matched against the system
        for folder, category in self.found.items():
            if category != "Kept":
                self.assertTrue(self.result["reasons"].get(folder), folder)

    def test_reasons_name_the_match(self):
        reasons = self.result["reasons"]
        self.assertIn("package 'zzpkgapp'", reasons[".config/zzpkgapp"])
        self.assertIn("executable 'zzcmdapp'", reasons[".config/zzcmdapp"])
        self.assertIn("Snap 'zzsnapapp'", reasons["snap/zzsnapapp"])
        self.assertIn("Flatpak app", reasons[".var/app/org.zz.Here"])


class SnapAndConfigTests(unittest.TestCase):
    def test_a_failing_snap_list_never_marks_snap_folders_orphaned(self):
        result = run_scenario(spec_with(commands={"snap": "exit 1"}))
        self.assertEqual(where(result).get("snap/zzsnapapp"), "Installed")
        self.assertIn("could not verify", result["reasons"]["snap/zzsnapapp"])

    def test_snap_folder_of_an_uninstalled_snap_is_orphaned(self):
        spec = spec_with()
        del spec["commands"]["snap"]
        result = run_scenario(spec)
        self.assertEqual(where(result).get("snap/zzsnapapp"), "Orphaned")

    def test_a_failing_flatpak_list_never_marks_flatpak_data_orphaned(self):
        result = run_scenario(spec_with(commands={"flatpak": "exit 1"}))
        found = where(result)
        self.assertEqual(found.get(".var/app/org.zz.Gone"), "Installed")
        self.assertIn("could not verify", result["reasons"][".var/app/org.zz.Gone"])

    def test_alias_from_config_json(self):
        spec = spec_with(
            dirs=BASE["dirs"] + [".zzalias"],
            executables=["zzcmdapp", "zzaliasexe"],
            files={**BASE["files"], ".local/share/orphycleaner/config.json":
                   json.dumps({"aliases": {".zzalias": "zzaliasexe"}})},
        )
        result = run_scenario(spec)
        self.assertIn(".zzalias", result["categories"]["Installed"])
        self.assertIn("zzaliasexe", result["reasons"][".zzalias"])

    def test_broken_config_json_is_moved_aside(self):
        spec = spec_with(files={**BASE["files"], ".local/share/orphycleaner/config.json": "{ not json"})
        result = run_scenario(spec)
        self.assertTrue(result["config_broken_exists"])
        self.assertEqual(where(result).get(".config/zzorphan1"), "Orphaned")


class FlatpakSandboxTests(unittest.TestCase):
    def test_same_results_inside_a_simulated_flatpak_sandbox(self):
        normal = run_scenario(spec_with())
        sandbox = run_scenario(spec_with(flatpak_sim=True))
        self.assertFalse(normal["flatpak_mode"])
        self.assertTrue(sandbox["flatpak_mode"])
        self.assertEqual(where(sandbox), where(normal))
        for folder in where(normal):
            self.assertEqual(sandbox["reasons"][folder], normal["reasons"][folder], folder)

    def test_other_apps_flatpak_data_is_found_through_the_host(self):
        sandbox = run_scenario(spec_with(flatpak_sim=True))
        found = where(sandbox)
        self.assertEqual(found.get(".var/app/org.zz.Gone"), "Orphaned")
        self.assertEqual(found.get(".var/app/org.zz.Mixed"), "Orphaned")
        self.assertNotIn(".var/app/org.zz.Stub", found)


class DescriptionTests(unittest.TestCase):
    SPEC = {
        "scenario": "describe",
        "dirs": [".config/zzdescpkg", ".config/zzfoo", ".config/zzowned", ".zzumbrella/zzchildapp",
                 ".config/zzmoz", ".config/zzstale", ".config/zzsnapapp"],
        "executables": ["zzowned", "zzchildapp"],
        "packages": ["zzdescpkg", "zzfoo-common", "zzsnapapp"],
        "descriptions": {"zzdescpkg": "A described package", "zzfoo-common": "Common files of zzfoo",
                         "zzowner-pkg": "Owner package description", "zzchild-pkg": "Child app description",
                         "zzsnapapp": "Transitional package"},
        "owners": {"{BIN}/zzowned": "zzowner-pkg", "{BIN}/zzchildapp": "zzchild-pkg"},
        "files": {".cache/orphycleaner/orphycleaner_pkg_cache.json":
                  json.dumps({"fake:zzstale": "STALE", "owner:zzstale": "STALE"})},
        "commands": {
            # a fuzzy search hit that only contains the word: it must not be used
            "flatpak": 'case "$1" in list) exit 0;; search) printf "ZzMoz VPN\\torg.zz.vpn\\tA VPN\\n";; *) exit 1;; esac',
            "snap": """
case "$1" in
  list) printf 'Name Version Rev Tracking Publisher Notes\\nzzsnapapp 1.0 5 latest/stable x -\\n';;
  info) [ "$2" = zzsnapapp ] && printf 'name: zzsnapapp\\nsummary:   Real snap summary\\n' || exit 1;;
esac
""",
        },
        "describe": [".config/zzdescpkg", ".config/zzfoo", ".config/zzowned", ".zzumbrella",
                     ".config/zzmoz", ".config/zzstale", ".config/zzsnapapp"],
    }

    @classmethod
    def setUpClass(cls):
        cls.labels = run_scenario(cls.SPEC)["labels"]

    def test_package_description(self):
        self.assertIn("A described package", self.labels[".config/zzdescpkg"])

    def test_description_of_the_package_that_owns_the_executable(self):
        label = self.labels[".config/zzowned"]
        self.assertIn("Owner package description", label)
        self.assertIn("(package zzowner-pkg)", label)

    def test_description_of_an_app_inside_the_folder(self):
        self.assertIn("Child app description", self.labels[".zzumbrella"])

    def test_closest_installed_package_for_decorated_names(self):
        self.assertIn("zzfoo-common: Common files of zzfoo", self.labels[".config/zzfoo"])

    def test_fuzzy_flatpak_hit_is_not_used(self):
        self.assertNotIn("A VPN", self.labels[".config/zzmoz"])
        self.assertIn("Description not found", self.labels[".config/zzmoz"])

    def test_stale_cache_without_version_is_ignored(self):
        self.assertNotIn("STALE", self.labels[".config/zzstale"])

    def test_snap_installed_apps_ask_snap_first(self):
        label = self.labels[".config/zzsnapapp"]
        self.assertIn("Real snap summary", label)
        self.assertNotIn("Transitional", label)


class WindowActionTests(unittest.TestCase):
    def test_keep_and_unkeep_are_remembered_in_the_kept_file(self):
        result = run_scenario(spec_with(scenario="keep", target=".config/zzorphan1"))
        self.assertTrue(result["kept_after_keep"])
        self.assertIn("zzorphan1", result["kept_file"])
        self.assertTrue(result["orphaned_after_unkeep"])
        self.assertNotIn("zzorphan1", result["kept_file_after_unkeep"])

    def test_delete_asks_first_and_then_removes_the_folder(self):
        result = run_scenario(spec_with(scenario="delete", target=".config/zzorphan1"))
        self.assertEqual(result["dialog_type"], "AlertDialog")
        # no `gio` on the test PATH: the dialog must say that the delete is permanent
        self.assertEqual(result["heading"], "Confirm Permanent Delete")
        self.assertFalse(result["exists_after"])
        self.assertFalse(result["still_listed"])

    def test_about_dialog_names_the_license_and_version(self):
        result = run_scenario(spec_with(scenario="about"))
        self.assertEqual(result["dialog_type"], "AboutDialog")
        self.assertTrue(result["license_or_later"])
        self.assertEqual(result["version"], result["program_version"])


class SettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = spec_with(scenario="settings", dirs=BASE["dirs"] + [".zzalias"], executables=["zzcmdapp", "zz-alias-exe"])
        cls.result = run_scenario(spec)

    def test_input_checks(self):
        r = self.result
        self.assertTrue(r["add_ignore"])
        self.assertFalse(r["add_duplicate"])
        self.assertFalse(r["add_outside_home"])
        self.assertFalse(r["add_protected"])
        self.assertFalse(r["add_empty"])

    def test_changes_are_saved_in_config_json(self):
        config = self.result["config_json"]
        self.assertEqual(config["ignored_folders"], ["~/.config/zzorphan1"])
        self.assertEqual(config["aliases"], {".zzalias": "Zz.Alias.Exe"})
        self.assertEqual(config["disabled_ignores"], ["~/.local/share/fonts"])

    def test_closing_the_dialog_rescans_with_the_new_settings(self):
        before, after = where({"categories": self.result["before"]}), where({"categories": self.result["after"]})
        self.assertEqual(before[".config/zzorphan1"], "Orphaned")
        self.assertNotIn(".config/zzorphan1", after)                 # now ignored
        self.assertEqual(after.get(".local/share/fonts"), "Orphaned")  # built-in ignore switched off
        self.assertIn(".zzalias", self.result["after"]["Installed"])   # alias normalised to zz-alias-exe

    def test_package_manager_choice_is_used_for_the_rescan(self):
        self.assertEqual(self.result["backend_choice"], self.result["expected_backend_choice"])
        self.assertEqual(self.result["backend_requests"][-1], self.result["expected_backend_choice"])


if __name__ == "__main__":
    unittest.main()
