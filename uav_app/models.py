import json
import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

STAGE_NAMES = ("Conceptual", "Preliminary", "Detail")
IMAGES_DIRNAME = "images"


def sanitize_filename(name: str) -> str:
    """Make an arbitrary user string safe to use as a file name."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned[:120] or "untitled"


def atomic_text(path: str, text: str):
    """Write a text file through a temporary one, so a failed write keeps the old copy."""
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp_path, path)


def default_stage_configs() -> Dict[str, List[Dict[str, Any]]]:
    return {
        "Conceptual": [
            {"name": "Configuration Type", "required": True},
            {"name": "Wing Type", "required": True},
            {"name": "Tail Type", "required": True},
            {"name": "Fuselage Geometry", "required": True},
            {"name": "Engine Type", "required": True},
            {"name": "Landing Gear Type", "required": True},
        ],
        "Preliminary": [
            {"name": "Max Takeoff Weight (W_TO)", "required": True},
            {"name": "Wing Area (S)", "required": True},
            {"name": "Engine Thrust/Power (T/P)", "required": True},
            {"name": "Autopilot Preliminary Data", "required": True},
        ],
        "Detail": [
            {"name": "Wing Parameters", "required": True},
            {"name": "Tail Parameters", "required": True},
            {"name": "Fuselage Parameters", "required": True},
            {"name": "Landing Gear Parameters", "required": True},
            {"name": "Engine Parameters", "required": True},
            {"name": "Autopilot Parameters", "required": True},
            {"name": "Subsystems Parameters", "required": True},
        ],
    }


def _expect(value: Any, kind: type, what: str) -> Any:
    if not isinstance(value, kind):
        raise ValueError(f"This project file is damaged: {what} is not in the expected format.")
    return value


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def check_parameter_config(config: Any) -> List[Dict[str, Any]]:
    """Validate a list of stage parameters and return it in canonical form."""
    if not isinstance(config, list):
        raise ValueError("Parameters must be a list of entries with a 'name'.")
    cleaned, seen = [], set()
    for entry in config:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Every parameter needs a non-empty text 'name'.")
        name = name.strip()
        if name in seen:
            raise ValueError(f"Parameter '{name}' is listed twice.")
        seen.add(name)
        cleaned.append({**entry, "name": name, "required": bool(entry.get("required", False))})
    return cleaned


@dataclass
class UAVStage:
    parameters: Dict[str, str] = field(default_factory=dict)
    images: List[Dict[str, str]] = field(default_factory=list)
    notes: Dict[str, Dict[str, str]] = field(default_factory=dict)
    completed: bool = False
    review_state: bool = False
    parameters_config: List[Dict[str, Any]] = field(default_factory=list)

    def required_names(self) -> List[str]:
        return [p["name"] for p in self.parameters_config if p.get("required")]

    def missing_required(self) -> List[str]:
        """Required parameters that have no value yet."""
        return [n for n in self.required_names()
                if not str(self.parameters.get(n, "")).strip()]

    def reopen_if_incomplete(self) -> bool:
        """A stage cannot stay complete once its values or review are withdrawn."""
        if self.completed and (self.missing_required() or not self.review_state):
            self.completed = False
            return True
        return False

    def completion_ratio(self) -> float:
        """Fraction of required parameters that currently hold a value."""
        required = self.required_names()
        if not required:
            return 1.0
        return 1.0 - len(self.missing_required()) / len(required)


@dataclass
class UAVProject:
    name: str = ""
    author: str = ""
    summary: str = ""
    image: Optional[str] = None
    tools: List[Dict[str, Any]] = field(default_factory=list)
    stages: Dict[str, UAVStage] = field(default_factory=dict)
    optimization: Dict[str, Any] = field(default_factory=lambda: {"studies": [], "runs": [], "applied": []})

    def __post_init__(self):
        if not self.stages:
            self.stages = {
                name: UAVStage(parameters_config=config)
                for name, config in default_stage_configs().items()
            }


class ProjectModel:
    def __init__(self):
        self.project_dir: Optional[str] = None
        self.json_path: Optional[str] = None
        self.data = UAVProject()
        self._migration_pending = False
        self._stale_notes: List[str] = []

    def reset(self):
        """Forget the open project."""
        self.__dict__.update(ProjectModel().__dict__)

    # ------------------------------------------------------------------ paths
    @property
    def images_dir(self) -> str:
        return os.path.join(self.project_dir or "", IMAGES_DIRNAME)

    def resolve_path(self, stored_path: str) -> str:
        """Turn a stored (project-relative) asset path into an absolute one."""
        if not stored_path:
            return ""
        if os.path.isabs(stored_path):
            return stored_path
        return os.path.join(self.project_dir or "", stored_path.replace("\\", "/"))

    def import_asset(self, source_path: str) -> str:
        """Copy a file into the project images folder.

        Returns the project-relative path that should be stored in the model.
        Existing names are never overwritten -- a numeric suffix is added.
        """
        os.makedirs(self.images_dir, exist_ok=True)
        base, ext = os.path.splitext(os.path.basename(source_path))
        base = sanitize_filename(base)
        dest_path = os.path.join(self.images_dir, f"{base}{ext}")

        counter = 1
        while (os.path.exists(dest_path)
               and os.path.abspath(source_path) != os.path.abspath(dest_path)):
            dest_path = os.path.join(self.images_dir, f"{base}_{counter}{ext}")
            counter += 1

        if os.path.abspath(source_path) != os.path.abspath(dest_path):
            shutil.copy2(source_path, dest_path)

        return f"{IMAGES_DIRNAME}/{os.path.basename(dest_path)}"

    def note_filename(self, stage_name: str, note_name: str) -> str:
        """File name for a note, unique within its stage.

        Different note names can sanitise to the same text ("a/b" and "a_b"),
        and Windows ignores case, so taken names get a numeric suffix.
        """
        stage = self.data.stages.get(stage_name)
        taken = {str(note.get("file", "")).lower()
                 for name, note in (stage.notes if stage else {}).items() if name != note_name}
        base = sanitize_filename(f"{self.data.name}_{stage_name}_{note_name}")
        candidate, counter = f"{base}.md", 1
        while candidate.lower() in taken:
            candidate = f"{base}_{counter}.md"
            counter += 1
        return candidate

    # --------------------------------------------------------------- lifecycle
    def create_project(self, name: str, author: str, summary: str,
                       img_path: str, project_folder: str):
        project_dir = os.path.join(project_folder, sanitize_filename(name))
        json_path = os.path.join(project_dir, f"{sanitize_filename(name)}.json")
        if os.path.exists(json_path):
            raise FileExistsError(
                f"A project named '{name}' already exists in this folder. "
                "Open it instead, or choose another name or folder.")

        # Built separately so a failure leaves the project that is open alone.
        fresh = ProjectModel()
        fresh.data = UAVProject(name=name, author=author, summary=summary)
        fresh.project_dir = project_dir
        fresh.json_path = json_path
        for folder in (*STAGE_NAMES, "Tools", IMAGES_DIRNAME):
            os.makedirs(os.path.join(project_dir, folder), exist_ok=True)

        if img_path and os.path.exists(img_path):
            fresh.data.image = fresh.import_asset(img_path)

        fresh.save_project()
        self.__dict__.update(fresh.__dict__)

    def load_project(self, json_file: str):
        """Open a project file. A file that cannot be read leaves this model untouched."""
        try:
            with open(json_file, "r", encoding="utf-8") as f:
                loaded = json.load(f)
        except (UnicodeDecodeError, RecursionError, json.JSONDecodeError) as exc:
            raise ValueError(f"This is not a readable project file: {exc}") from exc

        # Built separately so loading a second project cannot inherit anything
        # from the first, and a malformed one cannot half-replace it.
        fresh = ProjectModel()
        fresh._read(loaded, os.path.abspath(json_file))
        self.__dict__.update(fresh.__dict__)

    def _read(self, loaded: Any, json_file: str):
        _expect(loaded, dict, "the file")
        version = loaded.get("version", 1)
        if isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= 3:
            raise ValueError("Unsupported project schema version; use a compatible application.")

        # Studies and configurations are JSON too; opening one as a project
        # would let the next save overwrite it.
        if "vehicle" in loaded and "stages" not in loaded:
            raise ValueError("This is an optimization study, not a project. "
                             "Import it on the Optimization page.")
        stages = _expect(loaded.get("stages", {}), dict, "stages")

        self._migration_pending = version < 3
        self.project_dir = os.path.dirname(json_file)
        self.json_path = json_file

        optimization = _expect(loaded.get("optimization") or {}, dict, "optimization")
        self.data.optimization = {**optimization, **{
            key: _expect(optimization.get(key) or [], list, f"optimization {key}")
            for key in ("studies", "runs", "applied")}}
        self.data.name = _text(loaded.get("name"))
        self.data.author = _text(loaded.get("author"))
        self.data.summary = _text(loaded.get("summary"))
        self.data.image = self._migrate_asset_path(_text(loaded.get("image")) or None)
        self.data.tools = [_expect(tool, dict, "a tool")
                           for tool in _expect(loaded.get("tools") or [], list, "tools")]

        for stage_name in STAGE_NAMES:
            stage_data = _expect(stages.get(stage_name) or {}, dict, stage_name)
            if not stage_data:
                continue

            # Older files may omit the config entirely; fall back to defaults.
            # An empty list is a deliberate choice and is kept.
            param_config = stage_data.get("parameters_config")
            if param_config is None:
                param_config = default_stage_configs()[stage_name]

            images = []
            for img in _expect(stage_data.get("images") or [], list, f"{stage_name} images"):
                _expect(img, dict, f"a {stage_name} image")
                path = self._migrate_asset_path(_text(img.get("path")), stage_name)
                if path:
                    images.append({"path": path, "caption": _text(img.get("caption"))})

            parameters = _expect(stage_data.get("parameters") or {}, dict, f"{stage_name} parameters")
            notes = _expect(stage_data.get("notes") or {}, dict, f"{stage_name} notes")
            for note in notes.values():
                _expect(note, dict, f"a {stage_name} note")
            self.data.stages[stage_name] = UAVStage(
                parameters={k: _text(v) for k, v in parameters.items()},
                images=images,
                notes=notes,
                completed=bool(stage_data.get("completed", False)),
                review_state=bool(stage_data.get("review_state", False)),
                parameters_config=check_parameter_config(param_config),
            )

        self.load_note_contents()

    def _migrate_asset_path(self, stored: Optional[str], stage_name: str = "") -> Optional[str]:
        """Locate an asset saved by an older version of the app.

        Earlier releases stored bare file names and scattered images between the
        project root, the stage folder and ``images/``. Anything that resolves is
        rewritten to the canonical ``images/<file>`` form.
        """
        if not stored:
            return stored
        if os.path.isabs(stored) and os.path.exists(stored):
            return stored

        normalised = stored.replace("\\", "/")
        basename = os.path.basename(normalised)
        candidates = [normalised, f"{IMAGES_DIRNAME}/{basename}", basename]
        if stage_name:
            candidates.insert(1, f"{stage_name}/{basename}")

        for candidate in candidates:
            if os.path.exists(os.path.join(self.project_dir or "", candidate)):
                return candidate
        return f"{IMAGES_DIRNAME}/{basename}"

    def load_note_contents(self):
        """Read every note's markdown file into the in-memory model."""
        for stage_name, stage in self.data.stages.items():
            stage_dir = os.path.join(self.project_dir or "", stage_name)
            claimed = set()
            for note_name, note in stage.notes.items():
                # Keep notes inside their stage folder whatever the file says.
                stored = os.path.basename(_text(note.get("file")).replace("\\", "/"))
                source = stored or self.note_filename(stage_name, note_name)
                note["file"] = source
                if source.lower() in claimed:
                    # Saved by a version that let two notes share one file.
                    note["file"] = self.note_filename(stage_name, note_name)
                claimed.add(note["file"].lower())
                md_path = os.path.join(stage_dir, source)
                if os.path.exists(md_path):
                    with open(md_path, "r", encoding="utf-8", errors="replace") as f:
                        note["content"] = f.read()
                else:
                    note.setdefault("content", "")

    def save_project(self):
        if not self.project_dir:
            raise ValueError("Project directory is not set.")
        if self._migration_pending and self.json_path and os.path.exists(self.json_path):
            backup = self.json_path + ".v2.bak"
            if not os.path.exists(backup):
                shutil.copy2(self.json_path, backup)

        os.makedirs(self.images_dir, exist_ok=True)

        for stage_name, stage in self.data.stages.items():
            stage_dir = os.path.join(self.project_dir, stage_name)
            os.makedirs(stage_dir, exist_ok=True)

            # Note text lives on disk as markdown; the controller syncs the
            # editors into the model before we get here.
            for note_name, note in stage.notes.items():
                if not note.get("file"):
                    note["file"] = self.note_filename(stage_name, note_name)
                atomic_text(os.path.join(stage_dir, note["file"]), note.get("content", ""))

        save_data = {
            "version": 3,
            "optimization": self.data.optimization,
            "name": self.data.name,
            "author": self.data.author,
            "summary": self.data.summary,
            "image": self.data.image,
            "tools": self.data.tools,
            "stages": {
                stage_name: {
                    "parameters": stage.parameters,
                    "images": stage.images,
                    # Note bodies live in their .md files, not in the JSON.
                    "notes": {k: {"file": v["file"]} for k, v in stage.notes.items()},
                    "completed": stage.completed,
                    "review_state": stage.review_state,
                    "parameters_config": stage.parameters_config,
                }
                for stage_name, stage in self.data.stages.items()
            },
        }

        if not self.json_path:
            self.json_path = os.path.join(
                self.project_dir, f"{sanitize_filename(self.data.name)}.json")

        # Write via a temp file so an interrupted save cannot truncate the
        # existing project file.
        atomic_text(self.json_path, json.dumps(save_data, indent=2, ensure_ascii=False))
        self._migration_pending = False
        self._remove_stale_notes()

    def _remove_stale_notes(self):
        """Delete files of removed notes, once the saved project no longer names them."""
        in_use = {os.path.normcase(os.path.join(self.project_dir or "", stage_name, note["file"]))
                  for stage_name, stage in self.data.stages.items()
                  for note in stage.notes.values()}
        for path in self._stale_notes:
            if os.path.normcase(path) not in in_use and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass  # A leftover file is better than failing the save.
        self._stale_notes.clear()

    def rename_note(self, stage_name: str, old_name: str, new_name: str):
        """Rename a note, keeping its position. The old file goes at the next save."""
        stage = self.data.stages[stage_name]
        if new_name in stage.notes:
            raise ValueError(f"A note called '{new_name}' already exists.")
        note = stage.notes[old_name]
        renamed = {"file": self.note_filename(stage_name, new_name),
                   "content": note.get("content", "")}
        self._retire(stage_name, note)
        stage.notes = {new_name if name == old_name else name:
                       renamed if name == old_name else value
                       for name, value in stage.notes.items()}

    def _retire(self, stage_name: str, note: Dict[str, str]):
        if note.get("file"):
            self._stale_notes.append(
                os.path.join(self.project_dir or "", stage_name, note["file"]))

    def delete_note(self, stage_name: str, note_name: str):
        """Drop a note from the model. Its markdown file goes at the next save."""
        stage = self.data.stages.get(stage_name)
        if not stage or note_name not in stage.notes:
            return
        self._retire(stage_name, stage.notes.pop(note_name))

    def update_project_description(self, name: str, author: str, summary: str):
        self.data.name = name
        self.data.author = author
        self.data.summary = summary

    def overall_progress(self) -> float:
        stages = list(self.data.stages.values())
        if not stages:
            return 0.0
        return sum(s.completion_ratio() for s in stages) / len(stages)
