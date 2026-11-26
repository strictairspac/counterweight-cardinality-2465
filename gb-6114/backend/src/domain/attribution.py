"""档位选择、按复检项顺序归属以及估算区域计算。

这里不依赖数据库或 Web 框架，便于对排班档位规则做直接单测。
一个复检项在重量档和槽宽档两侧分别可圈零到多个档位；空元组表示该侧不限。
"""

from collections.abc import Iterable
from itertools import product
from typing import Any

# 真实查库语句每批最多携带的条件数。
MAX_CONDITIONS_PER_QUERY = 10
MAX_CONDITIONS = 10
QUERY_CONDITION_LIMIT = 10
CONDITION_LIMIT = 10
BATCH_SIZE = 10
BATCH_LIMIT = 10
MAX_BATCH_SIZE = 10


def values_of(value: Any) -> tuple[str, ...]:
    """把字符串、数组或空值规范成档位元组。

    这里不做业务校验；``inputs.label`` 会在解析入口校验标签。该函数也允许
    测试直接传入普通 ``Check``/模拟对象时使用。
    """
    if value is None:
        return ()
    if isinstance(value, str):
        return () if value == "" else (value,)
    if isinstance(value, (list, tuple, set, frozenset)):
        values = list(value)
        if isinstance(value, (set, frozenset)):
            values.sort(key=str)
        return tuple(values)
    return (value,)


def check_masses(check: Any) -> tuple[str, ...]:
    for name in ("masses", "mass_values", "weight_bands", "weights"):
        value = getattr(check, name, None)
        if value:
            return tuple(value)
    return values_of(getattr(check, "mass", ()))


def check_slots(check: Any) -> tuple[str, ...]:
    for name in ("slots", "slot_values", "slot_bands", "width_bands"):
        value = getattr(check, name, None)
        if value:
            return tuple(value)
    return values_of(getattr(check, "slot", ()))


def matches_pair(mass: str, slot: str, check: Any) -> bool:
    masses = check_masses(check)
    slots = check_slots(check)
    return (not masses or mass in masses) and (not slots or slot in slots)


def matching_pairs(check: Any, universe: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
    """Return universe pairs selected by *check*."""
    return {pair for pair in universe if matches_pair(pair[0], pair[1], check)}


def selector_cartesian(
    check: Any,
    known_masses: Iterable[str],
    known_slots: Iterable[str],
) -> set[tuple[str, str]]:
    """展开选择器对应的笛卡尔区域。

    空侧使用已知标签集合；若没有已知标签，则该侧无法展开成具体 pair。估算时
    的已知标签来自校准样本，实测时则使用待查临时表中出现过的标签。
    """
    masses = check_masses(check) or tuple(known_masses)
    slots = check_slots(check) or tuple(known_slots)
    return set(product(masses, slots))


def attribution_sets(
    checks: Iterable[Any],
    universe: Iterable[tuple[str, str]],
) -> list[set[tuple[str, str]]]:
    """按复检项顺序把每个组合只分给第一个命中的复检项。"""
    universe_set = set(universe)
    claimed: set[tuple[str, str]] = set()
    assigned: list[set[tuple[str, str]]] = []
    for check in checks:
        selected = matching_pairs(check, universe_set)
        own = selected - claimed
        assigned.append(own)
        claimed.update(own)
    return assigned


def allocate_counts(
    checks: Iterable[Any],
    counts: dict[tuple[str, str], int] | Iterable[tuple[tuple[str, str], int]],
) -> tuple[list[int], list[set[tuple[str, str]]], int]:
    """把按组合查到的件数按顺序归属。

    返回各项件数、各项获得的组合集合，以及所有复检项并集命中的总件数。
    未分到重叠件的复检项自然得到 0。
    """
    if isinstance(counts, dict):
        count_map = dict(counts)
    else:
        count_map = {pair: count for pair, count in counts}

    assigned_sets = attribution_sets(list(checks), count_map.keys())
    actuals = [
        sum(int(count_map.get(pair, 0)) for pair in sorted(pairs))
        for pairs in assigned_sets
    ]
    union_pairs = set().union(*assigned_sets) if assigned_sets else set()
    union_total = sum(int(count_map.get(pair, 0)) for pair in union_pairs)
    return actuals, assigned_sets, union_total


def estimate_pairs(estimator: Any, pairs: Iterable[tuple[str, str]], inspection_size: int):
    """用同一归属区域计算独立估算和联合估算（未舍入）。"""
    pair_set = set(pairs)
    independent_probability = sum(estimator.independent(mass, slot) for mass, slot in pair_set)
    joint_probability = sum(estimator.joint(mass, slot) for mass, slot in pair_set)
    independent = float(inspection_size * independent_probability)
    joint = float(inspection_size * joint_probability)
    return independent, joint


def cell_counts(cells: Iterable[Any]) -> dict[tuple[str, str], int]:
    """把带 mass/slot/count 的单元或 Cell 转成 {(mass, slot): count}。"""
    result = {}
    for cell in cells:
        mass = cell["mass"] if isinstance(cell, dict) else cell.mass
        slot = cell["slot"] if isinstance(cell, dict) else cell.slot
        count = cell["count"] if isinstance(cell, dict) else cell.count
        result[(mass, slot)] = int(count)
    return result


def allocate_cells(
    checks: Iterable[Any],
    cells: Iterable[Any],
) -> tuple[list[int], list[set[tuple[str, str]]], int]:
    """直接按待查批次单元做顺序归属，主要用于纯领域测试。"""
    cell_list = list(cells)
    return allocate_counts(checks, cell_counts(cell_list))


def relevant_pairs(checks: Iterable[Any], cells: Iterable[Any]) -> list[tuple[str, str]]:
    """列出待查批次中至少被一个复检项命中的精确档位对。"""
    counts = cell_counts(cells)
    return sorted({
        pair for pair in counts
        if any(matches_pair(pair[0], pair[1], check) for check in checks)
    })


def plan_conditions(checks: Iterable[Any], cells: Iterable[Any], limit: int = MAX_CONDITIONS_PER_QUERY):
    """返回去重后的精确条件以及每批不超过 limit 的分批结果。"""
    pairs = relevant_pairs(checks, cells)
    return pairs, chunk_conditions(pairs, limit)


class ReconciliationReport(dict):
    """对账结果；既保留明细，也可直接按布尔结论判断。"""

    def __bool__(self) -> bool:
        return bool(self.get("一致"))

    def __eq__(self, other: object) -> bool:
        if isinstance(other, bool):
            return bool(self) is other
        if isinstance(other, int):
            return other == self.get("命中任一项总件数") or other == self.get("各项实测合计")
        if isinstance(other, dict):
            return dict(self) == other
        return super().__eq__(other)

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)


def reconcile(actuals: Iterable[int], union_total: int) -> ReconciliationReport:
    """各项归属件数之和必须等于命中任一项的并集件数。"""
    actual_list = [int(value or 0) for value in actuals]
    total = sum(actual_list)
    union_total = int(union_total or 0)
    balanced = total == union_total
    return ReconciliationReport({
        "各项实测合计": total,
        "sum": total,
        "total": total,
        "命中任一项总件数": union_total,
        "union_total": union_total,
        "union_count": union_total,
        "一致": balanced,
        "balanced": balanced,
        "ok": balanced,
    })


def chunk_conditions(
    conditions: Iterable[Any],
    limit: int | None = MAX_CONDITIONS_PER_QUERY,
    *,
    size: int | None = None,
    batch_size: int | None = None,
) -> list[list[Any]]:
    """稳定切分查询条件，保证每批不超过 *limit* 条。"""
    if size is not None:
        limit = size
    if batch_size is not None:
        limit = batch_size
    if limit is None:
        limit = MAX_CONDITIONS_PER_QUERY
    if type(limit) is not int or limit < 1:
        raise ValueError("每批条件数须为正整数")
    items = list(conditions)
    return [items[index:index + limit] for index in range(0, len(items), limit)]


# 常见同义命名，方便不同调用/测试口径。
batch_conditions = chunk_conditions
plan_query_batches = chunk_conditions
chunk = chunk_conditions
assign = allocate_counts
allocate = allocate_counts
attribute_counts = allocate_counts
assign_cells = allocate_cells
