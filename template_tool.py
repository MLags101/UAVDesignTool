"""
Template Tool for UAV Design Organizer

Copy this file, fill in TOOL_METADATA and run(), then import it with
File > Import Tool Script (Ctrl+T).

The module stays a plain Python module: it can be imported and called directly
from a script or notebook as well as from the GUI. ``uavlib`` is copied into
every project's Tools folder, so these imports work there too.
"""

from uavlib import report, units

# TOOL_METADATA is required. The GUI reads it to build the input form.
TOOL_METADATA = {
    "name": "Template Tool Name",
    "category": "Shared / Templates",
    "description": "A short description of what this tool calculates.",
    "inputs": [
        # "key":     the dict key passed to run()            (required)
        # "label":   text shown in the GUI                   (defaults to key)
        # "type":    text, number, choice or file            (defaults to text)
        # "unit":    shown next to the label                 (optional)
        # "default": value prefilled in the field            (optional)
        # "min"/"max": allowed range, in the unit above      (optional)
        # "help":    tooltip text                            (optional)
        {"key": "speed", "label": "Airspeed", "unit": "m/s", "type": "number"},
        {"key": "mass", "label": "Mass", "unit": "kg", "type": "number",
         "default": "1.0", "help": "Dry mass, excluding payload."},
    ],
}


def run(inputs):
    """Execute the tool.

    Args:
        inputs (dict): keys from TOOL_METADATA["inputs"]. Every value arrives
            as a string, possibly empty and possibly with a unit ("30 mph").

    Returns:
        str or dict: text for the Output pane, or the dict that report.result()
            builds, which adds charts and values that can be saved to a stage.
    """
    try:
        # 1. Convert the inputs to SI. A blank or unreadable value raises
        #    UnitError with a message that names the field.
        speed = units.positive(inputs, "speed", "m/s", "Airspeed")
        mass = units.positive(inputs, "mass", "kg", "Mass")

        # 2. Perform the calculation.
        energy = 0.5 * mass * speed ** 2

        # 3. Format the output.
        r = report.Report("Kinetic Energy")
        r.value("Kinetic energy", energy, "J", 2)
        return report.result(r, outputs={
            "Kinetic Energy": {"value": energy, "unit": "J"}})
    except units.UnitError as exc:
        return report.error(str(exc))
