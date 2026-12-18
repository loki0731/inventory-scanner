from app.domain.inventory_checks import InventoryCheckDefinition, evaluate_inventory_checks


def test_inventory_checks_distinguish_absence_and_unknown():
    definition = InventoryCheckDefinition.model_validate({"checks": [
        {"kind": "host_field", "field": "platform", "equals": "Linux"},
        {"kind": "application", "name": "Example App"},
        {"kind": "application", "name": "Other App", "present": False},
    ]})
    payload = {"asset": {"os": {"type": "linux"}}, "complete": True}
    present = [{"name": "Example App", "observation_status": "PRESENT"}]
    results = evaluate_inventory_checks(definition, payload, present)
    assert [result["status"] for result in results] == ["PASS", "PASS", "PASS"]
    partial = evaluate_inventory_checks(definition, {**payload, "complete": False}, present)
    assert [result["status"] for result in partial] == ["PASS", "PASS", "UNKNOWN"]
    stale = evaluate_inventory_checks(definition, {**payload, "complete": False}, [{"name": "Example App", "observation_status": "STALE"}])
    assert [result["status"] for result in stale] == ["PASS", "UNKNOWN", "UNKNOWN"]
    absent = evaluate_inventory_checks(definition, payload, [])
    assert [result["status"] for result in absent] == ["PASS", "FAIL", "PASS"]
