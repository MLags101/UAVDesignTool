"""Behaviour of the desktop app that once lost data, crashed or misled."""
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
# The user's own theme and recent projects must not be touched.
os.environ["UAV_DESIGN_SETTINGS"] = os.path.join(tempfile.mkdtemp(prefix="uav-settings-"), "settings.ini")
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from uav_app import tool_base
from uav_app.controllers import ProjectController
from uav_app.generator import escape_tex, escape_tex_block, generate_overleaf_zip
from uav_app.models import ProjectModel, check_parameter_config
from uav_app.views import MainWindow

BUTTON = QMessageBox.StandardButton
TOOL = '''TOOL_METADATA = {{"name": "{name}", "inputs": [
    {{"key": "x", "label": "X", "type": "number", "min": 0, "max": 10, "default": "1"}}]}}
import time
def run(inputs):
    time.sleep({delay})
    return {{"text": "{name} got " + inputs["x"], "warnings": {warnings},
            "outputs": {{"Result": {{"value": 3.0, "unit": "kg"}}}}}}
'''


class ModelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.model = ProjectModel()
        self.model.create_project("Kite", "Engineer", "First", "", self.folder)

    def rewrite(self, change):
        data = json.loads(Path(self.model.json_path).read_text(encoding="utf-8"))
        change(data)
        Path(self.model.json_path).write_text(json.dumps(data), encoding="utf-8")

    def reload(self):
        model = ProjectModel()
        model.load_project(self.model.json_path)
        return model

    def test_creating_a_project_never_overwrites_one(self):
        other = ProjectModel()
        with self.assertRaises(FileExistsError):
            other.create_project("Kite", "Someone", "Second", "", self.folder)
        self.assertIsNone(other.project_dir)
        self.assertEqual(self.reload().data.summary, "First")

    def test_similar_note_names_keep_separate_files(self):
        stage = self.model.data.stages["Detail"]
        for name in ("a/b", "a_b", "A_B"):
            stage.notes[name] = {"file": self.model.note_filename("Detail", name), "content": name}
        self.model.save_project()
        notes = self.reload().data.stages["Detail"].notes
        self.assertEqual({k: v["content"] for k, v in notes.items()}, {n: n for n in ("a/b", "a_b", "A_B")})

    def test_renamed_note_survives_until_the_project_is_saved(self):
        stage = self.model.data.stages["Detail"]
        for name in ("one", "two"):
            stage.notes[name] = {"file": self.model.note_filename("Detail", name), "content": name}
        self.model.save_project()
        self.model.rename_note("Detail", "one", "uno")
        # Nothing saved yet, so what is on disk must still be complete.
        self.assertEqual(self.reload().data.stages["Detail"].notes["one"]["content"], "one")
        self.model.save_project()
        notes = self.reload().data.stages["Detail"].notes
        self.assertEqual(list(notes), ["uno", "two"])
        self.assertEqual(notes["uno"]["content"], "one")
        self.assertEqual(len(list((Path(self.model.project_dir) / "Detail").glob("*.md"))), 2)

    def test_deleting_then_adding_the_same_note_keeps_the_new_one(self):
        stage = self.model.data.stages["Detail"]
        stage.notes["n"] = {"file": self.model.note_filename("Detail", "n"), "content": "old"}
        self.model.save_project()
        self.model.delete_note("Detail", "n")
        stage.notes["n"] = {"file": self.model.note_filename("Detail", "n"), "content": "new"}
        self.model.save_project()
        self.assertEqual(self.reload().data.stages["Detail"].notes["n"]["content"], "new")

    def test_empty_parameter_list_is_kept(self):
        self.model.data.stages["Conceptual"].parameters_config = []
        self.model.save_project()
        self.assertEqual(self.reload().data.stages["Conceptual"].parameters_config, [])

    def test_malformed_project_is_refused_and_changes_nothing(self):
        bad = Path(self.folder) / "bad.json"
        for content in ("[]", "{", '{"stages": []}', '{"version": 1, "vehicle": {}}', '{"stages": {"Detail": {"images": ["x"]}}}',
                        '{"tools": [1]}', '{"version": 99}', '{"version": "3"}', '{"optimization": []  , "stages": 4}',
                        '{"stages": {"Detail": {"parameters_config": [{"required": true}]}}}'):
            bad.write_text(content, encoding="utf-8")
            with self.subTest(content), self.assertRaises(ValueError):
                self.model.load_project(str(bad))
            self.assertEqual(self.model.data.name, "Kite")
            self.assertTrue(self.model.json_path.endswith("Kite.json"))

    def test_note_file_cannot_leave_the_stage_folder(self):
        outside = Path(self.model.project_dir) / "secret.md"
        outside.write_text("secret", encoding="utf-8")
        self.rewrite(lambda d: d["stages"]["Detail"].update(notes={"n": {"file": "../secret.md"}}))
        self.assertNotIn("secret", self.reload().data.stages["Detail"].notes["n"]["content"])

    def test_parameter_config_validation(self):
        self.assertEqual(check_parameter_config([{"name": " A "}]), [{"name": "A", "required": False}])
        for bad in ({}, ["A"], [{"name": ""}], [{"name": "A"}, {"name": "A"}]):
            with self.subTest(bad), self.assertRaises(ValueError):
                check_parameter_config(bad)


class ExportTests(unittest.TestCase):
    def export(self, name="Kite", images=()):
        with tempfile.TemporaryDirectory() as folder:
            model = ProjectModel()
            model.create_project("Kite", "", "", "", folder)
            model.data.name = name
            stage = model.data.stages["Detail"]
            for i, (relative, content) in enumerate(images):
                path = Path(model.project_dir) / relative
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(content)
                stage.images.append({"path": relative, "caption": str(i)})
            with zipfile.ZipFile(generate_overleaf_zip(model, ["Detail"], {})) as archive:
                return {n: archive.read(n) for n in archive.namelist()}

    def test_project_names_with_path_characters_export(self):
        self.assertIn("main.tex", self.export("A/B: C"))

    def test_images_with_the_same_name_stay_apart(self):
        files = self.export(images=[("images/a b.jpg", b"one"), ("Detail/a b.jpg", b"two")])
        pictures = {n: c for n, c in files.items() if n.startswith("images/")}
        self.assertEqual(sorted(pictures.values()), [b"one", b"two"])
        for name in pictures:
            self.assertNotIn(" ", name)
            self.assertIn(name, files["main.tex"].decode())

    def test_images_latex_cannot_read_become_png(self):
        import io
        from PIL import Image
        buffer = io.BytesIO()
        Image.new("RGB", (4, 4), "red").save(buffer, "BMP")
        files = self.export(images=[("images/chart.bmp", buffer.getvalue())])
        self.assertTrue(files["images/chart.png"].startswith(b"\x89PNG"))

    def test_symbols_the_tools_print_become_latex(self):
        text = escape_tex("≥ √ η ≈ → m⁻¹ C₀ 中")
        self.assertTrue(text.isascii() or all(ord(c) < 0x180 for c in text), text)
        for expected in (r"\geq", r"\surd", r"\eta", r"\approx", r"\rightarrow", r"\textsubscript{0}"):
            self.assertIn(expected, text)

    def test_line_break_is_not_followed_by_an_argument(self):
        for start in ("[x]", "* item", "  [x]"):
            after = escape_tex_block("first\n" + start).split("\\\\\n")[1].lstrip()
            self.assertTrue(after.startswith("{"), after)


class WindowCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.model = ProjectModel()
        self.model.create_project("Kite", "Engineer", "", "", self.folder)
        self.view = MainWindow()
        self.controller = ProjectController(self.view, self.model)
        self.controller._setup_project_ui(is_loaded=True)
        self.workspace = self.controller.optimization_workspace
        self.addCleanup(self.close)
        # An unexpected question would block forever; an exception in a slot would abort.
        self.failures = []
        for target in ("question", "critical", "warning", "information"):
            patcher = patch.object(QMessageBox, target, side_effect=self.unexpected(target))
            patcher.start()
            self.addCleanup(patcher.stop)
        previous = sys.excepthook
        sys.excepthook = lambda kind, value, trace: self.failures.append(value)
        self.addCleanup(lambda: setattr(sys, "excepthook", previous))
        self.addCleanup(lambda: self.assertEqual(self.failures, []))

    def unexpected(self, kind):
        def show(*args, **_kwargs):
            self.failures.append(AssertionError(f"unexpected {kind}: {args[1:]}"))
            return BUTTON.Cancel
        return show

    def close(self):
        self.controller._leave_project()
        self.view.hide()
        self.view.deleteLater()
        self.app.processEvents()

    def wait(self, done, seconds=20):
        for _ in range(int(seconds * 50)):
            if done():
                return
            QTest.qWait(20)
        self.fail("timed out")

    def add_tool(self, name, delay=0, warnings=()):
        path = Path(self.folder) / f"{name}.py"
        path.write_text(TOOL.format(name=name, delay=delay, warnings=list(warnings)), encoding="utf-8")
        _, metadata = tool_base.ToolManager.load_tool_from_file(str(path))
        self.controller._add_tools([(str(path), metadata)])

    def fill_stage(self, stage="Conceptual"):
        page = self.view.stage_views[stage]
        for edit in page["param_widgets"].values():
            edit.setText("value")
        page["review_cb"].setChecked(True)
        self.controller.complete_stage(stage)
        return page


class StageTests(WindowCase):
    def test_escape_returns_a_detached_stage(self):
        page = self.view.stage_views["Conceptual"]
        for close in (lambda w: QTest.keyClick(w, Qt.Key.Key_Escape), lambda w: w.close()):
            self.controller.detach_stage("Conceptual")
            window = self.controller.detached_stages["Conceptual"]
            self.assertIsNot(self.view.central_stack.widget(0), page["widget"])
            close(window)
            QTest.qWait(20)
            self.assertIs(self.view.central_stack.widget(0), page["widget"])
            self.assertEqual(self.controller.detached_stages, {})
            self.assertEqual(self.view.central_stack.count(), 5)

    def test_completed_stage_reopens_when_a_value_is_cleared(self):
        page = self.fill_stage()
        stage = self.model.data.stages["Conceptual"]
        self.assertTrue(stage.completed)
        self.assertEqual(page["complete_btn"].text(), "Reopen Stage")
        page["param_widgets"]["Wing Type"].setText("")
        self.controller.save_project()
        self.assertFalse(stage.completed)
        self.assertFalse(self.view.doc_view["doc_include"]["Conceptual"].isEnabled())

    def test_stage_can_be_reopened_by_hand(self):
        page = self.fill_stage()
        page["complete_btn"].click()
        self.assertFalse(self.model.data.stages["Conceptual"].completed)
        self.assertFalse(page["review_cb"].isChecked())

    def import_config(self, data):
        path = Path(self.folder) / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            self.controller.import_params()

    def test_malformed_parameter_import_changes_nothing(self):
        before = self.model.data.stages["Detail"].parameters_config
        with patch.object(QMessageBox, "critical") as shown:
            self.import_config({"stages": {"Conceptual": [{"name": "New"}], "Detail": [{"required": 1}]}})
            self.import_config([1])
        self.assertEqual(shown.call_count, 2)
        self.assertIs(self.model.data.stages["Detail"].parameters_config, before)
        self.assertNotEqual(self.model.data.stages["Conceptual"].parameters_config[0]["name"], "New")

    def test_import_keeps_text_typed_just_before_it(self):
        self.view.stage_views["Conceptual"]["param_widgets"]["Wing Type"].setText("Swept")
        self.import_config({"stages": {"Conceptual": [{"name": "Wing Type"}, {"name": "New"}]}})
        self.assertEqual(self.view.stage_views["Conceptual"]["param_widgets"]["Wing Type"].text(), "Swept")

    def test_import_asks_before_discarding_values(self):
        self.view.stage_views["Conceptual"]["param_widgets"]["Wing Type"].setText("Swept")
        with patch.object(QMessageBox, "question", return_value=BUTTON.No) as asked:
            self.import_config({"stages": {"Conceptual": [{"name": "Other"}]}})
        asked.assert_called_once()
        self.assertEqual(self.model.data.stages["Conceptual"].parameters["Wing Type"], "Swept")


class ToolTests(WindowCase):
    def test_result_never_reaches_another_tool(self):
        self.add_tool("Slow", delay=0.4)
        self.add_tool("Quick")
        self.controller._focus_tool(1)
        self.assertEqual(self.controller.tool_form.tool_data["name"], "Slow")
        self.controller.tool_form.run()
        self.controller._focus_tool(0)
        self.wait(lambda: not self.controller.tool_workers)
        self.assertEqual(self.controller.tool_form.output.toPlainText(), "")

    def test_warnings_are_shown(self):
        self.add_tool("Careful", warnings=["Margin is thin"])
        form = self.controller.tool_form
        form.run()
        self.wait(form.run_btn.isEnabled)
        self.assertFalse(form.banner.isHidden())
        self.assertIn("Margin is thin", form.banner.text())

    def test_run_uses_the_current_project_value(self):
        self.controller.save_outputs_to_stage({"Span": {"value": 2, "unit": ""}}, "Detail")
        self.add_tool("Follow")
        form = self.controller.tool_form
        form.sources["x"].setCurrentText("[Detail] Span")
        self.assertEqual(form.inputs["x"].text(), "2")
        self.view.stage_views["Detail"]["param_widgets"]["Span"].setText("3")
        form.run()
        self.wait(form.run_btn.isEnabled)
        self.assertEqual(form.output.toPlainText(), "Follow got 3")
        self.view.stage_views["Detail"]["param_widgets"]["Span"].setText("")
        form.run()
        self.assertIn("no longer have a value", form.output.toPlainText())

    def test_declared_limits_are_enforced(self):
        self.add_tool("Limited")
        form = self.controller.tool_form
        form.inputs["x"].setText("11")
        form.run()
        self.wait(form.run_btn.isEnabled)
        self.assertEqual(form.output.toPlainText(), "Error: X must be at most 10 (got 11).")
        form.reset()
        self.assertEqual(form.inputs["x"].text(), "1")

    def test_library_adds_bundled_tools(self):
        from uav_app.tool_panel import ToolLibraryDialog
        dialog = ToolLibraryDialog(self.view, os.path.join(self.model.project_dir, "Tools"), set())
        self.assertEqual(len(dialog._leaves), 47)
        dialog.search.setText("constraint")
        shown = [item for item in dialog._leaves if not item.isHidden()]
        self.assertTrue(0 < len(shown) < 10)
        for item in shown[:2]:
            item.setCheckState(0, Qt.CheckState.Checked)
        chosen = dialog.selected()
        self.assertEqual(len(chosen), 2)
        self.controller._add_tools([(e["path"], e["metadata"]) for e in chosen])
        self.assertEqual(len(self.model.data.tools), 2)
        for tool in self.model.data.tools:
            self.assertTrue(os.path.exists(os.path.join(self.model.project_dir, "Tools", tool["filename"])))
        again = ToolLibraryDialog(self.view, os.path.join(self.model.project_dir, "Tools"),
                                  {t["filename"] for t in self.model.data.tools})
        self.assertEqual(sum(item.text(1) == "In project" for item in again._leaves), 2)

    def test_edited_tool_is_replaced_only_on_request(self):
        self.add_tool("Mine")
        copy = Path(self.model.project_dir) / "Tools" / "Mine.py"
        copy.write_text(copy.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
        with patch.object(QMessageBox, "question", return_value=BUTTON.No):
            self.add_tool("Mine")
        self.assertIn("# edited", copy.read_text(encoding="utf-8"))


class ProjectSwitchTests(WindowCase):
    def second_project(self):
        other = ProjectModel()
        other.create_project("Glider", "", "", "", self.folder)
        return other.json_path

    def test_switching_and_closing_projects(self):
        self.controller._load_from_path(self.second_project())
        self.assertEqual(self.model.data.name, "Glider")
        self.assertEqual(self.view.central_stack.count(), 5)
        self.app.sendPostedEvents(None, 52)  # DeferredDelete
        self.assertEqual(len(self.view.findChildren(type(self.view.tools_dock))), 1)
        self.controller.close_project()
        self.assertFalse(self.view.project_ui_ready)
        self.assertIsNone(self.model.project_dir)

    def test_failed_open_leaves_the_project_usable(self):
        bad = Path(self.folder) / "bad.json"
        bad.write_text("[]", encoding="utf-8")
        with patch.object(QMessageBox, "critical") as shown:
            self.controller._load_from_path(str(bad))
        shown.assert_called_once()
        self.view.stage_views["Detail"]["param_widgets"]["Wing Parameters"].setText("x")
        self.assertTrue(self.controller.save_project())
        self.assertEqual(self.model.data.name, "Kite")

    def test_shortcuts_stay_unique_after_switching(self):
        self.controller._load_from_path(self.second_project())
        self.app.sendPostedEvents(None, 52)  # DeferredDelete
        from PyQt6.QtGui import QAction
        saves = [a for a in self.view.findChildren(QAction) if a.shortcut().toString() == "Ctrl+S"]
        self.assertEqual(len(saves), 1)

    def test_unsaved_edits_prompt_and_cancel_keeps_everything(self):
        path = self.second_project()
        self.view.stage_views["Detail"]["param_widgets"]["Wing Parameters"].setText("kept")
        with patch.object(QMessageBox, "question", return_value=BUTTON.Cancel):
            self.controller._switch_to(path)
        self.assertEqual(self.model.data.name, "Kite")
        self.assertTrue(self.controller.autosave_timer.isActive())
        with patch.object(QMessageBox, "question", return_value=BUTTON.Save):
            self.controller._switch_to(path)
        self.assertEqual(self.model.data.name, "Glider")
        kite = ProjectModel()
        kite.load_project(str(Path(self.folder) / "Kite" / "Kite.json"))
        self.assertEqual(kite.data.stages["Detail"].parameters["Wing Parameters"], "kept")

    def test_tools_panel_steps_aside_for_the_workbench(self):
        self.view.show()
        self.view.sidebar_list.setCurrentRow(4)
        self.assertTrue(self.view.tools_dock.isHidden())
        self.view.sidebar_list.setCurrentRow(0)
        self.assertFalse(self.view.tools_dock.isHidden())
        self.view.tools_dock.close()
        self.view.sidebar_list.setCurrentRow(4)
        self.view.sidebar_list.setCurrentRow(1)
        self.assertTrue(self.view.tools_dock.isHidden(), "a panel the user closed came back")


class OptimizationTests(WindowCase):
    def finish(self):
        self.wait(lambda: self.workspace.process is None)

    def test_cancelled_run_leaves_the_app_alive(self):
        self.workspace.start("evaluate")
        self.workspace.cancel()
        self.finish()
        QTest.qWait(3300)  # the kill timer fires after three seconds

    def test_cancelling_the_close_prompt_keeps_the_run(self):
        self.workspace.start("evaluate")
        with patch.object(QMessageBox, "question", return_value=BUTTON.No):
            self.view.close()
        self.assertIsNotNone(self.workspace.process)
        self.finish()
        self.assertIsNotNone(self.workspace.result)

    def test_work_saved_outside_the_app_is_listed(self):
        from uavlib.optimization import evaluate, template
        from uavlib.optimization.schema import OptimizationResult
        study = template("multirotor")
        study.name = "From MCP"
        baseline = evaluate(study)
        self.workspace.store.save_study(study)
        self.workspace.store.save_run(study, OptimizationResult(
            "completed", baseline, [baseline], input_hash=study.fingerprint()))
        damaged = Path(self.model.project_dir) / "Optimization/studies/damaged.json"
        damaged.write_text("[]", encoding="utf-8")
        for _ in range(2):  # listing twice must not add twice
            self.workspace.refresh_saved()
        self.assertEqual([self.workspace.saved.itemText(i) for i in range(self.workspace.saved.count())], ["From MCP"])
        self.assertEqual(self.workspace.saved_runs.itemText(0), "From MCP · completed")
        self.workspace.open_study()
        self.assertEqual(self.workspace.loaded.vehicle.family, "multirotor")

    def test_uncertainty_sample_cannot_be_applied(self):
        from uavlib.optimization import assess_uncertainty
        study = self.workspace.loaded
        self.workspace.run_study = study
        self.workspace.result = assess_uncertainty(study, {}, {
            "samples": 1, "inputs": {"cd0": {"lower": .01, "upper": .02}}}).to_dict()
        self.workspace.result["candidates"] = self.workspace.result["evaluations"]
        self.workspace.candidates.setRowCount(1)
        self.workspace.candidates.selectRow(0)
        with patch.object(QMessageBox, "warning") as shown:
            self.workspace.apply_selected()
        self.assertIn("uncertainty sample", shown.call_args[0][2])
        self.assertEqual(self.model.data.optimization["applied"], [])

    def test_missing_run_does_not_break_the_comparison(self):
        from PyQt6.QtWidgets import QDialog
        self.model.data.optimization["runs"].append(
            {"study": "Gone", "path": "Optimization/runs/gone", "status": "completed"})
        with patch.object(QDialog, "exec") as opened:
            self.workspace.compare_runs()
        opened.assert_called_once()

    def test_analysis_uses_the_selected_candidate(self):
        from uavlib.optimization import evaluate
        from uavlib.optimization.schema import OptimizationResult
        study = self.workspace.loaded
        candidate = evaluate(study, {"wing_area": 0.8})
        self.workspace.result = OptimizationResult(
            "completed", candidate, [candidate], input_hash=study.fingerprint()).to_dict()
        self.workspace.candidates.setRowCount(1)
        self.workspace.candidates.selectRow(0)
        self.assertEqual(self.workspace._design_point(study), {})
        self.workspace.at_candidate.setChecked(True)
        point = self.workspace._design_point(study)
        self.assertEqual(point["wing_area"], 0.8)
        self.assertTrue(evaluate(study, point).valid)

    def test_forms_build_working_specifications(self):
        from uavlib.optimization import assess_uncertainty, sweep
        form, study = self.workspace.specification, self.workspace.loaded
        self.assertEqual(form.specification("evaluate"), {})
        self.assertEqual(form.specification("sweep"), {"kind": "latin_hypercube", "samples": 25})
        form.sweep.method.setCurrentIndex(1)
        for row in range(2):
            form.sweep.axes.item(row, 3).setText("2")
        self.assertEqual(len(sweep(study, form.specification("sweep")).evaluations), 4)
        form.uncertainty.samples.setValue(2)
        form.uncertainty.table.item(0, 1).setText("normal")
        spec = form.specification("uncertainty")
        self.assertEqual(spec["inputs"]["cd0"]["distribution"], "normal")
        self.assertEqual(spec["inputs"]["cd0"]["mean"], study.vehicle.assumptions["cd0"])
        self.assertEqual(len(assess_uncertainty(study, {}, spec).evaluations), 2)
        form.use_json.setChecked(True)
        form.json.setPlainText('{"samples": 7}')
        self.assertEqual(form.specification("sweep"), {"samples": 7})
        form.json.setPlainText("{")
        with self.assertRaises(ValueError):
            form.specification("sweep")

    def test_added_rows_are_valid_and_dropdowns_fit_the_family(self):
        from PyQt6.QtWidgets import QPushButton
        for family in ("fixed_wing", "supersonic", "rocket"):
            self.workspace.family.setCurrentIndex(self.workspace.family.findData(family))
            self.workspace.mark_clean()
            self.workspace.new_template()
            self.assertEqual("accelerate" in dict(self.workspace._segment_kinds()), family == "supersonic")
            if family != "rocket":
                before = self.workspace.variables.rowCount()
                for button in self.workspace.findChildren(QPushButton):
                    if button.text() == "Add row":
                        button.click()
                self.assertEqual(self.workspace.variables.rowCount(), before + 1)
                self.workspace.read_editor()

    def test_choice_editor_writes_the_picked_value(self):
        table = self.workspace.mission
        delegate = table.itemDelegateForColumn(1)
        index = table.model().index(0, 1)
        editor = delegate.createEditor(table.viewport(), None, index)
        delegate.setEditorData(editor, index)
        self.assertEqual(editor.currentText(), "cruise")
        editor.setCurrentText("climb")
        delegate.setModelData(editor, table.model(), index)
        self.assertEqual(table.item(0, 1).text(), "climb")

    def test_edited_study_is_not_dropped_silently(self):
        self.workspace.name.setText("Edited")
        with patch.object(QMessageBox, "question", return_value=BUTTON.Cancel):
            self.workspace.new_template()
        self.assertEqual(self.workspace.name.text(), "Edited")
        self.workspace.mark_clean()


if __name__ == "__main__":
    unittest.main()
