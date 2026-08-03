"""Tkinter forms: the pre-record run form and the post-record review dialog.

One window holds every field, pre-filled from the sticky defaults, so a run
that differs from the last one by a single variable costs a single edit.
"""

import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .brightness import format_summary, frame_metrics
from .schema import (
    BED_TYPES,
    DEPTH_PRESETS_FT,
    GLARE_LEVELS,
    LIGHT_ANGLES,
    ORTHO_PRESETS,
    RUN_QUALITY,
    suggest_glare,
)

MUTED = "#7a7a7a"
PAD = {"padx": 4, "pady": 2}


def _to_bool(value):
    return str(value).strip().upper() in {"TRUE", "1", "YES"}


class RunForm:
    """Pre-record form. show() returns a dict of choices, or None if cancelled."""

    def __init__(self, cameras, defaults, run_id, recent_descriptions=(), last_run=None):
        self.cameras = cameras
        self.defaults = defaults
        self.run_id = run_id
        self.recent_descriptions = list(recent_descriptions)
        self.last_run = last_run
        self.result = None

        self.vars = {}
        self.hints = {}          # field -> hint label showing when it was set
        self.entries = {}        # field -> widget, for styling and enable/disable
        self.camera_vars = {}    # camera name -> {field: var}
        self.camera_widgets = {}
        self.preview_metrics = {}
        self.glare_touched = set()

        self.root = tk.Tk()
        self.root.title(f"Record Run — {run_id}")
        self.root.minsize(940, 640)

        style = ttk.Style(self.root)
        style.configure("Inherited.TEntry", foreground=MUTED)
        style.configure("Inherited.TCombobox", foreground=MUTED)
        style.configure("Hint.TLabel", foreground=MUTED)
        style.configure("Section.TLabelframe.Label", font=("TkDefaultFont", 10, "bold"))

        # field -> (normal style, inherited style), so sticky highlighting works
        # for both plain entries and editable comboboxes.
        self.field_styles = {}

        self._build()

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------

    def _build(self):
        outer = ttk.Frame(self.root, padding=8)
        outer.pack(fill="both", expand=True)

        self._build_toolbar(outer)

        middle = ttk.Frame(outer)
        middle.pack(fill="x")
        middle.columnconfigure(0, weight=1)
        middle.columnconfigure(1, weight=1)
        self._build_flow(middle)
        self._build_optics(middle)

        self._build_obstacles(outer)
        self._build_cameras(outer)
        self._build_notes(outer)
        self._build_actions(outer)

    def _build_toolbar(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="Repeat last run", command=self._repeat_last).pack(side="left")
        ttk.Button(
            bar, text="Repeat + toggle seeding", command=self._repeat_toggle_seeding
        ).pack(side="left", padx=4)
        ttk.Button(bar, text="Clear", command=self._clear).pack(side="left")
        ttk.Label(bar, text=f"  {self.run_id}", style="Hint.TLabel").pack(side="right")

    def _section(self, parent, title, **grid):
        frame = ttk.LabelFrame(parent, text=title, padding=6, style="Section.TLabelframe")
        if grid:
            frame.grid(sticky="nsew", **grid, **PAD)
        else:
            frame.pack(fill="x", pady=3)
        return frame

    def _build_flow(self, parent):
        frame = self._section(parent, "Flow & bed", row=0, column=0)

        self._entry(frame, 0, "Discharge", "discharge_cfs", "cfs")
        self._entry(
            frame, 1, "Water depth", "water_depth_ft", "ft", presets=DEPTH_PRESETS_FT
        )
        self._check(frame, 2, "varying depth", "depth_varying", indent=True)
        self._entry(frame, 3, "Water temp", "water_temp_c", "°C")

        self.vars["bed_type"] = tk.StringVar(value=BED_TYPES[0])
        row = ttk.Frame(frame)
        row.grid(row=4, column=0, columnspan=4, sticky="w", **PAD)
        ttk.Label(row, text="Bed", width=12).pack(side="left")
        for bed in BED_TYPES:
            ttk.Radiobutton(
                row, text=bed.capitalize(), value=bed, variable=self.vars["bed_type"]
            ).pack(side="left")

        self.vars["seeding"] = tk.BooleanVar(value=False)
        row = ttk.Frame(frame)
        row.grid(row=5, column=0, columnspan=4, sticky="w", **PAD)
        ttk.Label(row, text="Seeding", width=12).pack(side="left")
        ttk.Radiobutton(row, text="Off", value=False, variable=self.vars["seeding"]).pack(side="left")
        ttk.Radiobutton(row, text="On", value=True, variable=self.vars["seeding"]).pack(side="left")

        self._entry(frame, 6, "  └ material", "seeding_material", "", width=16)

    def _build_optics(self, parent):
        frame = self._section(parent, "Optics & weather", row=0, column=1)

        self.vars["added_light"] = tk.BooleanVar(value=False)
        row = ttk.Frame(frame)
        row.grid(row=0, column=0, columnspan=4, sticky="w", **PAD)
        ttk.Label(row, text="Added light", width=12).pack(side="left")
        for text, value in (("No", False), ("Yes", True)):
            ttk.Radiobutton(
                row, text=text, value=value, variable=self.vars["added_light"],
                command=self._sync_light_angle,
            ).pack(side="left")

        self.vars["light_angle"] = tk.StringVar()
        ttk.Label(frame, text="  └ angle").grid(row=1, column=0, sticky="w", **PAD)
        self.light_angle_box = ttk.Combobox(
            frame, textvariable=self.vars["light_angle"], values=LIGHT_ANGLES,
            width=8, state="disabled",
        )
        self.light_angle_box.grid(row=1, column=1, sticky="w", **PAD)

        self._check(frame, 2, "IR light", "ir_light")
        self._entry(frame, 3, "Lighting notes", "lighting_notes", "", width=22)

        row = ttk.Frame(frame)
        row.grid(row=4, column=0, columnspan=4, sticky="w", **PAD)
        ttk.Label(row, text="Weather", width=12).pack(side="left")
        for field in ("rain", "wind", "cloudy"):
            self.vars[field] = tk.BooleanVar(value=False)
            ttk.Checkbutton(row, text=field.capitalize(), variable=self.vars[field]).pack(side="left")

    def _build_obstacles(self, parent):
        frame = self._section(parent, "Obstacles")

        for index, (key, label, dim_key, dim_label, station_key) in enumerate([
            ("obstacle_abutment", "Abutment", "abutment_width_ft", "width",
             "abutment_station_ft"),
            ("obstacle_pier", "Bridge pier", "pier_diameter_ft", "diameter",
             "pier_station_ft"),
        ]):
            self.vars[key] = tk.BooleanVar(value=False)
            ttk.Checkbutton(
                frame, text=label, variable=self.vars[key], width=14,
                command=self._sync_obstacles,
            ).grid(row=index, column=0, sticky="w", **PAD)

            self._entry(frame, index, dim_label, dim_key, "ft", column=1, width=8)
            self._entry(frame, index, "station", station_key, "ft", column=5, width=8)

        ttk.Label(
            frame,
            text="Dimensions are remembered even while the obstacle is unchecked.",
            style="Hint.TLabel",
        ).grid(row=2, column=0, columnspan=9, sticky="w", **PAD)

    def _build_cameras(self, parent):
        frame = self._section(parent, "Cameras")

        headers = ["", "Camera", "Ortho", "Pitch", "Yaw", "Glare", "", "Measured"]
        for column, text in enumerate(headers):
            ttk.Label(frame, text=text, style="Hint.TLabel").grid(
                row=0, column=column, sticky="w", **PAD
            )

        for index, camera in enumerate(self.cameras, start=1):
            self._build_camera_row(frame, index, camera)

        footer = ttk.Frame(frame)
        footer.grid(row=len(self.cameras) + 1, column=0, columnspan=9, sticky="w", pady=(6, 0))
        ttk.Label(footer, text="Duration").pack(side="left", padx=(4, 4))
        self.vars["duration_s"] = tk.StringVar(value="60")
        entry = ttk.Entry(footer, textvariable=self.vars["duration_s"], width=6)
        entry.pack(side="left")
        self.entries["duration_s"] = entry
        ttk.Label(footer, text="s").pack(side="left", padx=(2, 12))

        self.preview_button = ttk.Button(footer, text="Preview all", command=self._preview_all)
        self.preview_button.pack(side="left")
        self.preview_status = ttk.Label(footer, text="", style="Hint.TLabel")
        self.preview_status.pack(side="left", padx=8)

        self._apply_sticky("duration_s", entry)

    def _build_camera_row(self, frame, row, camera):
        name = camera.name
        fields = {}

        fields["enabled"] = tk.BooleanVar(value=True)
        ttk.Checkbutton(frame, variable=fields["enabled"]).grid(row=row, column=0, **PAD)

        label = name if camera.is_network else f"{name}  (manual)"
        ttk.Label(frame, text=label, width=26).grid(row=row, column=1, sticky="w", **PAD)

        if camera.is_network:
            fields["ortho_preset"] = tk.StringVar()
            combo = ttk.Combobox(
                frame, textvariable=fields["ortho_preset"],
                values=sorted(ORTHO_PRESETS), width=4,
            )
            combo.grid(row=row, column=2, **PAD)
            combo.bind(
                "<<ComboboxSelected>>", lambda _event, n=name: self._apply_ortho(n)
            )

            for column, key in ((3, "pitch"), (4, "yaw")):
                fields[key] = tk.StringVar()
                entry = ttk.Entry(frame, textvariable=fields[key], width=6)
                entry.grid(row=row, column=column, **PAD)
                self.entries[f"{name}:{key}"] = entry
        else:
            ttk.Label(frame, text="—", style="Hint.TLabel").grid(row=row, column=2, **PAD)
            fields["clock_offset_s"] = tk.StringVar(value="0")
            entry = ttk.Entry(frame, textvariable=fields["clock_offset_s"], width=6)
            entry.grid(row=row, column=3, **PAD)
            self.entries[f"{name}:clock_offset_s"] = entry
            ttk.Label(frame, text="offset s", style="Hint.TLabel").grid(
                row=row, column=4, sticky="w", **PAD
            )

        fields["glare"] = tk.StringVar(value="none")
        glare_box = ttk.Combobox(
            frame, textvariable=fields["glare"], values=GLARE_LEVELS,
            width=8, state="readonly",
        )
        glare_box.grid(row=row, column=5, **PAD)
        glare_box.bind(
            "<<ComboboxSelected>>", lambda _event, n=name: self.glare_touched.add(n)
        )

        fields["glare_on_lens"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(frame, text="on lens", variable=fields["glare_on_lens"]).grid(
            row=row, column=6, sticky="w", **PAD
        )

        measured = ttk.Label(frame, text="", style="Hint.TLabel", width=30)
        measured.grid(row=row, column=7, sticky="w", **PAD)

        self.camera_vars[name] = fields
        self.camera_widgets[name] = {"measured": measured, "glare": glare_box}

        for key in ("enabled", "ortho_preset", "pitch", "yaw", "clock_offset_s"):
            if key in fields:
                self._apply_sticky(
                    key, self.entries.get(f"{name}:{key}"), var=fields[key], camera=name
                )

    def _build_notes(self, parent):
        frame = self._section(parent, "Notes")

        self.vars["run_quality"] = tk.StringVar(value="good")
        row = ttk.Frame(frame)
        row.grid(row=0, column=0, columnspan=4, sticky="w", **PAD)
        ttk.Label(row, text="Run quality", width=12).pack(side="left")
        for quality in RUN_QUALITY:
            ttk.Radiobutton(
                row, text=quality.capitalize(), value=quality,
                variable=self.vars["run_quality"],
            ).pack(side="left")

        ttk.Label(frame, text="Description").grid(row=1, column=0, sticky="w", **PAD)
        self.vars["description"] = tk.StringVar()
        combo = ttk.Combobox(
            frame, textvariable=self.vars["description"],
            values=self.recent_descriptions, width=78,
        )
        combo.grid(row=1, column=1, columnspan=3, sticky="we", **PAD)
        ttk.Label(
            frame,
            text="Blank each run on purpose. Pick a recent one from the dropdown to reuse it.",
            style="Hint.TLabel",
        ).grid(row=2, column=1, columnspan=3, sticky="w", **PAD)

    def _build_actions(self, parent):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Cancel", command=self._cancel).pack(side="right")
        ttk.Button(row, text="RECORD", command=self._submit).pack(side="right", padx=6)

    # ------------------------------------------------------------------
    # small widget helpers
    # ------------------------------------------------------------------

    def _entry(self, parent, row, label, key, unit, column=0, width=10, presets=None):
        """A labelled field. With `presets` it becomes an editable dropdown."""
        ttk.Label(parent, text=label).grid(row=row, column=column, sticky="w", **PAD)
        var = tk.StringVar()
        self.vars[key] = var

        if presets:
            entry = ttk.Combobox(parent, textvariable=var, values=list(presets), width=width - 2)
            self.field_styles[key] = ("TCombobox", "Inherited.TCombobox")
        else:
            entry = ttk.Entry(parent, textvariable=var, width=width)
            self.field_styles[key] = ("TEntry", "Inherited.TEntry")

        entry.grid(row=row, column=column + 1, sticky="w", **PAD)
        self.entries[key] = entry
        if unit:
            ttk.Label(parent, text=unit, style="Hint.TLabel").grid(
                row=row, column=column + 2, sticky="w"
            )
        hint = ttk.Label(parent, text="", style="Hint.TLabel")
        hint.grid(row=row, column=column + 3, sticky="w", **PAD)
        self.hints[key] = hint
        self._apply_sticky(key, entry)
        return entry

    def _check(self, parent, row, label, key, indent=False):
        var = tk.BooleanVar(value=False)
        self.vars[key] = var
        text = f"  └ {label}" if indent else label
        ttk.Checkbutton(parent, text=text, variable=var).grid(
            row=row, column=0, columnspan=3, sticky="w", **PAD
        )
        self._apply_sticky(key, None, var=var)
        return var

    def _apply_sticky(self, key, widget, var=None, camera=None):
        """Pre-fill from the defaults store and mark the value as inherited.

        Inherited text entries render muted with the date they were set, so a
        dimension carried over from weeks ago cannot pass for something typed
        today. Touching the field restores normal styling.
        """
        var = var or self.vars.get(key)
        if var is None:
            return

        value, when = self.defaults.get(key, camera=camera)
        if value is None or value == "":
            return

        if isinstance(var, tk.BooleanVar):
            var.set(_to_bool(value))
            return

        var.set(str(value))
        if widget is not None:
            _, inherited = self.field_styles.get(key, ("TEntry", "Inherited.TEntry"))
            widget.configure(style=inherited)
            hint = self.hints.get(key)
            if hint is not None and when:
                hint.configure(text=f"set {when}")
            var.trace_add("write", lambda *_a: self._mark_fresh(key, widget))

    def _mark_fresh(self, key, widget):
        normal, _ = self.field_styles.get(key, ("TEntry", "Inherited.TEntry"))
        try:
            widget.configure(style=normal)
        except tk.TclError:
            return
        hint = self.hints.get(key)
        if hint is not None:
            hint.configure(text="")

    def _sync_light_angle(self):
        state = "normal" if self.vars["added_light"].get() else "disabled"
        self.light_angle_box.configure(state=state)
        if state == "disabled":
            self.vars["light_angle"].set("")

    def _sync_obstacles(self):
        """Grey out dimensions for unchecked obstacles without clearing them."""
        for flag, keys in (
            ("obstacle_abutment", ("abutment_width_ft", "abutment_station_ft")),
            ("obstacle_pier", ("pier_diameter_ft", "pier_station_ft")),
        ):
            state = "normal" if self.vars[flag].get() else "disabled"
            for key in keys:
                self.entries[key].configure(state=state)

    def _apply_ortho(self, camera_name):
        preset = self.camera_vars[camera_name]["ortho_preset"].get().strip().upper()
        if preset in ORTHO_PRESETS:
            pitch, yaw = ORTHO_PRESETS[preset]
            self.camera_vars[camera_name]["pitch"].set(str(pitch))
            self.camera_vars[camera_name]["yaw"].set(str(yaw))

    # ------------------------------------------------------------------
    # toolbar actions
    # ------------------------------------------------------------------

    def _repeat_last(self, toggle_seeding=False):
        if not self.last_run:
            messagebox.showinfo("Repeat last run", "No previous run found.")
            return
        for key, var in self.vars.items():
            if key in ("description", "run_quality"):
                continue
            if key not in self.last_run:
                continue
            value = self.last_run[key]
            var.set(_to_bool(value) if isinstance(var, tk.BooleanVar) else value)

        if toggle_seeding:
            self.vars["seeding"].set(not self.vars["seeding"].get())
        self.vars["description"].set("" if toggle_seeding else self.last_run.get("description", ""))
        self._sync_light_angle()
        self._sync_obstacles()

    def _repeat_toggle_seeding(self):
        self._repeat_last(toggle_seeding=True)

    def _clear(self):
        for key, var in self.vars.items():
            if isinstance(var, tk.BooleanVar):
                var.set(False)
            elif key == "bed_type":
                var.set(BED_TYPES[0])
            elif key == "run_quality":
                var.set("good")
            elif key == "duration_s":
                var.set("60")
            else:
                var.set("")
        self._sync_light_angle()
        self._sync_obstacles()

    # ------------------------------------------------------------------
    # preview
    # ------------------------------------------------------------------

    def _preview_all(self):
        selected = [
            camera for camera in self.cameras
            if camera.is_network and self.camera_vars[camera.name]["enabled"].get()
        ]
        if not selected:
            messagebox.showinfo("Preview", "No network cameras selected.")
            return

        from .recorder import ffmpeg_path

        self.preview_button.configure(state="disabled")
        self.preview_status.configure(text="opening live preview…")

        preview = LivePreview(selected, ffmpeg_path(), self.root)
        preview.show()

        # When the preview window is closed, apply metrics to the form.
        for camera_name, m in preview.final_metrics.items():
            self._show_preview(camera_name, m, None)
        self._preview_done()

    def _show_preview(self, camera_name, metrics, error):
        widgets = self.camera_widgets[camera_name]
        if error:
            widgets["measured"].configure(text=f"⚠ {error[:40]}")
            return

        if metrics is None:
            return

        self.preview_metrics[camera_name] = metrics
        suggested = suggest_glare(metrics["clipped_highlight_pct"])
        text = format_summary(metrics)
        if suggested and suggested != "none":
            text += f"  → {suggested}"
        widgets["measured"].configure(text=text)

        # Only auto-fill glare the user has not set by hand.
        if camera_name not in self.glare_touched and suggested:
            self.camera_vars[camera_name]["glare"].set(suggested)

    def _preview_done(self):
        self.preview_button.configure(state="normal")
        self.preview_status.configure(text="")

    # ------------------------------------------------------------------
    # submit
    # ------------------------------------------------------------------

    def _validate(self):
        errors = []

        duration = self.vars["duration_s"].get().strip()
        if not duration.isdigit() or int(duration) <= 0:
            errors.append("Duration must be a whole number of seconds.")

        for key, label in (
            ("discharge_cfs", "Discharge"),
            ("water_depth_ft", "Water depth"),
        ):
            if not self.vars[key].get().strip():
                errors.append(f"{label} is required.")

        numeric = ["discharge_cfs", "water_depth_ft", "water_temp_c"]
        if self.vars["obstacle_abutment"].get():
            numeric += ["abutment_width_ft", "abutment_station_ft"]
            if not self.vars["abutment_width_ft"].get().strip():
                errors.append("Abutment is checked but has no width.")
        if self.vars["obstacle_pier"].get():
            numeric += ["pier_diameter_ft", "pier_station_ft"]
            if not self.vars["pier_diameter_ft"].get().strip():
                errors.append("Bridge pier is checked but has no diameter.")

        for key in numeric:
            value = self.vars[key].get().strip()
            if value:
                try:
                    float(value)
                except ValueError:
                    errors.append(f"{key} must be a number (got '{value}').")

        if self.vars["added_light"].get() and not self.vars["light_angle"].get().strip():
            errors.append("Added light is on but no angle is set.")

        enabled = [n for n, f in self.camera_vars.items() if f["enabled"].get()]
        if not enabled:
            errors.append("Select at least one camera.")

        for name in enabled:
            fields = self.camera_vars[name]
            for key in ("pitch", "yaw"):
                if key in fields and fields[key].get().strip():
                    try:
                        float(fields[key].get())
                    except ValueError:
                        errors.append(f"{name}: {key} must be a number.")

        return errors

    def _submit(self):
        errors = self._validate()
        if errors:
            messagebox.showerror("Check the form", "\n".join(f"• {e}" for e in errors))
            return

        run = {key: var.get() for key, var in self.vars.items()}
        run["duration_s"] = int(run["duration_s"])

        cameras = []
        for camera in self.cameras:
            fields = self.camera_vars[camera.name]
            if not fields["enabled"].get():
                continue
            row = {key: var.get() for key, var in fields.items() if key != "enabled"}
            row["camera"] = camera.name
            row["enabled"] = True
            row["preview_metrics"] = self.preview_metrics.get(camera.name, {})
            cameras.append((camera, row))

        self.result = {"run": run, "cameras": cameras}
        self.root.destroy()

    def _cancel(self):
        self.result = None
        self.root.destroy()

    def show(self):
        self._sync_light_angle()
        self._sync_obstacles()
        self.root.protocol("WM_DELETE_WINDOW", self._cancel)
        self.root.mainloop()
        return self.result


class LiveMonitor:
    """Live view of every camera while the run records.

    Each recording ffmpeg process overwrites one small PNG a couple of times a
    second; this window just re-reads those files on a timer. Nothing here
    touches the cameras or the recording processes, so a slow or wedged window
    cannot affect what gets written to disk.
    """

    REFRESH_MS = 400

    def __init__(self, cameras, preview_paths, duration, is_running):
        self.preview_paths = preview_paths
        self.duration = duration
        self.is_running = is_running
        self.images = {}  # keep references or Tk garbage-collects the images
        self.started = time.monotonic()

        self.root = tk.Tk()
        self.root.title("Recording…")

        style = ttk.Style(self.root)
        style.configure("Hint.TLabel", foreground=MUTED)

        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        self.status = ttk.Label(outer, text="", font=("TkDefaultFont", 12, "bold"))
        self.status.pack(anchor="w")

        grid = ttk.Frame(outer)
        grid.pack(fill="both", expand=True, pady=(8, 0))

        self.panels = {}
        for index, camera in enumerate(cameras):
            column = index % 2
            row = index // 2
            panel = ttk.LabelFrame(grid, text=camera.name, padding=4)
            panel.grid(row=row, column=column, sticky="nsew", padx=4, pady=4)

            image_label = ttk.Label(
                panel, text="waiting for first frame…", style="Hint.TLabel",
                anchor="center", width=40,
            )
            image_label.pack(fill="both", expand=True)
            self.panels[camera.name] = image_label

        ttk.Label(
            outer,
            text="Closing this window does not stop the recording.",
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(8, 0))

    def _tick(self):
        elapsed = time.monotonic() - self.started
        remaining = max(0, self.duration - elapsed)

        for name, path in self.preview_paths.items():
            self._refresh_panel(name, path)

        if not self.is_running():
            self.status.configure(text="Finishing up…")
            self.root.after(300, self.root.destroy)
            return

        self.status.configure(text=f"Recording — {remaining:.0f}s remaining")
        self.root.after(self.REFRESH_MS, self._tick)

    def _refresh_panel(self, name, path):
        label = self.panels.get(name)
        if label is None or not path.exists():
            return
        try:
            image = tk.PhotoImage(file=str(path))
        except tk.TclError:
            # Caught the file mid-write. The next tick gets a whole one.
            return
        self.images[name] = image
        label.configure(image=image, text="")

    def show(self):
        # No WM_DELETE override: closing the window is allowed and simply stops
        # the display. The recording threads are untouched.
        self.root.after(self.REFRESH_MS, self._tick)
        self.root.mainloop()


class LivePreview:
    """Continuous live feed window for adjusting camera positioning.

    Launches one ffmpeg process per camera that streams frames into a temp PNG.
    The window refreshes those images on a timer until the user closes it.
    Closing kills all ffmpeg processes and optionally returns brightness metrics
    from the last captured frame.
    """

    REFRESH_MS = 500

    def __init__(self, cameras, ffmpeg_exe, parent):
        self.cameras = cameras
        self.ffmpeg_exe = ffmpeg_exe
        self.parent = parent
        self.processes = {}   # camera name -> subprocess.Popen
        self.temp_paths = {}  # camera name -> Path
        self.images = {}      # keep Tk PhotoImage refs alive
        self.final_metrics = {}

        import tempfile
        self._temp_dir = Path(tempfile.mkdtemp(prefix="axisvideo-livepreview-"))

    def _start_streams(self):
        """Start an ffmpeg process per camera that overwrites a PNG continuously."""
        _no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for camera in self.cameras:
            png_path = self._temp_dir / f"{camera.name}.png"
            self.temp_paths[camera.name] = png_path

            try:
                url = camera.resolved_url()
            except Exception:
                continue

            cmd = [
                self.ffmpeg_exe,
                "-rtsp_transport", "tcp",
                "-i", url,
                "-filter:v", f"fps={camera.preview_fps},scale={camera.preview_width}:-2",
                "-f", "image2",
                "-update", "1",
                "-y",
                str(png_path),
            ]
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=_no_window,
                )
                self.processes[camera.name] = proc
            except FileNotFoundError:
                pass

    def _stop_streams(self):
        """Kill all ffmpeg preview processes."""
        for proc in self.processes.values():
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass
        self.processes.clear()

        import shutil
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    def _tick(self):
        for camera in self.cameras:
            name = camera.name
            path = self.temp_paths.get(name)
            label = self.panels.get(name)
            if not path or not label or not path.exists():
                continue
            try:
                image = tk.PhotoImage(file=str(path), master=self.root)
            except tk.TclError:
                continue
            self.images[name] = image
            label.configure(image=image, text="")

        self.root.after(self.REFRESH_MS, self._tick)

    def _on_close(self):
        """Capture final brightness metrics, then close."""
        try:
            from .brightness import frame_metrics
            import cv2
            for camera in self.cameras:
                path = self.temp_paths.get(camera.name)
                if path and path.exists():
                    frame = cv2.imread(str(path))
                    if frame is not None:
                        self.final_metrics[camera.name] = frame_metrics(
                            frame, camera.roi_box()
                        )
        except Exception:
            pass

        self._stop_streams()
        self.root.destroy()

    def show(self):
        """Open the preview window. Blocks until closed. Returns metrics dict."""
        self.root = tk.Toplevel(self.parent)
        self.root.title("Live Preview — close when positioning is correct")
        self.root.minsize(540, 360)

        style = ttk.Style(self.root)
        style.configure("Hint.TLabel", foreground=MUTED)

        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text="Adjust camera positioning. Close this window when ready.",
            font=("TkDefaultFont", 11, "bold"),
        ).pack(anchor="w")

        grid = ttk.Frame(outer)
        grid.pack(fill="both", expand=True, pady=(8, 0))

        self.panels = {}
        for idx, camera in enumerate(self.cameras):
            col = idx % 2
            row = idx // 2
            panel = ttk.LabelFrame(grid, text=camera.name, padding=4)
            panel.grid(row=row, column=col, sticky="nsew", padx=4, pady=4)
            grid.columnconfigure(col, weight=1)
            grid.rowconfigure(row, weight=1)

            img_label = ttk.Label(
                panel, text="connecting…", style="Hint.TLabel",
                anchor="center", width=40,
            )
            img_label.pack(fill="both", expand=True)
            self.panels[camera.name] = img_label

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._start_streams()
        self.root.after(self.REFRESH_MS, self._tick)
        self.root.wait_window()

        return self.final_metrics


class PostRunDialog:
    """Review what was actually captured, then keep or discard the run."""

    def __init__(self, run_id, clip_rows, description, run_quality="good"):
        self.clip_rows = clip_rows
        self.result = None

        self.root = tk.Tk()
        self.root.title(f"Run complete — {run_id}")
        self.root.minsize(720, 300)

        style = ttk.Style(self.root)
        style.configure("Hint.TLabel", foreground=MUTED)

        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        frame = ttk.LabelFrame(outer, text="Captured", padding=6)
        frame.pack(fill="x")

        for column, text in enumerate(["Camera", "Status", "Measured", "Glare"]):
            ttk.Label(frame, text=text, style="Hint.TLabel").grid(
                row=0, column=column, sticky="w", **PAD
            )

        self.glare_vars = {}
        for index, clip in enumerate(clip_rows, start=1):
            name = clip["camera"]
            ttk.Label(frame, text=name, width=26).grid(row=index, column=0, sticky="w", **PAD)

            status = clip.get("status", "")
            marker = {"ok": "✓", "manual": "—", "failed": "✗"}.get(status, "")
            label = ttk.Label(frame, text=f"{marker} {status}", width=12)
            label.grid(row=index, column=1, sticky="w", **PAD)

            if clip.get("luma_mean") not in (None, ""):
                measured = (
                    f"luma {float(clip['luma_mean']):5.1f}   "
                    f"clip {float(clip.get('clipped_highlight_pct') or 0):4.1f}%   "
                    f"drift {float(clip.get('luma_drift') or 0):4.1f}"
                )
            else:
                measured = clip.get("error", "") or "—"
            ttk.Label(frame, text=measured, style="Hint.TLabel", width=42).grid(
                row=index, column=2, sticky="w", **PAD
            )

            var = tk.StringVar(value=clip.get("glare") or "none")
            self.glare_vars[name] = var
            ttk.Combobox(
                frame, textvariable=var, values=GLARE_LEVELS, width=8, state="readonly"
            ).grid(row=index, column=3, **PAD)

        notes = ttk.Frame(outer)
        notes.pack(fill="x", pady=(8, 0))

        self.quality_var = tk.StringVar(value=run_quality)
        row = ttk.Frame(notes)
        row.pack(fill="x")
        ttk.Label(row, text="Run quality", width=12).pack(side="left")
        for quality in RUN_QUALITY:
            ttk.Radiobutton(
                row, text=quality.capitalize(), value=quality, variable=self.quality_var
            ).pack(side="left")

        row = ttk.Frame(notes)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="Description", width=12).pack(side="left")
        self.description_var = tk.StringVar(value=description)
        ttk.Entry(row, textvariable=self.description_var, width=72).pack(
            side="left", fill="x", expand=True
        )

        actions = ttk.Frame(outer)
        actions.pack(fill="x", pady=(12, 0))
        # Named "Delete" rather than "Discard" so it is not confused with the
        # 'discard' run-quality label, which keeps the row and the footage.
        ttk.Button(actions, text="Delete run & files", command=self._discard).pack(side="left")
        ttk.Label(
            actions, text="removes the video files, writes no rows", style="Hint.TLabel"
        ).pack(side="left", padx=6)
        ttk.Button(actions, text="Save", command=self._save).pack(side="right")

    def _save(self):
        self.result = {
            "action": "save",
            "run_quality": self.quality_var.get(),
            "description": self.description_var.get(),
            "glare": {name: var.get() for name, var in self.glare_vars.items()},
        }
        self.root.destroy()

    def _discard(self):
        if not messagebox.askyesno(
            "Discard run", "Delete the recorded files and write no metadata?"
        ):
            return
        self.result = {"action": "discard"}
        self.root.destroy()

    def show(self):
        self.root.protocol("WM_DELETE_WINDOW", self._save)
        self.root.mainloop()
        return self.result
