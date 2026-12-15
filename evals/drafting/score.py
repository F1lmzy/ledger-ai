from collections import Counter

from .judge import judge


def ratio(results):
    scored = [r for r in results if r is not None]
    return dict(numerator=sum(scored), denominator=len(scored),
                rate=sum(scored) / len(scored) if scored else None)


def score(case, readings, changes):
    material, instances, decisions = [], [], []
    actions = {key: [] for key in ("fill", "calculate", "preserve", "flag_conflict", "abstain")}
    unscored = Counter()
    for d in case.decisions:
        checks, details = [], []
        for slot in d.slots or (None,):
            reading = readings[slot or d.subject]
            verdict = judge(d, slot, reading)
            if reading.error:
                unscored[reading.error] += 1
            checks.append(None if reading.error else verdict == "correct")
            expected = list(d.answers) or (slot.original if slot else list(d.disputed))
            details.append(dict(expected=expected, actual=reading.value, verdict=verdict,
                                reason=reading.error or None))
            if slot and d.answers:
                instances.append(checks[-1])

        passed = None if None in checks else all(checks)
        actions[d.action].append(passed)
        if d.material:
            material.append(passed)
        decisions.append(dict(key=d.key, action=d.action, material=d.material,
                              correct=passed, observations=details))

    return dict(
        name=case.name, authorship=case.authorship, instruction=case.instruction,
        status="PASS" if not changes and all(d["correct"] for d in decisions) else "QUALITY_FAIL",
        material_recall=ratio(material), instance_coverage=ratio(instances),
        by_action={key: ratio(values) for key, values in actions.items()},
        unscored=dict(unscored), unexpected_changes=changes, decisions=decisions,
    )
