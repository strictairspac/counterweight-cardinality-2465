from statistics import mean

from .attribution import (
    BATCH_SIZE,
    MAX_CONDITIONS,
    MAX_CONDITIONS_PER_QUERY,
    allocate,
    allocate_cells,
    allocate_counts,
    assign,
    attribution_sets,
    batch_conditions,
    chunk,
    chunk_conditions,
    estimate_pairs,
    plan_conditions,
    reconcile,
)
from .estimates import JointEstimator, q_error
from .fixtures import FIXTURES
from .inputs import Check, parse, scalar_view
from .lot_table import actual_count, actual_counts, inspection_table, joint_frequencies

_DEFAULT_ACTUAL_COUNT = actual_count


CONFIG = {
    "title": "铅绳梯检·货梯配重检索估算",
    "team": "铅绳梯检 11 人来料测量与井道复核组",
    "description": "用已校准批次预估组合公差复检清单的大小，拿待查库的真实结果校核单列估算与联合高频项。",
    "direction": "查询基数与相关列统计",
    "mechanism": "比较独立性基线和联合 MCV 估算，用真实 MySQL 双条件查询验核。",
    "modules": ["配重工装台", "批次与复检条件", "基数估算", "复检容量证明"],
    "unit": "检测批次",
    "max_parameter": 64,
    "default_parameter": 2,
    "parameter_label": "联合统计保留的档位对",
    "facts": ["双档位", "独立性估算", "联合高频项"],
    "palette": 14,
    "fixture": "counterweights-2411-calibration.json",
}


def validate(payload):
    parse(payload)


def _row(check, independent, joint, actual, base_q, joint_q, error=None):
    row = {
        "复检号": check.code,
        "重量档": scalar_view(check.masses),
        "槽宽档": scalar_view(check.slots),
        "独立估算": round(independent, 2),
        "联合估算": round(joint, 2),
    }
    if error is None:
        row.update({
            "数据库实测": actual,
            "独立 Q-error": round(base_q, 3),
            "联合 Q-error": round(joint_q, 3),
        })
    else:
        # 整单实测失败时仍保留两种估算；Q-error 不拿缺失实测硬算。
        row.update({
            "查库状态": "查库失败",
            "数据库实测": None,
            "独立 Q-error": None,
            "联合 Q-error": None,
            "说明": error,
        })
    return row


def run(payload, parameter, db, count_provider=None):
    calibration, inspection, checks = parse(payload)
    inspection_size = sum(cell.count for cell in inspection)

    # 估算归属只使用校准样本中出现的组合；空侧即对整个校准域不加该侧限制。
    with inspection_table(db, calibration, inspection) as table:
        frequencies = joint_frequencies(db, table)
        estimator = JointEstimator(frequencies, parameter)
        estimate_sets = attribution_sets(checks, frequencies.keys())

        # 实测按待查临时表中真实存在且被至少一项圈中的组合取数。每个精确组合
        # 只查一次，重叠件回到 Python 侧按整张复检单的顺序归属。
        query_pairs, condition_batches = plan_conditions(checks, inspection)
        batches = condition_batches

        actual_failure = None
        try:
            if count_provider is not None:
                pair_counts = count_provider(db, table, query_pairs)
            elif actual_count is not _DEFAULT_ACTUAL_COUNT:
                # 兼容针对旧公共函数 scenario.actual_count 的测试桩。
                pair_counts = {
                    pair: actual_count(db, table, Check("", pair[0], pair[1]))
                    for pair in query_pairs
                }
            else:
                pair_counts = actual_counts(db, table, query_pairs)
            if isinstance(pair_counts, (list, tuple)) and pair_counts and all(
                isinstance(value, int) for value in pair_counts
            ):
                pair_counts = dict(zip(query_pairs, pair_counts, strict=False))
            actuals, _actual_sets, union_total = allocate_counts(checks, pair_counts)
        except Exception as exc:
            actual_failure = str(exc) or exc.__class__.__name__
            failed_batch = getattr(exc, "batch_index", None)
            pair_counts = {}
            actuals = [None] * len(checks)
            union_total = None

    rows = []
    base_errors = []
    joint_errors = []
    for check, estimate_pairs_set in zip(checks, estimate_sets):
        independent, joint = estimate_pairs(estimator, estimate_pairs_set, inspection_size)
        if actual_failure is not None:
            rows.append(_row(check, independent, joint, None, None, None, actual_failure))
            continue

        actual = actuals[len(rows)]
        base_q = q_error(independent, actual)
        joint_q = q_error(joint, actual)
        base_errors.append(base_q)
        joint_errors.append(joint_q)
        rows.append(_row(check, independent, joint, actual, base_q, joint_q))

    if actual_failure is not None:
        metrics = {
            "实测查询": len(rows),
            "有效实测": 0,
            "实测失败项": len(rows),
            "独立平均误差": None,
            "联合平均误差": None,
            "实测状态": "失败",
            "失败批次": failed_batch,
            "条件批次数": len(batches),
            "每批条件上限": MAX_CONDITIONS_PER_QUERY,
        }
        return {
            "summary": (
                f"任一批查库失败：{actual_failure}；容量证明照给 {len(checks)} 项两种估算结果，"
                "整单实测标为失败，查全后才计算 Q-error 与对账。"
            ),
            "metrics": metrics,
            "rows": rows,
            "actual_status": "failed",
            "actual_failed": True,
            "整单实测": "失败",
            "实测状态": "失败",
            "实测错误": actual_failure,
            "失败批次": failed_batch,
            "reconciliation": None,
            "对账": None,
            "actual_sum": None,
            "union_total": None,
            "reconciled": False,
            "balanced": False,
            "query_batches": len(batches),
            "batches": len(batches),
            "batch_size": MAX_CONDITIONS_PER_QUERY,
        }

    base_mean, joint_mean = round(mean(base_errors), 3), round(mean(joint_errors), 3)
    reconciliation = reconcile(actuals, union_total)
    metrics = {
        "实测查询": len(rows),
        "有效实测": len(rows),
        "实测失败项": 0,
        "独立平均误差": base_mean,
        "联合平均误差": joint_mean,
        "实测状态": "查全",
        "对账一致": reconciliation["一致"],
        "各项实测合计": reconciliation["各项实测合计"],
        "命中任一项总件数": reconciliation["命中任一项总件数"],
        "条件批次数": len(batches),
        "每批条件上限": MAX_CONDITIONS_PER_QUERY,
    }
    return {
        "summary": f"已核验 {len(checks)} 条双条件查询。平均 Q-error 从 {base_mean:g} 变为 {joint_mean:g}，最优值为 1。",
        "metrics": metrics,
        "rows": rows,
        "actual_status": "complete",
        "actual_failed": False,
        "整单实测": "成功",
        "实测状态": "查全",
        "reconciliation": reconciliation,
        "对账": reconciliation,
        "actual_sum": reconciliation["各项实测合计"],
        "union_total": reconciliation["命中任一项总件数"],
        "reconciled": reconciliation["一致"],
        "balanced": reconciliation["一致"],
        "query_batches": len(batches),
        "batches": len(batches),
        "batch_size": MAX_CONDITIONS_PER_QUERY,
    }
