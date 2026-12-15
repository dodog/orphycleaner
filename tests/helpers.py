"""Helpers for the unit tests: import the program with a throw-away HOME and fake commands."""
import atexit
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import fixtures

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "orphycleaner.py"
DRIVER = Path(__file__).resolve().parent / "scan_driver.py"

# One throw-away home for the whole test process (GLib caches the XDG directories once).
FAKE_HOME = Path(tempfile.mkdtemp(prefix="orphycleaner-test-home-"))
atexit.register(shutil.rmtree, FAKE_HOME, True)
os.environ.update(
    HOME=str(FAKE_HOME),
    XDG_DATA_HOME=str(FAKE_HOME / ".local" / "share"),
    XDG_CACHE_HOME=str(FAKE_HOME / ".cache"),
    XDG_CONFIG_HOME=str(FAKE_HOME / ".config"),
    GSK_RENDERER="cairo",
)

_module = None


def app_module():
    """The program as a module (imported once). Skips the test if GTK4/libadwaita is missing."""
    global _module
    if _module is None:
        spec = importlib.util.spec_from_file_location("orphycleaner_under_test", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
        except SystemExit:
            raise unittest.SkipTest("GTK4 / libadwaita (1.5+) for Python is not available")
        _module = module
    return _module


def reset_config():
    """Back to the built-in lists: remove config.json and its leftovers, reload."""
    oc = app_module()
    for suffix in ("", ".broken", ".tmp"):
        try:
            os.unlink(oc.CONFIG_FILE + suffix)
        except FileNotFoundError:
            pass
    oc.CONFIG.load()


@contextmanager
def fake_path(commands=None):
    """PATH with fake commands and a few basic tools only (no real package manager).

    `commands` maps a command name to the body of a shell script.
    """
    oc = app_module()
    with tempfile.TemporaryDirectory(prefix="orphycleaner-fakepath-") as tmp:
        bin_dir = Path(tmp) / "bin"
        for name, body in (commands or {}).items():
            fixtures.write_script(bin_dir / name, body)
        bin_dir.mkdir(exist_ok=True)
        tools_dir = fixtures.make_tools_dir(Path(tmp) / "tools", os.environ.get("PATH"))
        new_path = f"{bin_dir}:{tools_dir}"
        # SUBPROCESS_ENV is a copy of the environment made when the program was imported
        with mock.patch.dict(os.environ, {"PATH": new_path}), \
                mock.patch.dict(oc.SUBPROCESS_ENV, {"PATH": new_path}):
            yield bin_dir


def gui_command_prefix():
    """How to start the GUI driver: under xvfb-run if possible, else on the real display, else None."""
    if shutil.which("xvfb-run"):
        return ["xvfb-run", "-a"]
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return []
    return None


def run_scenario(spec, timeout=120):
    """Run scan_driver.py in its own process and return its decoded result."""
    prefix = gui_command_prefix()
    if prefix is None:
        raise unittest.SkipTest("no display and no xvfb-run (install xorg-server-xvfb or xvfb)")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
        json.dump(spec, handle)
    try:
        proc = subprocess.run(prefix + [sys.executable, str(DRIVER), handle.name],
                              capture_output=True, text=True, timeout=timeout)
    finally:
        os.unlink(handle.name)
    for line in proc.stdout.splitlines():
        if line.startswith("RESULT:"):
            result = json.loads(line[len("RESULT:"):])
            break
    else:
        raise AssertionError("the driver printed no result\n--- stdout ---\n%s\n--- stderr ---\n%s"
                             % (proc.stdout[-1500:], proc.stderr[-2500:]))
    if "error" in result:
        raise AssertionError(result["error"])
    return result
