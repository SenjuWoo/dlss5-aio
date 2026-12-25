# Contributing

A personal project kept up in free time, so answers can take a few days.

## Before you write code

- Search the issues first. For a feature or a larger change, open one and agree on the approach.
- One change per pull request, in the style of the code around it.
- Anything that writes into a game folder, the registry or the driver keeps to the rules in
  [docs/AUDIT.md](docs/AUDIT.md): the original is kept and checked first, the change is recorded, and undo leaves
  alone what somebody changed since.

## Run it and test it

Python 3.12 or newer with Tk, on Windows. There is nothing to install to run it from source:

```powershell
python app\dlss5_aio.py
python scripts\check.py
```

`check.py` is what CI runs: lint (if `ruff` is installed), documents and links, and every test that runs offline. They use an empty
profile and never go online. `python scripts\check.py scan` runs only the files with that word in their name. A bug fix
comes with a test that fails without it.

To build the portable ZIP, install the locked tools and run the build script. With Visual Studio's C++ tools present it
also compiles PyInstaller's start program from source, as the releases do:

```powershell
python -m pip install --require-hashes -r requirements-build.txt
.\scripts\Build-Release.ps1
```

## Translations

The words of the window are in `app/lang`, one file per language, with `en.json` as the original. Every file needs
every entry of `en.json`; `python scripts\check.py i18n` names what is missing, left over or has lost a placeholder.

## Security problems

Not in a public issue: see [SECURITY.md](SECURITY.md).

Contributions are licensed under the same license as the project.
