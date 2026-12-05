[![Static Badge](https://img.shields.io/badge/pypi-v1.0.1-blue)](https://pypi.org/project/pymousetracker/) ![Static Badge](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13%20%7C%203.14%20%7C%203.15-blue) [![MIT License](https://img.shields.io/badge/License-MIT-green.svg)](https://choosealicense.com/licenses/mit/)

# PyFileObfuscatorToolkit

A dark-mode Tkinter GUI utility for obfuscating Python scripts on the PyArmor free tier and reversing obfuscated builds via AST identifier restoration and static unpacking. Designed as a lightweight, terminal-launched desktop application.

---

## Python Version Compatibility

| Module                                      | Supported Python Versions | Notes                                                                                                                                                                                                             |
| :------------------------------------------ | :------------------------ | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Obfuscator (`OBF`)**                      | **Python 3.9 – 3.15**     | Supported via `pyarmor >= 9.3.1` (`ast.unparse` requires Python 3.9+). Obfuscated scripts must be executed on the same Python minor version used during generation.                                               |
| **Deobfuscator (`REV`) — Full Unpack**      | **Python 3.7 – 3.13**     | `pyarmor-1shot`'s bundled `pycdc` decompiler supports bytecode up to Python 3.13. Scripts obfuscated under Python 3.14–3.15 can be decrypted to `.1shot.das` disassembly, but will not decompile to `.py` source. |
| **Deobfuscator (`REV`) — AST Restore Only** | **Python 3.9+**           | Pure-Python AST identifier cleanup works on any valid `.py` source file.                                                                                                                                          |

---

## Features

### 1. PyFileObfuscator (`OBF`)

- **Standard Bytecode Encryption:** Compiles and encrypts Python scripts via `pyarmor gen` using free-tier-compatible settings.
- **Local AST Rename + Encryption:** Pre-processes scripts with Python's built-in `ast` module (`FreeRenamer`) to scramble local function and variable identifiers into randomized `_0x[A-Za-z]{10}` names prior to PyArmor encryption—emulating RFT-style identifier obfuscation without requiring a paid license.
- **Module Access Control:** Toggle between **Standard Module** (importable by external scripts) and **Private Script (`--private`)** (blocks external non-obfuscated imports and module inspection).
- **Free-Tier Guardrails:**
  - Live script size monitor enforcing PyArmor's **32.0 KB** free-tier ceiling before execution (including post-AST expansion checks).
  - Pre-flight CLI flag filter that blocks paid-only flags (`--enable-bcc`, `--enable-rft`, `--enable-jit`, `--enable-themida`, `--mix-str`, `--assert-call`, `--assert-import`, `--outer`, `--platform`).
- **Live Command Preview & Console Output:** Real-time preview of the exact `pyarmor` command and streaming build logs.

### 2. PyFileDeobfuscator (`REV`)

- **Full Unpack (`1shot + AST Restore`):** Integrates with [Pyarmor-Static-Unpack-1shot](https://github.com/Lil-House/Pyarmor-Static-Unpack-1shot) (`shot.py`) to statically decrypt PyArmor v8/v9 containers alongside `pyarmor_runtime` binaries, then automatically scans recovered `.py` files for scrambled `_0x...` symbols.
- **AST Identifier Restore Only:** Standalone pure-Python mode (`FreeRenamerRestorer`) that parses recovered `.py` source files, maps `_0x[A-Za-z]{10}` identifiers back into clean sequential names (`func_1`, `var_1`, etc.), and exports a `*_restored.py` file alongside a `*_symbol_map.txt` lookup file only when `_0x` symbols are present.

---

## Requirements

- **Python:** `3.9` – `3.15` for obfuscation; `3.9` – `3.13` recommended if you also need full `1shot` decompilation.
- **Dependencies:**
  - `pyarmor >= 9.3.1` (installed automatically)
  - `tkinter` (included with standard Windows/macOS Python installers; on Debian/Ubuntu, install via `sudo apt install python3-tk`)
- **Optional External Tool (for Full Unpack Deobfuscation):**
  - [Pyarmor-Static-Unpack-1shot](https://github.com/Lil-House/Pyarmor-Static-Unpack-1shot) (`shot.py` + `pyarmor-1shot` binary) and `pycryptodome` (`pip install pycryptodome`).

---

## Installation

Install directly from PyPI:

```bash
pip install pyobfuscatortoolkit
```

---

## Usage

This package is designed strictly as a terminal-launched GUI application. Run the following command from any terminal:

```bash
pyobfuscator
```

### Quick Start: Obfuscating a Script

1. Click **Launch Obfuscator** from the home menu.
2. Click **Browse** to select a `.py` file under **32.0 KB**.
3. Choose an **Obfuscation Mode** (_Standard Bytecode Encryption_ or _Local AST Rename + Encryption_) and **Module Access** (_Standard Module_ or _Private Script_).
4. _(Optional)_ Expand **Output Location** or **Advanced** to customize the destination folder or add free-tier CLI flags (e.g., `--no-wrap`).
5. Click **OBFUSCATE .PY FILE**. Output is saved to `dist_obfuscated/` by default.

### Quick Start: Deobfuscating a Script

1. Click **Launch Deobfuscator** from the home menu.
2. Click **Browse File** to select an obfuscated `.py` file (ensure its sibling `pyarmor_runtime_000000/` directory is in the same folder when using _Full Unpack_ mode).
3. If using **Full Unpack**, place your extracted `pyarmor-1shot` folder in your working directory or on `PATH`, or expand **PyArmor Unpacker Path** and click **Locate shot.py**.
4. Click **DEOBFUSCATE .PY FILE**. Recovered source files and symbol maps are saved to `dist_deobfuscated/`.

---

## Limitations & Disclaimer

- **PyArmor Trial Constraints:** Free-tier PyArmor enforces a ~32 KB code-object size limit and restricts commercial distribution in accordance with PyArmor's license terms.
- **Runtime Version Binding:** Obfuscated scripts are bound to the specific Python minor version used during generation (`3.9` through `3.15`) and must be executed with a matching interpreter.
- **Identifier Restoration Scope:** Because original variable and function names are discarded during AST renaming, `FreeRenamerRestorer` restores structural readability (`func_1`, `var_1`) rather than exact pre-obfuscation symbol names.
- **Authorized Use Only:** The deobfuscation utilities in this toolkit are intended for auditing, debugging, and recovering your own builds or code you have explicit authorization to analyze.

---

## Author

- **Henry Lee** — [GitHub (@hlee100)](https://github.com/hlee100)

## License

PyFileObfuscatorToolkit code is open-sourced under the [MIT](https://choosealicense.com/licenses/mit/) license.
