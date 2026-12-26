"""Forms that build sweep and uncertainty specifications without writing JSON."""

import json

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QSpinBox,
                             QTableWidgetItem, QTabWidget, QTextEdit, QVBoxLayout, QWidget)

from .views import set_role
from .widgets import ChoiceDelegate, SheetTable

METHODS = (("Random samples (Latin hypercube)", "latin_hypercube"),
           ("Grid of chosen values", "grid"))
DISTRIBUTIONS = [("uniform", "Any value between the lower and upper limit is equally likely"),
                 ("normal", "Bell curve given by its mean and standard deviation")]


def _hint(text):
    label = set_role(QLabel(text), "subtle")
    label.setWordWrap(True)
    return label


def _number(table, row, column, name):
    item = table.item(row, column)
    text = item.text().strip() if item else ""
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"{name} needs a number in the "
                         f"'{table.horizontalHeaderItem(column).text()}' column"
                         + (f" (got '{text}')" if text else "")) from None


class SweepForm(QWidget):
    """Samples the free variables between limits, or steps through a grid."""

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.method = QComboBox()
        for label, value in METHODS:
            self.method.addItem(label, value)
        row.addWidget(self.method)
        self.samples_label = QLabel("Samples")
        row.addWidget(self.samples_label)
        self.samples = QSpinBox()
        self.samples.setRange(1, 100000)
        self.samples.setValue(25)
        row.addWidget(self.samples)
        self.total = set_role(QLabel(""), "subtle")
        row.addWidget(self.total)
        row.addStretch()
        layout.addLayout(row)
        self.hint = _hint("")
        layout.addWidget(self.hint)
        self.axes = SheetTable(["Variable", "From", "To", "Points"])
        layout.addWidget(self.axes, 1)
        self.method.currentIndexChanged.connect(self._update)
        self.samples.valueChanged.connect(self._update)
        self.axes.itemChanged.connect(self._update)
        self._integers = set()
        self._update()

    def set_variables(self, variables):
        """List the free variables with their bounds, keeping the ticks."""
        ticked = {name for name, *_ in self._ticked()}
        usable = [v for v in variables if v.free and v.lower < v.upper]
        self._integers = {v.key for v in usable if v.integer}
        self.axes.blockSignals(True)
        self.axes.setRowCount(len(usable))
        for i, variable in enumerate(usable):
            name = QTableWidgetItem(variable.key)
            name.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
                          | Qt.ItemFlag.ItemIsSelectable)
            chosen = variable.key in ticked or (not ticked and i < 2)
            name.setCheckState(Qt.CheckState.Checked if chosen else Qt.CheckState.Unchecked)
            self.axes.setItem(i, 0, name)
            for column, value in ((1, f"{variable.lower:g}"), (2, f"{variable.upper:g}"), (3, "5")):
                self.axes.setItem(i, column, QTableWidgetItem(value))
        self.axes.blockSignals(False)
        self.axes.fit_columns()
        self._update()

    def _ticked(self):
        for row in range(self.axes.rowCount()):
            item = self.axes.item(row, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                yield item.text(), row

    def _axis(self, name, row):
        low = _number(self.axes, row, 1, name)
        high = _number(self.axes, row, 2, name)
        points = _number(self.axes, row, 3, name)
        if points != int(points) or not 1 <= points <= 1000:
            raise ValueError(f"{name} needs a whole number of points from 1 to 1000")
        points = int(points)
        if high < low:
            raise ValueError(f"{name}: 'From' must not be above 'To'")
        values = [low + (high - low) * i / max(points - 1, 1) for i in range(points)]
        if name in self._integers:
            values = [float(round(v)) for v in values]
        return sorted(set(values))

    def specification(self):
        if self.method.currentData() == "latin_hypercube":
            return {"kind": "latin_hypercube", "samples": self.samples.value()}
        axes = {name: self._axis(name, row) for name, row in self._ticked()}
        if not axes:
            raise ValueError("Tick at least one variable for the grid")
        return {"kind": "grid", "axes": axes}

    def _update(self, *_):
        grid = self.method.currentData() == "grid"
        self.axes.setVisible(grid)
        self.samples.setVisible(not grid)
        self.samples_label.setVisible(not grid)
        self.hint.setText(
            "Tick the variables to step through. Every combination is evaluated; the others stay "
            "at their initial values." if grid else
            "Spreads the samples evenly across every free variable's bounds from tab 4.")
        self.total.setText("")
        if grid:
            try:
                total = 1
                for values in self.specification()["axes"].values():
                    total *= len(values)
                self.total.setText(f"{total:,} evaluations")
            except ValueError as exc:
                self.total.setText(str(exc))


class UncertaintyForm(QWidget):
    """Describes how well each technology assumption is known."""

    def __init__(self):
        super().__init__()
        self._assumptions = {}
        layout = QVBoxLayout(self)
        layout.addWidget(_hint(
            "Samples what you do not know exactly, such as drag or battery energy, while the "
            "vehicle stays as designed. The share of feasible samples shows how robust it is."))
        row = QHBoxLayout()
        row.addWidget(QLabel("Samples"))
        self.samples = QSpinBox()
        self.samples.setRange(1, 100000)
        self.samples.setValue(100)
        row.addWidget(self.samples)
        add, remove = QPushButton("Add assumption"), QPushButton("Remove selected")
        add.setToolTip("Adds the next assumption with a range of 10% either side")
        add.clicked.connect(lambda: self.add_row())
        remove.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        layout.addLayout(row)
        self.table = SheetTable(["Assumption", "Distribution", "Lower / mean",
                                 "Upper / std deviation"])
        self.table.setItemDelegateForColumn(0, ChoiceDelegate(
            lambda: [(k, f"Current value {v:g}") for k, v in self._assumptions.items()], self.table))
        self.table.setItemDelegateForColumn(1, ChoiceDelegate(lambda: DISTRIBUTIONS, self.table))
        self.table.itemChanged.connect(self._on_changed)
        layout.addWidget(self.table, 1)

    def set_assumptions(self, assumptions):
        """Offer the open study's assumptions; rows it does not have are dropped."""
        self._assumptions = dict(assumptions)
        for row in reversed(range(self.table.rowCount())):
            if self._text(row, 0) not in self._assumptions:
                self.table.removeRow(row)
        if not self.table.rowCount():
            self.add_row()

    def _text(self, row, column):
        item = self.table.item(row, column)
        return item.text().strip() if item else ""

    def add_row(self):
        used = {self._text(row, 0) for row in range(self.table.rowCount())}
        name = next((k for k, v in self._assumptions.items() if k not in used and v), None)
        if name is None:
            return
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._fill(row, name, "uniform")
        self.table.fit_columns()

    def _fill(self, row, name, distribution):
        """Write a sensible starting range around the assumption's present value."""
        value = self._assumptions.get(name, 0.0)
        spread = abs(value) * 0.1 or 0.1
        numbers = (value, spread / 2) if distribution == "normal" else (value - spread, value + spread)
        self.table.blockSignals(True)
        for column, text in enumerate((name, distribution, *(f"{n:.6g}" for n in numbers))):
            self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.blockSignals(False)

    def _on_changed(self, item):
        # The numbers belong to the previous choice, so start them again.
        if item.column() in (0, 1):
            self._fill(item.row(), self._text(item.row(), 0), self._text(item.row(), 1))

    def specification(self):
        inputs = {}
        for row in range(self.table.rowCount()):
            name, distribution = self._text(row, 0), self._text(row, 1)
            if name in inputs:
                raise ValueError(f"Assumption {name} is listed twice")
            first = _number(self.table, row, 2, name)
            second = _number(self.table, row, 3, name)
            if distribution == "normal":
                if second <= 0:
                    raise ValueError(f"{name} needs a positive standard deviation")
                inputs[name] = {"distribution": "normal", "mean": first, "std": second}
            else:
                if second < first:
                    raise ValueError(f"{name}: the lower limit is above the upper limit")
                inputs[name] = {"distribution": "uniform", "lower": first, "upper": second}
        if not inputs:
            raise ValueError("Add at least one uncertain assumption")
        return {"samples": self.samples.value(), "inputs": inputs}


class SpecificationForm(QTabWidget):
    """Sweep and uncertainty settings, with the raw JSON kept for advanced use."""

    def __init__(self):
        super().__init__()
        self.sweep, self.uncertainty = SweepForm(), UncertaintyForm()
        self.addTab(self.sweep, "Sweep settings")
        self.addTab(self.uncertainty, "Uncertainty settings")
        advanced = QWidget()
        layout = QVBoxLayout(advanced)
        self.use_json = QCheckBox("Use this JSON instead of the forms")
        layout.addWidget(self.use_json)
        row = QHBoxLayout()
        for text, form in (("Copy from sweep form", self.sweep),
                           ("Copy from uncertainty form", self.uncertainty)):
            button = QPushButton(text)
            button.clicked.connect(lambda _, f=form: self._copy(f))
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        self.json = QTextEdit('{"kind": "latin_hypercube", "samples": 25}')
        self.json.setAcceptRichText(False)
        layout.addWidget(self.json, 1)
        self.addTab(advanced, "Advanced")

    def set_study(self, study):
        self.sweep.set_variables(study.variables)
        self.uncertainty.set_assumptions(study.vehicle.assumptions)

    def _copy(self, form):
        try:
            self.json.setPlainText(json.dumps(form.specification(), indent=2))
            self.use_json.setChecked(True)
        except ValueError as exc:
            self.json.setPlainText(f"// {exc}")

    def specification(self, mode):
        """The specification for a run mode; modes without settings get {}."""
        if mode not in ("sweep", "uncertainty"):
            return {}
        if self.use_json.isChecked():
            try:
                data = json.loads(self.json.toPlainText() or "{}")
            except json.JSONDecodeError as exc:
                raise ValueError(f"The JSON on the Advanced tab is not valid: {exc}") from exc
            if not isinstance(data, dict):
                raise ValueError("The JSON on the Advanced tab must be an object")
            return data
        return (self.sweep if mode == "sweep" else self.uncertainty).specification()
