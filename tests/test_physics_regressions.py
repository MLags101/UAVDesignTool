"""Numbers that were once wrong, checked against theory rather than old output."""
import math
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from uav_app import tool_base  # noqa: E402
from uavlib import (aero, airbreathing, battery, compressible, geometry, propulsion,  # noqa: E402
                    structures, units)


def run(path, **inputs):
    """Run a bundled tool on its defaults plus the given inputs."""
    tool, metadata = tool_base.ToolManager.load_tool_from_file(os.path.join(ROOT, path + ".py"))
    values = {s["key"]: s["default"] or (s["choices"][0] if s["type"] == "choice" else "")
              for s in metadata["inputs"]}
    values.update(inputs)
    return tool_base.run_tool(tool, values) if hasattr(tool_base, "run_tool") \
        else tool_base.normalise_result(tool.run(values))


def output(result, name):
    if name not in result["outputs"]:
        raise AssertionError(f"no output '{name}': {result['text'][:200]}")
    return result["outputs"][name]["value"]


class UnitTests(unittest.TestCase):
    def test_ambiguous_or_impossible_fractions_are_refused(self):
        self.assertEqual(units.fraction({"x": "80"}, "x"), 0.8)
        self.assertEqual(units.fraction({"x": "80%"}, "x"), 0.8)
        for text in ("1.05", "-0.2", "500", "nan"):
            with self.subTest(text), self.assertRaises(ValueError):
                units.fraction({"x": text}, "x")

    def test_numbers_must_be_finite(self):
        for text in ("1e999", "inf", "nan"):
            with self.subTest(text), self.assertRaises(ValueError):
                units.parse(text)


class AeroTests(unittest.TestCase):
    def test_hinge_moment_matches_thin_airfoil_theory(self):
        # Glauert's flap: integrate the loading over the flap about its hinge.
        E = 0.25
        theta_h = math.acos(1 - 2 * (1 - E))
        steps, total = 20000, 0.0
        for i in range(steps):
            t = theta_h + (math.pi - theta_h) * (i + 0.5) / steps
            # Vortex sheet of a unit deflection, on the flap.
            series = (math.pi - theta_h) / math.pi * (1 + math.cos(t)) / math.sin(t)
            series += sum(2 / (n * math.pi) * math.sin(n * theta_h) * math.sin(n * t) for n in range(1, 60))
            x = (1 - math.cos(t)) / 2
            total += 4 * series * (x - (1 - E)) * math.sin(t) / 2 * (math.pi - theta_h) / steps
        theory = total / E ** 2 * math.radians(10)
        value = abs(aero.hinge_moment_coefficient(E, 10))
        self.assertAlmostEqual(value / theory, 0.8, delta=0.03)  # documented viscous factor

    def test_oswald_factor_has_no_jump_at_thirty_degrees(self):
        self.assertAlmostEqual(aero.oswald_efficiency(8, 29.99), aero.oswald_efficiency(8, 30.01), delta=0.002)

    def test_neutral_point_is_weighted_by_both_surfaces(self):
        x = aero.neutral_point(0.1, 0.25, 0.5, 5.0, 4.0, 0.1, 0.8, downwash_slope=0.4, tail_efficiency=1.0)
        k = (4.0 / 5.0) * (0.1 / 0.5) * 0.6
        self.assertAlmostEqual(x, 0.1 + 0.8 * k / (1 + k), places=6)


class GeometryTests(unittest.TestCase):
    def test_every_layout_puts_motors_at_the_arm_length(self):
        for name in geometry.LAYOUTS:
            for x, y in geometry.layout(name, 0.3).positions:
                with self.subTest(name):
                    self.assertAlmostEqual(math.hypot(x, y), 0.3, places=9)

    def test_overlapping_h_frame_propellers_are_reported(self):
        positions = geometry.layout("H-frame Quad", 0.2).positions
        closest = min(math.dist(a, b) for i, a in enumerate(positions) for b in positions[:i])
        propeller = closest * 1.05
        result = run("Multicopter Tools/RotorArmSizing", layout="H-frame Quad",
                     rotor_diameter=f"{propeller} m", arm_length="0.2")
        self.assertIn("OVERLAP", (result["text"] + " ".join(result["warnings"])).upper())


class StructureTests(unittest.TestCase):
    def test_flutter_limit_is_the_two_dimensional_one(self):
        result = structures.panel_flutter(2.0, 50000, 0.2, 0.001, 70e9)
        # Critical parameter 2qL^3/(beta D) = 343 for a simply supported 2-D panel.
        stiffness = 70e9 * 0.001 ** 3 / (12 * (1 - 0.3 ** 2))
        applied = 2 * 50000 * 0.2 ** 3 / (math.sqrt(3) * stiffness)
        self.assertAlmostEqual(result["margin"], 343 / applied - 1, places=2)


class PowerTests(unittest.TestCase):
    def test_hover_throttle_follows_thrust_with_speed_squared(self):
        self.assertAlmostEqual(propulsion.hover_throttle(2.0), math.sqrt(0.5), places=6)

    def test_battery_heavier_than_the_aircraft_is_refused(self):
        result = run("Fixed Wing Tools/RangeEnduranceEstimator", mass="1", wing_area="0.5", span="2",
                     capacity="20000 mAh")
        self.assertTrue(result["text"].startswith("Error:"), result["text"][:80])

    def test_unknown_chemistry_is_refused(self):
        with self.assertRaises(ValueError):
            battery.nominal_voltage(3, "Lipoo")

    def test_loads_written_in_amps_are_counted(self):
        result = run("Shared Tools/CurrentBudget", consumers="Servos, 0.8 A, 4\nRX, 0.1, 1",
                     propulsion_current="20", capacity="5000 mAh")
        self.assertAlmostEqual(output(result, "Total Pack Current"), 20 + 0.8 * 4 + 0.1, places=3)


class GasDynamicsTests(unittest.TestCase):
    def test_zero_deflection_shock_is_a_mach_wave(self):
        for mach in (1.05, 1.3, 1.85, 1.9, 2.05, 3.15):
            with self.subTest(mach):
                self.assertAlmostEqual(compressible.oblique_shock(mach, 0)["p2/p1"], 1.0, places=4)

    def test_slender_and_blunt_attached_cones_are_solved(self):
        for mach, angle in ((1.2, 1), (1.5, 2), (2.0, 1), (2.0, 40), (3.0, 1)):
            with self.subTest(mach=mach, angle=angle):
                self.assertTrue(compressible.cone_flow(mach, math.radians(angle)))

    def test_engine_without_nozzle_pressure_is_refused(self):
        # Far below idle: this once returned a thrust of -5 x 10^12 N.
        for tt4 in (500, 600):
            with self.subTest(tt4), self.assertRaises(ValueError):
                airbreathing.Turbojet().point(0.0, 0.0, tt4=tt4)


class ToolTests(unittest.TestCase):
    def test_ballast_goes_on_the_side_that_moves_the_cg(self):
        # CG at 0.233 must move forward to 0.200, so ballast belongs at the nose.
        result = run("Shared Tools/MassProperties", components="wing, 1.0, 0.30\nbattery, 0.5, 0.10",
                     target_cg="0.20")
        self.assertIn("at the nose", result["text"])
        self.assertNotIn("at the tail", result["text"])

    def test_missing_tail_is_not_analysed_as_a_flying_wing(self):
        result = run("Fixed Wing Tools/CGStaticMargin", wing_area="0.5", span="2", x_cg="0.08")
        self.assertTrue(result["text"].startswith("Error:"))

    def test_divergent_aircraft_is_not_called_good(self):
        result = run("Fixed Wing Tools/DynamicStability", mass="2", wing_area="0.5", span="2", mac="0.25",
                     velocity="15", static_margin="-0.5", iyy="0.1", ixx="0.1", izz="0.2")
        self.assertIn("diverg", (result["text"] + " ".join(result["warnings"])).lower())
        self.assertNotIn("Short Period Damping", result["outputs"])

    def test_servo_tools_agree(self):
        """The same surface must need the same hinge moment in both tools."""
        surface = run("Fixed Wing Tools/ControlSurfaceEstimator", span="2", area="0.5", root_chord="0.25",
                      y_inboard="0.5", y_outboard="0.95", velocity="20", deflection="25", horn_length="15 mm")
        servo = run("Shared Tools/ServoTorque", velocity="20", deflection="25", horn_length="15 mm",
                    servo_arm="15 mm", surface_chord=str(0.25 * 0.25), friction_allowance="0",
                    surface_area=str(output(surface, "Aileron Area")))
        ratio = output(surface, "Aileron Servo Torque") / output(servo, "Servo Torque Required")
        self.assertTrue(0.5 < ratio < 2, ratio)

    def test_entered_zero_taper_is_not_read_as_blank(self):
        pointed = run("Fixed Wing Tools/CGStaticMargin", wing_area="0.5", span="2", taper="0", x_cg="0.08",
                      tail_area="0.1", tail_arm="0.8")
        # Below the tool's limit, so refused; it was once analysed as a rectangular wing.
        self.assertIn("Taper", pointed["text"])
        self.assertTrue(pointed["text"].startswith("Error:"))

    def test_pitching_moment_is_read_from_its_own_column(self):
        rows = "\n".join(f"{a:7.3f} {0.1 * a:8.4f} {0.01:9.5f} {0.005:9.5f} {-0.05:8.4f} 0.5 0.5" for a in range(-4, 11))
        text = (" XFOIL Version 6.99\n Calculated polar for: TEST\n Mach = 0.000 Re = 0.200 e 6 Ncrit = 9.000\n\n"
                "   alpha    CL        CD       CDp       CM     Top_Xtr  Bot_Xtr\n"
                "  ------ -------- --------- --------- -------- -------- --------\n" + rows + "\n")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "polar.txt")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(text)
            result = run("Fixed Wing Tools/AirfoilPolarReader", polar_file=path)
        self.assertIn("-0.05", result["text"])
        self.assertRegex(result["text"].replace(",", ""), r"200000|2\.0+e\+?0?5")


class ScenarioTests(unittest.TestCase):
    def test_altitude_offset_keeps_a_held_altitude_held(self):
        from uavlib.optimization import evaluate, template
        from uavlib.optimization.engine import _evaluate_one
        from uavlib.optimization.schema import OperatingScenario
        study = template("supersonic")
        seen = []
        from uavlib.optimization import engine

        def spy(alternate, design, sized=None):
            seen.append([s.altitude for s in alternate.mission.segments if s.kind == "cruise"])
            return _evaluate_one(alternate, design, sized)

        study.scenarios = [OperatingScenario("Hot and high", altitude_offset=100)]
        study.robust = True
        engine._evaluate_one = spy
        try:
            result = evaluate(study)
        finally:
            engine._evaluate_one = _evaluate_one
        self.assertTrue(result.valid, result.errors)
        nominal, scenario = seen
        self.assertIn(0, nominal)
        for before, after in zip(nominal, scenario):
            self.assertEqual(after, before + 100 if before else 0)


class ChartTests(unittest.TestCase):
    def test_electric_aircraft_chart_shows_power(self):
        from unittest.mock import patch
        from matplotlib.axes import Axes
        from uavlib.optimization import evaluate, template
        from uavlib.optimization.charts import chart_png
        for family, label in (("fixed_wing", "Shaft power (W)"), ("supersonic", "Mach"), ("rocket", "Altitude (m)")):
            with self.subTest(family), patch.object(Axes, "set_ylabel", autospec=True,
                                                    side_effect=Axes.set_ylabel) as labels:
                chart_png({}, evaluate(template(family)).to_dict(), "Mission power")
                self.assertIn(label, [call[0][1] for call in labels.call_args_list])


if __name__ == "__main__":
    unittest.main()
