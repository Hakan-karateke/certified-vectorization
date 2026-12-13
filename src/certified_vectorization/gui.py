"""Tkinter workspace; runs analysis and save jobs in the background."""

import gc
import json
import queue
import tkinter as tk
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from tkinter import filedialog, messagebox, ttk
from typing import Any

import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
from PIL import Image, ImageOps

from .cad_geometry import CadOptions
from .curves import equation
from .export import ExportOptions, equation_report, export_result, make_figure
from .fitting import AnalysisCancelled
from .imaging import normalize_image
from .models import AnalysisConfig, AnalysisResult
from .pipeline import analyze
from .project import choose_candidate, load_project, save_project

FAMILIES = {
    "Automatic mixed model": "auto",
    "Exact pixel boundary": "exact",
    "Polygon simplification": "polygon",
    "Circle": "circle",
    "Ellipse": "ellipse",
    "Cubic Bézier": "bezier",
    "Cubic B-spline": "bspline",
    "Mixed with conic arcs": "mixed",
    "Corner-aware mixed": "adaptive",
    "Closed Fourier series": "fourier",
    "Contact-preserving polygon": "topology",
    "Minimum-edge polygon (proven)": "minlink",
    "Minimum-piece line + arc (proven)": "linearc",
}
SEARCHES = {"Deterministic candidate graph": "deterministic", "Budgeted simulated annealing": "annealing"}
CERTIFICATES = {
    "Try to certify the selected model": "selected",
    "Certified result required": "strict",
    "Numerical measurement only": "off",
}
PREFERENCES = {"Balanced": "balanced", "Simpler": "simple", "Higher accuracy": "accurate"}
VIEWS = {
    "Overlay comparison": "overlay",
    "Source image": "source",
    "Normalized image": "normalized",
    "Reference boundary": "reference",
    "Mathematical model": "model",
    "Error distribution": "error",
}


class AnalysisWindow:
    """Manages the single-worker, cancellable desktop analysis and reopen workflow.

    Widgets are accessed only on the main thread. Worker results are published
    atomically via poll; cancellation/failure leaves the last successful project unchanged.
    """

    def __init__(self, root: tk.Tk) -> None:
        """Builds the window and initial state; does not start a local analysis."""
        self.root = root
        self.result: AnalysisResult | None = None
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.future: Future | None = None
        self.operation = ""
        self.cancel_event = Event()
        self.messages: queue.Queue[str] = queue.Queue()
        self.canvas: FigureCanvasTkAgg | None = None
        self.toolbar: NavigationToolbar2Tk | None = None
        self.closed = False
        self.image = tk.StringVar()
        self.threshold = tk.StringVar(value="127")
        self.padding = tk.StringVar(value="20")
        self.tolerance = tk.StringVar(value="2")
        self.family = tk.StringVar(value="Automatic mixed model")
        self.preference = tk.StringVar(value="Balanced")
        self.degree = tk.StringVar(value="Off")
        self.spacing = tk.StringVar(value="1")
        self.embed = tk.BooleanVar(value=False)
        self.search = tk.StringVar(value="Deterministic candidate graph")
        self.certificate = tk.StringVar(value="Try to certify the selected model")
        self.search_budget = tk.StringVar(value="20")
        self.seed = tk.StringVar(value="20261015")
        self.workers = tk.StringVar(value="1")
        self.view = tk.StringVar(value="Overlay comparison")
        self.status = tk.StringVar(value="Open an image, review preprocessing and compute the model.")
        self.controls = []
        root.title("Certified Vectorization · Research workspace")
        initial_width = min(1380, root.winfo_screenwidth() - 60)
        initial_height = min(900, root.winfo_screenheight() - 100)
        root.geometry(f"{initial_width}x{initial_height}")
        root.minsize(1000, 650)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TButton", padding=(10, 6))
        style.configure("Title.TLabel", font=("Segoe UI", 21, "bold"), foreground="#173b52")
        style.configure("Hint.TLabel", foreground="#526476")
        style.configure("Treeview", rowheight=26)
        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Certified Vectorization", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            frame,
            text="Local geometric analysis  /  source pixel units  /  measured error and model complexity",
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(2, 12))
        top = ttk.Frame(frame)
        top.pack(fill="x", pady=(0, 12))
        ttk.Entry(top, textvariable=self.image).pack(side="left", fill="x", expand=True)
        for label, command in [
            ("Open image", self.choose_image),
            ("Open project", self.open_project),
            ("Save project", self.save_project_dialog),
        ]:
            button = ttk.Button(top, text=label, command=command)
            button.pack(side="left", padx=(8, 0))
            self.controls.append(button)
        panes = ttk.Panedwindow(frame, orient="horizontal")
        panes.pack(fill="both", expand=True)
        sidehost = ttk.Frame(panes, width=310)
        sidecanvas = tk.Canvas(
            sidehost,
            width=286,
            highlightthickness=0,
            background=style.lookup("TFrame", "background"),
        )
        sidescroll = ttk.Scrollbar(sidehost, orient="vertical", command=sidecanvas.yview)
        sidecanvas.configure(yscrollcommand=sidescroll.set)
        sidescroll.pack(side="right", fill="y")
        sidecanvas.pack(side="left", fill="both", expand=True)
        sidebar = ttk.Frame(sidecanvas, padding=(0, 0, 12, 0))
        sidewindow = sidecanvas.create_window((0, 0), window=sidebar, anchor="nw")
        sidebar.bind(
            "<Configure>", lambda _: sidecanvas.configure(scrollregion=sidecanvas.bbox("all"))
        )
        sidecanvas.bind(
            "<Configure>", lambda event: sidecanvas.itemconfigure(sidewindow, width=event.width)
        )

        def scroll_sidebar(event: tk.Event) -> None:
            """Routes mouse-wheel events over the settings panel to scrolling."""
            if str(event.widget).startswith(str(sidehost)):
                sidecanvas.yview_scroll(-int(event.delta / 120), "units")

        root.bind("<MouseWheel>", scroll_sidebar, add="+")
        content = ttk.Frame(panes)
        panes.add(sidehost, weight=0)
        panes.add(content, weight=1)
        ttk.Label(sidebar, text="Analysis settings", font=("Segoe UI", 12, "bold")).pack(
            anchor="w", pady=(0, 8)
        )
        for label, var, values in [
            ("Black threshold (0..254)", self.threshold, None),
            ("Padding (units)", self.padding, None),
            ("Geometric error tolerance ε (units)", self.tolerance, None),
            ("Model family", self.family, list(FAMILIES)),
            ("Simplicity / accuracy preference", self.preference, list(PREFERENCES)),
            ("Maximum measurement spacing (units)", self.spacing, None),
            ("Exploration: implicit polynomial degree", self.degree, ["Off", *map(str, range(2, 13))]),
            ("Search strategy", self.search, list(SEARCHES)),
            ("Annealing candidate budget (4..100)", self.search_budget, None),
            ("Random seed", self.seed, None),
            ("CPU evaluation workers", self.workers, ["1", "2", "4", "8"]),
            ("Error and topology certificate", self.certificate, list(CERTIFICATES)),
        ]:
            ttk.Label(sidebar, text=label).pack(anchor="w", pady=(5, 2))
            widget = (
                ttk.Combobox(sidebar, textvariable=var, values=values, state="readonly")
                if values
                else ttk.Entry(sidebar, textvariable=var)
            )
            widget.pack(fill="x")
        ttk.Checkbutton(sidebar, text="Embed source image in project", variable=self.embed).pack(
            anchor="w", pady=9
        )
        self.preview_button = ttk.Button(
            sidebar, text="Preprocessing preview", command=self.preview_preprocessing
        )
        self.preview_button.pack(fill="x", pady=3)
        self.run_button = ttk.Button(sidebar, text="Compute models", command=self.run)
        self.run_button.pack(fill="x", pady=3)
        self.cancel_button = ttk.Button(
            sidebar, text="Cancel", command=self.cancel, state="disabled"
        )
        self.cancel_button.pack(fill="x", pady=3)
        self.save_button = ttk.Button(
            sidebar, text="Export PDF · PNG · JPEG · SVG", command=self.save, state="disabled"
        )
        self.save_button.pack(fill="x", pady=3)
        self.cad_button = ttk.Button(
            sidebar, text="CAD: STEP · IGES · DXF", command=self.save_cad, state="disabled"
        )
        self.cad_button.pack(fill="x", pady=3)
        pilot_button = ttk.Button(
            sidebar, text="Research · three-CAD pilot", command=self.open_pilot
        )
        pilot_button.pack(fill="x", pady=3)
        self.controls.append(pilot_button)
        ttk.Button(
            sidebar, text="Run validation dataset", command=self.run_benchmark
        ).pack(fill="x", pady=3)
        ttk.Button(
            sidebar, text="Complex data · 40 × 4 tolerance sweep", command=self.run_stress
        ).pack(fill="x", pady=3)
        ttk.Label(
            sidebar,
            text="ε=0: exact pixel boundary.\n\nApproximate models are evaluated by measured distance and a computed upper bound. Curve topology is checked on a controlled polygon.\n\nThick strokes yield their area boundary. Centerline extraction and optional morphology are not available in this version.",
            wraplength=280,
            style="Hint.TLabel",
        ).pack(anchor="w", pady=14)
        self.notebook = ttk.Notebook(content)
        self.notebook.pack(fill="both", expand=True)
        chart = ttk.Frame(self.notebook)
        candidates_tab = ttk.Frame(self.notebook, padding=8)
        parts_tab = ttk.Frame(self.notebook, padding=8)
        report_tab = ttk.Frame(self.notebook)
        self.notebook.add(chart, text="Visual workspace")
        self.notebook.add(candidates_tab, text="Candidate comparison")
        self.notebook.add(parts_tab, text="Pieces and equations")
        self.notebook.add(report_tab, text="Academic report")
        viewbar = ttk.Frame(chart, padding=6)
        viewbar.pack(fill="x")
        ttk.Label(viewbar, text="View").pack(side="left", padx=(0, 8))
        combo = ttk.Combobox(
            viewbar, textvariable=self.view, values=list(VIEWS), state="readonly", width=30
        )
        combo.pack(side="left")
        combo.bind("<<ComboboxSelected>>", lambda _: self.draw())
        self.preview = ttk.Frame(chart)
        self.preview.pack(fill="both", expand=True)
        self.candidate_tree = ttk.Treeview(
            candidates_tab,
            columns=("id", "pieces", "bits", "upper", "rms", "topology", "pareto", "accept"),
            show="headings",
            height=13,
        )
        for key, label, width in [
            ("id", "Candidate", 130),
            ("pieces", "Piece", 60),
            ("bits", "Bits", 80),
            ("upper", "H upper bound", 90),
            ("rms", "RMS", 80),
            ("topology", "Topology*", 85),
            ("pareto", "Pareto", 65),
            ("accept", "Status", 65),
        ]:
            self.candidate_tree.heading(key, text=label)
            self.candidate_tree.column(key, width=width, stretch=True)
        self.candidate_tree.pack(fill="both", expand=True)
        self.candidate_tree.bind("<<TreeviewSelect>>", self.inspect_candidate)
        self.candidate_tree.bind("<Double-1>", lambda _: self.use_candidate())
        ttk.Button(
            candidates_tab, text="Use selected accepted model", command=self.use_candidate
        ).pack(anchor="w", pady=8)
        self.candidate_detail = tk.Text(
            candidates_tab, height=10, wrap="word", font=("Consolas", 10)
        )
        self.candidate_detail.pack(fill="x")
        ttk.Label(
            candidates_tab,
            text="* Passed: controlled polygon. Proof: analytic topology sufficient conditions hold. The error certificate is reported separately.",
            wraplength=850,
            style="Hint.TLabel",
        ).pack(anchor="w", pady=4)
        self.piece_tree = ttk.Treeview(
            parts_tab,
            columns=("index", "kind", "boundary", "interval", "error"),
            show="headings",
            height=8,
        )
        for key, label in [
            ("index", "Piece"),
            ("kind", "Kind"),
            ("boundary", "Boundary / component"),
            ("interval", "Parameter interval"),
            ("error", "Ring H upper"),
        ]:
            self.piece_tree.heading(key, text=label)
            self.piece_tree.column(key, width=130)
        scrollbar = ttk.Scrollbar(parts_tab, command=self.piece_tree.yview)
        self.piece_tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.piece_tree.pack(fill="both", expand=True)
        self.piece_tree.bind("<<TreeviewSelect>>", self.inspect_piece)
        self.piece_detail = tk.Text(parts_tab, height=13, wrap="word", font=("Consolas", 10))
        self.piece_detail.pack(fill="x", pady=8)
        self.text = tk.Text(report_tab, wrap="word", font=("Consolas", 10))
        scroll = ttk.Scrollbar(report_tab, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(fill="both", expand=True)
        self.progress = ttk.Progressbar(frame, mode="indeterminate")
        self.progress.pack(fill="x", pady=(10, 4))
        ttk.Label(frame, textvariable=self.status, wraplength=1250).pack(anchor="w")

    def config(self) -> AnalysisConfig:
        """Takes a single validated analysis snapshot of the widget values."""
        return AnalysisConfig(
            threshold=int(self.threshold.get()),
            padding=int(self.padding.get()),
            tolerance=float(self.tolerance.get()),
            degree=None if self.degree.get() == "Off" else int(self.degree.get()),
            family=FAMILIES[self.family.get()],
            preference=PREFERENCES[self.preference.get()],
            evaluation_spacing=float(self.spacing.get()),
            embed_input=self.embed.get(),
            search_strategy=SEARCHES[self.search.get()],
            search_budget=int(self.search_budget.get()),
            random_seed=int(self.seed.get()),
            evaluation_workers=int(self.workers.get()),
            certificate_mode=CERTIFICATES[self.certificate.get()],
        )

    def choose_image(self) -> None:
        """Selects a local raster file; the source path is independent of the project model."""
        path = filedialog.askopenfilename(
            filetypes=[
                ("Raster images", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp"),
                ("All files", "*"),
            ]
        )
        if path:
            self.image.set(path)
            self.preview_preprocessing()

    def start_job(self, operation: str, function: Any, *args: Any, **kwargs: Any) -> None:
        """Submits a single job; widget and result changes are left to the main loop."""
        if self.future is not None:
            return
        self.operation = operation
        self.cancel_event = Event()
        self.future = self.executor.submit(function, *args, **kwargs)
        self.run_button.configure(state="disabled")
        self.preview_button.configure(state="disabled")
        self.save_button.configure(state="disabled")
        self.cad_button.configure(state="disabled")
        for button in self.controls:
            button.configure(state="disabled")
        self.cancel_button.configure(
            state="normal" if operation in {"analyze", "benchmark", "select"} else "disabled"
        )
        self.progress.start(12)
        self.status.set("Operation in progress…")
        self.root.after(80, self.poll)

    def run(self) -> None:
        """Starts the analysis; long computations do not block the Tk thread."""
        if self.future is not None:
            return
        try:
            config = self.config()
            if not self.image.get().strip():
                raise ValueError("Open an image first.")
            # start_job creates its own event; the worker must receive the same event.
            self.start_job("analyze", self._analyze_job, Path(self.image.get()), config)
        except ValueError as error:
            messagebox.showerror("Invalid setting", str(error))

    def _analyze_job(self, path: Path, config: AnalysisConfig) -> AnalysisResult:
        """Reports progress from the worker only through the queue; never touches widgets."""
        return analyze(path, config, cancel=self.cancel_event, progress=self.messages.put)

    def preview_preprocessing(self) -> None:
        """Shows the source and normalized threshold images side by side before analysis."""
        if self.future is not None or not self.image.get():
            return
        try:
            config = self.config()
        except ValueError as error:
            messagebox.showerror("Invalid setting", str(error))
            return
        path = self.image.get()

        def work():
            """Completes file reading and preprocessing in the background."""
            mask, metadata = normalize_image(
                path, config.threshold, config.padding, config.working_size or None
            )
            with Image.open(path) as source:
                rgba = ImageOps.exif_transpose(source).convert("RGBA")
                image = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert(
                    "RGB"
                )
            return image, mask, metadata

        self.start_job("preview", work)

    def open_project(self) -> None:
        """Opens a saved model without refitting; a moved source is reported."""
        if self.future is not None:
            return
        path = filedialog.askopenfilename(filetypes=[("Certified Vectorization project", "*.json")])
        if path:
            self.start_job("load", load_project, path)

    def save_project_dialog(self) -> None:
        """Saves a validated project to the user-selected JSON target."""
        if self.result is None or self.future is not None:
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("Project JSON", "*.json")]
        )
        if path:
            self.start_job("project_save", save_project, self.result, path)

    def cancel(self) -> None:
        """Sets the cancel event; the last successful result is kept."""
        self.cancel_event.set()
        self.status.set("Cancellation requested; waiting for the running numerical step to finish…")

    def poll(self) -> None:
        """Drains the worker queue; publishes a completed result in one step."""
        if self.closed or self.future is None:
            return
        while True:
            try:
                self.status.set(self.messages.get_nowait())
            except queue.Empty:
                break
        if not self.future.done():
            self.root.after(80, self.poll)
            return
        future, self.future = self.future, None
        self.progress.stop()
        self.run_button.configure(state="normal")
        self.preview_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        for button in self.controls:
            button.configure(state="normal")
        try:
            value = future.result()
            if self.cancel_event.is_set() and self.operation in {"analyze", "benchmark"}:
                raise AnalysisCancelled("Operation cancelled; the previous model is kept.")
            if self.operation in {"analyze", "load", "select"}:
                self.set_result(value)
            elif self.operation == "preview":
                image, mask, metadata = value
                fig = Figure(figsize=(10, 5), dpi=110, layout="tight")
                a, b = fig.subplots(1, 2)
                a.imshow(image)
                a.set_title("Source · EXIF-corrected")
                a.set_axis_off()
                b.imshow(np.where(mask, 0, 255), cmap="gray", vmin=0, vmax=255)
                b.set_title("Normalized · threshold + nearest")
                b.set_axis_off()
                self.show_figure(fig)
                self.notebook.select(0)
                self.status.set(
                    f"Preview: {metadata['foreground_pixels']} black pixels. No geometry-altering morphology was applied."
                )
            else:
                self.status.set(f"Files generated and verified by reopening: {value}")
        except AnalysisCancelled as error:
            self.status.set(str(error))
        except Exception as error:
            self.status.set("Operation failed; the previous result is still available.")
            messagebox.showerror("Operation could not be completed", str(error))
        self.save_button.configure(state="normal" if self.result else "disabled")
        self.cad_button.configure(state="normal" if self.result else "disabled")

    def set_result(self, result: AnalysisResult) -> None:
        """Refreshes the successful project, candidates and piece list on screen."""
        self.result = result
        self.save_button.configure(state="normal")
        self.cad_button.configure(state="normal")
        cfg = result.config
        self.threshold.set(str(cfg.threshold))
        self.padding.set(str(cfg.padding))
        self.tolerance.set(str(cfg.tolerance))
        self.family.set(next(k for k, v in FAMILIES.items() if v == cfg.family))
        self.preference.set(next(k for k, v in PREFERENCES.items() if v == cfg.preference))
        self.spacing.set(str(cfg.evaluation_spacing))
        self.degree.set(str(cfg.degree) if cfg.degree else "Off")
        self.embed.set(cfg.embed_input)
        self.search.set(next(k for k, v in SEARCHES.items() if v == cfg.search_strategy))
        self.certificate.set(next(k for k, v in CERTIFICATES.items() if v == cfg.certificate_mode))
        self.search_budget.set(str(cfg.search_budget))
        self.seed.set(str(cfg.random_seed))
        self.workers.set(str(cfg.evaluation_workers))
        self.image.set(result.provenance.get("source_path", ""))
        self.candidate_tree.delete(*self.candidate_tree.get_children())
        for c in result.candidates:
            upper = c.metrics.get("hausdorff_upper_bound")
            rms = c.metrics.get("rms")
            topology = c.metrics.get("topology", {}).get("preserved", False)
            self.candidate_tree.insert(
                "",
                "end",
                iid=c.id,
                values=(
                    c.id,
                    len(c.pieces),
                    c.complexity.get("score_bits", "-"),
                    f"{upper:.5g}" if upper is not None else "-",
                    f"{rms:.5g}" if rms is not None else "-",
                    "Proof"
                    if c.metrics.get("topology", {}).get("analytic_isotopy_proven")
                    else "Passed*"
                    if topology or c.family == "exact"
                    else "Rejected",
                    "Yes" if c.pareto else "-",
                    "Accepted" if c.accepted else "Rejected",
                ),
            )
        self.candidate_tree.selection_set(result.selected_id)
        self.refresh_model()
        warnings = result.provenance.get("load_warnings", [])
        self.status.set(
            f"{result.selected_id} · {len(result.selected.pieces)} pieces · H upper={result.selected.metrics['hausdorff_upper_bound']:.5g} · "
            f"{result.metrics['outer_count']} components / {result.metrics['hole_count']} holes. "
            f"Certificate: {result.selected.metrics.get('certification', {}).get('status', 'off')}. "
            + " ".join(warnings)
        )

    def refresh_model(self) -> None:
        """Refreshes the equations and drawing of the selected candidate in the same project."""
        if self.result is None:
            return
        self.text.delete("1.0", "end")
        self.text.insert("1.0", equation_report(self.result))
        self.piece_tree.delete(*self.piece_tree.get_children())
        for i, p in enumerate(self.result.selected.pieces):
            self.piece_tree.insert(
                "",
                "end",
                iid=str(i),
                values=(
                    i + 1,
                    p.kind,
                    f"{p.boundary_id} / {p.component_id}",
                    f"[{p.interval[0]:.6g}, {p.interval[1]:.6g}]",
                    f"{p.errors.get('hausdorff_upper_bound', 0):.5g}",
                ),
            )
        self.draw()

    def show_figure(self, figure: Figure) -> None:
        """Releases old canvas resources and places the new figure in the Tk area."""
        if self.canvas:
            # Figure.clear notifies the toolbar; clearing while the buttons still
            # exist avoids invalid widget references in Tk.
            self.canvas.figure.clear()
        if self.toolbar:
            self.toolbar.destroy()
        if self.canvas:
            self.canvas.get_tk_widget().destroy()
        self.canvas = FigureCanvasTkAgg(figure, master=self.preview)
        self.toolbar = NavigationToolbar2Tk(self.canvas, self.preview, pack_toolbar=False)
        self.toolbar.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.draw()
        # Not leaving Tk PhotoImage cycles to the next numerical worker's garbage
        # collector ensures image resources are released on the main thread.
        gc.collect()

    def draw(self, selected_piece: int | None = None) -> None:
        """Draws the saved coefficients in the selected view; performs no fitting."""
        if self.result:
            self.show_figure(
                make_figure(self.result, view=VIEWS[self.view.get()], selected_piece=selected_piece)
            )

    def inspect_candidate(self, _event: Any = None) -> None:
        """Shows the candidate's acceptance/rejection reasons and all metrics."""
        if not self.result or not self.candidate_tree.selection():
            return
        c = next(c for c in self.result.candidates if c.id == self.candidate_tree.selection()[0])
        self.candidate_detail.delete("1.0", "end")
        self.candidate_detail.insert(
            "1.0",
            json.dumps(
                {
                    "id": c.id,
                    "rejection_reasons": c.reasons,
                    "complexity": c.complexity,
                    "metrics": c.metrics,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )

    def use_candidate(self) -> None:
        """Re-measures the saved candidate in the background; certification does not block the UI."""
        if not self.result or not self.candidate_tree.selection() or self.future is not None:
            return
        candidate_id = self.candidate_tree.selection()[0]
        candidate = next(c for c in self.result.candidates if c.id == candidate_id)
        if not candidate.accepted:
            messagebox.showinfo("Candidate cannot be selected", "A rejected model cannot be selected.")
            return
        result = self.result

        def work() -> AnalysisResult:
            """Validates the selection without changing the previous result or widgets."""
            updated = choose_candidate(result, candidate_id)
            return replace(
                updated,
                provenance={
                    **updated.provenance,
                    "selection_reason": "User selected an accepted candidate from the comparison table.",
                },
            )

        self.start_job("select", work)

    def inspect_piece(self, _event: Any = None) -> None:
        """Shows the piece equation/interval and highlights it in orange on the figure."""
        if not self.result or not self.piece_tree.selection():
            return
        index = int(self.piece_tree.selection()[0])
        p = self.result.selected.pieces[index]
        self.piece_detail.delete("1.0", "end")
        self.piece_detail.insert(
            "1.0", equation(p) + "\n\n" + json.dumps(p.__dict__, ensure_ascii=False, indent=2)
        )
        self.draw(index)

    def save(self) -> None:
        """Opens the options dialog for the four real output formats and the project."""
        if self.result is None or self.future is not None:
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("Export options")
        dialog.geometry("510x660")
        dialog.transient(self.root)
        box = ttk.Frame(dialog, padding=20)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="Formats and rendering", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        formats = {
            k: tk.BooleanVar(value=True) for k in ("pdf", "png", "jpeg", "svg", "json", "txt")
        }
        row = ttk.Frame(box)
        row.pack(fill="x", pady=12)
        for k, v in formats.items():
            ttk.Checkbutton(row, text=k.upper(), variable=v).pack(side="left")
        size = tk.StringVar(value="1600")
        dpi = tk.StringVar(value="160")
        quality = tk.StringVar(value="95")
        orient = tk.StringVar(value="Portrait")
        background = tk.StringVar(value="white")
        for label, var in [
            ("Square output side (pixels)", size),
            ("DPI", dpi),
            ("JPEG quality (1..100)", quality),
        ]:
            ttk.Label(box, text=label).pack(anchor="w", pady=(7, 2))
            ttk.Entry(box, textvariable=var).pack(fill="x")
        ttk.Label(box, text="A4 orientation").pack(anchor="w", pady=(7, 2))
        ttk.Combobox(box, textvariable=orient, values=["Portrait", "Landscape"], state="readonly").pack(
            fill="x"
        )
        ttk.Label(box, text="Background (JPEG is always opaque)").pack(anchor="w", pady=(7, 2))
        ttk.Combobox(
            box, textvariable=background, values=["white", "#f4f6fa"], state="readonly"
        ).pack(fill="x")
        flags = {
            "annotated": tk.BooleanVar(value=True),
            "transparent": tk.BooleanVar(value=False),
            "grid": tk.BooleanVar(value=True),
            "axes": tk.BooleanVar(value=True),
            "legend": tk.BooleanVar(value=True),
        }
        for k, label in [
            ("annotated", "Annotated academic output (off: clean figure)"),
            ("transparent", "PNG/SVG transparent background"),
            ("grid", "Grid"),
            ("axes", "Axes"),
            ("legend", "Legend"),
        ]:
            ttk.Checkbutton(box, text=label, variable=flags[k]).pack(anchor="w", pady=2)

        def confirm():
            """Validates the choices, asks for the target folder and starts the save job."""
            try:
                options = ExportOptions(
                    pixel_size=int(size.get()),
                    dpi=int(dpi.get()),
                    quality=int(quality.get()),
                    background=background.get(),
                    orientation="portrait" if orient.get() == "Portrait" else "landscape",
                    **{k: v.get() for k, v in flags.items()},
                )
                selected = [k for k, v in formats.items() if v.get()]
                if not selected:
                    raise ValueError("Select at least one format.")
                directory = filedialog.askdirectory(parent=dialog, title="Output folder")
                if not directory:
                    return
                names = {
                    "pdf": "a4.pdf",
                    "png": "reconstruction.png",
                    "jpeg": "reconstruction.jpg",
                    "svg": "reconstruction.svg",
                    "json": "model.json",
                    "txt": "equations.txt",
                }
                if any(
                    (Path(directory) / names[k]).exists() for k in selected
                ) and not messagebox.askyesno(
                    "Files will be replaced",
                    "Replace selected files with the same names?",
                    parent=dialog,
                ):
                    return
                dialog.destroy()
                self.start_job(
                    "export",
                    export_result,
                    self.result,
                    directory,
                    formats=selected,
                    options=options,
                )
            except ValueError as error:
                messagebox.showerror("Invalid output setting", str(error), parent=dialog)

        ttk.Button(box, text="Save selected outputs", command=confirm).pack(fill="x", pady=15)

    def save_cad(self) -> None:
        """Selects CAD unit/scale and the three formats on the desktop and exports in the background."""
        if self.result is None or self.future is not None:
            return
        from .cad import available_formats

        support = available_formats()
        defaults = getattr(self, "cad_defaults", CadOptions())
        dialog = tk.Toplevel(self.root)
        dialog.title("CAD export · STEP / IGES / DXF")
        dialog.geometry("610x650")
        dialog.transient(self.root)
        box = ttk.Frame(dialog, padding=20)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="Editable CAD geometry", font=("Segoe UI", 14, "bold")).pack(
            anchor="w"
        )
        variables = {}
        for kind, label in [
            ("step", "STEP · planar faces with holes"),
            ("iges", "IGES · planar faces with holes"),
            ("dxf", "DXF · native lines, conics and parametric splines"),
        ]:
            variables[kind] = tk.BooleanVar(value=support[kind])
            ttk.Checkbutton(
                box,
                text=label,
                variable=variables[kind],
                state="normal" if support[kind] else "disabled",
            ).pack(anchor="w", pady=4)
        if not all(support.values()):
            ttk.Label(
                box,
                text="Run install_cad_windows.cmd to add missing CAD support.",
                wraplength=560,
            ).pack(anchor="w", pady=5)
        unit = tk.StringVar(value=defaults.unit)
        scale = tk.StringVar(value=str(defaults.scale))
        tolerance = tk.StringVar(value=str(defaults.tolerance))
        approximate = tk.BooleanVar(value=defaults.allow_approximation)
        ttk.Label(box, text="Physical output unit").pack(anchor="w", pady=(12, 3))
        ttk.Combobox(box, textvariable=unit, values=["mm", "cm", "m", "in"], state="readonly").pack(
            fill="x"
        )
        for label, var in [
            ("1 working coordinate = how many output units?", scale),
            ("CAD export tolerance (in the selected output unit)", tolerance),
        ]:
            ttk.Label(box, text=label).pack(anchor="w", pady=(10, 3))
            ttk.Entry(box, textvariable=var).pack(fill="x")
        extent = tk.StringVar()

        def update_extent(*_):
            """Keeps the physical meaning of the scale mapping visible before computing."""
            try:
                extent.set(
                    f"1 working unit = {float(scale.get()):g} {unit.get()}. The scale is a user-assigned mapping; no physical calibration is inferred from the image."
                )
            except ValueError:
                extent.set("Enter a valid CAD scale.")

        scale.trace_add("write", update_extent)
        unit.trace_add("write", update_extent)
        update_extent()
        ttk.Label(box, textvariable=extent, wraplength=560).pack(anchor="w", pady=12)
        ttk.Checkbutton(
            box,
            text="Allow controlled line approximation for curves such as Fourier",
            variable=approximate,
        ).pack(anchor="w", pady=6)
        ttk.Label(
            box,
            text="Each CAD file is accompanied by a .cad.json record with equations, coefficients/intervals, topology and export checks. Geometric parameters are transferred; no CAD-program-specific dimension/constraint history is created.",
            wraplength=560,
        ).pack(anchor="w", pady=8)

        def confirm():
            """Validates concrete CAD settings; asks for overwrite confirmation for existing files."""
            try:
                options = CadOptions(
                    unit.get(), float(scale.get()), float(tolerance.get()), approximate.get()
                )
                formats = [k for k, var in variables.items() if var.get()]
                if not formats:
                    raise ValueError("Select at least one installed CAD format.")
                directory = filedialog.askdirectory(parent=dialog, title="CAD output folder")
                if not directory:
                    return
                targets = [
                    Path(directory) / f"reconstruction.{k}{suffix}"
                    for k in formats
                    for suffix in ("", ".cad.json")
                ]
                if any(p.exists() for p in targets) and not messagebox.askyesno(
                    "CAD files will be replaced",
                    "Replace the selected CAD files and mapping records?",
                    parent=dialog,
                ):
                    return
                self.cad_defaults = options
                dialog.destroy()
                self.start_job(
                    "export",
                    export_result,
                    self.result,
                    directory,
                    formats=formats,
                    options=ExportOptions(cad=options),
                )
            except ValueError as error:
                messagebox.showerror("Invalid CAD setting", str(error), parent=dialog)

        ttk.Button(box, text="Save selected CAD formats", command=confirm).pack(
            fill="x", pady=12
        )

    def open_pilot(self) -> None:
        """Opens the separate research/pilot workspace with a snapshot of the current model."""
        if self.future is not None:
            return
        from .pilot_gui import PilotWindow

        current = getattr(self, "pilot_window", None)
        if current is not None and not current.closed:
            current.window.lift()
            return
        self.pilot_window = PilotWindow(self.root, self.result)

    def run_benchmark(self) -> None:
        """Generates the analytic dataset and real comparisons without needing a terminal."""
        if self.future is not None:
            return
        directory = filedialog.askdirectory(title="Validation data/results folder")
        if directory:
            from .benchmark import run_benchmark

            self.start_job(
                "benchmark",
                lambda: run_benchmark(
                    directory, cancel=self.cancel_event, progress=self.messages.put
                ),
            )

    def run_stress(self) -> None:
        """Sweeps the selected manifest at ε=1,2,3,5; keeps the background and cancellation contract."""
        if self.future is not None:
            return
        manifest = filedialog.askopenfilename(
            title="Complex data manifest", filetypes=[("JSON manifest", "*.json")]
        )
        if not manifest:
            return
        directory = filedialog.askdirectory(title="Separate folder for sweep results")
        if directory:
            from .stress import run_grid

            self.start_job(
                "benchmark",
                lambda: run_grid(
                    manifest, directory, cancel=self.cancel_event, progress=self.messages.put
                ),
            )

    def close(self) -> None:
        """Requests cancellation, drops pending jobs and closes the Tk window."""
        pilot = getattr(self, "pilot_window", None)
        if pilot is not None and not pilot.closed:
            if (
                pilot.dirty
                or pilot.form_dirty
                or pilot.preparation.dirty
                or pilot.future is not None
            ):
                pilot.window.lift()
                self.status.set("Save the pilot study and close the pilot window first.")
                return
            pilot.close(force=True)
        self.closed = True
        self.cancel_event.set()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


def main() -> None:
    """Opens the offline desktop application."""
    root = tk.Tk()
    AnalysisWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
