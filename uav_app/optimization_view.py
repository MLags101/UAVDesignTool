"""Desktop study editor and isolated process runner."""
from pathlib import Path
import json
import sys
import uuid
from PyQt6.QtCore import QProcess, QTimer, Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QTabWidget, QTableWidget, QTableWidgetItem, QTextEdit, QLineEdit,
    QMessageBox, QFileDialog, QSpinBox, QCheckBox, QGroupBox, QSplitter,
    QInputDialog, QDialog, QMenu, QProgressBar,
    QToolButton,
)
from uavlib.optimization import StudyDefinition, template
from uavlib.optimization.schema import OptimizationResult, EvaluationResult
from uavlib.optimization.storage import StudyStore, atomic_json, export_study, project_path
from uavlib.optimization.engine import REGISTRY
from uavlib.optimization.templates import (PARAMETERS, METRICS, FAMILY_PARAMETERS, SEGMENT_KINDS,
                                           COMPONENT_KINDS)
from uavlib import units
from .optimization_forms import SpecificationForm
from .views import accent, set_role
from .widgets import ChoiceDelegate, ImageLabel, SheetTable


FAMILIES = (("Fixed wing", "fixed_wing"), ("Multirotor", "multirotor"), ("Helicopter", "helicopter"),
            ("Lift + cruise", "lift_cruise"), ("Rocket", "rocket"), ("Supersonic jet", "supersonic"))
WORKFLOWS = (("Requirements first", "requirements"), ("Hardware first", "hardware"))
PROPULSIONS = (("Electric", "electric"), ("Fuel", "fuel"), ("Turbojet (jet family)", "turbojet"),
               ("Afterburning turbojet (jet family)", "afterburning_turbojet"))
LAYOUTS = (("Quad X", "quad_x"), ("Quad +", "quad_plus"), ("Quad H", "quad_h"), ("Hex", "hex"),
           ("Y6 coaxial", "y6"), ("Octo", "octo"), ("X8 coaxial", "x8"), ("Tri", "tri"))
SOLVERS = (("Differential evolution — global", "differential_evolution"),
           ("SLSQP — local, continuous only", "slsqp"))
SENSES = [(">=", "The metric must be at least the limit"), ("<=", "The metric must be at most the limit"),
          ("==", "The metric must equal the limit within the tolerance")]
BOOLEANS = ["true", "false"]
# Set by sizing in a requirements study, so they cannot be variables there.
DERIVED = ("installed_power", "energy_capacity", "fuel_mass", "installed_thrust")
SEGMENT_HELP = {
    "cruise": "Level flight at the given speed", "hover": "Stationary flight on the rotors",
    "climb": "Gain height", "descent": "Lose height", "transition": "Change between hover and wing-borne flight",
    "manual": "Power given directly in the Manual power column", "takeoff": "Ground roll and lift-off",
    "launch": "Start already flying at the given Mach or speed", "accelerate": "Gain speed at constant altitude",
}
PARAMETER_HELP = {
    "payload": "Mass carried in addition to the airframe, propulsion and energy store.",
    "wing_area": "Reference planform area. If this row says Variable, edit the bounds on tab 4.",
    "aspect_ratio": "Span squared divided by wing area. Values above 16 are outside the conceptual polar.",
    "tail_area": "Horizontal tail area used for the static-margin estimate.",
    "tail_arm": "Distance from the wing quarter-chord to the tail quarter-chord.",
    "cruise_speed": "Speed used by cruise segments. Other segment speeds stay on the mission table.",
    "rotor_diameter": "Diameter of one rotor disk.",
    "rotor_rpm": "Main-rotor or lift-rotor speed.",
    "blade_chord": "Constant blade chord used by the rotor trim model.",
    "blade_count": "Blades per rotor. Use an integer variable when the count itself is a choice.",
    "tail_rotor_diameter": "Tail-rotor diameter. Tail power uses momentum theory.",
    "tail_rotor_arm": "Distance from the main-rotor shaft to the tail rotor.",
    "main_rotor_x": "Main hub, forward of the mass datum. Aircraft datum is the wing leading edge.",
    "main_rotor_height": "Main hub height above the mass datum.",
    "tail_rotor_height": "Tail-rotor height above the mass datum.",
    "arm_length": "Center to motor. Adjacent-rotor clearance uses this length.",
    "arm_diameter": "Outer diameter of the arm tube.",
    "arm_wall": "Wall thickness. Must be less than half the outer diameter.",
    "body_length": "Rocket body length, nose to tail.",
    "body_diameter": "Rocket body outer diameter.",
    "fin_area": "Planform area of one fin set used in the static-margin estimate.",
    "fin_span": "Fin span measured outward from the body.",
    "propellant_mass": "Propellant loaded at ignition. Requirements mode can derive this.",
    "burn_time": "Duration of the constant-thrust burn when no thrust curve is supplied.",
    "recovery_area": "Parachute reference area.",
    "launch_altitude": "Geometric altitude of the launch site.",
    "le_sweep": "Wing leading-edge sweep. Behind the Mach cone (subsonic edge) keeps suction.",
    "taper": "Tip chord divided by root chord.",
    "thickness_ratio": "Wing thickness-to-chord ratio; wave drag grows with its square.",
    "vtail_area": "Vertical tail area; it loses effectiveness as 1/beta at high Mach.",
    "cruise_mach": "Mach used by cruise segments without their own Mach, and by accelerate segments.",
    "cruise_altitude": "Altitude used by design cruise segments and as the climb target.",
    "pressure_ratio": "Turbojet compressor design pressure ratio.",
    "turbine_temperature": "Maximum turbine inlet temperature, K.",
    "cg_position": "Centre of gravity as a fraction of wing MAC aft of its leading edge.",
}


def fill_choices(combo, pairs):
    combo.clear()
    for label, value in pairs:
        combo.addItem(label, value)


def select_choice(combo, value):
    index = combo.findData(value)
    if index < 0:
        raise ValueError(f"Unknown choice {value}")
    combo.setCurrentIndex(index)


def candidate_rows(candidates):
    rows = []
    for i, row in enumerate(candidates):
        objectives = row.get("objectives", [])
        shown = ", ".join(f"{value:.4g}" for value in objectives) if isinstance(objectives, list) else str(objectives)
        violations = ", ".join(key for key, value in row.get("margins", {}).items() if value < -1e-8)
        rows.append([i, "Yes" if row.get("valid") else "No", "Yes" if row.get("feasible") else "No",
                     shown, violations or "—", "Yes" if row.get("converged") else "No"])
    return rows


def candidate_text(candidate):
    lines = ["Feasible" if candidate.get("feasible") else "Not feasible",
             "Converged" if candidate.get("converged") else "Closure did not converge"]
    if candidate.get("errors"):
        lines.append("Errors: " + "; ".join(candidate["errors"]))
    if candidate.get("warnings"):
        lines.extend(["", "Model warnings", *("  " + item for item in candidate["warnings"])])
    lines.extend(["", "Metrics"])
    for key, value in candidate.get("metrics", {}).items():
        lines.append(f"  {key}: {value:.6g} {METRICS.get(key, '')}".rstrip())
    lines.extend(["", "Design"])
    for key, value in candidate.get("design", {}).items():
        if str(key).startswith("_"):
            continue
        lines.append(f"  {key}: {value:.6g} {PARAMETERS.get(key, ('',))[0]}".rstrip())
    tight = [(key, value) for key, value in candidate.get("margins", {}).items() if value < 0.05]
    if tight:
        lines.extend(["", "Tight or violated margins (normalized, nonnegative is feasible)"])
        for key, value in sorted(tight, key=lambda item: item[1]):
            lines.append(f"  {key}: {value:.4g}")
    record = {key: value for key, value in candidate.items() if key not in ("mission_history", "endurance_history")}
    lines.extend(["", "Record", json.dumps(record, indent=2)])
    return "\n".join(lines)


def note(text):
    """Explanatory text that wraps instead of being cut off."""
    label = set_role(QLabel(text), "subtle")
    label.setWordWrap(True)
    return label


table = SheetTable


def put_rows(widget, rows):
    widget.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            widget.setItem(i, j, QTableWidgetItem(str(value)))
    if isinstance(widget, SheetTable):
        widget.fit_columns()


def rows(widget):
    return [[widget.item(i, j).text().strip() if widget.item(i, j) else ""
             for j in range(widget.columnCount())] for i in range(widget.rowCount())]


class OptimizationWorkspace(QWidget):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.model = controller.model
        self.project_dir = self.model.project_dir
        self.store = StudyStore(self.project_dir)
        self.study_path = None
        self.result = None
        self.run_study = None
        self.run_path = None
        self.process = None
        self.loaded = template()
        self.saved_snapshot = None
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(6, 0, 0, 0)
        self.layout.addWidget(set_role(QLabel("Optimization Workbench"), "heading"))
        self.layout.addWidget(note(
            "Engineering preview: a feasible result satisfies the implemented checks; it is not an "
            "airworthiness finding. Review the assumptions and limits before applying a design."))
        toolbar = QHBoxLayout()
        self.saved, self.saved_runs = QComboBox(), QComboBox()
        for label, combo, open_it, actions in (
                ("Study", self.saved, self.open_study,
                 (("Duplicate study", self.duplicate), ("Import study JSON…", self.import_study),
                  ("Export study and results…", self.export))),
                ("Run", self.saved_runs, self.open_run,
                 (("Compare saved runs…", self.compare_runs),
                  ("Recover interrupted run…", self.recover_run)))):
            toolbar.addWidget(QLabel(label))
            combo.setMinimumWidth(130)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            toolbar.addWidget(combo, 1)
            open_button = QPushButton("Open")
            open_button.setToolTip(f"Open the {label.lower()} selected in the list")
            open_button.clicked.connect(open_it)
            toolbar.addWidget(open_button)
            if combo is self.saved:
                save = QPushButton("Save")
                save.setToolTip("Save the study being edited")
                save.clicked.connect(self.save_study)
                toolbar.addWidget(save)
            more = QToolButton()
            more.setText("More")
            more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(more)
            for text, fn in actions:
                menu.addAction(text).triggered.connect(fn)
            more.setMenu(menu)
            toolbar.addWidget(more)
        self.layout.addLayout(toolbar)
        self.tabs = QTabWidget()
        self.layout.addWidget(self.tabs, 1)

        vehicle_page = QWidget()
        vl = QVBoxLayout(vehicle_page)
        self.name = QLineEdit()
        vl.addWidget(QLabel("Study name"))
        vl.addWidget(self.name)
        row = QHBoxLayout()
        self.family, self.workflow, self.propulsion, self.topology = QComboBox(), QComboBox(), QComboBox(), QComboBox()
        fill_choices(self.family, FAMILIES)
        fill_choices(self.workflow, WORKFLOWS)
        fill_choices(self.propulsion, PROPULSIONS)
        fill_choices(self.topology, LAYOUTS)
        self.family.setToolTip("Vehicle family. Apply it with Load new template.")
        self.family.currentIndexChanged.connect(self._match_propulsion)
        self.workflow.setToolTip("Requirements-first sizes the vehicle. Hardware-first locks parts you enter.")
        self.propulsion.setToolTip("Electric or fuel. Apply it with Load new template.")
        self.topology.setToolTip("Rotor arrangement. Coaxial layouts share disks and pay an interference penalty.")
        for widget in (self.family, self.workflow, self.propulsion, self.topology):
            row.addWidget(widget)
        new = accent(QPushButton("Load new template"))
        new.setToolTip("Replace the open study with a fresh template for the selectors above.")
        new.clicked.connect(self.new_template)
        row.addWidget(new)
        vl.addLayout(row)
        vl.addWidget(note("Changing family, workflow or propulsion applies only when you load a new template."))
        self.parameters = table(["Parameter ID", "Value (unit suffix accepted)", "SI unit", "Role"])
        vl.addWidget(self.parameters)
        vl.addWidget(note("Templates are conceptual assumptions. Hardware mode requires your installed parts and performance data."))
        self.tabs.addTab(vehicle_page, "1 · Vehicle")

        mission_page = QWidget()
        ml = QVBoxLayout(mission_page)
        mission_box = self._section("Mission segments", "Flown in order. Cells with ▾ open a list; numbers accept "
                                    "units such as 10 min or 65 km/h. The Mach columns are for the supersonic jet family.")
        self.mission = table(["Name", "Kind", "Duration s", "Speed m/s", "Altitude m", "Climb m/s", "End speed m/s",
                              "End altitude m", "Manual power W", "Mach", "End Mach"])
        mission_box.layout().addWidget(self.mission)
        buttons = self._row_buttons(mission_box.layout(), self.mission, self._new_segment)
        self.reserve = QLineEdit("0.2")
        self.reserve.setMaximumWidth(90)
        self.reserve.setToolTip("Share of the energy or fuel kept unused at the end, for example 0.2 or 20%")
        buttons.addWidget(QLabel("Energy reserve"))
        buttons.addWidget(self.reserve)
        requirement_box = self._section("Requirements", "Limits every design must meet. Leave the segment "
                                        "blank to test the whole mission.")
        self.requirements = table(["Metric", "Limit", "Sense", "Scale", "Tolerance", "Segment"])
        requirement_box.layout().addWidget(self.requirements)
        self._row_buttons(requirement_box.layout(), self.requirements,
                          lambda: ["endurance", "600", ">=", "600", "1e-6", ""])
        ml.addWidget(self._stack(mission_box, requirement_box))
        self.tabs.addTab(mission_page, "2 · Mission")

        hardware_page = QWidget()
        hl = QVBoxLayout(hardware_page)
        hardware_box = self._section("Installed components", "Mass is per item; position is from the model datum. "
                                     "Properties are SI values written as JSON; the tooltip of a kind lists what it needs.")
        self.hardware = table(["ID", "Kind", "Mass kg", "Quantity", "Position m", "Properties JSON", "Source", "Conceptual"])
        hardware_box.layout().addWidget(self.hardware)
        buttons = self._row_buttons(hardware_box.layout(), self.hardware, self._new_component)
        import_curve = QPushButton("Import performance curve…")
        import_curve.setToolTip("Attach a CSV curve in SI units to the selected component")
        import_curve.clicked.connect(self.import_curve)
        buttons.addWidget(import_curve)
        assumption_box = self._section("Technology assumptions", "Editable values, not manufacturer data.")
        self.assumptions = table(["Assumption", "Value"])
        assumption_box.layout().addWidget(self.assumptions)
        hl.addWidget(self._stack(hardware_box, assumption_box))
        self.tabs.addTab(hardware_page, "3 · Hardware")

        variables_page = QWidget()
        dl = QVBoxLayout(variables_page)
        variable_box = self._section("Design variables", "Only variables marked free may change. Dimensions and "
                                     "capacities owned by installed hardware are locked.")
        self.variables = table(["Variable", "Initial", "Lower", "Upper", "Unit", "Scale", "Free", "Integer"])
        variable_box.layout().addWidget(self.variables)
        self._row_buttons(variable_box.layout(), self.variables, self._new_variable)
        objective_box = self._section("Objectives", "One to three goals. With more than one, the result is a set of trade-offs.")
        self.objectives = table(["Metric", "Goal", "Scale"])
        objective_box.layout().addWidget(self.objectives)
        self._row_buttons(objective_box.layout(), self.objectives, lambda: ["takeoff_mass", "min", "1"])
        scenario_box = self._section("Operating scenarios", "")
        self.scenarios = table(["Scenario", "Altitude offset m", "Speed factor", "Payload delta kg"])
        scenario_box.layout().addWidget(self.scenarios)
        self._row_buttons(scenario_box.layout(), self.scenarios,
                          lambda: [f"Scenario {self.scenarios.rowCount() + 1}", "0", "1", "0"])
        self.robust = QCheckBox("Require every scenario to be feasible; optimize worst-case objective")
        scenario_box.layout().addWidget(self.robust)
        dl.addWidget(self._stack(variable_box, objective_box, scenario_box))
        self.tabs.addTab(variables_page, "4 · Variables")
        self._install_choices()

        run_page = QWidget()
        rl = QVBoxLayout(run_page)
        run_row = QHBoxLayout()
        self.solver = QComboBox()
        fill_choices(self.solver, SOLVERS)
        self.solver.setToolTip("SLSQP is for continuous variables. Differential evolution accepts integers.")
        run_row.addWidget(self.solver)
        self.refine = QCheckBox("Local refinement")
        self.refine.setToolTip("After the global search, hold integer choices fixed and polish continuous variables with SLSQP. Uses part of the evaluation budget. Single objective only.")
        run_row.addWidget(self.refine)
        self.budget = QSpinBox()
        self.budget.setRange(1, 100000)
        self.seed = QSpinBox()
        self.seed.setRange(0, 2147483647)
        for label, widget in (("Evaluation budget", self.budget), ("Seed", self.seed)):
            run_row.addWidget(QLabel(label))
            run_row.addWidget(widget)
        run_row.addStretch()
        rl.addLayout(run_row)
        self.run_buttons = []
        buttons = QHBoxLayout()
        for text, mode in (("Evaluate baseline", "evaluate"), ("Optimize", "optimize"),
                           ("Sweep", "sweep"), ("Sensitivity", "sensitivity"), ("Uncertainty", "uncertainty")):
            button = accent(QPushButton(text)) if mode == "optimize" else QPushButton(text)
            button.setToolTip({
                "evaluate": "Analyse the current design once, with no search.",
                "optimize": "Search the free variables. Run a baseline first if you want that point on its own.",
                "sweep": "Evaluate the samples or grid described under Sweep settings.",
                "sensitivity": "Finite-difference the metrics against each continuous free variable.",
                "uncertainty": "Sample technology assumptions with the installed vehicle held fixed.",
            }[mode])
            button.clicked.connect(lambda _, m=mode: self.start(m))
            self.run_buttons.append(button)
            buttons.addWidget(button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel)
        buttons.addWidget(self.cancel_button)
        rl.addLayout(buttons)
        self.at_candidate = QCheckBox("Run sensitivity and uncertainty at the selected candidate")
        self.at_candidate.setToolTip("Otherwise they use the initial values from tab 4. "
                                     "Select a candidate on tab 6 first.")
        self.at_candidate.setEnabled(False)
        rl.addWidget(self.at_candidate)
        self.specification = SpecificationForm()
        rl.addWidget(self.specification, 3)
        self.progress = QLabel("Ready. Baseline evaluation runs before optimization.")
        self.progress.setWordWrap(True)
        rl.addWidget(self.progress)
        self.progress_bar = QProgressBar()
        self.progress_bar.hide()
        rl.addWidget(self.progress_bar)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Messages from the run appear here.")
        rl.addWidget(self.log, 2)
        self.tabs.addTab(run_page, "5 · Run")

        result_page = QWidget()
        rr = QVBoxLayout(result_page)
        self.candidates = table(["Candidate", "Valid", "Feasible", "Objectives", "Violations", "Converged"])
        self.candidates.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.candidates.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.candidates.itemSelectionChanged.connect(self.select_result)
        self.candidates.setAlternatingRowColors(True)
        controls = QHBoxLayout()
        comparison = QPushButton("External comparison…")
        comparison.clicked.connect(self.external_comparison)
        controls.addWidget(comparison)
        self.chart_kind = QComboBox()
        self.chart_kind.addItems(["Mission power", "Mission energy", "Endurance mission", "Mass breakdown", "Constraint margins", "Convergence", "Pareto", "Uncertainty"])
        self.chart_kind.currentTextChanged.connect(self.select_result)
        controls.addWidget(self.chart_kind)
        self.pareto_x, self.pareto_y = QComboBox(), QComboBox()
        for combo in (self.pareto_x, self.pareto_y):
            combo.addItems(["Objective 1", "Objective 2", "Objective 3"])
            combo.currentIndexChanged.connect(self.select_result)
            combo.hide()  # only the Pareto chart has axes to choose
            controls.addWidget(combo)
        self.pareto_y.setCurrentIndex(1)
        save_plot = QPushButton("Save plot")
        save_plot.clicked.connect(self.save_plot)
        controls.addWidget(save_plot)
        controls.addStretch()
        controls.addWidget(QLabel("Apply to"))
        self.stage = QComboBox()
        self.stage.addItems(["Conceptual", "Preliminary", "Detail"])
        controls.addWidget(self.stage)
        apply = accent(QPushButton("Apply design…"))
        apply.setToolTip("Write the selected candidate's values into that stage's parameters")
        apply.clicked.connect(self.apply_selected)
        controls.addWidget(apply)
        rr.addLayout(controls)
        self.chart = ImageLabel("Run a study, then select a candidate to plot it.")
        self.chart.setMinimumHeight(170)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        rr.addWidget(self._stack(self.candidates, self.chart, self.details, sizes=(130, 320, 200)), 1)
        self.tabs.addTab(result_page, "6 · Results")
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.poll)
        self.refresh_saved()
        self.load_editor(self.loaded)

    @staticmethod
    def _section(title, help_text):
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        if help_text:
            layout.addWidget(note(help_text))
        return box

    @staticmethod
    def _stack(*widgets, sizes=None):
        """Sections above each other, with their heights adjustable."""
        splitter = QSplitter(Qt.Orientation.Vertical)
        for widget in widgets:
            splitter.addWidget(widget)
        splitter.setChildrenCollapsible(False)
        if sizes:
            splitter.setSizes(list(sizes))
        return splitter

    def _row_buttons(self, layout, widget, defaults):
        """Buttons under a table. ``defaults`` returns the cells of a new row, or None."""
        row = QHBoxLayout()
        add, remove = QPushButton("Add row"), QPushButton("Remove selected row")

        def on_add():
            values = defaults()
            if values is None:
                return
            index = widget.rowCount()
            widget.insertRow(index)
            for column, value in enumerate(values):
                widget.setItem(index, column, QTableWidgetItem(str(value)))
            widget.setCurrentCell(index, 0)

        def on_remove():
            if widget.currentRow() >= 0:
                widget.removeRow(widget.currentRow())

        add.clicked.connect(on_add)
        remove.clicked.connect(on_remove)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        layout.addLayout(row)
        return row

    def _match_propulsion(self, *_):
        """Jet engines belong to the jet family only, and it takes nothing else."""
        jet = self.family.currentData() == "supersonic"
        if jet != ("turbojet" in str(self.propulsion.currentData())):
            select_choice(self.propulsion, "afterburning_turbojet" if jet else "electric")

    # ------------------------------------------------------------ choices
    def _install_choices(self):
        """Dropdowns for every cell that only accepts known values."""
        for widget, column, choices in (
                (self.mission, 1, self._segment_kinds), (self.requirements, 0, self._metrics),
                (self.requirements, 2, lambda: SENSES), (self.requirements, 5, self._segment_names),
                (self.hardware, 1, lambda: list(COMPONENT_KINDS.items())),
                (self.hardware, 7, lambda: BOOLEANS), (self.variables, 0, self._variable_names),
                (self.variables, 6, lambda: BOOLEANS), (self.variables, 7, lambda: BOOLEANS),
                (self.objectives, 0, self._metrics), (self.objectives, 1, lambda: ["min", "max"])):
            widget.setItemDelegateForColumn(column, ChoiceDelegate(choices, widget))
        self.variables.itemChanged.connect(self._variable_changed)

    def _segment_kinds(self):
        group = "supersonic" if self.loaded.vehicle.family == "supersonic" else "aircraft and rotorcraft"
        return [(kind, SEGMENT_HELP.get(kind, "")) for kind in SEGMENT_KINDS[group]]

    def _metrics(self):
        known = REGISTRY[self.loaded.vehicle.family].metrics
        return [(key, unit or "dimensionless") for key, unit in METRICS.items() if key in known]

    def _segment_names(self):
        return [""] + [row[0] for row in rows(self.mission) if row[0]]

    def _variable_names(self):
        known = dict.fromkeys(FAMILY_PARAMETERS[self.loaded.vehicle.family] + list(self.loaded.vehicle.parameters))
        keys = [key for key in known if not (self.loaded.workflow == "requirements" and key in DERIVED)]
        keys += [f"component.{row[0]}.position" for row in rows(self.hardware) if row[0]]
        return [(key, PARAMETER_HELP.get(key, "")) for key in keys]

    def _variable_defaults(self, key):
        """Unit and a starting range of 20% either side of the present value."""
        value = self.loaded.vehicle.parameters.get(key, 1.0)
        spread = abs(value) * 0.2 or 1.0
        unit = "m" if key.startswith("component.") else PARAMETERS.get(key, ("",))[0]
        return [f"{value:g}", f"{value - spread:g}", f"{value + spread:g}", unit, f"{abs(value) or 1.0:g}"]

    def _variable_changed(self, item):
        """Another variable has other units, so its old numbers cannot stay."""
        if item.column() != 0 or self.signalsBlocked():
            return
        self.variables.blockSignals(True)
        for column, value in enumerate(self._variable_defaults(item.text()), start=1):
            self.variables.setItem(item.row(), column, QTableWidgetItem(value))
        self.variables.blockSignals(False)

    def _new_segment(self):
        names = {row[0] for row in rows(self.mission)}
        number = next(n for n in range(1, len(names) + 2) if f"Segment {n}" not in names)
        return [f"Segment {number}", "cruise", "60", "0" if self.loaded.vehicle.family == "supersonic" else "18",
                "0", "0", "", "", "", "", ""]

    def _new_component(self):
        names = {row[0] for row in rows(self.hardware)}
        number = next(n for n in range(1, len(names) + 2) if f"part{n}" not in names)
        return [f"part{number}", "motor", "0.1", "1", "0", "{}", "", "true"]

    def _new_variable(self):
        used = {row[0] for row in rows(self.variables)}
        key = next((name for name, _ in self._variable_names() if name not in used), None)
        if key is None:
            self.error("Every parameter of this vehicle family is already a variable.")
            return None
        return [key, *self._variable_defaults(key), "true", "false"]

    # ---------------------------------------------------------- unsaved edits
    def _snapshot(self):
        """What the editor holds, for telling whether it was changed."""
        return ([rows(widget) for widget in (self.parameters, self.assumptions, self.mission, self.hardware,
                                             self.variables, self.requirements, self.objectives, self.scenarios)],
                self.name.text(), self.reserve.text(), self.robust.isChecked(), self.seed.value(),
                self.budget.value(), self.solver.currentData(), self.refine.isChecked(), self.topology.currentData())

    def mark_clean(self):
        self.saved_snapshot = self._snapshot()

    def has_edits(self):
        return self._snapshot() != self.saved_snapshot

    def confirm_replace(self):
        """Offer to save an edited study; False means stay on it."""
        if not self.has_edits():
            return True
        buttons = QMessageBox.StandardButton
        reply = QMessageBox.question(
            self, "Unsaved Study", f"The study '{self.name.text()}' has changes that are not saved. Save them first?",
            buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save)
        if reply == buttons.Save:
            return self.save_study() is not None
        return reply == buttons.Discard

    # ------------------------------------------------------------- saved work
    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_saved()

    def refresh_saved(self):
        index = self.model.data.optimization
        if self.model.project_dir == self.project_dir:
            # Studies saved through the MCP server or a script are not listed yet.
            self.store.discover(index["studies"], index["runs"])
        for combo, entries, label, selected in (
                (self.saved, index["studies"], lambda e: e["name"], self.study_path),
                (self.saved_runs, index["runs"], lambda e: f"{e['study']} · {e['status']}", self.run_path)):
            selected = selected or combo.currentData()
            combo.clear()
            for entry in entries:
                combo.addItem(label(entry), entry["path"])
            combo.setCurrentIndex(max(0, combo.findData(selected)) if entries else -1)
            combo.setPlaceholderText("None saved yet")
            combo.setEnabled(bool(entries))

    def open_run(self):
        relative = self.saved_runs.currentData()
        if not relative or not self.confirm_replace():
            return
        try:
            folder = project_path(self.project_dir, relative)
            study = StudyDefinition.from_dict(json.loads((folder / "study.json").read_text(encoding="utf-8")))
            result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
            self.run_study, self.result = study, result
            self.run_path = relative
            self.study_path = None
            self.load_editor(self.run_study)
            put_rows(self.candidates, candidate_rows(self.result.get("candidates", [])))
            if self.candidates.rowCount():
                self.candidates.selectRow(0)
            self.tabs.setCurrentIndex(5)
        except Exception as exc:
            self.error(exc)

    def compare_runs(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Compare saved designs — check assumptions and model validity")
        layout = QVBoxLayout(dialog)
        comparison = table(["Study", "Candidate", "Status", "Mass kg", "Endurance s", "Range m", "Apogee m", "Power W"])
        data, unreadable = [], []
        try:
            for item in self.model.data.optimization["runs"]:
                try:
                    result = json.loads((project_path(self.project_dir, item["path"]) / "result.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    unreadable.append(f"{item['study']} ({item['path']})")
                    continue
                for i, candidate in enumerate(result.get("candidates", [])):
                    if not candidate["valid"]:
                        continue
                    metrics = candidate["metrics"]
                    data.append([item["study"], i, "Feasible" if candidate["feasible"] else "Infeasible"] +
                                [f"{metrics[k]:.5g}" if k in metrics else "—" for k in
                                 ("takeoff_mass", "endurance", "range", "apogee", "installed_power")])
            put_rows(comparison, data)
            comparison.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            layout.addWidget(comparison)
            if unreadable:
                layout.addWidget(note("Left out because their files are missing or damaged: " + ", ".join(unreadable)))
            dialog.resize(1100, 500)
            dialog.exec()
        except Exception as exc:
            self.error(exc)

    def import_curve(self):
        index = self.hardware.currentRow()
        if index < 0:
            self.error("Select the installed component that owns the curve first.")
            return
        key, ok = QInputDialog.getItem(self, "Performance curve", "SI curve property", [
            "efficiency_map", "max_power_map", "performance_map", "ocv_map", "resistance_map", "fuel_flow_map", "thrust_curve", "propellant_curve", "cd_mach", "cp_mach"], 0, False)
        if not ok:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import SI x,y curve", "", "CSV (*.csv)")
        if not path:
            return
        try:
            from uavlib.optimization.data import read_curve_csv, read_propeller_csv
            points = read_propeller_csv(path) if key == "performance_map" else read_curve_csv(path)
            item = self.hardware.item(index, 5)
            properties = json.loads(item.text() if item and item.text().strip() else "{}")
            relative, digest = self.store.import_data(path)
            self.loaded.source_hashes[relative] = digest
            properties[key] = points
            self.hardware.setItem(index, 5, QTableWidgetItem(json.dumps(properties)))
            self.hardware.setItem(index, 6, QTableWidgetItem(relative))
        except Exception as exc:
            self.error(exc)

    def new_template(self):
        # Taken first: saving the open study would put its own selectors back.
        chosen = [combo.currentData() for combo in (self.family, self.workflow, self.propulsion)]
        if self.has_edits():
            for combo, value in zip((self.family, self.workflow, self.propulsion),
                                    (self.loaded.vehicle.family, self.loaded.workflow, self.loaded.vehicle.propulsion)):
                select_choice(combo, value)
            if not self.confirm_replace():
                return
        try:
            self.loaded = template(*chosen)
            self.study_path = None
            self.load_editor(self.loaded)
        except Exception as exc:
            self.error(exc)

    def load_editor(self, study):
        self.loaded = study
        self.name.setText(study.name)
        select_choice(self.family, study.vehicle.family)
        select_choice(self.workflow, study.workflow)
        select_choice(self.propulsion, study.vehicle.propulsion)
        select_choice(self.topology, study.vehicle.layout)
        variable_keys = {v.key for v in study.variables}
        defaults = template(study.vehicle.family, study.workflow, study.vehicle.propulsion).vehicle.parameters
        put_rows(self.parameters, [[k, study.vehicle.parameters.get(k, defaults[k]), PARAMETERS.get(k, ("",))[0],
                                   "Variable: edit in tab 4" if k in variable_keys else "Fixed"]
                                  for k in FAMILY_PARAMETERS[study.vehicle.family]])
        for i, row in enumerate(rows(self.parameters)):
            for col in (0, 2, 3):
                self.parameters.item(i, col).setFlags(self.parameters.item(i, col).flags() & ~Qt.ItemFlag.ItemIsEditable)
            note = PARAMETER_HELP.get(row[0], "")
            if row[0] in variable_keys:
                self.parameters.item(i, 1).setFlags(self.parameters.item(i, 1).flags() & ~Qt.ItemFlag.ItemIsEditable)
                note = (note + " " if note else "") + "This value is a free variable: edit its initial value and bounds on tab 4."
            if note:
                for col in range(self.parameters.columnCount()):
                    item = self.parameters.item(i, col)
                    if item:
                        item.setToolTip(note)
        put_rows(self.assumptions, list(study.vehicle.assumptions.items()))
        put_rows(self.mission, [[s.name, s.kind, s.duration, s.speed, s.altitude, s.climb_rate,
                                "" if s.end_speed is None else s.end_speed,
                                "" if s.end_altitude is None else s.end_altitude,
                                "" if s.power is None else s.power,
                                "" if s.mach is None else s.mach,
                                "" if s.end_mach is None else s.end_mach] for s in study.mission.segments])
        put_rows(self.hardware, [[c.id, c.kind, c.mass, c.quantity, c.position, json.dumps(c.properties), c.source, str(c.conceptual).lower()]
                                for c in study.vehicle.components])
        self.variables.blockSignals(True)
        put_rows(self.variables, [[v.key, v.initial, v.lower, v.upper, v.unit, v.scale, str(v.free).lower(), str(v.integer).lower()]
                                 for v in study.variables])
        self.variables.blockSignals(False)
        put_rows(self.requirements, [[r.metric, r.limit, r.sense, r.scale, r.tolerance, r.segment] for r in study.requirements])
        put_rows(self.objectives, [[o.metric, o.sense, o.scale] for o in study.objectives])
        put_rows(self.scenarios, [[s.name, s.altitude_offset, s.speed_factor, s.payload_delta] for s in study.scenarios])
        self.reserve.setText(str(study.mission.reserve_fraction))
        self.robust.setChecked(study.robust)
        self.seed.setValue(study.seed)
        self.budget.setValue(study.max_evaluations)
        select_choice(self.solver, study.solver)
        self.refine.setChecked(bool(study.local_refinement))
        self.specification.set_study(study)
        self.mark_clean()
        self.details.setPlainText(
            "Run a study, then select a candidate.\n\n"
            "Metrics you can use as objectives or requirements:\n"
            + "\n".join(f"  {key}  ({unit or 'dimensionless'})" for key, unit in METRICS.items()))

    def read_editor(self):
        chosen = (self.family.currentData(), self.workflow.currentData(), self.propulsion.currentData())
        loaded = (self.loaded.vehicle.family, self.loaded.workflow, self.loaded.vehicle.propulsion)
        if chosen != loaded:
            raise ValueError("The family, workflow, or propulsion selector does not match this study. "
                             "Click Load new template to build that problem, or set the selector back before saving.")
        data = self.loaded.to_dict()
        data.update(name=self.name.text(), workflow=self.workflow.currentData(), seed=self.seed.value(),
                    max_evaluations=self.budget.value(), solver=self.solver.currentData(),
                    robust=self.robust.isChecked(), local_refinement=self.refine.isChecked())
        data["vehicle"].update(family=self.family.currentData(), propulsion=self.propulsion.currentData(),
                               layout=self.topology.currentData())
        data["vehicle"]["parameters"].update({k: self.number(v, unit)
                                           for k, v, unit, role in rows(self.parameters)})
        data["vehicle"]["assumptions"] = {k: float(v) for k, v in rows(self.assumptions)}
        data["vehicle"]["components"] = [dict(id=i, kind=k, mass=self.number(m, "kg"), quantity=int(n), position=self.number(x, "m"),
                                              properties=json.loads(p or "{}"), source=source, conceptual=self.boolean(conceptual or "false"))
                                         for i, k, m, n, x, p, source, conceptual in rows(self.hardware)]
        data["mission"] = dict(reserve_fraction=self.number(self.reserve.text(), ""), segments=[
            dict(name=n, kind=k, duration=self.number(t, "s"), speed=self.number(v, "m/s"), altitude=self.number(h, "m"), climb_rate=self.number(c, "m/s"),
                 end_speed=self.number(ev, "m/s") if ev else None, end_altitude=self.number(eh, "m") if eh else None, power=self.number(power, "W") if power else None,
                 mach=self.number(mach, "") if mach else None, end_mach=self.number(end_mach, "") if end_mach else None)
            for n, k, t, v, h, c, ev, eh, power, mach, end_mach in rows(self.mission)])
        data["variables"] = [dict(key=k, initial=self.number(i, u), lower=self.number(lo, u), upper=self.number(hi, u), unit=u,
                                   scale=self.number(s, u), free=self.boolean(f), integer=self.boolean(n))
                              for k, i, lo, hi, u, s, f, n in rows(self.variables)]
        data["requirements"] = [dict(metric=m, limit=self.number(l, METRICS.get(m, "")), sense=s,
                                     scale=self.number(sc, METRICS.get(m, "")), tolerance=self.number(t, METRICS.get(m, "")), segment=seg)
                                 for m, l, s, sc, t, seg in rows(self.requirements)]
        data["objectives"] = [dict(metric=m, sense=s, scale=float(sc)) for m, s, sc in rows(self.objectives)]
        data["scenarios"] = [dict(name=n, altitude_offset=self.number(h, "m"), speed_factor=self.number(v, ""), payload_delta=self.number(p, "kg"))
                              for n, h, v, p in rows(self.scenarios)]
        study = StudyDefinition.from_dict(data)
        study.validate()
        return study

    @staticmethod
    def number(value, unit):
        if unit == "rpm":
            return float(value.lower().removesuffix("rpm").strip())
        result = units.parse(value, unit, None)
        if result is None:
            raise ValueError("A numeric value is required")
        return result

    @staticmethod
    def boolean(value):
        if value.lower() not in ("true", "false"):
            raise ValueError("Boolean cells must be true or false")
        return value.lower() == "true"

    def notify(self, text):
        self.controller.view.status_bar.showMessage(text, 5000)

    def error(self, exc):
        QMessageBox.warning(self, "Optimization", str(exc))

    def save_study(self, *_):
        try:
            study = self.read_editor()
            self.study_path = self.store.save_study(study, self.study_path)
            entries = self.model.data.optimization["studies"]
            entries[:] = [e for e in entries if e["path"] != self.study_path]
            entries.append({"name": study.name, "path": self.study_path})
            self.controller.save_project()
            self.refresh_saved()
            self.loaded = study
            self.mark_clean()
            self.notify(f"Study '{study.name}' saved.")
            return study
        except Exception as exc:
            self.error(exc)
            return None

    def open_study(self):
        path = self.saved.currentData()
        if path and self.confirm_replace():
            try:
                self.load_editor(self.store.load_study(path))
                self.study_path = path
            except Exception as exc:
                self.error(exc)

    def duplicate(self):
        self.study_path = None
        self.name.setText(self.name.text() + " copy")
        self.save_study()

    def import_study(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import study", "", "JSON (*.json)")
        if path and self.confirm_replace():
            try:
                self.load_editor(StudyDefinition.from_dict(json.loads(Path(path).read_text(encoding="utf-8"))))
                self.study_path = None
            except Exception as exc:
                self.error(exc)

    def export(self):
        directory = QFileDialog.getExistingDirectory(self, "Export study and Python runner")
        if directory:
            try:
                study = self.read_editor()
                if self.result and self.run_study and study.fingerprint() != self.run_study.fingerprint():
                    raise ValueError("Results are stale. Re-run before exporting them with this study.")
                export_study(study, directory, self.result)
                self.notify(f"Study exported to {directory}")
            except Exception as exc:
                self.error(exc)

    def start(self, mode):
        if self.process:
            return
        study = self.save_study()
        if study is None:
            return
        try:
            self.specification.set_study(study)
            specification = self.specification.specification(mode)
            design = self._design_point(study) if mode in ("sensitivity", "uncertainty") else {}
            self.run_study = study
            self.mode = mode
            self.pending = Path(self.project_dir) / "Optimization" / "pending" / uuid.uuid4().hex
            self.pending.mkdir(parents=True)
            atomic_json(self.pending / "request.json", {"study": study.to_dict(), "mode": mode, "specification": specification,
                                                         "design": design})
            self.progress_offset = 0
            self.process = QProcess(self)
            self.process.setWorkingDirectory(str(Path(__file__).resolve().parent.parent))
            self.process.finished.connect(self.finished)
            self.process.errorOccurred.connect(self.process_error)
            if getattr(sys, "frozen", False):
                args = ["--optimization-worker", str(self.pending)]
            else:
                args = ["-B", "-m", "uavlib.optimization.worker", str(self.pending)]
            self.process.start(sys.executable, args)
            for button in self.run_buttons:
                button.setEnabled(False)
            self.cancel_button.setEnabled(True)
            self.timer.start()
            self.log.clear()
            self._show_progress(self._expected_evaluations(mode, study, specification))
            self.progress.setText("Running in a separate process…" if not design else
                                  "Running at the selected candidate, in a separate process…")
        except Exception as exc:
            self.error(exc)

    def _design_point(self, study):
        """Free-variable values of the selected candidate, or {} for the initial values."""
        index = self.candidates.currentRow()
        if not self.at_candidate.isChecked() or not self.result or index < 0:
            return {}
        if self.store.stale(study, self.result):
            raise ValueError("The selected candidate belongs to an earlier version of this study. "
                             "Run the study again, or untick 'at the selected candidate'.")
        candidate = self.result["candidates"][index]
        if not candidate["valid"] or candidate.get("sampled_inputs"):
            raise ValueError("Select a valid design candidate, not an uncertainty sample or a failed evaluation.")
        return {v.key: candidate["design"][v.key] for v in study.variables
                if v.free and v.key in candidate["design"]}

    @staticmethod
    def _expected_evaluations(mode, study, specification):
        """Evaluations a run will make, or 0 when that is not known."""
        if mode == "optimize":
            return study.max_evaluations
        if mode == "sensitivity":
            return 2 * sum(v.free and not v.integer and v.lower < v.upper for v in study.variables)
        if mode == "sweep" and specification.get("kind") == "grid":
            total = 1
            for values in specification.get("axes", {}).values():
                total *= len(values)
            return total
        return int(specification.get("samples", {"sweep": 25, "uncertainty": 100}[mode])) if mode != "evaluate" else 0

    def _show_progress(self, total):
        self.progress_bar.setRange(0, total)  # 0 to 0 shows a busy bar
        self.progress_bar.setValue(0)
        self.progress_bar.show()

    def recover_run(self):
        if self.process:
            self.error("Wait for the active worker to stop before recovering a run.")
            return
        path = QFileDialog.getExistingDirectory(self, "Select interrupted run folder", str(Path(self.project_dir) / "Optimization" / "pending"))
        if not path:
            return
        try:
            folder = Path(path).resolve()
            pending_root = (Path(self.project_dir) / "Optimization" / "pending").resolve()
            if not folder.is_relative_to(pending_root):
                raise ValueError("Select a pending run from this project")
            request = json.loads((folder / "request.json").read_text(encoding="utf-8"))
            if request.get("mode") == "compare":
                raise ValueError("External comparisons must be rerun after interruption")
            self.pending = folder
            self.mode = request.get("mode", "optimize")
            self.run_study = StudyDefinition.from_dict(request["study"])
            self.load_editor(self.run_study)
            self.study_path = None
            self.progress_offset = 0
            self.finished()
        except Exception as exc:
            self.error(exc)

    def external_comparison(self):
        if self.process:
            return
        index = self.candidates.currentRow()
        if not self.result or index < 0 or not self.run_study:
            self.error("Select a valid candidate from a saved run first.")
            return
        candidate = self.result["candidates"][index]
        if not candidate["valid"]:
            self.error("External comparison requires a valid candidate.")
            return
        backend, ok = QInputDialog.getItem(self, "External comparison", "Backend", ["aerosandbox", "openvsp", "rocketpy"], 0, False)
        if not ok:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Comparison configuration JSON", "", "JSON (*.json)")
        if not path:
            return
        python, _ = QFileDialog.getOpenFileName(self, "Python executable with the optional backend and matching uavlib installed", "", "Python (python.exe);;All files (*)")
        if not python:
            return
        try:
            config = json.loads(Path(path).read_text(encoding="utf-8"))
            self.mode = "compare"
            self.pending = Path(self.project_dir) / "Optimization" / "pending" / uuid.uuid4().hex
            self.pending.mkdir(parents=True)
            atomic_json(self.pending / "request.json", dict(study=self.run_study.to_dict(), mode="compare",
                        backend=backend, candidate=candidate, config=config, source_run=self.run_path, candidate_index=index))
            self.progress_offset = 0
            self.process = QProcess(self)
            self.process.setWorkingDirectory(str(Path(__file__).resolve().parent.parent))
            self.process.finished.connect(self.finished)
            self.process.errorOccurred.connect(self.process_error)
            self.process.start(python, ["-B", "-m", "uavlib.optimization.worker", str(self.pending)])
            for button in self.run_buttons:
                button.setEnabled(False)
            self.cancel_button.setEnabled(True)
            self.timer.start()
            self.log.clear()
            self._show_progress(0)
            self.progress.setText("Running external comparison in its separate Python environment…")
        except Exception as exc:
            self.error(exc)

    def process_error(self, error):
        if self.process and error == QProcess.ProcessError.FailedToStart:
            self.log.append(self.process.errorString())
            self.finished(-1)

    def poll(self):
        path = self.pending / "progress.jsonl"
        if path.exists():
            with path.open("r", encoding="utf-8") as stream:
                stream.seek(self.progress_offset)
                while True:
                    before = stream.tell()
                    line = stream.readline()
                    if not line or not line.endswith("\n"):
                        self.progress_offset = before
                        break
                    row = json.loads(line)
                    best = row.get("best_feasible_objectives")
                    self.progress.setText(
                        f"Evaluation {row['evaluation']} · "
                        + ("feasible" if row["feasible"] else "not feasible" if row["valid"] else "invalid")
                        + (" · best feasible objective " + ", ".join(f"{v:.5g}" for v in best) if best else ""))
                    self.progress_bar.setValue(min(row["evaluation"], self.progress_bar.maximum()))
                    if row["errors"]:
                        self.log.append("; ".join(row["errors"]))
                    self.progress_offset = stream.tell()

    def cancel(self):
        if self.process:
            (self.pending / "cancel").touch()
            process = self.process

            def kill():
                # Compared first: once finished, the process object is deleted.
                if self.process is process:
                    process.kill()

            QTimer.singleShot(3000, kill)
            self.cancel_button.setEnabled(False)
            self.progress.setText("Cancelling… completed evaluations remain on disk.")

    def shutdown(self):
        """Stop the worker without touching the project; its evaluations can be recovered."""
        self.timer.stop()
        process, self.process = self.process, None
        if process:
            process.finished.disconnect(self.finished)
            process.errorOccurred.disconnect(self.process_error)
            (self.pending / "cancel").touch()
            if not process.waitForFinished(1000):
                process.kill()
                process.waitForFinished(1000)
            process.deleteLater()

    def finished(self, exit_code=0, *_):
        self.timer.stop()
        self.poll()
        process, self.process = self.process, None
        if process:
            stderr = bytes(process.readAllStandardError()).decode("utf-8", errors="replace")
            if stderr:
                self.log.append(stderr)
            process.deleteLater()
        self.cancel_button.setEnabled(False)
        self.progress_bar.hide()
        for button in self.run_buttons:
            button.setEnabled(True)
        path = self.pending / "result.json"
        if not path.exists():
            from uavlib.optimization.worker import recover
            try:
                recovered = recover(self.pending)
                if not recovered["ok"]:
                    self.progress.setText(recovered["error"])
                    return
            except Exception as exc:
                self.progress.setText("Recovery failed: " + str(exc))
                return
        try:
            response = json.loads(path.read_text(encoding="utf-8"))
            if not response["ok"]:
                raise ValueError(response["error"])
            data = response["result"]
            if self.mode == "compare":
                request = json.loads((self.pending / "request.json").read_text(encoding="utf-8"))
                relative = f"Optimization/comparisons/{uuid.uuid4().hex}.json"
                record = dict(result=data, source_run=request["source_run"], candidate_index=request["candidate_index"],
                              study=request["study"], candidate=request["candidate"])
                atomic_json(project_path(self.project_dir, relative), record)
                self.details.setPlainText(json.dumps(record, indent=2))
                self.progress.setText("External comparison saved: " + relative)
                self.tabs.setCurrentIndex(5)
                return
            if self.mode == "evaluate":
                data = OptimizationResult("evaluated", EvaluationResult(**data),
                                          [EvaluationResult(**data)], input_hash=self.run_study.fingerprint()).to_dict()
            elif self.mode != "optimize":
                data = {**data, "candidates": data["evaluations"], "status": data.get("status", data["kind"])}
            self.result = data
            # Persist exact snapshots before updating the project index.
            self.run_path = f"Optimization/runs/{uuid.uuid4().hex}"
            folder = project_path(self.project_dir, self.run_path)
            atomic_json(folder / "study.json", self.run_study.to_dict())
            atomic_json(folder / "result.json", data)
            if self.model.project_dir == self.project_dir:
                self.model.data.optimization["runs"].append({"study": self.run_study.name, "path": self.run_path,
                                                             "status": data["status"], "input_hash": self.run_study.fingerprint()})
                self.controller.save_project()
                self.refresh_saved()
            self.progress.setText(data["status"] + " · " + data.get("solver_message", ""))
            candidates = data.get("candidates", [])
            put_rows(self.candidates, candidate_rows(candidates))
            if candidates:
                self.candidates.selectRow(0)
            else:
                self.details.setPlainText(json.dumps(data.get("baseline", data), indent=2))
            self.tabs.setCurrentIndex(5)
        except Exception as exc:
            self.progress.setText("Failed: " + str(exc))
            self.log.append(str(exc))

    def select_result(self, *_):
        for combo in (self.pareto_x, self.pareto_y):
            combo.setVisible(self.chart_kind.currentText() == "Pareto")
        index = self.candidates.currentRow()
        self.at_candidate.setEnabled(bool(self.result) and index >= 0)
        if not self.result or index < 0:
            return
        candidate = self.result["candidates"][index]
        text = candidate_text(candidate)
        if "summary" in self.result:
            text += "\n\nStudy summary\n" + json.dumps(self.result["summary"], indent=2)
        self.details.setPlainText(text)
        try:
            from uavlib.optimization.charts import chart_png
            png = chart_png(self.result, candidate, self.chart_kind.currentText(),
                            (self.pareto_x.currentIndex(), self.pareto_y.currentIndex()))
            image = QPixmap()
            image.loadFromData(png)
            self.chart.set_picture(image)
        except Exception as exc:
            self.chart.set_message(str(exc))

    def save_plot(self):
        index = self.candidates.currentRow()
        if not self.result or index < 0 or not self.run_path:
            return
        try:
            from uavlib.optimization.charts import chart_png
            data = chart_png(self.result, self.result["candidates"][index], self.chart_kind.currentText(),
                             (self.pareto_x.currentIndex(), self.pareto_y.currentIndex()))
            relative = f"{self.run_path}/charts/{uuid.uuid4().hex}.png"
            path = project_path(self.project_dir, relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            self.notify("Plot saved: " + relative)
        except Exception as exc:
            self.error(exc)

    def apply_selected(self):
        index = self.candidates.currentRow()
        if not self.result or index < 0:
            return
        try:
            if self.model.project_dir != self.project_dir:
                raise ValueError("The active project changed")
            study = self.read_editor()
            if self.store.stale(study, self.result):
                raise ValueError("Result is stale; rerun this study before applying")
            result = self.result["candidates"][index]
            if result.get("sampled_inputs"):
                raise ValueError("This is an uncertainty sample: it was evaluated with altered assumptions ("
                                 + ", ".join(result["sampled_inputs"]) + "), not the study's own. "
                                 "Apply a candidate from an evaluation, sweep or optimization instead.")
            if not result["valid"] or not result["feasible"]:
                raise ValueError("Only physically feasible, valid candidates can be applied")
            self.controller._sync_ui_to_model()
            name = self.stage.currentText()
            stage = self.model.data.stages[name]
            values = {f"Optimization: {key}": f"{value:.8g} {METRICS.get(key, '')}".strip()
                      for key, value in result["metrics"].items()}
            values.update({f"Design: {key}": f"{value:.8g} {PARAMETERS.get(key, ('',))[0]}".strip()
                           for key, value in result["design"].items() if not key.startswith("_")})
            if "takeoff_mass" in result["metrics"]:
                values["Max Takeoff Weight (W_TO)"] = f"{result['metrics']['takeoff_mass'] * 9.80665:.8g} N"
            if study.vehicle.family in ("fixed_wing", "lift_cruise", "supersonic"):
                values["Wing Area (S)"] = f"{result['design']['wing_area']:.8g} m^2"
            if "installed_thrust" in result["metrics"]:
                values["Engine Thrust/Power (T/P)"] = f"{result['metrics']['installed_thrust']:.8g} N"
            elif "installed_power" in result["metrics"]:
                values["Engine Thrust/Power (T/P)"] = f"{result['metrics']['installed_power']:.8g} W"
            preview = "\n".join(f"{k}: {stage.parameters.get(k, '(new)')} → {v}" for k, v in values.items())
            if QMessageBox.question(self, "Apply design and reset stage review?", preview) != QMessageBox.StandardButton.Yes:
                return
            stage.parameters.update(values)
            existing = {p["name"] for p in stage.parameters_config}
            stage.parameters_config.extend({"name": k, "required": False} for k in values if k not in existing)
            stage.completed = stage.review_state = False
            sv = self.controller.view.stage_views[name]
            sv["review_cb"].setChecked(False)
            self.controller._refresh_params(name)
            self.controller._update_stage_status()
            self.model.data.optimization["applied"].append(dict(stage=name, run=self.run_path, candidate=index,
                                                               study=study.name, input_hash=study.fingerprint()))
            self.controller.save_project()
        except Exception as exc:
            self.error(exc)
