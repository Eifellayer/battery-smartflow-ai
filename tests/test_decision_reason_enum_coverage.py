"""Jeder fest im Code gesetzte Entscheidungsgrund muss ein gültiger Sensorzustand sein.

Regressionstest: Der Grund "strategic_ac_charge_blocked_price_conflict" fehlte in
den options des Entscheidungsgrund-Sensors; Home Assistant lehnte den Zustand
mit ValueError ab und der Sensor blieb auf dem alten Wert stehen.
"""

from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "battery_smartflow_ai"


def _decision_reason_enums() -> list[str]:
    tree = ast.parse((COMPONENT / "const.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "DECISION_REASON_ENUMS"
            for target in node.targets
        ):
            return list(ast.literal_eval(node.value))
    raise AssertionError("DECISION_REASON_ENUMS fehlt")


def _result_literals(node: ast.AST) -> list[str]:
    """Zeichenketten, die als Ergebnis eines Ausdrucks herauskommen können."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _result_literals(node.body) + _result_literals(node.orelse)
    return []


def _hard_coded_decision_reasons() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in sorted(COMPONENT.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            values: list[ast.AST] = []
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name == "DecisionResult":
                    values += [kw.value for kw in node.keywords if kw.arg == "reason"]
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr == "reason"
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "decision"
                    ):
                        values.append(node.value)
            for value in values:
                for literal in _result_literals(value):
                    found.setdefault(literal, f"{path.name}:{node.lineno}")
    return found


class DecisionReasonEnumCoverageTests(unittest.TestCase):
    def test_hard_coded_reasons_are_sensor_options(self) -> None:
        enums = set(_decision_reason_enums())
        found = _hard_coded_decision_reasons()
        self.assertIn("strategic_ac_charge_blocked_price_conflict", found)
        missing = {reason: where for reason, where in found.items() if reason not in enums}
        self.assertEqual(missing, {})

    def test_price_conflict_and_target_reached_are_translated(self) -> None:
        for filename in ("strings.json", "de.json", "en.json", "fr.json", "nl.json"):
            path = COMPONENT / (
                filename if filename == "strings.json" else f"translations/{filename}"
            )
            states = json.loads(path.read_text(encoding="utf-8"))["entity"]["sensor"][
                "decision_reason"
            ]["state"]
            for reason in (
                "strategic_ac_charge_blocked_price_conflict",
                "charge_commit_target_reached",
            ):
                self.assertIn(reason, states, f"{filename}: {reason}")

    def test_every_option_is_translated(self) -> None:
        enums = _decision_reason_enums()
        for filename in ("de.json", "en.json"):
            states = json.loads(
                (COMPONENT / "translations" / filename).read_text(encoding="utf-8")
            )["entity"]["sensor"]["decision_reason"]["state"]
            self.assertEqual([e for e in enums if e not in states], [], filename)

    def test_unknown_enum_value_is_not_passed_to_home_assistant(self) -> None:
        source = (COMPONENT / "sensor.py").read_text(encoding="utf-8")
        block = source[source.index("if self.device_class == SensorDeviceClass.ENUM:"):]
        block = block[: block.index("val = details.get(key, data.get(key))\n\n        if val is None")]
        self.assertNotIn("return str(val)", block)
        self.assertIn("_UNKNOWN_ENUM_VALUES_LOGGED", block)


if __name__ == "__main__":
    unittest.main()
