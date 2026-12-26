"""
Payload Mass to Weight Converter

A minimal worked example of a tool; see template_tool.py for a starting point.
"""

from uavlib import report, units
from uavlib.atmosphere import G

TOOL_METADATA = {
    "name": "Mass to Weight Converter",
    "category": "Shared / Conversion",
    "description": "Converts a mass into the force gravity exerts on it.",
    "inputs": [
        {"key": "mass", "label": "Payload Mass", "unit": "kg", "type": "number"},
        {"key": "gravity", "label": "Gravity", "unit": "m/s^2", "type": "number",
         "default": str(G), "help": "Leave blank for standard gravity."},
    ],
}


def run(inputs):
    try:
        mass = units.positive(inputs, "mass", "kg", "Payload mass")
        gravity = units.positive(inputs, "gravity", "m/s^2", "Gravity", default=G)
        weight = mass * gravity

        r = report.Report("Weight")
        r.value("Mass", mass, "kg", 3)
        r.value("Gravity", gravity, "m/s^2", 3)
        r.value("Weight", weight, "N", 2)
        return report.result(r, outputs={"Weight": {"value": weight, "unit": "N"}})
    except units.UnitError as exc:
        return report.error(str(exc))
