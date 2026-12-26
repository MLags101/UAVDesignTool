"""The form that runs one tool, and the dialog that adds bundled tools."""

import filecmp
import os

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFontMetrics, QPixmap
from PyQt6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                             QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                             QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .models import STAGE_NAMES
from .theme import monospace_font
from .tool_base import (ToolError, ToolManager, ToolWorker, bundled_tool_folders, discover_tools)
from .views import accent, clear_layout, set_role
from .widgets import ImageLabel

MANUAL = "Manual"


class SourceCombo(QComboBox):
    """Chooses between typing a value and following a project parameter."""

    def __init__(self, parameters):
        super().__init__()
        self._parameters = parameters
        self.setToolTip("Type a value, or follow a parameter stored on one of the stages")
        self.setMaximumWidth(160)
        self.refresh()

    def refresh(self):
        """List the parameters that exist now, keeping the current selection."""
        current = self.currentText()
        self.blockSignals(True)
        self.clear()
        self.addItem(MANUAL)
        self.addItems(list(self._parameters()))
        if current and self.findText(current) < 0:
            self.addItem(current)  # its value was cleared; say so when running
        self.setCurrentText(current or MANUAL)
        self.blockSignals(False)
        self.view().setMinimumWidth(self.view().sizeHintForColumn(0) + 24)

    def showPopup(self):
        self.refresh()
        super().showPopup()

    def parameter(self) -> str:
        return "" if self.currentIndex() <= 0 else self.currentText()


class ToolForm(QWidget):
    """Inputs, run button and results for one tool.

    Each form owns its own run. Selecting another tool deletes this widget, and
    Qt then drops the worker's queued results, so they can neither reach a
    deleted widget nor appear under a different tool.
    """

    def __init__(self, controller, tool_data, scroll_area=None):
        super().__init__()
        self.controller = controller
        self.tool_data = tool_data
        self.scroll_area = scroll_area
        self.inputs = {}    # {input key: QLineEdit or QComboBox}
        self.sources = {}   # {input key: SourceCombo}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 6, 0)

        title = set_role(QLabel(tool_data["name"]), "heading")
        title.setWordWrap(True)
        layout.addWidget(title)
        if tool_data.get("description"):
            description = set_role(QLabel(tool_data["description"]), "subtle")
            description.setWordWrap(True)
            layout.addWidget(description)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(line)

        for spec in tool_data.get("inputs", []):
            layout.addWidget(self._build_input(spec))

        run_row = QHBoxLayout()
        self.run_btn = accent(QPushButton("Run Tool"))
        self.run_btn.setMinimumHeight(34)
        self.run_btn.clicked.connect(self.run)
        run_row.addWidget(self.run_btn, 1)
        reset_btn = QPushButton("Reset")
        reset_btn.setToolTip("Put every input back to its default")
        reset_btn.clicked.connect(self.reset)
        run_row.addWidget(reset_btn)
        layout.addLayout(run_row)

        self.output_header = QWidget()
        header = QHBoxLayout(self.output_header)
        header.setContentsMargins(0, 6, 0, 0)
        header.addWidget(set_role(QLabel("Output"), "subtle"))
        header.addStretch()
        copy_btn = QPushButton("Copy")
        copy_btn.clicked.connect(
            lambda: QApplication.clipboard().setText(self.output.toPlainText()))
        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self.clear_output)
        header.addWidget(copy_btn)
        header.addWidget(clear_btn)
        layout.addWidget(self.output_header)

        self.banner = set_role(QLabel(""), "warning")
        self.banner.setWordWrap(True)
        self.banner.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.banner.hide()
        layout.addWidget(self.banner)

        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setFont(monospace_font())
        self.output.setPlaceholderText("Results appear here after running the tool.")
        self.output.setFixedHeight(120)
        layout.addWidget(self.output)

        self.extras = QVBoxLayout()
        layout.addLayout(self.extras)
        layout.addStretch()

    # ---------------------------------------------------------------- inputs
    def _build_input(self, spec):
        """One labelled input row, rendered according to its declared type."""
        row = QWidget()
        row_layout = QVBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 6)
        row_layout.setSpacing(3)

        key, unit = spec["key"], spec.get("unit", "")
        limits = []
        if spec.get("min") is not None:
            limits.append(f"min {spec['min']:g}")
        if spec.get("max") is not None:
            limits.append(f"max {spec['max']:g}")
        help_text = "\n".join(filter(None, [spec.get("help", ""), ", ".join(limits)]))

        label = QLabel(spec.get("label", key) + (f"  ({unit})" if unit else ""))
        label.setWordWrap(True)
        label.setToolTip(help_text)
        row_layout.addWidget(label)

        kind = spec.get("type", "text")
        if kind == "choice":
            combo = QComboBox()
            combo.addItems(spec.get("choices", []))
            combo.setToolTip(help_text)
            row_layout.addWidget(combo)
            self.inputs[key] = combo
            self._set_default(spec)
            return row

        edit = QLineEdit()
        hint = unit or ("number" if kind == "number" else "value")
        edit.setPlaceholderText(f"{hint}  ({', '.join(limits)})" if limits else hint)
        edit.setToolTip(help_text)
        edit.returnPressed.connect(self.run)
        self.inputs[key] = edit

        field_row = QHBoxLayout()
        if kind == "file":
            browse_btn = QPushButton("Browse…")
            browse_btn.clicked.connect(lambda _, e=edit: self._browse(e))
            field_row.addWidget(edit, 1)
            field_row.addWidget(browse_btn)
        else:
            source = SourceCombo(self.controller.get_all_project_parameters)
            source.currentIndexChanged.connect(lambda _, k=key: self._follow_source(k))
            self.sources[key] = source
            field_row.addWidget(source)
            field_row.addWidget(edit, 1)
        row_layout.addLayout(field_row)
        self._set_default(spec)
        return row

    def _set_default(self, spec):
        widget, default = self.inputs[spec["key"]], spec.get("default", "")
        if isinstance(widget, QComboBox):
            widget.setCurrentIndex(max(0, widget.findText(default)))
        else:
            widget.setText(default)

    def reset(self):
        for source in self.sources.values():
            source.setCurrentIndex(0)
        for spec in self.tool_data.get("inputs", []):
            self._set_default(spec)

    def _follow_source(self, key):
        """Show the followed parameter's current value; returns False if it has none."""
        name, edit = self.sources[key].parameter(), self.inputs[key]
        edit.setReadOnly(bool(name))
        edit.style().unpolish(edit)  # the read-only look is a stylesheet state
        edit.style().polish(edit)
        if not name:
            return True
        value = self.controller.get_all_project_parameters().get(name, "")
        edit.setText(str(value))
        return bool(value)

    def _browse(self, edit):
        file, _ = QFileDialog.getOpenFileName(
            self, "Select File", self.controller.model.project_dir or "")
        if file:
            edit.setText(file)

    def values(self):
        return {key: widget.currentText() if isinstance(widget, QComboBox) else widget.text()
                for key, widget in self.inputs.items()}

    # --------------------------------------------------------------- running
    def clear_output(self):
        self.output.clear()
        self.output.setFixedHeight(120)
        self.banner.hide()
        clear_layout(self.extras)

    def run(self):
        if not self.run_btn.isEnabled():
            return
        self.clear_output()

        # Stage values may have changed since the form was opened.
        missing = [self.sources[key].parameter() for key in self.sources
                   if not self._follow_source(key)]
        if missing:
            self._show_text("Error: These project parameters no longer have a value: "
                            + ", ".join(missing) + ".")
            return

        path = os.path.join(self.controller.model.project_dir, "Tools",
                            os.path.basename(self.tool_data["filename"]))
        try:
            tool, _ = ToolManager.load_tool_from_file(path)
        except Exception as exc:
            self._show_text(str(exc) if isinstance(exc, ToolError)
                            else f"Error: Failed to load tool: {exc}")
            return

        self._show_text("Running…")
        self.run_btn.setEnabled(False)
        worker = ToolWorker(tool, self.values())
        worker.result_ready.connect(self._on_result)
        worker.failed.connect(self._on_failure)
        self.controller.start_worker(worker)
        self.controller.view.status_bar.showMessage(f"Running {self.tool_data['name']}…", 2000)

    def _on_result(self, result):
        self.run_btn.setEnabled(True)
        warnings = result.get("warnings", [])
        if warnings:
            self.banner.setText("\n".join(f"⚠  {text}" for text in warnings))
            self.banner.show()
        self._show_text(result.get("text", ""))
        for figure in result.get("figures", []):
            self.extras.addWidget(self._build_figure(figure))
        if result.get("outputs"):
            self.extras.addWidget(self._build_outputs(result["outputs"]))
        name = self.tool_data["name"]
        failed = result.get("text", "").startswith("Error:")
        self.controller.view.status_bar.showMessage(
            f"{name} could not run with these inputs." if failed else f"{name} finished.", 4000)
        QTimer.singleShot(0, self._scroll_to_results)

    def _on_failure(self, message):
        self.run_btn.setEnabled(True)
        self._show_text(message)
        QTimer.singleShot(0, self._scroll_to_results)

    def _show_text(self, text):
        self.output.setPlainText(text)
        # Tall enough for the whole report, so it needs no second scrollbar.
        lines = text.count("\n") + 2
        height = QFontMetrics(self.output.font()).lineSpacing() * lines + 24
        self.output.setFixedHeight(min(max(height, 80), 460))

    def _scroll_to_results(self):
        if self.scroll_area is not None:
            bar = self.scroll_area.verticalScrollBar()
            bar.setValue(self.output_header.mapTo(self.scroll_area.widget(),
                                                  self.output_header.rect().topLeft()).y())

    # --------------------------------------------------------------- results
    def _build_figure(self, figure):
        group = QGroupBox(figure.get("title", "Figure"))
        group_layout = QVBoxLayout(group)

        pixmap = QPixmap()
        pixmap.loadFromData(figure["png"])
        picture = ImageLabel(fill_width=True)
        if pixmap.isNull():
            picture.set_message("Chart could not be rendered.")
        else:
            picture.set_picture(pixmap)
        group_layout.addWidget(picture)

        stage_combo = QComboBox()
        stage_combo.addItems(STAGE_NAMES)
        attach_btn = QPushButton("Attach to stage")
        attach_btn.setToolTip("Adds this chart to the stage's images, which the report includes")

        def attach():
            if self.controller.attach_figure(figure, stage_combo.currentText()):
                attach_btn.setText("Attached ✓")

        attach_btn.clicked.connect(attach)
        stage_combo.currentIndexChanged.connect(lambda *_: attach_btn.setText("Attach to stage"))
        save_btn = QPushButton("Save as…")
        save_btn.clicked.connect(lambda: self.controller.save_figure(figure))
        button_row = QHBoxLayout()
        for widget in (stage_combo, attach_btn, save_btn):
            button_row.addWidget(widget)
        button_row.addStretch()
        group_layout.addLayout(button_row)
        return group

    def _build_outputs(self, outputs):
        """Structured results, with a control to write them into a stage."""
        group = QGroupBox("Computed Values")
        group_layout = QVBoxLayout(group)
        for name, spec in outputs.items():
            value, unit = spec.get("value", ""), spec.get("unit", "")
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            row = QHBoxLayout()
            label = set_role(QLabel(name), "subtle")
            label.setWordWrap(True)
            row.addWidget(label, 1)
            text = QLabel(f"{f'{value:,.4g}' if number else value} {unit}".strip())
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(text)
            group_layout.addLayout(row)

        stage_combo = QComboBox()
        stage_combo.addItems(STAGE_NAMES)
        save_btn = QPushButton("Save to stage parameters")
        save_btn.setToolTip("Adds these as parameters on the selected stage, "
                            "so other tools can read them.")
        save_btn.clicked.connect(
            lambda: self.controller.save_outputs_to_stage(outputs, stage_combo.currentText()))
        button_row = QHBoxLayout()
        button_row.addWidget(stage_combo)
        button_row.addWidget(save_btn)
        button_row.addStretch()
        group_layout.addLayout(button_row)
        return group


_library = None  # the bundled scripts do not change while the app runs


def bundled_tools():
    """Bundled calculators as ``(registry, problems)``; loaded once."""
    global _library
    if _library is None:
        _library = discover_tools(bundled_tool_folders())
    return _library


class ToolLibraryDialog(QDialog):
    """Browse every bundled calculator and choose which to add to the project."""

    def __init__(self, parent, tools_dir, installed):
        """``installed`` holds the file names already listed in the project."""
        super().__init__(parent)
        self.setWindowTitle("Tool Library")
        self.resize(760, 620)
        layout = QVBoxLayout(self)
        intro = set_role(QLabel(
            "Calculators included with the app. Tick the ones this project needs; "
            "ticking a category selects everything in it."), "subtle")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search by name, category or description…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Calculator", "Status"])
        self.tree.setColumnWidth(0, 540)
        layout.addWidget(self.tree, 1)

        self.description = set_role(QLabel("Select a calculator to see what it does."), "subtle")
        self.description.setWordWrap(True)
        self.description.setMinimumHeight(54)
        self.description.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.description)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.add_btn = accent(QPushButton("Add selected"))
        buttons.addButton(self.add_btn, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        registry, problems = bundled_tools()
        self._leaves = []
        categories = {}
        order = sorted(registry.values(), key=lambda e: (e["metadata"]["category"].lower(),
                                                         e["metadata"]["name"].lower()))
        for entry in order:
            metadata, category = entry["metadata"], entry["metadata"]["category"]
            if category not in categories:
                parent_item = QTreeWidgetItem([category, ""])
                parent_item.setFlags(parent_item.flags() | Qt.ItemFlag.ItemIsAutoTristate
                                     | Qt.ItemFlag.ItemIsUserCheckable)
                parent_item.setCheckState(0, Qt.CheckState.Unchecked)
                self.tree.addTopLevelItem(parent_item)
                categories[category] = parent_item
            item = QTreeWidgetItem([metadata["name"], ""])
            filename = os.path.basename(entry["path"])
            copy = os.path.join(tools_dir, filename)
            if filename in installed and os.path.exists(copy):
                same = filecmp.cmp(entry["path"], copy, shallow=False)
                item.setText(1, "In project" if same else "Differs from library")
                if not same:
                    item.setToolTip(1, "The project's copy is an older version or was edited. "
                                       "Adding it again replaces that copy.")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Unchecked)
            item.setData(0, Qt.ItemDataRole.UserRole, entry)
            categories[category].addChild(item)
            self._leaves.append(item)
        self.tree.expandAll()
        self.tree.itemChanged.connect(self._update_count)
        self.tree.currentItemChanged.connect(self._describe)
        if problems:
            self.description.setText("Some calculators could not be loaded:\n" + "\n".join(problems))
        elif not registry:
            self.description.setText("No bundled calculators were found with this copy of the app.")
        self._update_count()

    def selected(self):
        """Chosen entries: ``{"tool", "metadata", "path"}``."""
        return [item.data(0, Qt.ItemDataRole.UserRole) for item in self._leaves
                if item.checkState(0) == Qt.CheckState.Checked]

    def _update_count(self, *_):
        count = len(self.selected())
        self.add_btn.setEnabled(count > 0)
        self.add_btn.setText(f"Add {count} selected" if count else "Add selected")

    def _describe(self, item, _previous=None):
        entry = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if entry:
            self.description.setText(entry["metadata"]["description"] or "No description.")

    def _filter(self, text):
        words = text.lower().split()
        for item in self._leaves:
            metadata = item.data(0, Qt.ItemDataRole.UserRole)["metadata"]
            haystack = " ".join((metadata["name"], metadata["category"],
                                 metadata["description"])).lower()
            item.setHidden(not all(word in haystack for word in words))
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            parent.setHidden(all(parent.child(j).isHidden() for j in range(parent.childCount())))
