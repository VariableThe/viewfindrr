# Source installation on Apple silicon

The [Homebrew formula](https://github.com/VariableThe/homebrew-tap) installs the
tagged Viewfindrr source, not a prebuilt app or bottle. It targets **arm64,
macOS 15+ and Python 3.12**. The pinned OpenCV wheel sets the macOS 15 minimum.
The Qt modules used here are in PySide6 Essentials. No system Python packages,
global pip install, PyInstaller, Apple Developer account or post-install
download is required.

Homebrew fetches the release archive and the original upstream runtime wheels.
The formula verifies the hashes, installs only those local wheels into an
isolated environment, then copies the pure Python `monitor_desktop` package
and all its assets into that environment. No `pip install .`, PEP 517 build,
setuptools or wheel build step is required. Keep the formula's resource hashes
in sync with [requirements.txt](requirements.txt).

The `viewfindrr` command launches the Qt GUI from Terminal, not Finder. It uses
Homebrew for updates rather than changing an unrelated source install:

![Homebrew settings in an offline test](../../docs/screenshots/homebrew-settings.png)

## Release checks

1. Verify the version in `pyproject.toml` matches `monitor_desktop/__init__.py`.
2. Require Linux CI and the **Apple silicon source smoke** job. The latter
   downloads hash-locked wheels, installs offline, checks dependencies, then
   runs the installed app outside the checkout and exercises the phone
   controls against fixtures.
3. Push a tag matching `vMAJOR.MINOR.PATCH` for a commit on main. CI publishes
   the source archive and its SHA-256, and the tap opens a formula update within
   six hours. It merges once the install and smoke test pass.
4. If [requirements.txt](requirements.txt) changed, update the formula's
   resources by hand in the tap.
5. On Apple silicon, install the formula from the tap and run
   `brew test variablethe/tap/viewfindrr`. For manual checks, run
   `viewfindrr --version` and `viewfindrr --smoke-test`.

The smoke test checks Qt windows, fonts and icons, OpenCV image encoding,
USB driver discovery, OBS bindings, QR generation and ephemeral TLS credentials.
It does not start a server or access a physical camera. Test real preview,
remote pairing, camera permissions and OBS output separately. OBS Studio 30+
must register its Virtual Camera before virtual output can work.
