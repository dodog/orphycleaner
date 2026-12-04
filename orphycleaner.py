#!/usr/bin/env python3
__version__ = "2.1.0"
# OrphyCleaner - finds folders left behind by uninstalled applications
# Author:  Jozef Gaal (dodog)
# Web:     https://github.com/dodog/orphycleaner
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
import sys
import platform
import os
import subprocess
import shutil
import json
import re
import shlex
import time
import threading

# Environment checks

if sys.version_info < (3, 9):
    print("Error: OrphyCleaner requires Python 3.9 or newer.")
    sys.exit(1)

if "Linux" not in platform.system():
    print("Warning: This application was designed for Linux.")
    print("It may not work correctly on your system.\n")

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gtk, Adw, GLib, Gio, GObject, Gdk
except (ModuleNotFoundError, ImportError, ValueError):
    print("Error: GTK4 / libadwaita (PyGObject) is not installed or configured on your system.")
    _hints = {
        "pacman": "sudo pacman -S python-gobject gtk4 libadwaita",
        "apt": "sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1",
        "dnf": "sudo dnf install python3-gobject gtk4 libadwaita",
        "zypper": "sudo zypper install python3-gobject typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1",
    }
    _found = [cmd for cmd in _hints if shutil.which(cmd)]
    if _found:
        print("Install it with:")
        for cmd in _found:
            print(f"    {_hints[cmd]}")
    else:
        print("Install PyGObject, GTK 4 and libadwaita with your package manager.")
    print("(libadwaita 1.5 or newer is required.)")
    sys.exit(1)

if not hasattr(Adw, "AlertDialog"):      # added in libadwaita 1.5
    print("Error: libadwaita 1.5 or newer is required "
          f"(found {Adw.get_major_version()}.{Adw.get_minor_version()}).")
    sys.exit(1)

# =========================================================
# CONFIGURATION
# =========================================================
HOME = os.path.expanduser("~")
APP_ID = "sk.mayday.OrphyCleaner"

# Flatpak: host commands go through flatpak-spawn --host
IN_FLATPAK = os.path.exists("/.flatpak-info")
HOST_PREFIX = (["flatpak-spawn", "--host", "--env=LANG=C", "--env=LC_ALL=C"]
               if IN_FLATPAK else [])
# host-os and host-etc mount the host's /usr and /etc here
HOST_OS_MOUNT = "/run/host"

# XDG directories (inside Flatpak: ~/.var/app/<app-id>/)
USER_CACHE_DIR = GLib.get_user_cache_dir()
USER_DATA_DIR  = GLib.get_user_data_dir()

CACHE_FILE    = os.path.join(USER_CACHE_DIR, "orphycleaner", "orphycleaner_pkg_cache.json")
KEPT_FILE     = os.path.join(USER_DATA_DIR, "orphycleaner", "kept_folders.txt")
DESCRIPTION_CACHE_VERSION = 3   # bump to discard old cached descriptions
SETTINGS_FILE = os.path.join(USER_DATA_DIR, "orphycleaner", "settings.json")
CONFIG_FILE   = os.path.join(USER_DATA_DIR, "orphycleaner", "config.json")

FLATPAK_DATA_DIR = os.path.join(HOME, ".var", "app")
SNAP_DATA_DIR = os.path.join(HOME, "snap")

SUBPROCESS_ENV = os.environ.copy()
SUBPROCESS_ENV["LANG"] = "C"
SUBPROCESS_ENV["LC_ALL"] = "C"

# Built-in ignore list (can be switched off in Settings)
DEFAULT_IGNORED_FOLDERS = [
    f"{HOME}/.local/share/applications",
    f"{HOME}/.local/share/backgrounds",
    f"{HOME}/.local/share/keyrings",
    f"{HOME}/.local/share/sounds",
    f"{HOME}/.local/share/Trash",
    f"{HOME}/.local/share/orphycleaner",
    f"{HOME}/.local/share/gvfs-metadata",
    f"{HOME}/.local/share/mime",
    f"{HOME}/.local/share/fonts",
    f"{HOME}/.local/share/icons",
    f"{HOME}/.local/share/desktop-directories",
    f"{HOME}/.local/share/flatpak",       # Flatpak user installation
    f"{HOME}/.local/share/containers",    # Podman / container storage
    f"{HOME}/.local/share/icc",           # colour profiles (colord)
    f"{HOME}/.config/kdedefaults",              # KDE Plasma defaults
    f"{HOME}/.local/share/libkunitconversion",  # KDE unit conversion library
    f"{HOME}/.config/caja",                     # created by default on Linux Mint
    f"{HOME}/.config/menus",
    f"{HOME}/.local/share/themes",
    f"{HOME}/.cache",
    f"{HOME}/.mozilla/cache",
    f"{HOME}/.thumbnails",
    f"{HOME}/.npm",
    f"{HOME}/.themes",
    f"{HOME}/.pki",
    f"{HOME}/.fonts",
    f"{HOME}/.Templates",
    f"{HOME}/.Public",
    f"{HOME}/.config/pulse",
    f"{HOME}/.config/gtk-4.0",
    f"{HOME}/.config/gtk-3.0",
    f"{HOME}/.config/gtk-2.0",
    f"{HOME}/.local/share/flatpak/runtime",
    f"{HOME}/.config/autostart",
]

# Built-in aliases: folder name -> package/command (can be switched off in Settings)
DEFAULT_ALIASES = {
    ".audacity-data": "audacity",
    ".SynologyDrive": "synology-drive",
    "Code - OSS": "code-oss",
    ".eID_klient": "eidklient",
    ".mozilla": "mozilla",
    "mozilla": "firefox",     # Firefox 147+ keeps its profile in ~/.config/mozilla
}

# Category -> libadwaita CSS class (follows the light/dark theme)
CATEGORY_STYLES = {
    "Installed": "success",
    "Maybe Installed": "warning",
    "Orphaned": "error",
    "Kept": "accent",
}
CATEGORY_ICONS = {
    "Installed": "package-x-generic-symbolic",
    "Maybe Installed": "dialog-question-symbolic",
    "Orphaned": "user-trash-symbolic",
    "Kept": "starred-symbolic",
}
CATEGORY_ORDER = list(CATEGORY_STYLES.keys())


# =========================================================
# HELPER FUNCTIONS
# =========================================================
def normalize(name):
    return name.lower().replace(' ', '-').replace('_', '-').replace('.', '-')


# ---------------------------------------------------------
# User configuration (config.json): ignore list and aliases
# ---------------------------------------------------------
# Never offered for deletion
PROTECTED_FOLDERS = [
    f"{HOME}/.ssh",
    f"{HOME}/.gnupg",
    f"{HOME}/.password-store",
    f"{HOME}/.config/dconf",
    f"{HOME}/.local/share/keyrings",
]


def collapse_home(path):
    """/home/me/x -> ~/x (for display and for config.json)."""
    if path == HOME or path.startswith(HOME + "/"):
        return "~" + path[len(HOME):]
    return path


def expand_home(path):
    return os.path.normpath(os.path.expanduser(path.strip()))


class Config:
    """User lists (ignored folders, aliases) stored in config.json."""

    def __init__(self):
        self.load_error = None
        self.load()

    @staticmethod
    def _str_list(value, convert=lambda s: s):
        result = []
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str) and item.strip():
                    item = convert(item)
                    if item not in result:
                        result.append(item)
        return result

    def load(self):
        self.ignored_folders = []
        self.disabled_ignores = []
        self.aliases = {}
        self.disabled_aliases = []
        self.load_error = None
        try:
            if os.path.exists(CONFIG_FILE):
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError("the top level must be a JSON object")
                self.ignored_folders = self._str_list(data.get("ignored_folders"), expand_home)
                self.disabled_ignores = self._str_list(data.get("disabled_ignores"), expand_home)
                self.disabled_aliases = self._str_list(data.get("disabled_aliases"), str.strip)
                aliases = data.get("aliases")
                if isinstance(aliases, dict):
                    self.aliases = {
                        k.strip(): v.strip() for k, v in aliases.items()
                        if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()
                    }
        except (ValueError, OSError) as e:
            # move a broken file aside so it is not overwritten
            self.load_error = str(e)
            try:
                os.replace(CONFIG_FILE, CONFIG_FILE + ".broken")
            except OSError:
                pass
        self.rebuild()

    def save(self):
        data = {
            "ignored_folders": [collapse_home(p) for p in self.ignored_folders],
            "disabled_ignores": [collapse_home(p) for p in self.disabled_ignores],
            "aliases": dict(self.aliases),
            "disabled_aliases": list(self.disabled_aliases),
        }
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, CONFIG_FILE)
        self.rebuild()

    def rebuild(self):
        """Merge built-in and user entries into the lists the scan uses."""
        off = set(self.disabled_ignores)
        self.ignored_paths = (
            [p for p in DEFAULT_IGNORED_FOLDERS if p not in off]
            + self.ignored_folders + PROTECTED_FOLDERS
        )
        off_aliases = set(self.disabled_aliases)
        alias_map = {k: v for k, v in DEFAULT_ALIASES.items() if k not in off_aliases}
        alias_map.update({k: normalize(v) for k, v in self.aliases.items()})
        self.alias_map = alias_map


CONFIG = Config()


def is_ignored(folder):
    return any(folder == p or folder.startswith(p + "/") for p in CONFIG.ignored_paths)


# ---------------------------------------------------------
# Package manager backends
# ---------------------------------------------------------
def run_cmd(cmd, timeout=5):
    """Run a command (on the host in Flatpak); stripped stdout, or "" on failure."""
    try:
        result = subprocess.run(
            HOST_PREFIX + cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=timeout, env=SUBPROCESS_ENV
        )
        return result.stdout.strip()
    except Exception:
        return ""


# ---------------------------------------------------------
# Host access helpers
# ---------------------------------------------------------
def host_path(path):
    """Path to read a host /usr or /etc file from (under /run/host in Flatpak)."""
    if IN_FLATPAK and (path in ("/usr", "/etc") or path.startswith(("/usr/", "/etc/"))):
        return HOST_OS_MOUNT + path
    return path


def host_which(command):
    """Full path of `command` on the host system, or None."""
    if not IN_FLATPAK:
        return shutil.which(command)
    out = run_cmd(["sh", "-c", 'command -v "$1"', "sh", command])
    return out.splitlines()[0] if out else None


def host_realpath(path):
    if not IN_FLATPAK:
        return os.path.realpath(path)
    return run_cmd(["readlink", "-f", path]) or path


def in_flatpak_data(path):
    """~/.var/app/<id>: hidden from the Flatpak sandbox, so it is read on the host."""
    return IN_FLATPAK and path.startswith(FLATPAK_DATA_DIR + "/")


def dir_exists(path):
    if in_flatpak_data(path):
        return bool(run_cmd(["sh", "-c", '[ -d "$1" ] && echo yes', "sh", path]))
    return os.path.isdir(path)


def host_reachable():
    """False if we run in Flatpak but cannot start commands on the host."""
    if not IN_FLATPAK:
        return True
    try:
        return subprocess.run(
            HOST_PREFIX + ["true"], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=15
        ).returncode == 0
    except Exception:
        return False


def parse_field_description(text, fields=("description", "popis")):
    """Return the value of the first 'Label : value' line whose label matches."""
    if not text:
        return None
    for line in text.splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            label, val = line.split(":", 1)
            lab = label.strip().lower()
            if "md5" in lab:
                continue
            if any(f in lab for f in fields) and val.strip():
                return val.strip()
    return None


def parse_pacman_ss(text, wanted_name):
    """Extract the description line from `pacman -Ss` output."""
    if not text:
        return None
    lines = text.splitlines()
    wanted_name = wanted_name.strip().lower()
    for i, line in enumerate(lines):
        line = line.strip("\n")
        if not line or line.startswith("==>") or "matches found" in line.lower():
            continue
        if re.search(r"/" + re.escape(wanted_name) + r"\b", line.lower()):
            if i + 1 < len(lines):
                nxt = lines[i + 1]
                if nxt.startswith("    ") or nxt.startswith("\t"):
                    return nxt.strip()
    for line in lines:
        if line.startswith("    ") or line.startswith("\t"):
            val = line.strip()
            if val and "matches found" not in val.lower():
                return val
    return None


class PackageBackend:
    """Base class; subclass it and add it to BACKENDS to support another package manager."""
    name = "none"
    command = None

    def list_installed(self):
        """Return the set of installed package names (raw, not normalized)."""
        return set()

    def describe(self, name):
        """Return a one-line description for a package name, or None."""
        return None

    def owns(self, path):
        """True/False if some package owns this path, None if unknown."""
        return None

    def owner(self, path):
        """Name of the package that owns this file, or None."""
        return None


class PacmanBackend(PackageBackend):
    """Arch, Manjaro, EndeavourOS, ... (AUR packages are included in -Qq)."""
    name = "pacman"
    command = "pacman"

    def list_installed(self):
        return set(run_cmd(["pacman", "-Qq"], timeout=30).splitlines())

    def owns(self, path):
        return bool(run_cmd(["pacman", "-Qqo", path], timeout=5))

    def owner(self, path):
        out = run_cmd(["pacman", "-Qqo", path], timeout=5)
        return out.splitlines()[0].strip() if out else None

    def describe(self, name):
        desc = parse_field_description(run_cmd(["pacman", "-Qi", name], timeout=2))
        if desc:
            return desc
        desc = parse_field_description(run_cmd(["pacman", "-Si", name], timeout=8))
        if desc:
            return desc
        return parse_pacman_ss(run_cmd(["pacman", "-Ss", f"^{name}$"], timeout=8), name)


class DpkgBackend(PackageBackend):
    """Debian, Ubuntu, Linux Mint, Pop!_OS, ..."""
    name = "dpkg"
    command = "dpkg-query"

    def list_installed(self):
        # only "installed" counts, not removed packages with leftover config ("rc")
        out = run_cmd(["dpkg-query", "-W", r"-f=${db:Status-Status} ${Package}\n"], timeout=30)
        pkgs = set()
        for line in out.splitlines():
            status, _, pkg = line.partition(" ")
            if status == "installed" and pkg:
                pkgs.add(pkg.strip())
        return pkgs

    def owns(self, path):
        return bool(run_cmd(["dpkg-query", "-S", path], timeout=5))

    def owner(self, path):
        for line in run_cmd(["dpkg-query", "-S", path], timeout=5).splitlines():
            if line.startswith("diversion"):
                continue
            head = line.rsplit(": ", 1)[0]          # "pkg1, pkg2:arch: /path"
            return head.split(",")[0].split(":")[0].strip() or None
        return None

    def describe(self, name):
        # not a valid package name (apt-cache would treat it as a regex)
        if not re.fullmatch(r"[a-z0-9][a-z0-9+.\-]+", name):
            return None
        # dpkg database
        for fmt in (r"-f=${binary:Synopsis}", r"-f=${binary:Summary}", r"-f=${Description}"):
            out = run_cmd(["dpkg-query", "-W", fmt, name], timeout=3)
            line = out.splitlines()[0].strip() if out else ""
            if line == "(no description available)":
                break               # dpkg knows the name only: ask APT
            if line:
                return line
        # not installed: ask APT
        return self._apt_description(
            run_cmd(["apt-cache", "show", "--no-all-versions", name], timeout=8), name)

    @staticmethod
    def _apt_description(text, name):
        """Description of exactly this package from `apt-cache show` output."""
        for stanza in (text or "").split("\n\n"):
            fields = {}
            for line in stanza.splitlines():
                if line and not line.startswith((" ", "\t")) and ":" in line:
                    key, _, val = line.partition(":")
                    fields.setdefault(key.strip().lower(), val.strip())
            if fields.get("package") == name:
                desc = fields.get("description") or fields.get("description-en")
                if desc:
                    return desc
        return None


class RpmBackend(PackageBackend):
    """Fedora, RHEL and derivatives, openSUSE."""
    name = "rpm"
    command = "rpm"

    def list_installed(self):
        return set(run_cmd(["rpm", "-qa", "--qf", "%{NAME}\\n"], timeout=60).splitlines())

    def owns(self, path):
        out = run_cmd(["rpm", "-qf", path], timeout=5)
        return bool(out) and "not owned" not in out

    def owner(self, path):
        out = run_cmd(["rpm", "-qf", "--qf", "%{NAME}\\n", path], timeout=5)
        return out.splitlines()[0].strip() if out and "not owned" not in out else None

    def describe(self, name):
        out = run_cmd(["rpm", "-q", "--qf", "%{SUMMARY}\\n", name], timeout=3)
        if out and "not installed" not in out:
            return out.splitlines()[0].strip()
        if host_which("dnf"):
            return parse_field_description(run_cmd(["dnf", "-q", "info", name], timeout=15), fields=("summary",))
        return None


BACKENDS = [PacmanBackend, DpkgBackend, RpmBackend]


def detect_backend(preferred=None):
    """Pick the package backend. `preferred` (e.g. from settings) wins if usable."""
    if preferred:
        for cls in BACKENDS:
            if cls.name == preferred and host_which(cls.command):
                return cls()
    for cls in BACKENDS:
        if host_which(cls.command):
            return cls()
    return PackageBackend()


_flatpak_raw_cache = None
_flatpak_state = {"failed": False}   # 'flatpak list' failed


def get_flatpak_ids_raw():
    global _flatpak_raw_cache
    if _flatpak_raw_cache is not None:
        return _flatpak_raw_cache
    try:
        result = subprocess.run(
            HOST_PREFIX + ["flatpak", "list", "--app", "--columns=application"],
            stdout=subprocess.PIPE, text=True, check=True, env=SUBPROCESS_ENV
        )
        _flatpak_raw_cache = {x.strip() for x in result.stdout.splitlines() if x.strip()}
    except FileNotFoundError:
        _flatpak_raw_cache = set()
    except subprocess.CalledProcessError:
        _flatpak_raw_cache = set()
        _flatpak_state["failed"] = True
    return _flatpak_raw_cache


def reset_flatpak_cache():
    global _flatpak_raw_cache
    _flatpak_raw_cache = None
    _flatpak_state["failed"] = False


def get_flatpaks():
    return {normalize(app) for app in get_flatpak_ids_raw()}


_snap_state = {"failed": False}   # 'snap list' failed


def get_snaps():
    """Names of installed snaps (normalized)."""
    _snap_state["failed"] = False
    if not host_which("snap"):
        return set()
    try:
        result = subprocess.run(HOST_PREFIX + ["snap", "list"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=15, env=SUBPROCESS_ENV)
    except (OSError, subprocess.TimeoutExpired):
        _snap_state["failed"] = True
        return set()
    if result.returncode != 0:
        _snap_state["failed"] = True
        return set()
    names = [line.split()[0] for line in result.stdout.splitlines() if line.strip()]
    return {normalize(n) for n in names if n != "Name"}     # skip the header line


def get_folder_size(path):
    if in_flatpak_data(path):
        # regular files only, like the walk below
        script = "find \"$1\" -type f -printf '%s\\n' 2>/dev/null | awk '{s+=$1} END {print s+0}'"
        out = run_cmd(["sh", "-c", script, "sh", path], timeout=300)
        try:
            return int(out.split()[-1])
        except (ValueError, IndexError):
            return 0
    total = 0
    for dirpath, dirnames, filenames in os.walk(path, onerror=lambda e: None):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            try:
                if not os.path.islink(fp):
                    total += os.path.getsize(fp)
            except OSError:
                pass
    return total


def format_size(num_bytes):
    size = float(num_bytes)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def get_appimages():
    appimage_dir = os.path.join(HOME, "Applications")
    apps = set()
    if os.path.isdir(appimage_dir):
        for f in os.listdir(appimage_dir):
            if f.lower().endswith(".appimage"):
                apps.add(normalize(os.path.splitext(f)[0]))
    return apps


def get_installed_commands():
    if IN_FLATPAK:
        # host PATH, plus ~/.local/bin and ~/bin which flatpak-spawn may not include
        script = ('PATH="$PATH:$HOME/.local/bin:$HOME/bin"; IFS=:; '
                  'for d in $PATH; do [ -d "$d" ] && ls -1 -- "$d"; done')
        out = run_cmd(["sh", "-c", script], timeout=30)
        return {line for line in out.splitlines() if line}
    cmds = set()
    for path in os.environ.get("PATH", "").split(os.pathsep):
        if os.path.isdir(path):
            cmds.update(os.listdir(path))
    return cmds


# ---------------------------------------------------------
# Desktop-file index and system directories
# ---------------------------------------------------------
# launchers that say nothing about the app they start
GENERIC_LAUNCHERS = {
    "env", "flatpak", "snap", "sh", "bash", "dash", "python", "python3",
    "wine", "xdg-open", "gtk-launch", "gio", "sudo", "pkexec",
}
DESKTOP_KEYS = {"Exec", "TryExec", "StartupWMClass", "Hidden"}

# package-owned data dirs: a match only counts if a package owns the directory
SYSTEM_DATA_DIRS = [
    "/usr/share", "/usr/lib", "/usr/lib64", "/usr/libexec",
    "/usr/local/share", "/usr/local/lib", "/opt",
]
# config dirs, same rule (removed packages leave /etc/<name> behind)
SYSTEM_CONFIG_DIRS = ["/etc"]


def xdg_data_home():
    if IN_FLATPAK:      # flatpak passes the real XDG_DATA_HOME on
        return os.environ.get("HOST_XDG_DATA_HOME") or os.path.join(HOME, ".local", "share")
    return os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share")


def xdg_application_dirs():
    """All existing 'applications' dirs: XDG, Flatpak exports, Snap."""
    bases = [xdg_data_home()]
    system_dirs = "/usr/local/share:/usr/share"
    if not IN_FLATPAK:  # in the sandbox XDG_DATA_DIRS is the runtime's
        system_dirs = os.environ.get("XDG_DATA_DIRS") or system_dirs
    bases += system_dirs.split(":")
    bases += [
        "/var/lib/flatpak/exports/share",
        os.path.join(HOME, ".local", "share", "flatpak", "exports", "share"),
        "/var/lib/snapd/desktop",
    ]
    seen, result = set(), []
    for base in bases:
        if not base:
            continue
        d = host_path(os.path.join(base, "applications"))
        real = os.path.realpath(d)
        if real not in seen and os.path.isdir(real):
            seen.add(real)
            result.append(d)
    return result


def parse_desktop_entry(path):
    """Keys of the [Desktop Entry] group that are used (unlocalized)."""
    data = {}
    in_entry = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    if in_entry:
                        break
                    in_entry = (line == "[Desktop Entry]")
                    continue
                if in_entry and "=" in line and not line.startswith("#"):
                    key, _, val = line.partition("=")
                    key = key.strip()
                    if key in DESKTOP_KEYS and key not in data:
                        data[key] = val.strip()
    except OSError:
        return {}
    return data


def desktop_exec_binary(exec_line):
    """First real program of an Exec= line (skips 'env' and VAR=value)."""
    if not exec_line:
        return None
    try:
        parts = shlex.split(exec_line)
    except ValueError:
        parts = exec_line.split()
    i = 0
    while i < len(parts) and (parts[i] == "env" or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", parts[i])):
        i += 1
    return parts[i] if i < len(parts) else None


def command_exists(binary):
    if not binary:
        return False
    if os.path.isabs(binary):
        return os.path.exists(host_path(binary))
    return host_which(binary) is not None


def desktop_tokens(stem, entry, binary):
    """Names an app may use for its config folder, from its .desktop file."""
    raw = {stem}
    if stem.count(".") >= 2:                 # org.gnome.gedit -> gedit
        raw.add(stem.rsplit(".", 1)[1])
    # Name= and Icon= are not used: settings panels put generic words there
    if entry.get("StartupWMClass"):
        raw.add(entry["StartupWMClass"])
    if binary:
        base = os.path.basename(binary)
        if base not in GENERIC_LAUNCHERS:
            raw.add(base)
    return {normalize(t) for t in raw if len(t.strip()) >= 2}


def get_desktop_index(dirs=None):
    """Return (stems, tokens) from all .desktop files.

    stems:  normalized file names (substring matching)
    tokens: normalized exact name -> .desktop file (file name, StartupWMClass, Exec binary)

    Launchers in the user's own applications dir only count while their program exists.
    """
    user_real = os.path.realpath(os.path.join(xdg_data_home(), "applications"))
    stems, tokens = set(), {}
    for d in (dirs if dirs is not None else xdg_application_dirs()):
        is_user_dir = os.path.realpath(d) == user_real
        for dirpath, _, files in os.walk(d):
            for f in files:
                if not f.endswith(".desktop"):
                    continue
                entry = parse_desktop_entry(os.path.join(dirpath, f))
                if entry.get("Hidden", "").lower() == "true":
                    continue
                binary = desktop_exec_binary(entry.get("TryExec") or entry.get("Exec"))
                if is_user_dir and not command_exists(binary):
                    continue
                stem = os.path.splitext(f)[0]
                stems.add(normalize(stem))
                for token in desktop_tokens(stem, entry, binary):
                    tokens.setdefault(token, f)
    return stems, tokens


def list_dir_names(dirs):
    """Map normalized sub-directory name -> full path (first directory wins)."""
    names = {}
    for d in dirs:
        try:
            for entry in os.scandir(host_path(d)):
                if entry.is_dir():
                    # real host path
                    names.setdefault(normalize(entry.name), os.path.join(d, entry.name))
        except OSError:
            pass
    return names


KDE_BROWSER_STUB = "org.kde.plasma.browser_integration.json"


def is_kde_browser_stub(path):
    """True for a ~/.var/app/<id> folder with only the KDE native-messaging stub (recreated at every login)."""
    found = False
    for _, _, files in os.walk(path):
        for f in files:
            if f != KDE_BROWSER_STUB:
                return False
            found = True
    return found


def list_flatpak_data_dirs():
    """The folders in ~/.var/app, without KDE's browser-integration stubs."""
    if IN_FLATPAK:
        # one host call for all folders; stub = only the KDE native-messaging file
        script = (
            'for d in "$1"/*/; do d="${d%/}"; [ -d "$d" ] || continue; '
            'if [ -n "$(find "$d" ! -type d ! -name "$2" -print -quit 2>/dev/null)" ] '
            '|| [ -z "$(find "$d" ! -type d -print -quit 2>/dev/null)" ]; then '
            'printf "%s\\n" "$d"; fi; done')
        out = run_cmd(["sh", "-c", script, "sh", FLATPAK_DATA_DIR, KDE_BROWSER_STUB], timeout=60)
        return [line for line in out.splitlines() if line]
    if not os.path.isdir(FLATPAK_DATA_DIR):
        return []
    return [p for p in (os.path.join(FLATPAK_DATA_DIR, f) for f in os.listdir(FLATPAK_DATA_DIR))
            if not is_kde_browser_stub(p)]


def prepare_folders():
    folders = []
    config_path = os.path.join(HOME, ".config")
    if os.path.isdir(config_path):
        folders.extend(os.path.join(config_path, f) for f in os.listdir(config_path))

    local_share = os.path.join(HOME, ".local", "share")
    if os.path.isdir(local_share):
        folders.extend(os.path.join(local_share, f) for f in os.listdir(local_share))

    for f in os.listdir(HOME):
        full_path = os.path.join(HOME, f)
        if f.startswith('.') and os.path.isdir(full_path) and f not in ['.config', '.local', '.var']:
            folders.append(full_path)

    # Snap app data: ~/snap/<name>
    if os.path.isdir(SNAP_DATA_DIR):
        folders.extend(os.path.join(SNAP_DATA_DIR, f) for f in os.listdir(SNAP_DATA_DIR))

    result = [f for f in folders if os.path.isdir(f) and not is_ignored(f)]

    # Flatpak app data: ~/.var/app/<id>
    result.extend(p for p in list_flatpak_data_dirs() if not is_ignored(p))
    return result


# =========================================================
# DATA MODEL
# =========================================================
class FolderItem(GObject.Object):
    """Wraps a single folder path plus its lazily-computed size."""
    __gtype_name__ = "FolderItem"

    def __init__(self, path):
        super().__init__()
        self.path = path
        self.size = None  # None until computed in the background

    @property
    def size_text(self):
        return format_size(self.size) if self.size is not None else "calculating\u2026"


class FolderRow(Adw.ActionRow):
    """An Adw.ActionRow that remembers which FolderItem it represents."""
    def __init__(self, item: FolderItem):
        super().__init__()
        self.item = item
        self.set_title(GLib.markup_escape_text(item.path))
        self.set_subtitle(item.size_text)
        self.set_title_lines(1)
        self.set_subtitle_lines(1)

    def refresh(self):
        self.set_subtitle(self.item.size_text)


# =========================================================
# SETTINGS DIALOG
# =========================================================
class SettingsDialog(Adw.PreferencesDialog):
    """Edit the ignore list, aliases and the package manager override."""

    def __init__(self, parent):
        super().__init__(title="Settings")
        self.parent_win = parent
        self.changed = False
        self._ignore_rows = []
        self._alias_rows = []
        self.set_content_width(680)
        self.set_content_height(760)
        self.set_search_enabled(False)

        self.add(self._build_ignore_page())
        self.add(self._build_alias_page())
        self.add(self._build_general_page())
        self.connect("closed", self._on_closed)

    # ---------- helpers ----------
    def _toast_msg(self, text):
        self.add_toast(Adw.Toast(title=text))

    def _commit(self):
        """Save config.json; remember that a rescan is needed."""
        try:
            CONFIG.save()
        except OSError as e:
            self._toast_msg(f"Could not save config.json: {e.strerror or e}")
            return False
        self.changed = True
        return True

    @staticmethod
    def _remove_button(callback):
        btn = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                         tooltip_text="Remove")
        btn.add_css_class("flat")
        btn.connect("clicked", lambda b: callback())
        return btn

    def _on_closed(self, *args):
        if self.changed:
            self.parent_win.rescan()

    # ---------- ignore list ----------
    def _build_ignore_page(self):
        page = Adw.PreferencesPage(title="Ignore list", icon_name="view-conceal-symbolic")

        self.ignore_group = Adw.PreferencesGroup(
            title="Your ignored folders",
            description="These folders and everything inside them are skipped by the scan.")
        self.ignore_entry = Adw.EntryRow(title="Add folder, e.g. ~/.config/my-app")
        self.ignore_entry.set_show_apply_button(True)
        self.ignore_entry.connect("apply", self._on_ignore_entry_apply)
        browse = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Choose a folder\u2026")
        browse.add_css_class("flat")
        browse.connect("clicked", self._on_ignore_browse)
        self.ignore_entry.add_suffix(browse)
        self.ignore_group.add(self.ignore_entry)
        self._refresh_ignore_rows()
        page.add(self.ignore_group)

        builtin = Adw.PreferencesGroup(
            title="Built-in ignore list",
            description="Switch an entry off to have that folder scanned again.")
        for path in DEFAULT_IGNORED_FOLDERS:
            row = Adw.SwitchRow(title=GLib.markup_escape_text(collapse_home(path)))
            row.set_active(path not in CONFIG.disabled_ignores)
            row.connect("notify::active", self._on_builtin_ignore_toggled, path)
            builtin.add(row)
        page.add(builtin)

        protected = Adw.PreferencesGroup(
            title="Protected",
            description="Always ignored, to keep keys and passwords safe. This cannot be changed.")
        for path in PROTECTED_FOLDERS:
            row = Adw.ActionRow(title=GLib.markup_escape_text(collapse_home(path)))
            row.add_prefix(Gtk.Image.new_from_icon_name("changes-prevent-symbolic"))
            protected.add(row)
        page.add(protected)
        return page

    def _refresh_ignore_rows(self):
        for row in self._ignore_rows:
            self.ignore_group.remove(row)
        self._ignore_rows = []
        for path in CONFIG.ignored_folders:
            row = Adw.ActionRow(title=GLib.markup_escape_text(collapse_home(path)))
            row.add_suffix(self._remove_button(lambda p=path: self._on_ignore_remove(p)))
            self.ignore_group.add(row)
            self._ignore_rows.append(row)

    def _add_ignore_path(self, text):
        path = expand_home(text) if text.strip() else ""
        if not path.startswith(HOME + "/"):
            self._toast_msg("Enter a folder inside your home directory.")
            return False
        if is_ignored(path):
            self._toast_msg("That folder is already ignored.")
            return False
        CONFIG.ignored_folders.append(path)
        if not self._commit():
            return False
        self._refresh_ignore_rows()
        return True

    def _on_ignore_entry_apply(self, entry):
        if self._add_ignore_path(entry.get_text()):
            entry.set_text("")

    def _on_ignore_browse(self, button):
        dialog = Gtk.FileDialog(title="Choose a folder to ignore")
        dialog.set_initial_folder(Gio.File.new_for_path(HOME))
        dialog.select_folder(self.parent_win, None, self._on_ignore_browse_done)

    def _on_ignore_browse_done(self, dialog, result):
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return  # cancelled
        if folder is not None and folder.get_path():
            self._add_ignore_path(folder.get_path())

    def _on_ignore_remove(self, path):
        if path in CONFIG.ignored_folders:
            CONFIG.ignored_folders.remove(path)
        if self._commit():
            self._refresh_ignore_rows()

    def _on_builtin_ignore_toggled(self, row, _pspec, path):
        if row.get_active():
            if path in CONFIG.disabled_ignores:
                CONFIG.disabled_ignores.remove(path)
        elif path not in CONFIG.disabled_ignores:
            CONFIG.disabled_ignores.append(path)
        self._commit()

    # ---------- aliases ----------
    def _build_alias_page(self):
        page = Adw.PreferencesPage(title="Aliases", icon_name="insert-link-symbolic")

        self.alias_group = Adw.PreferencesGroup(
            title="Your aliases",
            description=(
                "Some apps keep data in a folder whose name differs from the package or "
                "command (for example .audacity-data \u2192 audacity). An alias tells "
                "OrphyCleaner which package or command a folder belongs to."))
        self.alias_folder_entry = Adw.EntryRow(title="Folder name, exactly as on disk")
        self.alias_target_entry = Adw.EntryRow(title="Package or command name")
        self.alias_target_entry.connect("entry-activated", lambda e: self._on_alias_add())
        add_row = Adw.ActionRow(title="Add alias")
        add_btn = Gtk.Button(label="Add", valign=Gtk.Align.CENTER)
        add_btn.add_css_class("suggested-action")
        add_btn.connect("clicked", lambda b: self._on_alias_add())
        add_row.add_suffix(add_btn)
        add_row.set_activatable_widget(add_btn)
        self.alias_group.add(self.alias_folder_entry)
        self.alias_group.add(self.alias_target_entry)
        self.alias_group.add(add_row)
        self._refresh_alias_rows()
        page.add(self.alias_group)

        builtin = Adw.PreferencesGroup(
            title="Built-in aliases",
            description="Switch an entry off to stop using it.")
        for folder, target in DEFAULT_ALIASES.items():
            row = Adw.SwitchRow(title=GLib.markup_escape_text(folder),
                                subtitle=GLib.markup_escape_text("\u2192 " + target))
            row.set_active(folder not in CONFIG.disabled_aliases)
            row.connect("notify::active", self._on_builtin_alias_toggled, folder)
            builtin.add(row)
        page.add(builtin)
        return page

    def _refresh_alias_rows(self):
        for row in self._alias_rows:
            self.alias_group.remove(row)
        self._alias_rows = []
        for folder, target in CONFIG.aliases.items():
            row = Adw.ActionRow(title=GLib.markup_escape_text(folder),
                                subtitle=GLib.markup_escape_text("\u2192 " + target))
            row.add_suffix(self._remove_button(lambda f=folder: self._on_alias_remove(f)))
            self.alias_group.add(row)
            self._alias_rows.append(row)

    def _on_alias_add(self):
        folder = self.alias_folder_entry.get_text().strip()
        target = self.alias_target_entry.get_text().strip()
        if not folder or not target or "/" in folder:
            self._toast_msg("Enter a folder name (without '/') and a package or command name.")
            return
        CONFIG.aliases[folder] = target
        if self._commit():
            self.alias_folder_entry.set_text("")
            self.alias_target_entry.set_text("")
            self._refresh_alias_rows()

    def _on_alias_remove(self, folder):
        CONFIG.aliases.pop(folder, None)
        if self._commit():
            self._refresh_alias_rows()

    def _on_builtin_alias_toggled(self, row, _pspec, folder):
        if row.get_active():
            if folder in CONFIG.disabled_aliases:
                CONFIG.disabled_aliases.remove(folder)
        elif folder not in CONFIG.disabled_aliases:
            CONFIG.disabled_aliases.append(folder)
        self._commit()

    # ---------- general ----------
    def _build_general_page(self):
        page = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")

        group = Adw.PreferencesGroup(
            title="Package manager",
            description="Used to find out which applications are installed.")
        names = [cls.name for cls in BACKENDS]
        self.backend_row = Adw.ComboRow(
            title="Package manager", model=Gtk.StringList.new(["Automatic"] + names))
        detected = self.parent_win.backend.name
        self.backend_row.set_subtitle(
            "Detected: " + (detected if detected != "none" else "none found"))
        current = self.parent_win.settings.get("backend")
        self.backend_row.set_selected(names.index(current) + 1 if current in names else 0)
        self.backend_row.connect("notify::selected", self._on_backend_changed)
        group.add(self.backend_row)
        page.add(group)
        return page

    def _on_backend_changed(self, row, _pspec):
        names = [cls.name for cls in BACKENDS]
        idx = row.get_selected()
        if idx == 0:
            self.parent_win.settings.pop("backend", None)
        else:
            self.parent_win.settings["backend"] = names[idx - 1]
        self.parent_win._save_settings()
        self.changed = True


# =========================================================
# MAIN APPLICATION WINDOW
# =========================================================
class OrphyCleanerWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="OrphyCleaner")

        self.settings = self._load_settings()
        self.backend = detect_backend(self.settings.get("backend"))
        w = self.settings.get("width", 1400)
        h = self.settings.get("height", 830)
        self.set_default_size(w, h)
        self.connect("close-request", self._on_close_request)

        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        os.makedirs(os.path.dirname(KEPT_FILE), exist_ok=True)

        self.cache_file = CACHE_FILE
        try:
            if os.path.exists(self.cache_file) and os.path.getsize(self.cache_file) > 0:
                with open(self.cache_file, "r") as f:
                    self.pkg_descriptions = json.load(f)
            else:
                self.pkg_descriptions = {}
        except Exception:
            self.pkg_descriptions = {}
        if (not isinstance(self.pkg_descriptions, dict)
                or self.pkg_descriptions.get("__version__") != DESCRIPTION_CACHE_VERSION):
            # cached by an older version: may be wrong
            self.pkg_descriptions = {"__version__": DESCRIPTION_CACHE_VERSION}

        self.aur_last_query = {}
        self.aur_backoff_base = 10
        self.aur_backoff_max = 300

        self.results = {cat: [] for cat in CATEGORY_STYLES.keys()}
        self.match_reason = {}          # folder path -> why it was classified
        self._reason_shown_for = None
        self.current_category = None
        self.kept_file = KEPT_FILE

        self.folder_items = {}          # path -> FolderItem (shared across categories)
        self.category_rows = {}         # category -> sidebar Adw.ActionRow
        self.category_count_labels = {}  # category -> count Gtk.Label
        self.folder_row_by_path = {}    # path -> FolderRow currently shown in the list
        self.sizing_in_progress = set()
        self._switching_category = False
        self._scan_running = True       # the first scan starts at the end of __init__
        self._rescan_pending = False

        self._build_actions()
        self._build_ui()

        self.folders_to_scan = prepare_folders()
        threading.Thread(target=self._load_system_data_thread, daemon=True).start()

    # =========================================================
    # SETTINGS
    # =========================================================
    def _load_settings(self):
        try:
            if os.path.exists(SETTINGS_FILE):
                with open(SETTINGS_FILE, "r") as f:
                    return json.load(f)
        except Exception:
            pass
        return {}

    def _save_settings(self):
        try:
            os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
            self.settings["width"] = self.get_width()
            self.settings["height"] = self.get_height()
            with open(SETTINGS_FILE, "w") as f:
                json.dump(self.settings, f, indent=2)
        except Exception:
            pass

    def _on_close_request(self, *args):
        self._save_settings()
        return False  # allow the window to close

    # =========================================================
    # ACTIONS (menu, shortcuts)
    # =========================================================
    def _build_actions(self):
        def add(name, callback):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda a, p: callback())
            self.add_action(action)

        add("open-folder", self.open_folder)
        add("load-description", self.load_description)
        add("keep-folder", self.keep_folder)
        add("unkeep-folder", self.unkeep_folder)
        add("delete-folder", self.delete_folder)
        add("export-list", self.export_orphaned_list)
        add("focus-search", lambda: self.search_entry.grab_focus())
        add("open-help", self.open_help)
        add("show-about", self.show_about)
        add("show-settings", self.show_settings)
        add("rescan", self.rescan)

        app = self.get_application()
        app.set_accels_for_action("win.delete-folder", ["Delete"])
        app.set_accels_for_action("win.open-folder", ["Return"])
        app.set_accels_for_action("win.focus-search", ["<Control>f"])
        app.set_accels_for_action("win.show-settings", ["<Control>comma"])
        app.set_accels_for_action("win.rescan", ["F5", "<Control>r"])

    # =========================================================
    # UI CONSTRUCTION
    # =========================================================
    def _build_ui(self):
        toolbar_view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        title_widget = Adw.WindowTitle(title="OrphyCleaner", subtitle=f"v{__version__}")
        header.set_title_widget(title_widget)

        menu_model = Gio.Menu()
        menu_model.append("Rescan", "win.rescan")
        menu_model.append("Settings", "win.show-settings")
        menu_model.append("Help", "win.open-help")
        menu_model.append("About OrphyCleaner", "win.show-about")
        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", tooltip_text="Main Menu")
        menu_button.set_menu_model(menu_model)
        header.pack_end(menu_button)

        toolbar_view.add_top_bar(header)

        self.toast_overlay = Adw.ToastOverlay()

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._build_scan_page(), "scanning")
        self.stack.add_named(self._build_main_page(), "main")
        self.stack.set_visible_child_name("scanning")

        self.toast_overlay.set_child(self.stack)
        toolbar_view.set_content(self.toast_overlay)
        self.set_content(toolbar_view)

    def _build_scan_page(self):
        status = Adw.StatusPage()
        status.set_title("Scanning your home folder\u2026")
        status.set_icon_name("folder-symbolic")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_halign(Gtk.Align.CENTER)
        box.set_size_request(420, -1)

        self.scan_progress_bar = Gtk.ProgressBar()
        self.scan_status_label = Gtk.Label(label="Loading installed package data\u2026")
        self.scan_status_label.add_css_class("dim-label")
        self.scan_status_label.set_wrap(True)
        self.scan_status_label.set_justify(Gtk.Justification.CENTER)

        box.append(self.scan_progress_bar)
        box.append(self.scan_status_label)
        status.set_child(box)
        return status

    def _build_main_page(self):
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)

        root.append(self._build_sidebar())
        root.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        root.append(self._build_folder_panel())
        root.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        root.append(self._build_action_panel())
        return root

    def _build_sidebar(self):
        outer = Gtk.ScrolledWindow()
        outer.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        outer.set_size_request(340, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        cat_label = Gtk.Label(label="Categories")
        cat_label.add_css_class("heading")
        cat_label.set_xalign(0)
        box.append(cat_label)

        self.category_list = Gtk.ListBox()
        self.category_list.add_css_class("boxed-list")
        self.category_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        for cat in CATEGORY_ORDER:
            row = Adw.ActionRow(title=cat)
            icon = Gtk.Image.new_from_icon_name(CATEGORY_ICONS[cat])
            icon.add_css_class(CATEGORY_STYLES[cat])
            row.add_prefix(icon)
            count_label = Gtk.Label(label="0")
            count_label.add_css_class("numeric")
            count_label.add_css_class(CATEGORY_STYLES[cat])
            row.add_suffix(count_label)
            row.category = cat
            self.category_list.append(row)
            self.category_rows[cat] = row
            self.category_count_labels[cat] = count_label
        self.category_list.connect(
            "row-selected",
            lambda lb, row: self.show_category(row.category) if row is not None else None,
        )
        box.append(self.category_list)

        info_group = Adw.PreferencesGroup(title="How to use")
        info_row = Adw.ActionRow()
        info_label = Gtk.Label(
            label=(
                "1. Select a category to see folders.\n"
                "2. Only \u2018Orphaned\u2019 folders can be deleted.\n"
                "3. Use Keep/Unkeep to mark important folders."
            )
        )
        info_label.set_wrap(True)
        info_label.set_xalign(0)
        info_label.set_margin_top(6)
        info_label.set_margin_bottom(6)
        info_row.set_child(info_label)
        info_group.add(info_row)
        box.append(info_group)

        warning_group = Adw.PreferencesGroup()
        warning_row = Adw.ActionRow()
        warning_title = Gtk.Label(label="\u26a0 WARNING")
        warning_title.add_css_class("heading")
        warning_title.add_css_class("error")
        warning_title.set_xalign(0)
        warning_body = Gtk.Label(
            label=(
                "\u2022 Deleting folders is permanent if Trash is unavailable.\n"
                "\u2022 Double-check and backup before deleting anything.\n"
                "\u2022 This application is not 100% accurate."
            )
        )
        warning_body.set_wrap(True)
        warning_body.set_xalign(0)
        warning_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        warning_box.set_margin_top(6)
        warning_box.set_margin_bottom(6)
        warning_box.append(warning_title)
        warning_box.append(warning_body)
        warning_row.set_child(warning_box)
        warning_group.add(warning_row)
        box.append(warning_group)

        outer.set_child(box)
        return outer

    def _build_folder_panel(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.set_hexpand(True)

        search_bar_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        search_bar_box.set_margin_top(8)
        search_bar_box.set_margin_bottom(8)
        search_bar_box.set_margin_start(8)
        search_bar_box.set_margin_end(8)
        self.search_entry = Gtk.SearchEntry(placeholder_text="Filter folders\u2026")
        self.search_entry.set_hexpand(True)
        self.search_entry.connect("search-changed", lambda e: self.show_category(self.current_category))
        search_bar_box.append(self.search_entry)
        box.append(search_bar_box)

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)

        self.folder_list = Gtk.ListBox()
        self.folder_list.add_css_class("boxed-list")
        self.folder_list.set_margin_start(8)
        self.folder_list.set_margin_end(8)
        self.folder_list.set_margin_bottom(8)
        self.folder_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.folder_list.connect("row-selected", self._on_folder_selected)
        self.folder_list.connect("row-activated", lambda lb, row: self.open_folder())

        gesture = Gtk.GestureClick(button=3)
        gesture.connect("pressed", self._on_folder_right_click)
        self.folder_list.add_controller(gesture)

        scroller.set_child(self.folder_list)
        box.append(scroller)
        return box

    def _build_action_panel(self):
        outer = Gtk.ScrolledWindow()
        outer.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        outer.set_size_request(230, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        self.keep_button = Gtk.Button(label="Keep")
        self.keep_button.add_css_class("suggested-action")
        self.keep_button.connect("clicked", lambda b: self._on_keep_button_clicked())
        box.append(self.keep_button)

        self.load_desc_button = Gtk.Button(label="Load Description")
        self.load_desc_button.connect("clicked", lambda b: self.load_description())
        box.append(self.load_desc_button)

        self.open_button = Gtk.Button(label="Open Folder")
        self.open_button.connect("clicked", lambda b: self.open_folder())
        box.append(self.open_button)

        self.delete_button = Gtk.Button(label="Delete")
        self.delete_button.add_css_class("destructive-action")
        self.delete_button.connect("clicked", lambda b: self.delete_folder())
        box.append(self.delete_button)

        self.export_button = Gtk.Button(label="Export List")
        self.export_button.connect("clicked", lambda b: self.export_orphaned_list())
        box.append(self.export_button)

        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        self.desc_label = Gtk.Label(label="")
        self.desc_label.set_wrap(True)
        self.desc_label.set_xalign(0)
        self.desc_label.set_yalign(0)
        self.desc_label.add_css_class("dim-label")
        self.desc_label.add_css_class("caption")
        box.append(self.desc_label)

        outer.set_child(box)
        return outer

    # =========================================================
    # BACKGROUND STARTUP
    # =========================================================
    def _host_unreachable(self):
        """Flatpak without host access: refuse to scan (the results would be wrong)."""
        self._scan_running = False
        self.scan_progress_bar.set_fraction(0)
        self.scan_status_label.set_label("Cannot reach the host system – scan cancelled.")
        dialog = Adw.AlertDialog(
            heading="Host access required",
            body=("OrphyCleaner needs to run commands on the host system to find out "
                  "which applications are installed. Without it the results would be "
                  "wrong and unsafe to delete.\n\nGrant the permission and start again:\n"
                  f"flatpak override --user --talk-name=org.freedesktop.Flatpak {APP_ID}"))
        dialog.add_response("close", "Close")
        dialog.present(self)
        return False

    def _load_system_data_thread(self):
        if not host_reachable():
            GLib.idle_add(self._host_unreachable)
            return
        raw_pkgs = self.backend.list_installed()
        installed_pkgs = {normalize(pkg) for pkg in raw_pkgs}
        pkg_raw = {}                      # normalized name -> real package name
        for pkg in sorted(raw_pkgs):
            pkg_raw.setdefault(normalize(pkg), pkg)
        installed_flatpaks = get_flatpaks()
        installed_snaps = get_snaps()
        installed_cmds = get_installed_commands()
        desktop_apps, desktop_tokens_set = get_desktop_index()
        system_dirs = list_dir_names(SYSTEM_DATA_DIRS)
        etc_dirs = list_dir_names(SYSTEM_CONFIG_DIRS)
        appimages = get_appimages()

        def apply():
            self.installed_pkgs = installed_pkgs
            self.pkg_raw = pkg_raw
            self.installed_flatpaks = installed_flatpaks
            self.installed_snaps = installed_snaps
            self.installed_cmds = installed_cmds
            self.desktop_apps = desktop_apps
            self.desktop_tokens = desktop_tokens_set
            self.system_dirs = system_dirs
            self.etc_dirs = etc_dirs
            self.appimages = appimages

            self.load_kept_folders()
            self.scan_status_label.set_label("Scanning folders\u2026")
            threading.Thread(target=self._scan_thread, daemon=True).start()
            return False

        GLib.idle_add(apply)

    # =========================================================
    # SCANNING LOGIC
    # =========================================================
    def load_kept_folders(self):
        if os.path.exists(self.kept_file):
            with open(self.kept_file, "r") as f:
                for line in f:
                    path = line.strip()
                    if dir_exists(path):
                        self.results["Kept"].append(path)

    def _classify(self, folder):
        base = os.path.basename(folder)
        name = CONFIG.alias_map.get(base, normalize(base.lstrip('.')))

        if os.path.dirname(folder) == FLATPAK_DATA_DIR:
            cat, why = self._classify_flatpak_data(name)
        elif os.path.dirname(folder) == SNAP_DATA_DIR:
            cat, why = self._classify_snap_data(name)
        else:
            cat, why = self._classify_name(name)
        self.match_reason[folder] = why
        return cat

    def _classify_name(self, name):
        """Return (category, human-readable reason) for a normalized name."""
        if name in self.installed_pkgs:
            return "Installed", f"package '{name}'"
        if name in self.installed_snaps:
            return "Installed", f"Snap '{name}'"
        if name in self.installed_cmds:
            return "Installed", f"executable '{name}' in PATH"
        app = min((a for a in self.installed_flatpaks if name in a), key=lambda x: (len(x), x), default=None)
        if app:
            return "Installed", f"Flatpak app '{app}'"
        app = min((a for a in self.appimages if name in a), key=lambda x: (len(x), x), default=None)
        if app:
            return "Installed", f"AppImage '{app}'"
        source = self.desktop_tokens.get(name)
        if source:
            return "Installed", f"'{name}' found in {source}"
        app = min((a for a in self.desktop_apps if name in a), key=lambda x: (len(x), x), default=None)
        if app:
            return "Installed", f"part of desktop file '{app}'"

        leftovers = []
        for table, in_package_area in ((self.system_dirs, True), (self.etc_dirs, False)):
            path = table.get(name)
            if path is None:
                continue
            owned = self.backend.owns(path)
            if owned:
                return "Installed", f"{path} (owned by a package)"
            if owned is None:
                # ownership cannot be checked: trust /usr/share, /usr/lib, ... but not /etc
                if in_package_area:
                    return "Installed", path
                continue
            if path.startswith(("/opt/", "/usr/local/")):
                return "Installed", f"{path} (installed manually, not by a package)"
            leftovers.append(path)

        pkg = min((p for p in self.installed_pkgs if name in p), key=lambda x: (len(x), x), default=None)
        if pkg:
            return "Maybe Installed", f"part of package '{pkg}'"
        if leftovers:
            return "Orphaned", "no match found (ignored unowned leftover: " + ", ".join(leftovers) + ")"
        return "Orphaned", "no match found"

    def _classify_flatpak_data(self, name):
        """~/.var/app/<app-id> belongs to exactly one Flatpak app."""
        if name in self.installed_flatpaks:
            return "Installed", f"Flatpak app '{name}' is installed"
        if _flatpak_state["failed"]:
            return "Installed", "could not verify: 'flatpak list' failed"
        return "Orphaned", "this Flatpak app is not installed"

    def _classify_snap_data(self, name):
        """~/snap/<snap-name> belongs to exactly one snap."""
        if name in self.installed_snaps:
            return "Installed", f"Snap '{name}' is installed"
        if _snap_state["failed"]:
            return "Installed", "could not verify: 'snap list' failed"
        return "Orphaned", "this snap is not installed"

    def _scan_thread(self):
        total = len(self.folders_to_scan)
        kept_set = set(self.results["Kept"])
        for i, folder in enumerate(self.folders_to_scan):
            if folder not in kept_set:
                cat = self._classify(folder)
                self.results[cat].append(folder)
            GLib.idle_add(self._update_scan_progress, i + 1, total, folder)
        GLib.idle_add(self._on_scan_complete)

    def _update_scan_progress(self, done, total, folder):
        frac = done / total if total else 1.0
        self.scan_progress_bar.set_fraction(frac)
        self.scan_status_label.set_label(f"Scanning ({done}/{total})\u2026\n{folder}")
        return False

    def _on_scan_complete(self):
        self._scan_running = False
        for cat in CATEGORY_ORDER:
            self._refresh_category_count(cat)
        self.stack.set_visible_child_name("main")
        self.show_category("Orphaned")
        if self.backend.name == "none":
            self._toast(
                "No supported package manager found (pacman, dpkg, rpm). "
                "Results are unreliable \u2013 do not delete anything based on them.",
                timeout=0,
            )
        if CONFIG.load_error:
            self._toast(
                "config.json was invalid and has been moved to config.json.broken: "
                + CONFIG.load_error, timeout=10)
            CONFIG.load_error = None
        if self._rescan_pending:
            self.rescan()
        return False

    # =========================================================
    # CATEGORY HANDLING
    # =========================================================
    def _refresh_category_count(self, cat):
        count = len(self.results.get(cat, []))
        label = str(count)
        if cat == "Orphaned" and count:
            total = sum((self.folder_items[f].size or 0) for f in self.results.get(cat, []) if f in self.folder_items)
            if total:
                label = f"{count} \u2014 {format_size(total)}"
        self.category_count_labels[cat].set_label(label)

    def show_category(self, category):
        if category is None or self._switching_category:
            return
        self._switching_category = True
        try:
            self._show_category_impl(category)
        finally:
            self._switching_category = False

    def _show_category_impl(self, category):
        self.current_category = category

        selected_row = self.folder_list.get_selected_row()
        selected_path = selected_row.item.path if selected_row is not None else None

        self.folder_list.remove_all()
        self.folder_row_by_path = {}

        target_row = self.category_rows.get(category)
        if target_row is not None and self.category_list.get_selected_row() is not target_row:
            self.category_list.select_row(target_row)

        query = self.search_entry.get_text().strip().lower()
        folders = self.results.get(category, [])
        if query:
            folders = [f for f in folders if query in f.lower()]

        if category in ("Orphaned", "Kept"):
            def _size_sort_key(f):
                item = self.folder_items.get(f)
                if item is None or item.size is None:
                    return (1, 0)
                return (0, -item.size)
            folders = sorted(folders, key=_size_sort_key)

        for path in folders:
            item = self.folder_items.get(path)
            if item is None:
                item = FolderItem(path)
                self.folder_items[path] = item
            row = FolderRow(item)
            self.folder_list.append(row)
            self.folder_row_by_path[path] = row

        if selected_path is not None and selected_path in self.folder_row_by_path:
            self.folder_list.select_row(self.folder_row_by_path[selected_path])

        if category == "Orphaned":
            self.keep_button.set_label("Keep")
            self.keep_button.set_sensitive(True)
            self.delete_button.set_sensitive(True)
        elif category == "Kept":
            self.keep_button.set_label("Unkeep")
            self.keep_button.set_sensitive(True)
            self.delete_button.set_sensitive(False)
        else:
            self.keep_button.set_sensitive(False)
            self.delete_button.set_sensitive(False)

        missing = [f for f in folders if f not in self.sizing_in_progress and
                   (f not in self.folder_items or self.folder_items[f].size is None)]
        if missing:
            self.sizing_in_progress.update(missing)
            threading.Thread(target=self._compute_sizes_thread, args=(category, missing), daemon=True).start()

    def _compute_sizes_thread(self, category, folders):
        for folder in folders:
            size = get_folder_size(folder)
            self.sizing_in_progress.discard(folder)
            GLib.idle_add(self._on_size_computed, folder, size, category)
        GLib.idle_add(self._on_category_sizes_done, category)

    def _on_category_sizes_done(self, category):
        if self.current_category == category:
            self.show_category(category)
        return False

    def _on_size_computed(self, folder, size, category):
        item = self.folder_items.get(folder)
        if item is None:
            item = FolderItem(folder)
            self.folder_items[folder] = item
        item.size = size
        row = self.folder_row_by_path.get(folder)
        if self.current_category == category and row is not None:
            row.refresh()
        self._refresh_category_count(category)
        return False

    def _on_folder_selected(self, listbox, row):
        # show the Match line (not on re-selection, so a loaded description stays)
        if row is None or row.item.path == self._reason_shown_for:
            return
        self._reason_shown_for = row.item.path
        why = self.match_reason.get(row.item.path)
        if why:
            self.desc_label.set_label(f"Match: {why}")

    def _listbox_rows(self, listbox):
        rows = []
        child = listbox.get_first_child()
        while child is not None:
            rows.append(child)
            child = child.get_next_sibling()
        return rows

    def _selected_item(self):
        row = self.folder_list.get_selected_row()
        return row.item if row is not None else None

    def _on_folder_right_click(self, gesture, n_press, x, y):
        row = self.folder_list.get_row_at_y(int(y))
        if row is None:
            return
        self.folder_list.select_row(row)

        menu = Gio.Menu()
        menu.append("Open Folder", "win.open-folder")
        menu.append("Load Description", "win.load-description")
        if self.current_category == "Orphaned":
            menu.append("Keep", "win.keep-folder")
        elif self.current_category == "Kept":
            menu.append("Unkeep", "win.unkeep-folder")
        if self.current_category == "Orphaned":
            menu.append("Delete", "win.delete-folder")

        popover = Gtk.PopoverMenu.new_from_model(menu)
        popover.set_parent(self.folder_list)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popover.set_pointing_to(rect)
        popover.popup()

    # =========================================================
    # DESCRIPTION HANDLER
    # =========================================================
    def _run_cmd(self, cmd, timeout=5):
        return run_cmd(cmd, timeout)

    def _parse_desc_from_qi_or_si(self, text):
        return parse_field_description(text)

    def _search_aur(self, pkg_name):
        cache_key = f"aur:{pkg_name}"
        if cache_key in self.pkg_descriptions:
            if self.pkg_descriptions[cache_key] == "<not found>":
                return None
            return self.pkg_descriptions[cache_key]

        now = time.time()
        last_attempt, backoff = self.aur_last_query.get(pkg_name, (0, self.aur_backoff_base))
        if now - last_attempt < backoff:
            return None

        if host_which("yay"):
            helper = "yay"
        elif host_which("paru"):
            helper = "paru"
        else:
            self.pkg_descriptions[cache_key] = "<not found>"
            return None

        retries = 2
        delay = 1
        attempt = 0
        while attempt < retries:
            attempt += 1
            try:
                result = subprocess.run(
                    HOST_PREFIX + [helper, "-Si", pkg_name], capture_output=True, text=True,
                    check=False, timeout=6, env=SUBPROCESS_ENV
                )
                if result.returncode == 0 and result.stdout.strip():
                    desc = self._parse_desc_from_qi_or_si(result.stdout)
                    if desc:
                        self.pkg_descriptions[cache_key] = desc
                        self.aur_last_query.pop(pkg_name, None)
                        return desc
                    break
                else:
                    time.sleep(delay)
                    delay *= 2
            except subprocess.TimeoutExpired:
                time.sleep(delay)
                delay *= 2
            except Exception:
                break

        next_backoff = min(backoff * 2, self.aur_backoff_max)
        self.aur_last_query[pkg_name] = (time.time(), next_backoff)
        self.pkg_descriptions[cache_key] = "<not found>"
        return None

    def _description_sources(self):
        """(cache-prefix, search function) pairs, tried in order."""
        sources = []
        if self.backend.name != "none":
            sources.append((self.backend.name, self.backend.describe))
            sources.append(("owner", self._describe_command_owner))
        if self.backend.name == "pacman":
            sources.append(("aur", self._search_aur))
        if host_which("snap"):
            sources.append(("snap", self._search_snap))
        sources.append(("flatpak", self._search_flatpak))
        return sources

    def _search_snap(self, name):
        """Summary of a snap from `snap info` (installed snaps and the store)."""
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            return None
        for line in run_cmd(["snap", "info", name], timeout=10).splitlines():
            if line.startswith("summary:"):
                return line.split(":", 1)[1].strip() or None
        return None

    def _describe_command_owner(self, name):
        """Describe the package that owns the executable `name` found in PATH."""
        exe = host_which(name)
        if not exe:
            return None
        for path in dict.fromkeys((exe, host_realpath(exe))):   # also follow symlinks
            pkg = self.backend.owner(path)
            if pkg:
                desc = self.backend.describe(pkg)
                if desc:
                    return desc if pkg == name else f"{desc} (package {pkg})"
        return None

    def _child_candidates(self, folder_path):
        """Sub-folders that are known apps, e.g. ~/.mozilla/firefox -> "firefox"."""
        names = []
        try:
            for entry in sorted(os.scandir(folder_path), key=lambda e: e.name):
                if entry.is_dir(follow_symlinks=False):
                    n = entry.name.strip().lower().replace(" ", "-")
                    if len(n) >= 2 and (normalize(n) in self.installed_pkgs or n in self.installed_cmds):
                        names.append(n)
        except OSError:
            pass
        return names[:5]

    def _flatpak_installed_ids(self):
        return get_flatpak_ids_raw()

    def _search_flatpak(self, name):
        cache_key = f"flatpak:{name}"
        if cache_key in self.pkg_descriptions:
            if self.pkg_descriptions[cache_key] == "<not found>":
                return None
            return self.pkg_descriptions[cache_key]

        if not host_which("flatpak"):
            self.pkg_descriptions[cache_key] = "<not found>"
            return None

        target = name.lower()
        installed_ids = self._flatpak_installed_ids()
        for appid in installed_ids:
            appid_l = appid.lower()
            last = appid_l.split(".")[-1]
            if appid_l == target or last == target:
                out = self._run_cmd(["flatpak", "info", appid], timeout=3)
                desc = self._parse_desc_from_qi_or_si(out)
                if desc:
                    self.pkg_descriptions[cache_key] = desc
                    return desc
                break

        out = self._run_cmd(["flatpak", "search", "--columns=name,application,description", name], timeout=5)
        if out:
            for line in out.splitlines():
                line = line.strip()
                if not line or ("Name" in line and "Application ID" in line):
                    continue
                cols = [c.strip() for c in line.split("\t")]
                if len(cols) < 2:
                    continue
                nm, appid = cols[0], cols[1]
                desc = cols[2] if len(cols) > 2 else ""
                nm_l = nm.lower()
                app_last = appid.lower().split(".")[-1] if appid else ""
                if nm_l == target or app_last == target or (appid and appid.lower() == target):
                    self.pkg_descriptions[cache_key] = desc or nm
                    return desc or nm

        self.pkg_descriptions[cache_key] = "<not found>"
        return None

    def _derive_name_candidates(self, folder_path):
        rel = os.path.relpath(folder_path, HOME) if folder_path.startswith(HOME) else folder_path
        parts = [p for p in rel.split(os.sep) if p]
        base = os.path.basename(folder_path)
        cand = set()

        for i, p in enumerate(parts):
            if p == ".config" and i + 1 < len(parts):
                cand.add(parts[i + 1])
            if p == ".local" and i + 2 < len(parts) and parts[i + 1] == "share":
                cand.add(parts[i + 2])

        cand.add(base)
        if base.startswith("."):
            cand.add(base.lstrip("."))
        if base in CONFIG.alias_map:
            cand.add(CONFIG.alias_map[base])

        norm = set()
        for c in cand:
            n = c.strip().lower().replace(" ", "-")
            if len(n) >= 2:
                norm.add(n)
        return sorted(norm, key=len)

    def load_description(self):
        threading.Thread(target=self._load_description_thread, daemon=True).start()

    def _update_desc_label(self, text):
        self.desc_label.set_label(text)
        return False

    def _load_description_thread(self):
        item = self._selected_item()
        if item is None:
            GLib.idle_add(self._update_desc_label, "Select a folder first")
            return
        folder_path = item.path

        GLib.idle_add(self._update_desc_label, "Loading description\u2026")

        candidates = self._derive_name_candidates(folder_path)
        sources = self._description_sources()

        def search(names):
            for cand in names:
                ordered = sources
                if normalize(cand) in self.installed_snaps:     # snap-installed: ask snap first
                    ordered = sorted(sources, key=lambda s: s[0] != "snap")
                for source, search_func in ordered:
                    cache_key = f"{source}:{cand}"
                    cached = self.pkg_descriptions.get(cache_key)
                    if cached and cached != "<not found>":
                        return cand, cached
                    GLib.idle_add(self._update_desc_label, f"Searching {source.upper()} for {cand}\u2026")
                    desc = search_func(cand)
                    if desc and desc != "(no description available)":
                        self.pkg_descriptions[cache_key] = desc
                        return cand, desc
                    self.pkg_descriptions[cache_key] = "<not found>"
            return None, None

        best_name, best_desc = search(candidates)
        children = []
        if not best_desc:
            # e.g. ~/.mozilla/firefox: describe the app inside
            children = self._child_candidates(folder_path)
            best_name, best_desc = search(children)

        if not best_desc and self.backend.name != "none":
            # decorated package names (-common, -core, -esr): try the closest installed one
            for cand in children + candidates:
                if len(cand) < 3:
                    continue
                for pkg in sorted((p for p in self.installed_pkgs if cand in p), key=len)[:3]:
                    raw = self.pkg_raw.get(pkg, pkg)
                    GLib.idle_add(self._update_desc_label,
                                  f"Searching {self.backend.name.upper()} for {raw}\u2026")
                    desc = self.backend.describe(raw)
                    if desc:
                        best_desc, best_name = desc, raw
                        break
                if best_desc:
                    break

        if not best_desc:
            best_name = candidates[0] if candidates else "(unknown)"
            best_desc = "Description not found"
            self.pkg_descriptions[f"any:{best_name}"] = best_desc

        try:
            with open(self.cache_file, "w") as f:
                json.dump(self.pkg_descriptions, f, indent=2)
        except Exception:
            pass

        GLib.idle_add(self._update_desc_label, f"{best_name}: {best_desc}")

    # =========================================================
    # ACTION HANDLERS
    # =========================================================
    def _toast(self, text, timeout=4):
        self.toast_overlay.add_toast(Adw.Toast(title=text, timeout=timeout))

    def move_folder_between_categories(self, src_category, dst_category):
        if self.current_category != src_category:
            return None
        item = self._selected_item()
        if item is None:
            return None
        folder = item.path
        if folder not in self.results.get(src_category, []):
            return None

        prev_index = self._listbox_rows(self.folder_list).index(self.folder_list.get_selected_row())

        self.results[src_category].remove(folder)
        self.results.setdefault(dst_category, []).append(folder)
        self.show_category(src_category)
        self._refresh_category_count(src_category)
        self._refresh_category_count(dst_category)
        self._select_row_near_index(prev_index)
        return folder

    def _select_row_near_index(self, index):
        rows = self._listbox_rows(self.folder_list)
        if not rows:
            return
        target = rows[min(index, len(rows) - 1)]
        self.folder_list.select_row(target)

    def _on_keep_button_clicked(self):
        if self.current_category == "Kept":
            self.unkeep_folder()
        else:
            self.keep_folder()

    def keep_folder(self):
        folder = self.move_folder_between_categories("Orphaned", "Kept")
        if folder:
            self.save_kept_folders()
            self._toast(f"Kept {os.path.basename(folder)}")

    def unkeep_folder(self):
        folder = self.move_folder_between_categories("Kept", "Orphaned")
        if folder:
            self.save_kept_folders()
            self._toast(f"Unkept {os.path.basename(folder)}")

    def save_kept_folders(self):
        with open(self.kept_file, "w") as f:
            for fpath in self.results["Kept"]:
                f.write(fpath + "\n")

    def open_folder(self):
        item = self._selected_item()
        if item is None:
            return
        if not host_which("xdg-open"):
            self._toast("xdg-open was not found on this system.")
            return
        try:
            subprocess.Popen(HOST_PREFIX + ["xdg-open", item.path])
        except Exception as e:
            self._toast(f"Could not open folder: {e}")

    def open_help(self):
        launcher = Gtk.UriLauncher(uri="https://orphycleaner.mayday.sk/#help")
        launcher.launch(self, None, self._on_uri_launched)

    def _on_uri_launched(self, launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error as e:
            self._toast(f"Could not open link: {e.message}")

    def show_settings(self):
        SettingsDialog(self).present(self)

    def rescan(self):
        """Scan again with the current settings and the current package state."""
        if self._scan_running:
            self._rescan_pending = True    # run again as soon as this scan ends
            return
        self._scan_running = True
        self._rescan_pending = False
        reset_flatpak_cache()
        self.backend = detect_backend(self.settings.get("backend"))
        self.results = {cat: [] for cat in CATEGORY_STYLES.keys()}
        self.match_reason = {}
        self._reason_shown_for = None
        self.folders_to_scan = prepare_folders()
        self.scan_progress_bar.set_fraction(0)
        self.scan_status_label.set_label("Loading installed package data\u2026")
        self.stack.set_visible_child_name("scanning")
        threading.Thread(target=self._load_system_data_thread, daemon=True).start()

    def show_about(self):
        about = Adw.AboutDialog(
            application_name="OrphyCleaner",
            application_icon=(APP_ID if Gtk.IconTheme.get_for_display(self.get_display()).has_icon(APP_ID)
                              else "folder-symbolic"),
            version=__version__,
            developer_name="Jozef Gaal",
            developers=["Jozef Gaal (dodog)"],
            copyright="\u00a9 Jozef Gaal",
            license_type=Gtk.License.AGPL_3_0,
            website="https://orphycleaner.mayday.sk",
            issue_url="https://github.com/dodog/orphycleaner/issues",
            comments=(
                "Scans your home directory for config folders that may belong "
                "to uninstalled or unused applications."
            ),
        )
        about.present(self)

    def delete_folder(self):
        item = self._selected_item()
        if item is None:
            return
        if self.current_category != "Orphaned":
            self._toast("Only Orphaned folders can be deleted.")
            return
        folder = item.path

        has_trash = bool(host_which("gio"))
        heading = "Confirm Delete" if has_trash else "Confirm Permanent Delete"
        body = (
            f"Are you sure you want to move this folder to Trash?\n\n{folder}"
            if has_trash else
            f"Trash is not available.\n\nAre you sure you want to permanently delete this folder?\n\n{folder}"
        )

        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_delete_confirmed, folder, has_trash)
        dialog.present(self)

    def _on_delete_confirmed(self, dialog, response, folder, has_trash):
        if response != "delete":
            return
        if has_trash:
            result = subprocess.run(HOST_PREFIX + ["gio", "trash", folder], stderr=subprocess.PIPE, text=True)
        else:
            result = subprocess.run(HOST_PREFIX + ["rm", "-rf", folder], stderr=subprocess.PIPE, text=True)

        if result.returncode != 0:
            self._toast(f"Could not delete folder: {result.stderr.strip()}")
            return

        selected_row = self.folder_list.get_selected_row()
        prev_index = self._listbox_rows(self.folder_list).index(selected_row) if selected_row else 0

        if folder in self.results.get("Orphaned", []):
            self.results["Orphaned"].remove(folder)
        self.folder_items.pop(folder, None)
        self.show_category("Orphaned")
        self._refresh_category_count("Orphaned")
        self._select_row_near_index(prev_index)
        self._toast(f"Deleted {os.path.basename(folder)}")

    def export_orphaned_list(self):
        folders = self.results.get("Orphaned", [])
        if not folders:
            self._toast("No orphaned folders to export.")
            return

        dialog = Gtk.FileDialog()
        dialog.set_initial_name("orphycleaner_orphaned.txt")
        dialog.save(self, None, self._on_export_path_chosen, folders)

    def _on_export_path_chosen(self, dialog, result, folders):
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error:
            return  # cancelled
        if gfile is None:
            return
        path = gfile.get_path()
        try:
            with open(path, "w") as f:
                total = 0
                for folder in folders:
                    item = self.folder_items.get(folder)
                    size = item.size if item else None
                    total += size or 0
                    size_str = format_size(size) if size is not None else "unknown"
                    f.write(f"{folder}\t{size_str}\n")
                f.write(f"\nTotal reclaimable (of folders sized so far): {format_size(total)}\n")
            self._toast(f"Orphaned folder list saved to {path}")
        except Exception as e:
            self._toast(f"Could not save file: {e}")


# =========================================================
# ENTRY POINT
# =========================================================
class OrphyCleanerApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.win = None

    def do_activate(self):
        if self.win is None:
            self.win = OrphyCleanerWindow(self)
        self.win.present()


if __name__ == "__main__":
    app = OrphyCleanerApp()
    app.run(sys.argv)
