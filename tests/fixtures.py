"""Helpers shared by the tests and the GUI driver. They never import the program itself."""
import shutil
from pathlib import Path

# The few basic tools the program (or a fake command) needs. Real package managers,
# snap, flatpak, firefox and so on are left out on purpose, so a test never depends
# on what is installed on the machine that runs it.
BASIC_TOOLS = ("sh", "ls", "find", "awk", "readlink", "rm", "true", "env",
               "cat", "sed", "grep", "sort", "head", "printf")


def write_script(path, body):
    """Create an executable shell script."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body.strip("\n") + "\n")
    path.chmod(0o755)
    return path


def make_tools_dir(directory, search_path=None):
    """A folder with symlinks to the basic tools only."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for tool in BASIC_TOOLS:
        found = shutil.which(tool, path=search_path)
        if found and not (directory / tool).exists():
            (directory / tool).symlink_to(found)
    return directory


def substitute(obj, mapping):
    """Replace placeholders such as {HOME} in every string of a nested structure."""
    if isinstance(obj, str):
        for key, value in mapping.items():
            obj = obj.replace(key, value)
        return obj
    if isinstance(obj, list):
        return [substitute(x, mapping) for x in obj]
    if isinstance(obj, dict):
        return {substitute(k, mapping): substitute(v, mapping) for k, v in obj.items()}
    return obj


def create_tree(home, spec):
    """Create the folders and files of a fake home directory.

    dirs        folders that contain one small file
    empty_dirs  empty folders
    files       {relative path: text}
    symlinks    {relative path: target}
    """
    home = Path(home)
    for rel in spec.get("dirs", []):
        folder = home / rel
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "data").write_text("x")
    for rel in spec.get("empty_dirs", []):
        (home / rel).mkdir(parents=True, exist_ok=True)
    for rel, text in spec.get("files", {}).items():
        target = home / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    for rel, target in spec.get("symlinks", {}).items():
        link = home / rel
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
