"""209018 experience costs and observed, zero-turn mage panel messages."""

import json
from bisect import bisect_right
from pathlib import Path


def load_experience_costs(tables_dir):
    """Return positive q_exp costs indexed by current level, with index zero unused."""
    rows = json.loads((Path(tables_dir) / "t_career_exp.json").read_bytes())
    by_level = {row["q_level"]: row["q_exp"] for key, row in rows.items() if key.isdecimal()}
    if not by_level or set(by_level) != set(range(1, len(by_level) + 1)):
        raise ValueError("经验表等级不连续")
    costs = tuple(by_level[level] for level in range(1, len(by_level) + 1))
    if any(type(cost) is not int or cost <= 0 for cost in costs):
        raise ValueError("升级经验必须是正整数")
    return (0, *costs)


def advance_experience(costs, level, experience, gained, *, max_level=None):
    """Apply a gain to the persisted level and remainder; return both as integers.

    The 551 captured experience awards all consumed q_exp[current level], including
    exact equality. max_level is a local ceiling. At that ceiling the remaining
    experience can fill the current row once, without advancing the level.
    """
    cap = len(costs) - 1 if max_level is None else max_level
    if type(cap) is not int or type(level) is not int or not 1 <= level <= cap < len(costs):
        raise ValueError("当前等级或等级上限超出经验表范围")
    if type(experience) is not int or type(gained) is not int or min(experience, gained) < 0:
        raise ValueError("当前及新增经验必须是非负整数")
    experience += gained
    while level < cap and experience >= costs[level]:
        experience -= costs[level]
        level += 1
    return level, min(experience, costs[level])


# The first SClientFightRole and subsequent SClientAttribute were 57 ms apart.
# Both describe the observed character's totals, including any active sources.
_INITIAL_PANEL = {
    1: 36029, 2: 1977, 3: 2007, 4: 1977, 5: 2007, 6: 1977, 7: 2007,
    8: 515, 9: 575, 10: 515, 11: 575, 12: 17, 13: 15, 19: 100,
    27: 2888, 36: 9600, 63: 2232, 65: 960, 66: 960, 113: 6, 192: 480, 193: 480,
}
_LOADED_PANEL = {
    **_INITIAL_PANEL,
    1: 148573, 2: 2323, 3: 4019, 4: 2323, 5: 4019, 6: 2323, 7: 4019,
    8: 850, 9: 1490, 10: 850, 11: 1490, 12: 117, 14: 300, 15: 300, 16: 100,
    18: 200, 19: 200, 20: 300, 21: 300, 22: 200, 23: 100, 35: 100, 36: 19600,
    42: 8800, 43: 3800, 44: 3800, 45: 3800, 63: 33990,
}

# Inbound report entry-20261229-011206. HP limit, MP limit, and the lower and
# upper limits of all three attacks from each actual 12015 push. No interpolation.
_PANEL_UPDATES = {
    51: (149952, 34213, 2424, 4163),
    101: (151333, 34436, 2526, 4308),
    151: (152714, 34659, 2628, 4453),
    201: (154094, 34882, 2729, 4596),
    251: (155475, 35106, 2831, 4741),
    301: (156856, 35329, 2933, 4886),
    350: (158237, 35552, 3034, 5030),
    400: (159618, 35775, 3136, 5175),
    450: (160999, 35998, 3238, 5319),
    500: (162380, 36222, 3340, 5464),
    520: (163759, 36445, 3441, 5608),
    540: (165140, 36668, 3543, 5753),
}
_CHECKPOINTS = (1, *sorted(_PANEL_UPDATES))


def mage_panel_checkpoint(level):
    """Last confirmed panel update at/before level, within the sampled range."""
    if type(level) is not int or not 1 <= level <= 545:
        return None
    return _CHECKPOINTS[bisect_right(_CHECKPOINTS, level) - 1]


def observed_mage_attributes(level, *, phase="loaded", career=2, career_level=0):
    """Return a fresh copy of the last observed panel, or None without coverage.

    'initial' selects only the original level-one login snapshot. 'loaded' replays
    the absolute, partial updates in capture order. Between updates the old panel
    stays displayed. Levels 541–545 retain the 540 panel. The recording ended at 545.
    Zero-turn samples must not be treated as unequipped class stats or applied
    to the separate level-1000 purchase or a high-level character.
    """
    if phase not in ("initial", "loaded"):
        raise ValueError("属性阶段必须是 initial 或 loaded")
    if career != 2 or career_level != 0:
        return None
    checkpoint = mage_panel_checkpoint(level)
    if phase == "initial":
        return _INITIAL_PANEL.copy() if level == 1 and checkpoint == 1 else None
    if checkpoint is None:
        return None
    panel = _LOADED_PANEL.copy()
    if checkpoint != 1:
        hp, mp, attack_min, attack_max = _PANEL_UPDATES[checkpoint]
        panel.update({1: hp, 63: mp, 2: attack_min, 3: attack_max, 4: attack_min,
                      5: attack_max, 6: attack_min, 7: attack_max})
    return panel
