"""Keep the app alive, and leave a trace, when something unexpected goes wrong.

PyQt6 aborts the whole process when a slot raises and no exception hook is
installed, which would lose any work not saved yet.
"""

import datetime
import os
import sys
import traceback

from .theme import APP_NAME


def log_path() -> str:
    from PyQt6.QtCore import QStandardPaths

    folder = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation) or os.path.expanduser("~")
    return os.path.join(folder, f"{APP_NAME}-errors.log")


def write_log(text: str) -> str:
    """Append to the error log; returns its path, or "" if it cannot be written."""
    try:
        path = log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(f"--- {datetime.datetime.now().isoformat(timespec='seconds')}\n{text}\n")
        return path
    except OSError:
        return ""


def install_exception_hook(parent=None):
    """Report unhandled errors in a dialog instead of letting Qt abort."""
    showing = []

    def hook(kind, value, trace):
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, value, trace)
            return
        details = "".join(traceback.format_exception(kind, value, trace))
        path = write_log(details)
        if sys.stderr is not None:  # None in the windowed executable
            sys.stderr.write(details)

        from PyQt6.QtCore import QThread
        from PyQt6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance()
        # One dialog at a time: a failing timer would otherwise bury the screen.
        if app is None or showing or QThread.currentThread() is not app.thread():
            return
        showing.append(True)
        try:
            box = QMessageBox(parent)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Something went wrong")
            box.setText(f"That action failed: {value or kind.__name__}")
            box.setInformativeText(
                "The app is still running. Save your project before continuing."
                + (f"\n\nDetails were written to:\n{path}" if path else ""))
            box.setDetailedText(details)
            box.exec()
        finally:
            showing.clear()

    sys.excepthook = hook
    return hook
