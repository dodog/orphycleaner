# OrphyCleaner GUI

## Overview
<img width="64" height="64" alt="64x64" src="https://github.com/user-attachments/assets/ab88f709-2ab5-446d-8219-2f50f1920540" align="left" style="margin-right:15px"/>

OrphyCleaner is a lightweight GUI tool for Linux that scans your home directory for **orphaned or unused application** folders and helps you decide whether to keep or remove them. It works on Arch/Manjaro, Debian/Ubuntu/Linux Mint and Fedora.


## ❓ Why I created this app
After a long time, I ended up with a **bunch of folders** in my home directory from installed apps. 
Some I had just tried out, some I had already uninstalled, and some I still use. </br>
And there was no way to tell whether an app was still installed or not, because some folders aren’t named after the app. So I created this app, which scans the home directory and **finds folders** that **no longer have a corresponding app**. 


## 🚀 Features

- Scans `~/.config`, `~/.local/share`, other hidden folders under your home, and the leftover data of Flatpak (`~/.var/app`) and Snap (`~/snap`) apps.
- Matches folders against installed packages (`pacman`, `dpkg`, `rpm`), Flatpak, Snap, AppImages, `.desktop` applications and executables in your PATH.
- Categorizes folders as  **Installed**, **Maybe Installed**, **Orphaned** and **Kept**.
- The **Match** line shows why a folder is in its list.
- Option to mark orphaned folders as important (Keep / Unkeep).
- Search/filter box to quickly narrow down folders within a category.
- Description lookup (package, AUR, Flatpak, Snap) for any folder, so you can see what a match actually is before deciding.
- Settings for the ignore list, aliases for special folder names and the package manager.
- Default ignored folders like cache, trash and other system-related directories; keys and passwords (`~/.ssh`, `~/.gnupg`, ...) are never listed.
- Folders are moved to the Trash only after you confirm.
- Lightweight and fast with native GTK4/libadwaita GUI.

## 🛠️ Installation

### Arch / Manjaro (AUR)
   ```bash
   yay -S orphycleaner
   ```

### Debian, Ubuntu, Linux Mint (.deb)
Download `orphycleaner_<version>_all.deb` from the [releases page](https://github.com/dodog/orphycleaner/releases) and install it with apt, which also installs the requirements:
   ```bash
   sudo apt install ./orphycleaner_2.1.0-1_all.deb
   ```
This needs **libadwaita 1.5 or newer**: Debian 13, Ubuntu 24.04, Linux Mint 22 or newer. On older systems apt refuses to install it. If apt prints `N: Download is performed unsandboxed as root ...`, that is harmless: apt's own user cannot read files in your home folder, so apt reads the file as root.

### Flatpak (any distribution)
Download `OrphyCleaner-<version>.flatpak` from the [releases page](https://github.com/dodog/orphycleaner/releases):
   ```bash
   flatpak install --user OrphyCleaner-2.1.0.flatpak
   flatpak run sk.mayday.OrphyCleaner
   ```
To update, install the newer file the same way with `--reinstall`.

OrphyCleaner has to find out what is installed on your *system*, so the Flatpak asks for these permissions:

| Permission | Why |
|---|---|
| `--filesystem=home:ro` | read your home folder to find the leftover folders |
| `--filesystem=host-os:ro` | read the host's `/usr` (applications, desktop files) |
| `--filesystem=host-etc:ro` | read the host's `/etc` (which package owns a configuration folder) |
| `--talk-name=org.freedesktop.Flatpak` | run `pacman`/`dpkg`/`rpm`, `flatpak list`, `snap list` and move folders to the Trash **on the host** |

The last permission lets the app run commands on the host, so the sandbox is only partial. If it is missing, OrphyCleaner refuses to scan instead of showing wrong results.

### From GitHub
   ```bash
   git clone https://github.com/dodog/orphycleaner.git
   cd orphycleaner
   python3 orphycleaner.py
   ```


> [!WARNING]
> This script cannot guarantee that orphaned folders are truly unused. Please backup and verify before deleting to avoid losing important data.

## 📋 Requirements

Only needed when you run the script from source; the AUR, deb and Flatpak packages bring their own.

   **Python version:**
   - **Python**: 3.9+
   - **PyGObject**, **GTK4**, and **libadwaita 1.5+** (GUI libraries)

   ### Installation of GTK4 / libadwaita

   Depending on your Linux distribution, install the dependencies with:

   [Manjaro](https://manjaro.org)/[Arch Linux](https://archlinux.org)
   ```
   sudo pacman -S python-gobject gtk4 libadwaita
   ```

   Debian / Ubuntu / Linux Mint
   ```
   sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
   ```

   Fedora
   ```
   sudo dnf install python3-gobject gtk4 libadwaita
   ```

## Screenshots
<img width="1456" alt="OrphyCleaner screenshot" src="screenshots/main.png" />


## Help
For help visit wiki [OrphyCleaner – Help & Documentation](https://github.com/dodog/orphycleaner/wiki)

## Customization
Open the main menu and choose **Settings** (Ctrl+,):

- **Ignore list**: add folders the scan should skip, or switch off built-in entries.
- **Aliases**: tell OrphyCleaner which package or command a folder belongs to when the names differ (for example `.audacity-data` → `audacity`).
- **Package manager**: use the detected one or choose another.

Changes take effect with an automatic rescan; **Rescan** (F5) is also in the menu.

The program keeps its files in the XDG directories:

| Normal install | Flatpak |
|---|---|
| `~/.local/share/orphycleaner/` (settings, config, kept folders) | `~/.var/app/sk.mayday.OrphyCleaner/data/orphycleaner/` |
| `~/.cache/orphycleaner/` (description cache) | `~/.var/app/sk.mayday.OrphyCleaner/cache/orphycleaner/` |

## Tested on
Manjaro (GNOME and KDE), Debian 13, Ubuntu, Linux Mint and Fedora. If a folder is classified wrongly, please [open an issue](https://github.com/dodog/orphycleaner/issues) and include its *Match* line.

## ❤️ Support
Do you find OrphyCleaner useful? You can buy me a [coffee ☕](https://ko-fi.com/dodog)

## License
OrphyCleaner is licensed under the **GNU Affero General Public License, version 3 or later** (AGPL-3.0-or-later). See [LICENSE](LICENSE).
