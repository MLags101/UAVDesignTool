import datetime
import io
import json
import os
import re
import zipfile

import jinja2

from uav_app.models import sanitize_filename

# Order matters: the backslash must be replaced first, and its replacement
# must not be re-processed by the later brace rules.
_TEX_ESCAPES = [
    ("\\", r"\textbackslash"),
    ("&", r"\&"),
    ("%", r"\%"),
    ("$", r"\$"),
    ("#", r"\#"),
    ("_", r"\_"),
    ("{", r"\{"),
    ("}", r"\}"),
    ("~", r"\textasciitilde{}"),
    ("^", r"\textasciicircum{}"),
]


# Characters the design tools routinely emit that pdflatex cannot typeset
# directly. Substituted after escaping so the replacements survive intact.
_UNICODE_TEX = {
    "²": r"\textsuperscript{2}",
    "³": r"\textsuperscript{3}",
    "°": r"\textdegree{}",
    "±": r"$\pm$",
    "×": r"$\times$",
    "−": "-",
    "–": "--",
    "—": "---",
    "µ": r"$\mu$",
    "α": r"$\alpha$", "β": r"$\beta$", "γ": r"$\gamma$", "δ": r"$\delta$",
    "θ": r"$\theta$", "λ": r"$\lambda$", "μ": r"$\mu$", "π": r"$\pi$",
    "ρ": r"$\rho$", "σ": r"$\sigma$", "φ": r"$\phi$", "ω": r"$\omega$",
    "Δ": r"$\Delta$", "Ω": r"$\Omega$",
    "ε": r"$\varepsilon$", "ζ": r"$\zeta$", "η": r"$\eta$", "κ": r"$\kappa$",
    "ν": r"$\nu$", "ξ": r"$\xi$", "τ": r"$\tau$", "χ": r"$\chi$", "ψ": r"$\psi$",
    "Γ": r"$\Gamma$", "Θ": r"$\Theta$", "Λ": r"$\Lambda$", "Σ": r"$\Sigma$",
    "Φ": r"$\Phi$", "Ψ": r"$\Psi$",
    "≥": r"$\geq$", "≤": r"$\leq$", "≠": r"$\neq$", "≈": r"$\approx$",
    "√": r"$\surd$", "∞": r"$\infty$", "∝": r"$\propto$", "∂": r"$\partial$",
    "∫": r"$\int$", "∑": r"$\sum$", "·": r"$\cdot$", "⋅": r"$\cdot$", "÷": r"$\div$",
    "→": r"$\rightarrow$", "←": r"$\leftarrow$", "↑": r"$\uparrow$", "↓": r"$\downarrow$",
    "⁻": r"\textsuperscript{-}", "⁺": r"\textsuperscript{+}",
    "•": r"\textbullet{}", "…": r"\ldots{}", "½": r"$\frac{1}{2}$", "¼": r"$\frac{1}{4}$",
    "¾": r"$\frac{3}{4}$", "€": r"\texteuro{}", "✓": r"$\surd$",
    "‘": "`", "’": "'", "“": "``", "”": "''", "‑": "-",
    "\u00a0": "~", "\u202f": "~", "\u2009": " ", "\u200b": "", "\ufeff": "",
    **{digit: rf"\textsuperscript{{{value}}}" for value, digit in enumerate("⁰¹²³⁴⁵⁶⁷⁸⁹")},
    **{digit: rf"\textsubscript{{{value}}}" for value, digit in enumerate("₀₁₂₃₄₅₆₇₈₉")},
}


LATEX_IMAGES = (".png", ".jpg", ".jpeg", ".pdf")


def escape_tex(text) -> str:
    """Escape a string so it renders literally in LaTeX."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    for char, replacement in _TEX_ESCAPES:
        text = text.replace(char, replacement)
    # \textbackslash needs its braces added after the brace rules have run,
    # otherwise they would be escaped too.
    text = text.replace(r"\textbackslash", r"\textbackslash{}")
    for char, replacement in _UNICODE_TEX.items():
        if char in text:
            text = text.replace(char, replacement)
    # A line starting with "[" or "*" would be read as an argument of the
    # line break before it.
    text = re.sub(r"(^|\n)([ \t]*)([\[*])", r"\1\2{\3}", text)
    # Anything else outside the range pdflatex's T1 fonts cover would stop the
    # whole report from compiling, so it is marked instead.
    return "".join(c if 0x20 <= ord(c) < 0x180 or c in "\n\t" else "?" for c in text)


def escape_tex_block(text) -> str:
    """Escape multi-line text, mapping blank lines to paragraph breaks."""
    escaped = escape_tex(str(text or "").replace("\r\n", "\n"))
    paragraphs = [p.strip() for p in escaped.split("\n\n")]
    paragraphs = [p.replace("\n", r"\\" + "\n") for p in paragraphs if p]
    return "\n\n".join(paragraphs)


def _template_dir() -> str:
    """Templates sit next to this file, or in _MEIPASS when frozen."""
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
    if os.path.isdir(local):
        return local
    import sys
    bundled = os.path.join(getattr(sys, "_MEIPASS", ""), "templates")
    if os.path.isdir(bundled):
        return bundled
    return local


def _latex_image(path: str) -> bytes:
    """Image bytes in a format pdflatex reads, converting to PNG where needed."""
    if os.path.splitext(path)[1].lower() in LATEX_IMAGES:
        with open(path, "rb") as stream:
            return stream.read()
    from PIL import Image  # installed with matplotlib

    try:
        with Image.open(path) as image:
            buffer = io.BytesIO()
            image.convert("RGBA").save(buffer, "PNG")
            return buffer.getvalue()
    except OSError as exc:
        raise ValueError(f"Could not read the image {os.path.basename(path)}: {exc}") from exc


def generate_overleaf_zip(model, selected_stages, options, export_path=None) -> str:
    """Build a zip with main.tex plus every referenced image, ready for Overleaf.

    Returns the absolute path of the zip that was written.
    """
    project_dir = model.project_dir
    if not project_dir:
        raise ValueError("Project directory is not set.")

    if export_path is None:
        safe_name = sanitize_filename(model.data.name or "UAV_Project").replace(" ", "_")
        export_path = os.path.join(project_dir, f"{safe_name}_Overleaf.zip")

    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(_template_dir()),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template("report.tex.j2")

    data = {
        "project": {
            "name": escape_tex(model.data.name),
            "author": escape_tex(model.data.author),
            "summary": escape_tex_block(model.data.summary),
            "image": None,
        },
        "date_str": (escape_tex(datetime.datetime.now().strftime("%B %d, %Y"))
                     if options.get("include_date") else ""),
        "include_page_numbers": options.get("include_page_numbers", True),
        "stages": [],
        "all_images": [],
        "optimization": [],
    }

    include_images = options.get("include_images", True)
    images_to_bundle = {}  # absolute source -> path inside the zip

    def add_image(stored_path: str) -> str:
        abs_path = model.resolve_path(stored_path)
        if not abs_path or not os.path.exists(abs_path):
            return ""
        key = os.path.normcase(os.path.abspath(abs_path))
        if key not in images_to_bundle:
            # LaTeX chokes on spaces, several dots and special characters in
            # file names, and images from different folders can share a name.
            stem, ext = os.path.splitext(os.path.basename(abs_path))
            ext = ext if ext.lower() in LATEX_IMAGES else ".png"
            stem = re.sub(r"[^A-Za-z0-9-]+", "-", stem).strip("-") or "image"
            taken = {path.lower() for path in images_to_bundle.values()}
            zip_path, counter = f"images/{stem}{ext.lower()}", 1
            while zip_path.lower() in taken:
                zip_path = f"images/{stem}-{counter}{ext.lower()}"
                counter += 1
            images_to_bundle[key] = zip_path
        return images_to_bundle[key]

    if model.data.image and include_images:
        data["project"]["image"] = add_image(model.data.image) or None

    for stage_name in selected_stages:
        stage = model.data.stages[stage_name]
        data["stages"].append({
            "name": escape_tex(stage_name),
            "parameters": [
                {"name": escape_tex(k), "value": escape_tex(v)}
                for k, v in stage.parameters.items() if str(v).strip()
            ],
            "notes": [
                {"name": escape_tex(k), "content": escape_tex_block(v.get("content", ""))}
                for k, v in stage.notes.items() if v.get("content", "").strip()
            ],
        })

        if include_images:
            for img in stage.images:
                zip_path = add_image(img.get("path", ""))
                if zip_path:
                    data["all_images"].append({
                        "path": zip_path,
                        "caption": escape_tex(img.get("caption", "")).replace("\n", " "),
                    })

    for selected in model.data.optimization.get("applied", []):
        if selected.get("stage") not in selected_stages:
            continue
        from uavlib.optimization.storage import project_path
        try:
            folder = project_path(project_dir, selected["run"])
            result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
            study = json.loads((folder / "study.json").read_text(encoding="utf-8"))
            candidate = result["candidates"][selected["candidate"]]
            data["optimization"].append({
                "name": escape_tex(selected["study"]), "hash": escape_tex(selected["input_hash"]),
                "version": escape_tex(result.get("model_version", "unknown")),
                "status": escape_tex(result.get("status", "unknown")),
                "assumptions": [{"name": escape_tex(k), "value": escape_tex(v)} for k, v in study["vehicle"]["assumptions"].items()],
                "margins": [{"name": escape_tex(k), "value": escape_tex(f"{v:.6g}")} for k, v in candidate["margins"].items()],
                "warnings": [escape_tex(w) for w in candidate["warnings"]],
            })
        except (OSError, ValueError, KeyError, IndexError) as exc:
            raise ValueError(f"Cannot export applied optimization provenance: {exc}") from exc

    tex_content = template.render(**data)

    with zipfile.ZipFile(export_path, "w", zipfile.ZIP_DEFLATED) as zipf:
        zipf.writestr("main.tex", tex_content)
        for abs_src, rel_dest in images_to_bundle.items():
            zipf.writestr(rel_dest, _latex_image(abs_src))

    return export_path
