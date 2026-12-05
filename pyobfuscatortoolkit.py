import ast
import glob
from importlib.metadata import PackageNotFoundError, version as pkg_version
import os
import random
import re
import shlex
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext
import webbrowser

# ==============================================================================
# SHARED THEME & CONSTANTS
# ==============================================================================
class Theme:
    BG_MAIN = "#1a191e"
    BG_INPUT = "#242329"
    BG_BTN_INACTIVE = "#201f24"
    BORDER_INACTIVE = "#45444a"
    ACCENT_BLUE = "#4794d4"
    ACCENT_BLUE_HOVER = "#3a7db5"
    ACCENT_GREEN = "#3ea873"
    ACCENT_GREEN_HOVER = "#328a5e"
    BORDER_RED = "#c94a4a"
    TEXT_PRIMARY = "#ffffff"
    TEXT_MUTED = "#8a8990"


PACKAGE_NAME = "pyobfuscatortoolkit"
MAX_FREE_TIER_BYTES = 32 * 1024  # 32 KB PyArmor free-tier limit

PAID_ONLY_FLAGS = {
    "--enable-bcc",
    "--enable-rft",
    "--enable-jit",
    "--enable-themida",
    "--mix-str",
    "--assert-call",
    "--assert-import",
    "--outer",
    "--platform",
}


def get_app_version() -> str:
    try:
        return pkg_version(PACKAGE_NAME)
    except PackageNotFoundError:
        return "1.0.0"


# ==============================================================================
# AST TRANSFORMERS (OBFUSCATOR & DEOBFUSCATOR)
# ==============================================================================
class FreeRenamer(ast.NodeTransformer):
    """Renames local functions and variables using Python's built-in AST."""

    def __init__(self):
        self.mapping = {}
        self.reserved = set(dir(__builtins__)) | {
            "self",
            "cls",
            "__init__",
            "__main__",
            "__name__",
        }

    def _get_obf_name(self, orig: str) -> str:
        if orig.startswith("__") and orig.endswith("__"):
            return orig
        if orig in self.reserved:
            return orig
        if orig not in self.mapping:
            rand_id = "".join(random.choices(string.ascii_letters, k=10))
            self.mapping[orig] = f"_0x{rand_id}"
        return self.mapping[orig]

    def visit_FunctionDef(self, node: ast.FunctionDef):
        node.name = self._get_obf_name(node.name)
        self.generic_visit(node)
        return node

    def visit_Name(self, node: ast.Name):
        if isinstance(node.ctx, (ast.Store, ast.Load)) and node.id in self.mapping:
            node.id = self.mapping[node.id]
        return node


def rename_identifiers_in_file(src_path: str) -> tuple[str, str]:
    """Creates a temporary renamed copy of the script before PyArmor runs."""
    with open(src_path, "r", encoding="utf-8") as f:
        source = f.read()

    tree = ast.parse(source)
    transformer = FreeRenamer()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            transformer._get_obf_name(node.name)

    new_tree = transformer.visit(tree)
    ast.fix_missing_locations(new_tree)
    obf_source = ast.unparse(new_tree)

    tmp_dir = tempfile.mkdtemp()
    tmp_file = os.path.join(tmp_dir, os.path.basename(src_path))
    with open(tmp_file, "w", encoding="utf-8") as f:
        f.write(obf_source)
    return tmp_file, tmp_dir


class FreeRenamerRestorer(ast.NodeTransformer):
    """Reverses FreeRenamer (_0x[A-Za-z]{10}) identifiers into readable sequential names."""

    OBF_PATTERN = re.compile(r"^_0x[A-Za-z]{10}$")

    def __init__(self):
        self.func_map: dict[str, str] = {}
        self.var_map: dict[str, str] = {}
        self.func_counter = 1
        self.var_counter = 1
        self.reserved = set(dir(__builtins__)) | {
            "self",
            "cls",
            "__init__",
            "__main__",
            "__name__",
        }

    def _is_obfuscated(self, name: str) -> bool:
        if name.startswith("__") and name.endswith("__"):
            return False
        if name in self.reserved:
            return False
        return bool(self.OBF_PATTERN.match(name))

    def _get_clean_func(self, orig: str) -> str:
        if not self._is_obfuscated(orig):
            return orig
        if orig not in self.func_map:
            self.func_map[orig] = f"func_{self.func_counter}"
            self.func_counter += 1
        return self.func_map[orig]

    def _get_clean_var(self, orig: str) -> str:
        if not self._is_obfuscated(orig):
            return orig
        if orig in self.func_map:
            return self.func_map[orig]
        if orig not in self.var_map:
            self.var_map[orig] = f"var_{self.var_counter}"
            self.var_counter += 1
        return self.var_map[orig]

    def visit_FunctionDef(self, node: ast.FunctionDef):
        node.name = self._get_clean_func(node.name)
        for arg in node.args.args + node.args.posonlyargs + node.args.kwonlyargs:
            arg.arg = self._get_clean_var(arg.arg)
        if node.args.vararg:
            node.args.vararg.arg = self._get_clean_var(node.args.vararg.arg)
        if node.args.kwarg:
            node.args.kwarg.arg = self._get_clean_var(node.args.kwarg.arg)
        self.generic_visit(node)
        return node

    def visit_Name(self, node: ast.Name):
        if isinstance(node.ctx, (ast.Store, ast.Load, ast.Del)):
            if node.id in self.func_map:
                node.id = self.func_map[node.id]
            elif self._is_obfuscated(node.id):
                node.id = self._get_clean_var(node.id)
        return node


def restore_identifiers_in_source(source: str) -> tuple[str, dict[str, str]]:
    """Parses Python source, renames _0x... identifiers cleanly, and returns (code, symbol_map)."""
    tree = ast.parse(source)
    restorer = FreeRenamerRestorer()

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            restorer._get_clean_func(node.name)

    new_tree = restorer.visit(tree)
    ast.fix_missing_locations(new_tree)
    clean_source = ast.unparse(new_tree)

    combined_map = {**restorer.func_map, **restorer.var_map}
    return clean_source, combined_map


# ==============================================================================
# BASE VIEW HELPER
# ==============================================================================
class BaseToolView(tk.Frame):
    def __init__(self, parent, root: tk.Tk, on_back):
        super().__init__(parent, bg=Theme.BG_MAIN, padx=20, pady=16)
        self.root = root
        self.on_back = on_back

    def _build_header(self, badge_text: str, title_text: str, badge_color: str = Theme.ACCENT_BLUE):
        header = tk.Frame(self, bg=Theme.BG_MAIN)
        header.pack(fill="x", pady=(0, 14))

        title_box = tk.Frame(header, bg=Theme.BG_MAIN)
        title_box.pack(side="left")

        back_wrap = tk.Frame(title_box, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        back_wrap.pack(side="left", padx=(0, 12))

        back_btn = tk.Button(
            back_wrap,
            text="← Menu",
            command=self.on_back,
            bg=Theme.BG_BTN_INACTIVE,
            fg=Theme.TEXT_PRIMARY,
            activebackground=Theme.BG_INPUT,
            activeforeground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            padx=8,
            pady=3,
            cursor="hand2",
        )
        back_btn.pack()

        badge = tk.Label(
            title_box,
            text=badge_text,
            bg=badge_color,
            fg="#1a191e",
            font=("Segoe UI", 12, "bold"),
            padx=7,
            pady=3,
        )
        badge.pack(side="left", padx=(0, 12))

        tk.Label(
            title_box,
            text=title_text,
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            font=("Segoe UI", 20),
        ).pack(side="left")

        gh_frame = tk.Frame(header, bg=Theme.BG_MAIN)
        gh_frame.pack(side="right", anchor="n")

        gh_link = tk.Label(
            gh_frame,
            text="GitHub (@hlee100) ↗",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        gh_link.pack(anchor="e")
        gh_link.bind(
            "<Button-1>",
            lambda e: webbrowser.open_new("https://github.com/hlee100"),
        )
        gh_link.bind("<Enter>", lambda e: gh_link.configure(fg=Theme.ACCENT_BLUE))
        gh_link.bind("<Leave>", lambda e: gh_link.configure(fg=Theme.TEXT_MUTED))

    def _build_section_title(self, title: str, subtitle: str):
        row = tk.Frame(self, bg=Theme.BG_MAIN)
        row.pack(anchor="w")
        tk.Label(
            row, text=title, bg=Theme.BG_MAIN, fg=Theme.TEXT_PRIMARY, font=("Segoe UI", 15)
        ).pack(side="left")
        tk.Label(
            row,
            text=f"  {subtitle}",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left", pady=(4, 0))

    def _create_toggle_btn(self, parent, text: str, command):
        wrapper = tk.Frame(parent, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        btn = tk.Button(
            wrapper,
            text=text,
            command=command,
            bg=Theme.BG_BTN_INACTIVE,
            fg=Theme.TEXT_MUTED,
            activebackground=Theme.BG_INPUT,
            activeforeground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            padx=14,
            pady=6,
            cursor="hand2",
        )
        btn.pack()
        wrapper._btn = btn
        return wrapper

    def _style_toggle(self, wrapper: tk.Frame, active: bool):
        if active:
            wrapper.configure(bg=Theme.ACCENT_BLUE)
            wrapper._btn.configure(bg=Theme.BG_MAIN, fg=Theme.TEXT_PRIMARY)
        else:
            wrapper.configure(bg=Theme.BORDER_INACTIVE)
            wrapper._btn.configure(bg=Theme.BG_BTN_INACTIVE, fg=Theme.TEXT_MUTED)

    def _create_collapsible_section(self, title: str, subtitle: str, state_var: tk.BooleanVar):
        outer = tk.Frame(self, bg=Theme.BG_MAIN)
        outer.pack(fill="x", pady=4)

        header = tk.Frame(outer, bg=Theme.BG_MAIN, cursor="hand2")
        header.pack(fill="x")

        arrow_lbl = tk.Label(
            header,
            text="⌄",
            bg=Theme.ACCENT_BLUE,
            fg=Theme.BG_MAIN,
            font=("Segoe UI", 10, "bold"),
            width=2,
        )
        arrow_lbl.pack(side="left", padx=(0, 10))

        title_lbl = tk.Label(
            header,
            text=title,
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            font=("Segoe UI", 14),
        )
        title_lbl.pack(side="left")

        sub_lbl = tk.Label(
            header,
            text=f"  {subtitle}",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 9),
        )
        sub_lbl.pack(side="left", pady=(3, 0))

        content_frame = tk.Frame(outer, bg=Theme.BG_MAIN, padx=28)

        def toggle(_event=None):
            if state_var.get():
                state_var.set(False)
                content_frame.pack_forget()
                arrow_lbl.configure(text="⌄")
            else:
                state_var.set(True)
                content_frame.pack(fill="x")
                arrow_lbl.configure(text="⌃")

        for widget in (header, arrow_lbl, title_lbl, sub_lbl):
            widget.bind("<Button-1>", toggle)

        return content_frame


# ==============================================================================
# OBFUSCATOR VIEW
# ==============================================================================
class ObfuscatorView(BaseToolView):
    def __init__(self, parent, root: tk.Tk, on_back):
        super().__init__(parent, root, on_back)
        self.script_path = tk.StringVar()
        self.output_dir = tk.StringVar(
            value=os.path.join(os.getcwd(), "dist_obfuscated")
        )
        self.obf_mode = tk.StringVar(value="standard")
        self.access_mode = tk.StringVar(value="default")
        self.extra_flags = tk.StringVar()

        self.output_expanded = tk.BooleanVar(value=False)
        self.advanced_expanded = tk.BooleanVar(value=False)

        self._build_ui()
        self._update_command_preview()

    def _build_ui(self):
        self._build_header("OBF", "PyFileObfuscator", Theme.ACCENT_BLUE)

        # Script Location + Free-Tier Size Indicator
        script_hdr = tk.Frame(self, bg=Theme.BG_MAIN)
        script_hdr.pack(fill="x", pady=(4, 6))

        tk.Label(
            script_hdr,
            text="Script Location",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            font=("Segoe UI", 15),
        ).pack(side="left")

        self.size_status_lbl = tk.Label(
            script_hdr,
            text="Max 32.0 KB (Free Tier)",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 9, "bold"),
        )
        self.size_status_lbl.pack(side="right", pady=(4, 0))

        file_row = tk.Frame(self, bg=Theme.BG_MAIN)
        file_row.pack(fill="x", pady=(0, 14))

        self.entry_border = tk.Frame(file_row, bg=Theme.BORDER_RED, padx=1, pady=1)
        self.entry_border.pack(side="left", fill="x", expand=True, padx=(0, 10))

        self.file_entry = tk.Entry(
            self.entry_border,
            textvariable=self.script_path,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_PRIMARY,
            insertbackground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 10),
        )
        self.file_entry.pack(fill="x", ipady=6, padx=6)
        self.script_path.trace_add("write", self._on_path_change)

        browse_border = tk.Frame(file_row, bg=Theme.ACCENT_BLUE, padx=1, pady=1)
        browse_border.pack(side="right")

        tk.Button(
            browse_border,
            text="Browse",
            command=self._browse_file,
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            activebackground=Theme.BG_INPUT,
            activeforeground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 10, "bold"),
            width=14,
            cursor="hand2",
        ).pack(ipady=3)

        # Obfuscation Mode
        self._build_section_title("Obfuscation Mode", "(free tier supported)")
        mode_row = tk.Frame(self, bg=Theme.BG_MAIN)
        mode_row.pack(anchor="w", pady=(6, 14))

        self.btn_mode_std = self._create_toggle_btn(
            mode_row,
            "Standard Bytecode Encryption",
            lambda: self._set_option(self.obf_mode, "standard"),
        )
        self.btn_mode_std.pack(side="left", padx=(0, 8))

        self.btn_mode_rft = self._create_toggle_btn(
            mode_row,
            "Local AST Rename + Encryption",
            lambda: self._set_option(self.obf_mode, "ast_rename"),
        )
        self.btn_mode_rft.pack(side="left")

        # Module Access
        self._build_section_title("Module Access", "(default vs. --private)")
        access_row = tk.Frame(self, bg=Theme.BG_MAIN)
        access_row.pack(anchor="w", pady=(6, 14))

        self.btn_acc_def = self._create_toggle_btn(
            access_row,
            "Standard Module",
            lambda: self._set_option(self.access_mode, "default"),
        )
        self.btn_acc_def.pack(side="left", padx=(0, 8))

        self.btn_acc_priv = self._create_toggle_btn(
            access_row,
            "Private Script (--private)",
            lambda: self._set_option(self.access_mode, "private"),
        )
        self.btn_acc_priv.pack(side="left")

        # Collapsible: Output Location
        self.out_content = self._create_collapsible_section(
            "Output Location", "(-O)", self.output_expanded
        )
        out_inner = tk.Frame(self.out_content, bg=Theme.BG_MAIN)
        out_inner.pack(fill="x", pady=(6, 4))

        out_entry_wrap = tk.Frame(out_inner, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        out_entry_wrap.pack(side="left", fill="x", expand=True, padx=(0, 10))

        tk.Entry(
            out_entry_wrap,
            textvariable=self.output_dir,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_PRIMARY,
            insertbackground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 9),
        ).pack(fill="x", ipady=5, padx=6)
        self.output_dir.trace_add("write", lambda *_: self._update_command_preview())

        out_btn_wrap = tk.Frame(out_inner, bg=Theme.ACCENT_BLUE, padx=1, pady=1)
        out_btn_wrap.pack(side="right")

        tk.Button(
            out_btn_wrap,
            text="Browse Folder",
            command=self._browse_output,
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            activebackground=Theme.BG_INPUT,
            activeforeground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            width=14,
            cursor="hand2",
        ).pack(ipady=2)

        # Collapsible: Advanced Flags
        self.adv_content = self._create_collapsible_section(
            "Advanced", "(free-tier CLI flags, e.g. --no-wrap)", self.advanced_expanded
        )
        adv_inner = tk.Frame(self.adv_content, bg=Theme.BG_MAIN)
        adv_inner.pack(fill="x", pady=(6, 4))

        adv_entry_wrap = tk.Frame(adv_inner, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        adv_entry_wrap.pack(fill="x")

        tk.Entry(
            adv_entry_wrap,
            textvariable=self.extra_flags,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_PRIMARY,
            insertbackground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Consolas", 9),
        ).pack(fill="x", ipady=5, padx=6)
        self.extra_flags.trace_add("write", lambda *_: self._update_command_preview())

        # Command Preview
        tk.Label(
            self,
            text="Current Command",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            font=("Segoe UI", 15),
        ).pack(anchor="w", pady=(12, 6))

        cmd_border = tk.Frame(self, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        cmd_border.pack(fill="x", pady=(0, 12))

        self.cmd_box = tk.Text(
            cmd_border,
            height=2,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Consolas", 9),
            wrap="word",
            state="disabled",
        )
        self.cmd_box.pack(fill="x", padx=6, pady=6)

        # Console Output
        log_border = tk.Frame(self, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        log_border.pack(fill="both", expand=True, pady=(0, 14))

        self.log_box = scrolledtext.ScrolledText(
            log_border,
            height=5,
            bg="#141317",
            fg="#b8b7be",
            relief="flat",
            font=("Consolas", 8),
            state="disabled",
        )
        self.log_box.pack(fill="both", expand=True)

        # Primary Action Button
        self.convert_btn = tk.Button(
            self,
            text="OBFUSCATE .PY FILE",
            command=self._start_obfuscation,
            bg=Theme.ACCENT_BLUE,
            fg=Theme.TEXT_PRIMARY,
            activebackground=Theme.ACCENT_BLUE_HOVER,
            activeforeground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 11, "bold"),
            height=2,
            cursor="hand2",
        )
        self.convert_btn.pack(fill="x", side="bottom")

        self._refresh_toggle_styles()

    def _set_option(self, var: tk.StringVar, value: str):
        var.set(value)
        self._refresh_toggle_styles()
        self._update_command_preview()

    def _refresh_toggle_styles(self):
        self._style_toggle(self.btn_mode_std, self.obf_mode.get() == "standard")
        self._style_toggle(self.btn_mode_rft, self.obf_mode.get() == "ast_rename")
        self._style_toggle(self.btn_acc_def, self.access_mode.get() == "default")
        self._style_toggle(self.btn_acc_priv, self.access_mode.get() == "private")

    def _on_path_change(self, *_):
        path = self.script_path.get().strip()
        if os.path.isfile(path):
            size_bytes = os.path.getsize(path)
            size_kb = size_bytes / 1024
            if size_bytes > MAX_FREE_TIER_BYTES:
                self.entry_border.configure(bg=Theme.BORDER_RED)
                self.size_status_lbl.configure(
                    text=f"{size_kb:.1f} KB / 32.0 KB (Exceeds Free Tier!)",
                    fg=Theme.BORDER_RED,
                )
            else:
                self.entry_border.configure(bg=Theme.ACCENT_BLUE)
                self.size_status_lbl.configure(
                    text=f"{size_kb:.1f} KB / 32.0 KB (OK)",
                    fg=Theme.ACCENT_GREEN,
                )
        else:
            self.entry_border.configure(bg=Theme.BORDER_RED)
            self.size_status_lbl.configure(
                text="Max 32.0 KB (Free Tier)",
                fg=Theme.TEXT_MUTED,
            )
        self._update_command_preview()

    def _browse_file(self):
        path = filedialog.askopenfilename(
            title="Select Python Script",
            filetypes=[("Python Files", "*.py"), ("All Files", "*.*")],
        )
        if path:
            self.script_path.set(path)
            self.output_dir.set(
                os.path.join(os.path.dirname(path), "dist_obfuscated")
            )
            size_kb = os.path.getsize(path) / 1024
            self._log(f"Loaded script: {path} ({size_kb:.1f} KB)")

    def _browse_output(self):
        folder = filedialog.askdirectory(title="Select Output Folder")
        if folder:
            self.output_dir.set(folder)

    def _parse_extra_flags(self) -> list[str]:
        extra = self.extra_flags.get().strip()
        if not extra:
            return []
        try:
            return shlex.split(extra, posix=(os.name != "nt"))
        except ValueError:
            return extra.split()

    def _find_disallowed_flags(self) -> list[str]:
        blocked = []
        for token in self._parse_extra_flags():
            flag_name = token.split("=", 1)[0]
            if flag_name in PAID_ONLY_FLAGS:
                blocked.append(flag_name)
        return blocked

    def _build_command_list(self, override_target: str = None) -> list[str]:
        cmd = ["pyarmor", "gen", "-O", self.output_dir.get().strip()]
        if self.access_mode.get() == "private":
            cmd.append("--private")
        cmd.extend(self._parse_extra_flags())
        target = override_target if override_target else self.script_path.get().strip()
        cmd.append(target if target else "<script.py>")
        return cmd

    def _update_command_preview(self):
        prefix = "[AST Pre-Rename] + " if self.obf_mode.get() == "ast_rename" else ""
        cmd_tokens = self._build_command_list()
        formatted = [
            f'"{tok}"' if (" " in tok and not tok.startswith('"')) else tok
            for tok in cmd_tokens
        ]
        cmd_str = prefix + " ".join(formatted)
        self.cmd_box.configure(state="normal")
        self.cmd_box.delete("1.0", tk.END)
        self.cmd_box.insert("1.0", cmd_str)
        self.cmd_box.configure(state="disabled")

    def _log(self, msg: str):
        self.log_box.configure(state="normal")
        self.log_box.insert(tk.END, msg + "\n")
        self.log_box.see(tk.END)
        self.log_box.configure(state="disabled")

    def _start_obfuscation(self):
        target = self.script_path.get().strip()
        if not target or not os.path.isfile(target):
            messagebox.showwarning(
                "Missing Script", "Please select a valid .py file first.", parent=self.root
            )
            return

        file_size = os.path.getsize(target)
        if file_size > MAX_FREE_TIER_BYTES:
            messagebox.showerror(
                "File Too Large (Free Tier Limit)",
                f"Selected script is {file_size / 1024:.1f} KB ({file_size:,} bytes).\n\n"
                f"PyArmor's free tier enforces a strict 32.0 KB ({MAX_FREE_TIER_BYTES:,} bytes) limit.\n"
                "Split the file into smaller modules or remove unused code before obfuscating.",
                parent=self.root,
            )
            return

        disallowed = self._find_disallowed_flags()
        if disallowed:
            messagebox.showerror(
                "Unsupported Free-Tier Option",
                f"The following flag(s) require a paid PyArmor license:\n{', '.join(disallowed)}",
                parent=self.root,
            )
            return

        self.convert_btn.configure(
            state="disabled", text="OBFUSCATING...", bg=Theme.BORDER_INACTIVE
        )
        self._log("-" * 60)

        threading.Thread(
            target=self._run_process, args=(target,), daemon=True
        ).start()

    def _run_process(self, target: str):
        tmp_dir = None
        try:
            active_target = target
            if self.obf_mode.get() == "ast_rename":
                self.root.after(0, self._log, "Running local AST identifier renamer...")
                active_target, tmp_dir = rename_identifiers_in_file(target)

                # Guard against AST unparse expansion pushing the file slightly over 32 KB
                renamed_size = os.path.getsize(active_target)
                if renamed_size > MAX_FREE_TIER_BYTES:
                    raise ValueError(
                        f"AST-renamed script expanded to {renamed_size / 1024:.1f} KB, "
                        "exceeding PyArmor's 32.0 KB free-tier limit. Try Standard Bytecode Encryption."
                    )

            raw_cmd = self._build_command_list(override_target=active_target)
            exec_cmd = [sys.executable, "-m", "pyarmor.cli"] + raw_cmd[1:]

            proc = subprocess.Popen(
                exec_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            for line in proc.stdout:
                self.root.after(0, self._log, line.rstrip())
            proc.wait()

            if proc.returncode == 0:
                out = self.output_dir.get().strip()
                self.root.after(0, self._log, f"DONE -> {out}")
                self.root.after(
                    0,
                    lambda d=out: messagebox.showinfo(
                        "Success", f"Obfuscated build saved to:\n{d}", parent=self.root
                    ),
                )
            else:
                self.root.after(
                    0,
                    lambda: messagebox.showerror(
                        "Error",
                        "Obfuscation failed. Check the console output box for details.",
                        parent=self.root,
                    ),
                )
        except Exception as err:
            err_msg = str(err)
            self.root.after(0, self._log, f"Exception: {err_msg}")
            self.root.after(
                0,
                lambda m=err_msg: messagebox.showerror("Error", m, parent=self.root),
            )
        finally:
            if tmp_dir and os.path.isdir(tmp_dir):
                shutil.rmtree(tmp_dir, ignore_errors=True)
            self.root.after(
                0,
                lambda: self.convert_btn.configure(
                    state="normal",
                    text="OBFUSCATE .PY FILE",
                    bg=Theme.ACCENT_BLUE,
                ),
            )


# ==============================================================================
# DEOBFUSCATOR VIEW
# ==============================================================================
class DeobfuscatorView(BaseToolView):
    def __init__(self, parent, root: tk.Tk, on_back):
        super().__init__(parent, root, on_back)
        self.target_path = tk.StringVar()
        self.output_dir = tk.StringVar(
            value=os.path.join(os.getcwd(), "dist_deobfuscated")
        )
        self.deobf_mode = tk.StringVar(value="full_pipeline")
        self.oneshot_path = tk.StringVar(value=self._detect_oneshot())

        self.output_expanded = tk.BooleanVar(value=False)
        self.tools_expanded = tk.BooleanVar(value=False)

        self._build_ui()
        self._update_command_preview()

    @staticmethod
    def _detect_oneshot() -> str:
        search_roots = {os.getcwd(), os.path.dirname(os.path.abspath(__file__))}
        for base in search_roots:
            patterns = [
                os.path.join(base, "shot.py"),
                os.path.join(base, "oneshot", "shot.py"),
                os.path.join(base, "pyarmor-1shot*", "oneshot", "shot.py"),
                os.path.join(base, "pyarmor-1shot*", "shot.py"),
            ]
            for pattern in patterns:
                matches = sorted(glob.glob(pattern), reverse=True)
                if matches and os.path.isfile(matches[0]):
                    return matches[0]

        found = shutil.which("shot.py") or shutil.which("pyarmor-1shot")
        return found if found else "shot.py"

    def _build_ui(self):
        self._build_header("REV", "PyFileDeobfuscator", Theme.ACCENT_GREEN)

        # Target File Location
        tk.Label(
            self,
            text="Obfuscated Script / Build Folder",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            font=("Segoe UI", 15),
        ).pack(anchor="w", pady=(4, 6))

        file_row = tk.Frame(self, bg=Theme.BG_MAIN)
        file_row.pack(fill="x", pady=(0, 14))

        self.entry_border = tk.Frame(file_row, bg=Theme.BORDER_RED, padx=1, pady=1)
        self.entry_border.pack(side="left", fill="x", expand=True, padx=(0, 10))

        self.file_entry = tk.Entry(
            self.entry_border,
            textvariable=self.target_path,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_PRIMARY,
            insertbackground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 10),
        )
        self.file_entry.pack(fill="x", ipady=6, padx=6)
        self.target_path.trace_add("write", self._on_path_change)

        browse_border = tk.Frame(file_row, bg=Theme.ACCENT_BLUE, padx=1, pady=1)
        browse_border.pack(side="right")

        tk.Button(
            browse_border,
            text="Browse File",
            command=self._browse_file,
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            activebackground=Theme.BG_INPUT,
            activeforeground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 10, "bold"),
            width=14,
            cursor="hand2",
        ).pack(ipady=3)

        # Deobfuscation Mode
        self._build_section_title("Reverse Mode", "(PyArmor v8/v9 + FreeRenamer AST)")
        mode_row = tk.Frame(self, bg=Theme.BG_MAIN)
        mode_row.pack(anchor="w", pady=(6, 14))

        self.btn_mode_full = self._create_toggle_btn(
            mode_row,
            "Full Unpack (1shot + AST Restore)",
            lambda: self._set_option(self.deobf_mode, "full_pipeline"),
        )
        self.btn_mode_full.pack(side="left", padx=(0, 8))

        self.btn_mode_ast = self._create_toggle_btn(
            mode_row,
            "AST Identifier Restore Only (.py)",
            lambda: self._set_option(self.deobf_mode, "ast_only"),
        )
        self.btn_mode_ast.pack(side="left")

        # Collapsible: Output Location
        self.out_content = self._create_collapsible_section(
            "Output Location", "(recovered files & symbol map)", self.output_expanded
        )
        out_inner = tk.Frame(self.out_content, bg=Theme.BG_MAIN)
        out_inner.pack(fill="x", pady=(6, 4))

        out_entry_wrap = tk.Frame(out_inner, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        out_entry_wrap.pack(side="left", fill="x", expand=True, padx=(0, 10))

        tk.Entry(
            out_entry_wrap,
            textvariable=self.output_dir,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_PRIMARY,
            insertbackground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 9),
        ).pack(fill="x", ipady=5, padx=6)
        self.output_dir.trace_add("write", lambda *_: self._update_command_preview())

        out_btn_wrap = tk.Frame(out_inner, bg=Theme.ACCENT_BLUE, padx=1, pady=1)
        out_btn_wrap.pack(side="right")

        tk.Button(
            out_btn_wrap,
            text="Browse Folder",
            command=self._browse_output,
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            activebackground=Theme.BG_INPUT,
            activeforeground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            width=14,
            cursor="hand2",
        ).pack(ipady=2)

        # Collapsible: Unpacker Script
        self.tools_content = self._create_collapsible_section(
            "PyArmor Unpacker Path", "(shot.py script)", self.tools_expanded
        )
        tools_inner = tk.Frame(self.tools_content, bg=Theme.BG_MAIN)
        tools_inner.pack(fill="x", pady=(6, 4))

        tools_entry_wrap = tk.Frame(tools_inner, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        tools_entry_wrap.pack(side="left", fill="x", expand=True, padx=(0, 10))

        tk.Entry(
            tools_entry_wrap,
            textvariable=self.oneshot_path,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_PRIMARY,
            insertbackground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Consolas", 9),
        ).pack(fill="x", ipady=5, padx=6)
        self.oneshot_path.trace_add("write", lambda *_: self._update_command_preview())

        tools_btn_wrap = tk.Frame(tools_inner, bg=Theme.ACCENT_BLUE, padx=1, pady=1)
        tools_btn_wrap.pack(side="right")

        tk.Button(
            tools_btn_wrap,
            text="Locate shot.py",
            command=self._browse_oneshot,
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            activebackground=Theme.BG_INPUT,
            activeforeground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            width=14,
            cursor="hand2",
        ).pack(ipady=2)

        # Pipeline Preview
        tk.Label(
            self,
            text="Pipeline Preview",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            font=("Segoe UI", 15),
        ).pack(anchor="w", pady=(12, 6))

        cmd_border = tk.Frame(self, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        cmd_border.pack(fill="x", pady=(0, 12))

        self.cmd_box = tk.Text(
            cmd_border,
            height=2,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Consolas", 9),
            wrap="word",
            state="disabled",
        )
        self.cmd_box.pack(fill="x", padx=6, pady=6)

        # Console Output
        log_border = tk.Frame(self, bg=Theme.BORDER_INACTIVE, padx=1, pady=1)
        log_border.pack(fill="both", expand=True, pady=(0, 14))

        self.log_box = scrolledtext.ScrolledText(
            log_border,
            height=7,
            bg="#141317",
            fg="#b8b7be",
            relief="flat",
            font=("Consolas", 8),
            state="disabled",
        )
        self.log_box.pack(fill="both", expand=True)

        # Primary Action Button
        self.run_btn = tk.Button(
            self,
            text="DEOBFUSCATE .PY FILE",
            command=self._start_deobfuscation,
            bg=Theme.ACCENT_GREEN,
            fg=Theme.TEXT_PRIMARY,
            activebackground=Theme.ACCENT_GREEN_HOVER,
            activeforeground=Theme.TEXT_PRIMARY,
            relief="flat",
            font=("Segoe UI", 11, "bold"),
            height=2,
            cursor="hand2",
        )
        self.run_btn.pack(fill="x", side="bottom")

        self._refresh_toggle_styles()

    def _set_option(self, var: tk.StringVar, value: str):
        var.set(value)
        self._refresh_toggle_styles()
        self._update_command_preview()

    def _refresh_toggle_styles(self):
        self._style_toggle(self.btn_mode_full, self.deobf_mode.get() == "full_pipeline")
        self._style_toggle(self.btn_mode_ast, self.deobf_mode.get() == "ast_only")

    def _on_path_change(self, *_):
        path = self.target_path.get().strip()
        if os.path.exists(path):
            self.entry_border.configure(bg=Theme.ACCENT_BLUE)
        else:
            self.entry_border.configure(bg=Theme.BORDER_RED)
        self._update_command_preview()

    def _browse_file(self):
        path = filedialog.askopenfilename(
            title="Select Obfuscated Python Script",
            filetypes=[("Python Files", "*.py"), ("All Files", "*.*")],
        )
        if path:
            self.target_path.set(path)
            self.output_dir.set(
                os.path.join(os.path.dirname(path), "dist_deobfuscated")
            )
            self._log(f"Loaded target: {path}")

    def _browse_output(self):
        folder = filedialog.askdirectory(title="Select Output Folder")
        if folder:
            self.output_dir.set(folder)

    def _browse_oneshot(self):
        path = filedialog.askopenfilename(
            title="Locate shot.py Script",
            filetypes=[("Python Scripts", "*.py"), ("Executables / All", "*.exe;*.*")],
        )
        if path:
            self.oneshot_path.set(path)

    def _update_command_preview(self):
        target = self.target_path.get().strip() or "<obfuscated_script.py>"
        out = self.output_dir.get().strip()
        if self.deobf_mode.get() == "full_pipeline":
            tool = self.oneshot_path.get().strip() or "shot.py"
            if tool.endswith(".py"):
                preview = f'python "{tool}" -o "{out}" "{target}"  -->  [AST FreeRenamer Restore]'
            else:
                preview = f'"{tool}" -o "{out}" "{target}"  -->  [AST FreeRenamer Restore]'
        else:
            preview = f'[AST FreeRenamer Restore] "{target}"  -->  "{out}"'

        self.cmd_box.configure(state="normal")
        self.cmd_box.delete("1.0", tk.END)
        self.cmd_box.insert("1.0", preview)
        self.cmd_box.configure(state="disabled")

    def _log(self, msg: str):
        self.log_box.configure(state="normal")
        self.log_box.insert(tk.END, msg + "\n")
        self.log_box.see(tk.END)
        self.log_box.configure(state="disabled")

    def _start_deobfuscation(self):
        target = self.target_path.get().strip()
        if not target or not os.path.exists(target):
            messagebox.showwarning(
                "Missing Target",
                "Please select a valid obfuscated .py file or build folder.",
                parent=self.root,
            )
            return

        self.run_btn.configure(
            state="disabled", text="DEOBFUSCATING...", bg=Theme.BORDER_INACTIVE
        )
        self._log("-" * 60)

        threading.Thread(
            target=self._run_pipeline, args=(target,), daemon=True
        ).start()

    def _find_pyarmor_runtime(self, base_dir: str) -> str | None:
        for entry in os.listdir(base_dir):
            full_path = os.path.join(base_dir, entry)
            if os.path.isdir(full_path) and entry.startswith("pyarmor_runtime"):
                for sub in os.listdir(full_path):
                    if sub.startswith("pyarmor_runtime") and sub.endswith((".pyd", ".so", ".dylib")):
                        return os.path.join(full_path, sub)
        return None

    def _run_ast_restore_on_file(self, src_py: str, dst_dir: str) -> int:
        with open(src_py, "r", encoding="utf-8", errors="replace") as f:
            raw_source = f.read()

        if "__pyarmor__" in raw_source and "b'PY" in raw_source:
            self.root.after(
                0,
                self._log,
                "WARNING: File still contains an encrypted __pyarmor__ payload. Run Full Unpack mode first.",
            )
            return 0

        try:
            clean_source, sym_map = restore_identifiers_in_source(raw_source)
        except SyntaxError as syn_err:
            self.root.after(
                0,
                self._log,
                f"AST parse skipped (decompiler syntax quirk on line {syn_err.lineno}); keeping {os.path.basename(src_py)} as-is.",
            )
            return 0

        if not sym_map:
            self.root.after(
                0,
                self._log,
                f"No _0x identifiers found; keeping {os.path.basename(src_py)} as-is.",
            )
            return 0

        base_name = os.path.splitext(os.path.basename(src_py))[0]
        for suffix in (".1shot.cdc", ".1shot"):
            if base_name.endswith(suffix):
                base_name = base_name[: -len(suffix)]
                break

        restored_path = os.path.join(dst_dir, f"{base_name}_restored.py")
        with open(restored_path, "w", encoding="utf-8") as f:
            f.write(clean_source + "\n")

        map_path = os.path.join(dst_dir, f"{base_name}_symbol_map.txt")
        with open(map_path, "w", encoding="utf-8") as f:
            for obf_name, clean_name in sym_map.items():
                f.write(f"{obf_name} -> {clean_name}\n")

        self.root.after(0, self._log, f"Restored {len(sym_map)} _0x identifiers -> {restored_path}")
        self.root.after(0, self._log, f"Saved symbol mapping -> {map_path}")
        return len(sym_map)

    def _run_pipeline(self, target: str):
        try:
            out_dir = self.output_dir.get().strip()
            os.makedirs(out_dir, exist_ok=True)

            if self.deobf_mode.get() == "ast_only":
                if not os.path.isfile(target):
                    raise ValueError("AST Restore Only mode requires a single .py file.")
                self._run_ast_restore_on_file(target, out_dir)
                self.root.after(0, self._log, f"DONE -> {out_dir}")
                self.root.after(
                    0,
                    lambda d=out_dir: messagebox.showinfo(
                        "Success", f"Deobfuscated output saved to:\n{d}", parent=self.root
                    ),
                )
                return

            tool = self.oneshot_path.get().strip()
            resolved_tool = tool if os.path.isfile(tool) else shutil.which(tool)
            if not resolved_tool:
                self.root.after(
                    0,
                    self._log,
                    "ERROR: 'shot.py' not found. Locate oneshot/shot.py under 'PyArmor Unpacker Path'.",
                )
                self.root.after(
                    0,
                    lambda: messagebox.showerror(
                        "Missing Unpacker",
                        "shot.py was not found.\n\n"
                        "Expand 'PyArmor Unpacker Path' and select oneshot/shot.py.",
                        parent=self.root,
                    ),
                )
                return

            target_dir = os.path.dirname(target) if os.path.isfile(target) else target
            runtime_bin = self._find_pyarmor_runtime(target_dir)

            if resolved_tool.endswith(".py"):
                cmd = [sys.executable, resolved_tool, target_dir, "-o", out_dir]
            else:
                cmd = [resolved_tool, target_dir, "-o", out_dir]

            if runtime_bin:
                cmd.extend(["-r", runtime_bin])
                self.root.after(0, self._log, f"Detected runtime binary: {runtime_bin}")

            self.root.after(0, self._log, "Step 1: Decrypting PyArmor v8/v9 container via shot.py...")
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            for line in proc.stdout:
                self.root.after(0, self._log, line.rstrip())
            proc.wait()

            self.root.after(0, self._log, "Step 2: Scanning unpacked output for FreeRenamer (_0x...) symbols...")
            unpacked_files = []
            for root_dir, _, files in os.walk(out_dir):
                for fname in files:
                    if fname.endswith((".1shot.cdc.py", ".1shot.py")):
                        unpacked_files.append(os.path.join(root_dir, fname))

            if not unpacked_files and proc.returncode != 0:
                self.root.after(
                    0,
                    lambda: messagebox.showerror(
                        "Unpack Failed",
                        "PyArmor unpacking exited with errors. Check the console output.",
                        parent=self.root,
                    ),
                )
                return

            if not unpacked_files:
                self.root.after(
                    0,
                    self._log,
                    "No .1shot.cdc.py / .1shot.py files produced (check .1shot.das disassembled bytecode).",
                )
            else:
                for py_file in unpacked_files:
                    self._run_ast_restore_on_file(py_file, os.path.dirname(py_file))

            self.root.after(0, self._log, f"DONE -> {out_dir}")
            self.root.after(
                0,
                lambda d=out_dir: messagebox.showinfo(
                    "Success", f"Deobfuscated output saved to:\n{d}", parent=self.root
                ),
            )

        except Exception as err:
            err_msg = str(err)
            self.root.after(0, self._log, f"Exception: {err_msg}")
            self.root.after(
                0,
                lambda m=err_msg: messagebox.showerror("Error", m, parent=self.root),
            )
        finally:
            self.root.after(
                0,
                lambda: self.run_btn.configure(
                    state="normal",
                    text="DEOBFUSCATE .PY FILE",
                    bg=Theme.ACCENT_GREEN,
                ),
            )


# ==============================================================================
# LAUNCHER HOME SCREEN & MAIN APPLICATION CONTROLLER
# ==============================================================================
class LauncherHomeView(tk.Frame):
    def __init__(self, parent, on_select_obf, on_select_deobf):
        super().__init__(parent, bg=Theme.BG_MAIN, padx=32, pady=24)
        self.on_select_obf = on_select_obf
        self.on_select_deobf = on_select_deobf
        self._build_ui()

    def _build_ui(self):
        # Top GitHub link + version & active runtime indicator
        top_bar = tk.Frame(self, bg=Theme.BG_MAIN)
        top_bar.pack(fill="x")

        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        tk.Label(
            top_bar,
            text=f"v{get_app_version()}  •  Active Runtime: Python {py_ver}",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")

        gh_link = tk.Label(
            top_bar,
            text="GitHub (@hlee100) ↗",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        gh_link.pack(side="right")
        gh_link.bind(
            "<Button-1>",
            lambda e: webbrowser.open_new("https://github.com/hlee100"),
        )
        gh_link.bind("<Enter>", lambda e: gh_link.configure(fg=Theme.ACCENT_BLUE))
        gh_link.bind("<Leave>", lambda e: gh_link.configure(fg=Theme.TEXT_MUTED))

        # Centered Hero Title
        center_box = tk.Frame(self, bg=Theme.BG_MAIN)
        center_box.pack(expand=True, fill="both")

        hero = tk.Frame(center_box, bg=Theme.BG_MAIN)
        hero.pack(pady=(24, 28))

        badge = tk.Label(
            hero,
            text="PY",
            bg=Theme.ACCENT_BLUE,
            fg="#1a191e",
            font=("Segoe UI", 16, "bold"),
            padx=12,
            pady=6,
        )
        badge.pack(pady=(0, 14))

        tk.Label(
            hero,
            text="PyFileObfuscatorToolkit",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_PRIMARY,
            font=("Segoe UI", 26, "bold"),
        ).pack()

        tk.Label(
            hero,
            text="Select a utility module to launch",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 11),
        ).pack(pady=(6, 0))

        # Two Option Cards with Python Compatibility Badges
        cards_frame = tk.Frame(center_box, bg=Theme.BG_MAIN)
        cards_frame.pack(fill="x", padx=20)

        self._create_option_card(
            parent=cards_frame,
            badge_text="OBF",
            badge_bg=Theme.ACCENT_BLUE,
            hover_border=Theme.ACCENT_BLUE,
            title="Launch Obfuscator",
            compat_text="Supported: Python 3.9 - 3.15 (Requires PyArmor 9.3.1+, max 32 KB)",
            subtitle="Encrypt Python scripts via PyArmor free tier + optional local AST identifier renaming",
            command=self.on_select_obf,
        ).pack(fill="x", pady=(0, 16))

        self._create_option_card(
            parent=cards_frame,
            badge_text="REV",
            badge_bg=Theme.ACCENT_GREEN,
            hover_border=Theme.ACCENT_GREEN,
            title="Launch Deobfuscator",
            compat_text="Supported: Python 3.7 - 3.13 (1shot Full Unpack) | Python 3.9+ (AST Restore Only)",
            subtitle="Unpack PyArmor v8/v9 containers via shot.py & restore scrambled _0x AST identifiers",
            command=self.on_select_deobf,
        ).pack(fill="x")

        # Footer Compatibility Note
        note_lbl = tk.Label(
            center_box,
            text="Note: Scripts obfuscated under Python 3.14-3.15 cannot be decompiled by pyarmor-1shot (max Python 3.13).",
            bg=Theme.BG_MAIN,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 8),
            wraplength=540,
            justify="center",
        )
        note_lbl.pack(pady=(20, 0))

    def _create_option_card(
        self,
        parent,
        badge_text: str,
        badge_bg: str,
        hover_border: str,
        title: str,
        compat_text: str,
        subtitle: str,
        command,
    ):
        border = tk.Frame(parent, bg=Theme.BORDER_INACTIVE, padx=1, pady=1, cursor="hand2")
        inner = tk.Frame(border, bg=Theme.BG_INPUT, padx=20, pady=18, cursor="hand2")
        inner.pack(fill="x")

        badge = tk.Label(
            inner,
            text=badge_text,
            bg=badge_bg,
            fg="#1a191e",
            font=("Segoe UI", 12, "bold"),
            width=5,
            pady=12,
            cursor="hand2",
        )
        badge.pack(side="left", padx=(0, 18))

        arrow_lbl = tk.Label(
            inner,
            text="→",
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 16, "bold"),
            cursor="hand2",
        )
        arrow_lbl.pack(side="right", padx=(10, 0))

        text_col = tk.Frame(inner, bg=Theme.BG_INPUT, cursor="hand2")
        text_col.pack(side="left", fill="x", expand=True)

        title_lbl = tk.Label(
            text_col,
            text=title,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_PRIMARY,
            font=("Segoe UI", 15, "bold"),
            anchor="w",
            cursor="hand2",
        )
        title_lbl.pack(fill="x")

        compat_lbl = tk.Label(
            text_col,
            text=compat_text,
            bg=Theme.BG_INPUT,
            fg=badge_bg,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
            cursor="hand2",
        )
        compat_lbl.pack(fill="x", pady=(2, 2))

        sub_lbl = tk.Label(
            text_col,
            text=subtitle,
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 9),
            anchor="w",
            justify="left",
            wraplength=410,
            cursor="hand2",
        )
        sub_lbl.pack(fill="x", pady=(2, 0))

        arrow_lbl = tk.Label(
            inner,
            text="→",
            bg=Theme.BG_INPUT,
            fg=Theme.TEXT_MUTED,
            font=("Segoe UI", 16, "bold"),
            cursor="hand2",
        )
        arrow_lbl.pack(side="right", padx=(10, 0))

        def on_enter(_e):
            border.configure(bg=hover_border)
            arrow_lbl.configure(fg=hover_border)

        def on_leave(_e):
            border.configure(bg=Theme.BORDER_INACTIVE)
            arrow_lbl.configure(fg=Theme.TEXT_MUTED)

        def on_click(_e):
            command()

        for widget in (
            border,
            inner,
            badge,
            text_col,
            title_lbl,
            compat_lbl,
            sub_lbl,
            arrow_lbl,
        ):
            widget.bind("<Enter>", on_enter)
            widget.bind("<Leave>", on_leave)
            widget.bind("<Button-1>", on_click)

        return border


class PyFileObfuscatorToolkitApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("PyFileObfuscatorToolkit")
        self.root.geometry("660x740")
        self.root.configure(bg=Theme.BG_MAIN)
        self.root.resizable(False, False)

        self.container = tk.Frame(self.root, bg=Theme.BG_MAIN)
        self.container.pack(fill="both", expand=True)

        self.home_view = LauncherHomeView(
            self.container,
            on_select_obf=self.show_obfuscator,
            on_select_deobf=self.show_deobfuscator,
        )
        self.obf_view = ObfuscatorView(
            self.container, self.root, on_back=self.show_home
        )
        self.deobf_view = DeobfuscatorView(
            self.container, self.root, on_back=self.show_home
        )

        self.show_home()

    def _hide_all(self):
        for view in (self.home_view, self.obf_view, self.deobf_view):
            view.pack_forget()

    def show_home(self):
        self._hide_all()
        self.root.title("PyFileObfuscatorToolkit")
        self.home_view.pack(fill="both", expand=True)

    def show_obfuscator(self):
        self._hide_all()
        self.root.title("PyFileObfuscatorToolkit — Obfuscator")
        self.obf_view.pack(fill="both", expand=True)

    def show_deobfuscator(self):
        self._hide_all()
        self.root.title("PyFileObfuscatorToolkit — Deobfuscator")
        self.deobf_view.pack(fill="both", expand=True)


def main():
    root = tk.Tk()
    app = PyFileObfuscatorToolkitApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()