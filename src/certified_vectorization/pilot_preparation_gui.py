"""Desktop tab for D: installation paths and task cards prepared before real users."""

import json
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from .cad_setup import (
    EXECUTABLES,
    ProgramLocation,
    ProgramSettings,
    default_search_roots,
    freecad_command,
    launch_program,
    load_programs,
    readiness,
    save_programs,
    scan_programs,
)
from .pilot import METHODS, TASKS
from .pilot_pack import asset_path, build_pack, load_pack, task_instructions


class PreparationPanel:
    """Shares the background worker; never treats a plan as a human measurement or compatibility result."""

    def __init__(self, owner: Any, tab: ttk.Frame, workspace: Path) -> None:
        """Reads settings inside the project; never launches or scans programs on its own."""
        self.owner, self.workspace = owner, workspace
        self.settings_path = workspace / "output/cad-programs.json"
        self.plan_path: Path | None = None
        self.plan: dict | None = None
        self.paths = {p: tk.StringVar() for p in EXECUTABLES}
        self.versions = {p: tk.StringVar() for p in EXECUTABLES}
        self.confirmed = {p: tk.BooleanVar(value=False) for p in EXECUTABLES}
        self.states = {p: tk.StringVar(value="No path selected.") for p in EXECUTABLES}
        self._loading = False
        self._saved_settings = self._snapshot()
        heading = ttk.Label(
            tab,
            text="1. Prepare the programs · 2. Start trials with the same targets",
            font=("Segoe UI", 12, "bold"),
        )
        heading.pack(anchor="w")
        ttk.Label(
            tab,
            text="You can install AutoCAD and SolidWorks on D: with your own license/access. A found file does not imply a license or import success. Verify the actual version and first launch yourself.",
            wraplength=1050,
        ).pack(anchor="w", pady=(6, 8))
        programs = ttk.Frame(tab)
        programs.pack(fill="x")
        programs.columnconfigure(1, weight=1)
        for row, product in enumerate(EXECUTABLES):
            ttk.Label(programs, text=product, width=12).grid(row=row * 2, column=0, sticky="w")
            ttk.Entry(programs, textvariable=self.paths[product]).grid(
                row=row * 2, column=1, sticky="ew", padx=5
            )
            owner._button(programs, "Select file", lambda p=product: self.pick(p)).grid(
                row=row * 2, column=2, padx=3
            )
            owner._button(programs, "Launch program", lambda p=product: self.launch(p)).grid(
                row=row * 2, column=3, padx=3
            )
            ttk.Entry(programs, textvariable=self.versions[product], width=14).grid(
                row=row * 2, column=4, padx=3
            )
            ttk.Checkbutton(
                programs,
                text="First launch done",
                variable=self.confirmed[product],
                command=self.refresh,
            ).grid(row=row * 2, column=5)
            ttk.Label(programs, textvariable=self.states[product]).grid(
                row=row * 2 + 1, column=1, columnspan=5, sticky="w", pady=(0, 7)
            )
            self.paths[product].trace_add("write", lambda *_, p=product: self._path_changed(p))
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=5)
        for label, command in [
            ("Find programs", self.scan),
            ("Save paths and versions", self.save),
            ("Save readiness report", self.export_readiness),
        ]:
            owner._button(bar, label, command).pack(side="left", padx=(0, 5))
        ttk.Label(
            tab,
            text="Enter the actual version from the program's About screen in the version box. Settings: "
            + str(self.settings_path),
            wraplength=1050,
        ).pack(anchor="w", pady=(0, 6))
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=5)
        for label, command in [
            ("Build three-case task pack", self.build),
            ("Open task plan", self.open_plan),
            ("Open pack guide", self.open_guide),
            ("Transfer task to pilot form", self.apply_task),
        ]:
            owner._button(bar, label, command).pack(side="left", padx=(0, 5))
        ttk.Label(
            tab,
            text="First stage: 18 import tasks. 54 planned tasks including profile and edit. No person assignment or result is created; the starting mode is training.",
            wraplength=1050,
        ).pack(anchor="w", pady=4)
        panes = ttk.Panedwindow(tab, orient="horizontal")
        panes.pack(fill="both", expand=True)
        left, right = ttk.Frame(panes), ttk.Frame(panes)
        panes.add(left, weight=1)
        panes.add(right, weight=1)
        self.tasks = ttk.Treeview(
            left, columns=("order", "program", "case", "task", "method"), show="headings", height=9
        )
        for key, label, width in [
            ("order", "Order", 40),
            ("program", "Program", 85),
            ("case", "Case", 90),
            ("task", "Task", 90),
            ("method", "Method", 100),
        ]:
            self.tasks.heading(key, text=label)
            self.tasks.column(key, width=width, stretch=True)
        scrollbar = ttk.Scrollbar(left, command=self.tasks.yview)
        self.tasks.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.tasks.pack(fill="both", expand=True)
        self.tasks.bind("<<TreeviewSelect>>", self.describe_task)
        self.details = tk.Text(right, wrap="word", height=9)
        details_scroll = ttk.Scrollbar(right, command=self.details.yview)
        self.details.configure(yscrollcommand=details_scroll.set)
        details_scroll.pack(side="right", fill="y")
        self.details.pack(fill="both", expand=True, padx=(6, 0))
        try:
            self.set_settings(load_programs(self.settings_path))
        except (ValueError, OSError) as error:
            self.details.insert(
                "1.0",
                f"Could not read saved program settings: {error}\nThe file is kept. You can reselect the paths and save them explicitly.",
            )

    def settings(self) -> ProgramSettings:
        """Converts widget values into a validatable record with no executable content."""
        return ProgramSettings(
            {
                p: ProgramLocation(
                    self.paths[p].get().strip(),
                    self.versions[p].get().strip(),
                    self.confirmed[p].get(),
                )
                for p in EXECUTABLES
            }
        )

    def _snapshot(self) -> tuple:
        """Compares unsaved path/version declarations without validation."""
        return tuple(
            (self.paths[p].get(), self.versions[p].get(), self.confirmed[p].get())
            for p in EXECUTABLES
        )

    @property
    def dirty(self) -> bool:
        """Ensures a warning on window close while program preparation is unsaved."""
        return self._snapshot() != self._saved_settings

    def set_settings(self, settings: ProgramSettings) -> None:
        """Does not accidentally clear the operator's earlier first-launch declaration while loading."""
        self._loading = True
        for product, location in settings.programs.items():
            self.paths[product].set(location.path)
            self.versions[product].set(location.version)
            self.confirmed[product].set(location.first_launch_confirmed)
        self._loading = False
        self._saved_settings = self._snapshot()
        self.refresh()
        if settings.programs["FreeCAD"].path:
            self.owner.freecad_path.set(freecad_command(settings))

    def _path_changed(self, product: str) -> None:
        """Prevents carrying over the previous version/first-launch confirmation when switching installations."""
        if not self._loading:
            self.confirmed[product].set(False)
            self.versions[product].set("")
            if product == "FreeCAD":
                self.owner.freecad_path.set(freecad_command(self.settings()))
            self.refresh()

    def refresh(self) -> None:
        """Shows only file existence and operator confirmation; makes no compatibility claim."""
        for product in EXECUTABLES:
            path = self.paths[product].get().strip()
            exists = bool(
                path and Path(path).is_file() and Path(path).name.casefold() == EXECUTABLES[product]
            )
            text = (
                "File found; awaiting first-launch/version confirmation."
                if exists
                else "Program path not found; install the program or use Select file."
            )
            if exists and self.confirmed[product].get() and self.versions[product].get().strip():
                text = "Operator confirmed the launch; actual task/compatibility not yet verified."
            self.states[product].set(text)

    def pick(self, product: str) -> None:
        """Selects the GUI program from the user's own installation, including D:."""
        path = filedialog.askopenfilename(
            parent=self.owner.window,
            title=f"{product}: select {EXECUTABLES[product]}",
            initialdir="D:/",
            filetypes=[("CAD program", "*.exe")],
        )
        if path:
            self.paths[product].set(path)

    def scan(self) -> None:
        """Performs a bounded background scan of known install roots; does not change filled-in paths."""

        def done(found: dict) -> None:
            for product, paths in found.items():
                if paths and not self.paths[product].get().strip():
                    self.paths[product].set(paths[-1])
            self.owner.status.set(
                "Bounded scan finished. Use Select file to point to installations that were not found."
            )
            self.details.delete("1.0", "end")
            self.details.insert("1.0", json.dumps(found, ensure_ascii=False, indent=2))

        self.owner.job(
            lambda: scan_programs(
                default_search_roots(self.workspace),
                cancel=self.owner.cancel_event,
                progress=self.owner.messages.put,
            ),
            done=done,
            cancellable=True,
        )

    def save(self) -> None:
        """Saves path/version declarations to the local settings file inside the project."""
        try:
            settings = self.settings()
            settings.validate()
            snapshot = self._snapshot()

            def done(_: Path) -> None:
                self._saved_settings = snapshot
                self.refresh()
                if self.paths["FreeCAD"].get().strip() == settings.programs["FreeCAD"].path:
                    self.owner.freecad_path.set(freecad_command(settings))

            self.owner.job(
                save_programs,
                settings,
                self.settings_path,
                done=done,
            )
        except ValueError as error:
            messagebox.showerror("Program settings", str(error), parent=self.owner.window)

    def export_readiness(self) -> None:
        """Writes the actual local file check to JSON with no success/human result."""
        from .pilot import atomic_text

        try:
            data = readiness(self.settings())
            path = filedialog.asksaveasfilename(
                parent=self.owner.window, defaultextension=".json", initialfile="cad-hazirlik.json"
            )
            if path:
                self.owner.job(
                    atomic_text,
                    path,
                    json.dumps(data, ensure_ascii=False, indent=2),
                    lambda p: json.loads(p.read_text(encoding="utf8")),
                )
        except (ValueError, OSError) as error:
            messagebox.showerror("Readiness report", str(error), parent=self.owner.window)

    def launch(self, product: str) -> None:
        """Opens the GUI only on an explicit button action; loads no document, macro or installer."""
        try:
            launch_program(product, self.paths[product].get().strip())
            self.owner.status.set(
                f"{product} launch requested. Check the first launch and the actual version inside the program."
            )
        except (ValueError, OSError) as error:
            messagebox.showerror("Could not launch program", str(error), parent=self.owner.window)

    def build(self) -> None:
        """Generates nine real CAD files from the same three saved cases in the background."""
        source = self.workspace / "examples/cad_product_validation"
        if not source.is_dir():
            selected = filedialog.askdirectory(
                parent=self.owner.window,
                title="Folder containing the circle, ring, mixed model.json cases",
            )
            if not selected:
                return
            source = Path(selected)
        target = filedialog.askdirectory(
            parent=self.owner.window, title="Output folder for the new task pack"
        )
        if target:
            self.owner.job(
                lambda: build_pack(
                    source, target, cancel=self.owner.cancel_event, progress=self.owner.messages.put
                ),
                done=self._built,
                cancellable=True,
            )

    def _built(self, path: Path) -> None:
        """Schedules loading of the worker-validated plan on the main event loop."""
        self.owner.job(load_pack, path, done=lambda data: self.set_plan(path, data))

    def open_plan(self) -> None:
        """Validates relative paths/hashes of a moved pack; keeps the previous plan."""
        path = filedialog.askopenfilename(
            parent=self.owner.window,
            title="Open the plan.json task plan",
            filetypes=[("Task plan", "*.json")],
        )
        if path:
            self.owner.job(load_pack, path, done=lambda data: self.set_plan(Path(path), data))

    def set_plan(self, path: Path, plan: dict) -> None:
        """Shows tasks without changing the observation count."""
        self.plan_path, self.plan = Path(path), plan
        self.tasks.delete(*self.tasks.get_children())
        for task in plan["tasks"]:
            self.tasks.insert(
                "",
                "end",
                iid=task["id"],
                values=(
                    task["order"],
                    task["product"],
                    plan["cases"][task["case"]]["label"],
                    TASKS[task["task"]],
                    METHODS[task["method"]],
                ),
            )
        self.tasks.selection_set(plan["tasks"][0]["id"])
        self.describe_task()
        self.owner.status.set(f"54 planned tasks loaded; no human result created. {path}")

    def selected_task(self) -> dict | None:
        """Returns the selected plan task; creates no automatic trial or success."""
        selected = self.tasks.selection()
        return (
            next((t for t in self.plan["tasks"] if t["id"] == selected[0]), None)
            if self.plan and selected
            else None
        )

    def describe_task(self, *_: Any) -> None:
        """Shows the equation/coefficient files and measurement scope for the selected task."""
        if (task := self.selected_task()) and self.plan is not None:
            case = self.plan["cases"][task["case"]]
            self.details.delete("1.0", "end")
            self.details.insert(
                "1.0",
                task_instructions(self.plan, task)
                + "\n\nCAD file: "
                + case["cad"][task["format"]]
                + "\nTarget coefficients: "
                + case["parameters"]
                + "\nAll equations, model/source previews and file links are available via Open pack guide.",
            )

    def apply_task(self) -> None:
        """Re-checks hashes in the worker and only then fills the measurement form."""
        task = self.selected_task()
        if task and self.plan_path:
            path, task_id = self.plan_path, task["id"]

            def done(plan: dict) -> None:
                selected = next(t for t in plan["tasks"] if t["id"] == task_id)
                self.owner.apply_planned_task(plan, selected, path, self.settings())

            self.owner.job(load_pack, path, done=done)

    def open_guide(self) -> None:
        """Checks pack hashes in the background so that modified HTML is never opened."""
        if self.plan_path:
            path = self.plan_path
            self.owner.job(
                load_pack,
                path,
                done=lambda _: webbrowser.open(asset_path(path, "index.html").as_uri()),
            )
