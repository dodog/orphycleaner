"""Runs OrphyCleaner headless for one scenario and prints RESULT:<json>.

Usage: python3 scan_driver.py spec.json     (started by helpers.run_scenario)

Everything happens in a throw-away home. The PATH holds only fake commands and a few
basic tools, and the package manager is replaced by a fake one, so the result does not
depend on what is installed on the machine.
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fixtures  # noqa: E402

raw_spec = json.loads(Path(sys.argv[1]).read_text())
work = Path(tempfile.mkdtemp(prefix="orphycleaner-driver-"))
home, bin_dir, tools_dir = work / "home", work / "bin", work / "tools"
home.mkdir()
bin_dir.mkdir()
fixtures.make_tools_dir(tools_dir, os.environ.get("PATH"))
spec = fixtures.substitute(raw_spec, {"{HOME}": str(home), "{BIN}": str(bin_dir)})

os.environ.update(
    HOME=str(home),
    XDG_DATA_HOME=str(home / ".local" / "share"),
    XDG_CACHE_HOME=str(home / ".cache"),
    XDG_CONFIG_HOME=str(home / ".config"),
    GSK_RENDERER="cairo",
    PATH=f"{bin_dir}:{tools_dir}",
)
for name, body in spec.get("commands", {}).items():
    fixtures.write_script(bin_dir / name, body)
for name in spec.get("executables", []):
    fixtures.write_script(bin_dir / name, "exit 0")
fixtures.create_tree(home, spec)

script = HERE.parent / "orphycleaner.py"
module_spec = importlib.util.spec_from_file_location("orphycleaner_driver", script)
oc = importlib.util.module_from_spec(module_spec)
sys.modules["orphycleaner_driver"] = oc
module_spec.loader.exec_module(oc)
from gi.repository import GLib, Gtk  # noqa: E402


class FakeBackend(oc.PackageBackend):
    """A package manager that knows exactly what the spec says."""
    name = "fake"

    def __init__(self):
        self.packages = set(spec.get("packages", []))
        self.descriptions = spec.get("descriptions", {})
        self.owners = spec.get("owners", {})

    def list_installed(self):
        return set(self.packages)

    def describe(self, name):
        return self.descriptions.get(name)

    def owns(self, path):
        return path in self.owners

    def owner(self, path):
        return self.owners.get(path)


backend_requests = []          # the "preferred" value of every detect_backend() call


def fake_detect_backend(preferred=None):
    backend_requests.append(preferred)
    return FakeBackend()


oc.detect_backend = fake_detect_backend

if spec.get("flatpak_sim"):
    # Pretend to run inside a Flatpak sandbox: host commands go through a stand-in for
    # `flatpak-spawn --host`, /usr and /etc are read from a fake /run/host, and the folders
    # of other apps in ~/.var/app are invisible to Python (as in the real sandbox).
    spawn = fixtures.write_script(bin_dir / "flatpak-spawn", '''
[ "$1" = "--host" ] && shift
while [ "${1#--env=}" != "$1" ]; do export "${1#--env=}"; shift; done
exec "$@"
''')
    run_host = work / "run-host"
    run_host.mkdir()
    (run_host / "usr").symlink_to("/usr")
    (run_host / "etc").symlink_to("/etc")
    oc.IN_FLATPAK = True
    oc.HOST_PREFIX = [str(spawn), "--host", "--env=LANG=C", "--env=LC_ALL=C"]
    oc.HOST_OS_MOUNT = str(run_host)

    var_app = str(home / ".var" / "app")
    own = os.path.join(var_app, oc.APP_ID)

    def hidden(p):
        p = str(p)
        return p.startswith(var_app + "/") and not (p == own or p.startswith(own + "/"))

    real = {n: getattr(os, n) for n in ("listdir", "scandir", "walk")}
    real_path = {n: getattr(os.path, n) for n in ("isdir", "exists", "islink", "getsize")}

    class _Scan:                   # a scandir() result that also works in a with-block
        def __init__(self, it): self.it = it
        def __iter__(self): return self
        def __next__(self): return next(self.it)
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def close(self): pass

    def _listdir(p="."):
        if hidden(p):
            raise PermissionError(p)
        return [x for x in real["listdir"](p) if not hidden(os.path.join(p, x))]

    def _scandir(p="."):
        if hidden(p):
            raise PermissionError(p)
        return _Scan(e for e in real["scandir"](p) if not hidden(e.path))

    def _walk(top, *a, **k):
        if hidden(top):
            return iter(())
        return real["walk"](top, *a, **k)

    def _getsize(p):
        if hidden(p):
            raise OSError(p)
        return real_path["getsize"](p)

    os.listdir, os.scandir, os.walk = _listdir, _scandir, _walk
    os.path.isdir = lambda p: False if hidden(p) else real_path["isdir"](p)
    os.path.exists = lambda p: False if hidden(p) else real_path["exists"](p)
    os.path.islink = lambda p: False if hidden(p) else real_path["islink"](p)
    os.path.getsize = _getsize


# ------------------------------------------------------------------ helpers
def rel(path):
    return os.path.relpath(path, home)


def collect(win):
    return {
        "flatpak_mode": oc.IN_FLATPAK,
        "category_order": list(win.results.keys()),
        "categories": {c: sorted(rel(p) for p in items) for c, items in win.results.items()},
        "reasons": {rel(p): win.match_reason.get(p) for items in win.results.values() for p in items},
        "config_broken_exists": os.path.exists(oc.CONFIG_FILE + ".broken"),
        "backend_requests": list(backend_requests),
    }


def category_of(win, path):
    return next((c for c, items in win.results.items() if path in items), None)


def select(win, path):
    win.show_category(category_of(win, path))
    yield 0.1
    win.folder_list.select_row(win.folder_row_by_path[path])
    yield 0.1


def scan_finished(win):
    return lambda: not win._scan_running


# ------------------------------------------------------------------ scenarios
def scenario_scan(win):
    yield scan_finished(win)
    return collect(win)


def scenario_describe(win):
    yield scan_finished(win)
    labels = {}
    for item in spec["describe"]:
        path = str(home / item)
        yield from select(win, path)
        worker = threading.Thread(target=win._load_description_thread)
        worker.start()
        yield lambda: not worker.is_alive()
        yield 0.4
        labels[item] = win.desc_label.get_label()
    return {"labels": labels, "categories": collect(win)["categories"]}


def scenario_settings(win):
    yield scan_finished(win)
    before = collect(win)
    dialog = oc.SettingsDialog(win)
    dialog.present(win)
    yield 0.5                       # let the dialog really open, as for a user
    result = {"before": before["categories"]}
    result["add_ignore"] = dialog._add_ignore_path("~/.config/zzorphan1")
    result["add_duplicate"] = dialog._add_ignore_path(str(home / ".config" / "zzorphan1"))
    result["add_outside_home"] = dialog._add_ignore_path("/etc")
    result["add_protected"] = dialog._add_ignore_path("~/.ssh")
    result["add_empty"] = dialog._add_ignore_path("   ")

    class Off:                      # stands in for a switch that was turned off
        @staticmethod
        def get_active():
            return False

    dialog._on_builtin_ignore_toggled(Off, None, str(home / ".local" / "share" / "fonts"))
    dialog.alias_folder_entry.set_text(".zzalias")
    dialog.alias_target_entry.set_text("Zz.Alias.Exe")
    dialog._on_alias_add()
    names = [cls.name for cls in oc.BACKENDS]
    dialog.backend_row.set_selected(1)               # first entry after "Automatic"
    result["backend_choice"] = win.settings.get("backend")
    result["expected_backend_choice"] = names[0]
    result["config_json"] = json.loads(Path(oc.CONFIG_FILE).read_text())
    closed = []
    dialog.connect("closed", lambda *a: closed.append(1))
    yield 0.3
    dialog.close()
    yield lambda: bool(closed)
    yield scan_finished(win)
    after = collect(win)
    result["after"] = after["categories"]
    result["after_reasons"] = after["reasons"]
    result["backend_requests"] = after["backend_requests"]
    return result


def scenario_keep(win):
    yield scan_finished(win)
    target = str(home / spec["target"])
    yield from select(win, target)
    win.keep_folder()
    yield 0.2
    kept_file = Path(oc.KEPT_FILE)
    result = {"kept_after_keep": rel(target) in [rel(p) for p in win.results["Kept"]],
              "kept_file": kept_file.read_text() if kept_file.exists() else ""}
    yield from select(win, target)
    win.unkeep_folder()
    yield 0.2
    result["orphaned_after_unkeep"] = target in win.results["Orphaned"]
    result["kept_file_after_unkeep"] = kept_file.read_text() if kept_file.exists() else ""
    return result


def scenario_delete(win):
    yield scan_finished(win)
    target = str(home / spec["target"])
    yield from select(win, target)
    win.delete_folder()
    yield 0.2
    dialog = win.get_visible_dialog()
    result = {"dialog_type": type(dialog).__name__, "heading": dialog.get_heading()}
    dialog.force_close()
    win._on_delete_confirmed(None, "delete", target, False)
    yield 0.5
    result["exists_after"] = os.path.exists(target)
    result["still_listed"] = target in win.results["Orphaned"]
    return result


def scenario_about(win):
    yield scan_finished(win)
    win.show_about()
    yield 0.3
    dialog = win.get_visible_dialog()
    return {"dialog_type": type(dialog).__name__,
            "license_or_later": dialog.get_license_type() == Gtk.License.AGPL_3_0,
            "version": dialog.get_version(), "program_version": oc.__version__}


# ------------------------------------------------------------------ run it
app = oc.OrphyCleanerApp()


def finish(result):
    print("RESULT:" + json.dumps(result), flush=True)
    app.quit()


def run_generator(gen):
    state = {"wait": None, "until": 0.0, "deadline": 0.0}

    def tick():
        try:
            now = time.time()
            if state["wait"] is not None:
                if not state["wait"]():
                    if now > state["deadline"]:
                        raise TimeoutError("a condition was not met within 40 seconds "
                                           f"(the scenario was waiting at line {gen.gi_frame.f_lineno})")
                    return True
                state["wait"] = None
            if now < state["until"]:
                return True
            step = next(gen)
            if callable(step):
                state["wait"], state["deadline"] = step, now + 40
            elif step:
                state["until"] = now + step
        except StopIteration as stop:
            finish(stop.value if stop.value is not None else {})
            return False
        except Exception:
            finish({"error": traceback.format_exc()})
            return False
        return True

    GLib.timeout_add(50, tick)


def start():
    def begin():
        if app.win is None:
            return True
        run_generator(globals()["scenario_" + spec["scenario"]](app.win))
        return False
    GLib.timeout_add(100, begin)


start()
GLib.timeout_add_seconds(90, lambda: (finish({"error": "driver timeout"}), False)[1])
app.run([])
