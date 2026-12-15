# Tests

Run them from the project folder:

```
bash tests/run_tests.sh          # everything (about a minute)
bash tests/run_tests.sh fast     # without the GUI tests, a few seconds
bash tests/run_tests.sh -k Snap  # only tests whose name contains "Snap"
```

You need Python 3.9+ with PyGObject, GTK4 and libadwaita 1.5+ (the same as for the program).
Nothing else is required: the tests use only the standard library `unittest`.

The GUI tests open the real window. They run under `xvfb-run` when it is installed,
so no window appears on your desktop (Arch: `xorg-server-xvfb xorg-xauth`, Debian/Ubuntu: `xvfb xauth`,
Fedora: `xorg-x11-server-Xvfb`). Without it they use your desktop session, and without any display they are skipped.

## What is tested

| File | What | Needs a display |
|---|---|---|
| `test_units.py` | parsers, desktop-file handling, `config.json`, package manager backends, Snap and Flatpak helpers | no |
| `test_classify.py` | the rules that decide Installed / Maybe Installed / Orphaned and why | no |
| `test_project.py` | release files agree: version and release notes, license, app id, icon sizes, packaging, validators when installed | no |
| `test_gui.py` | the real window: scan results, Settings, Keep, Delete, About, descriptions, and the same scan inside a simulated Flatpak sandbox | yes |

## How the tests stay independent of your system

- Every test uses a throw-away home folder; your real files are never touched.
- Package managers, `snap`, `flatpak` and `flatpak-spawn` are fake commands on a PATH that holds only a few basic tools
  (`helpers.fake_path`, `scan_driver.py`), so the result is the same on Arch, Debian and Fedora.
- The GUI tests start `scan_driver.py` in a separate process for every scenario. The driver replaces the package manager with a
  fake one that knows exactly what the test says, runs the scenario, and prints the result as JSON.
- The Flatpak sandbox is simulated without root: `IN_FLATPAK` is switched on, host commands go through a stand-in for
  `flatpak-spawn --host`, and the folders of other apps in `~/.var/app` are hidden from Python, as in a real sandbox.
  This does **not** replace a test of the real Flatpak: build it with `build-flatpak.sh` and try it.

## Adding a test

- A rule or a parser: add a case to `test_units.py` or `test_classify.py`.
- Something in the window: add a `scenario_<name>` generator to `scan_driver.py` (it can `yield` a number to wait,
  or a function to wait until it returns true) and a test in `test_gui.py` that calls `run_scenario(spec)`.
- After you add a test, break the code on purpose once and check that the test fails. A test that never fails proves nothing.
