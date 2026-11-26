from contextlib import contextmanager
from uuid import uuid4

from sqlalchemy import text

from .attribution import MAX_CONDITIONS_PER_QUERY, chunk_conditions


class QueryBatchError(RuntimeError):
    """一批查库条件失败。整单是否仍出估算由 scenario 决定。"""

    def __init__(self, batch_index, batch, cause=None):
        self.batch_index = batch_index
        self.batch = list(batch)
        self.cause = cause
        super().__init__(f"第 {batch_index} 批查库失败（每批最多 {MAX_CONDITIONS_PER_QUERY} 条条件）")
        if cause is not None:
            self.__cause__ = cause


def _dialect_name(db):
    return getattr(getattr(db, "dialect", None), "name", "mysql")


def _band_collation(db):
    if _dialect_name(db) != "mysql":
        return ""
    # MariaDB 不一定支持 MySQL 8 的 utf8mb4_0900_bin。
    if getattr(getattr(db, "dialect", None), "is_mariadb", False):
        return " COLLATE utf8mb4_bin"
    return " COLLATE utf8mb4_0900_bin"


@contextmanager
def inspection_table(db, calibration, inspection):
    table = f"counterweight_lot_{uuid4().hex[:12]}"
    collation = _band_collation(db)
    if _dialect_name(db) == "mysql":
        ddl = f"""
        CREATE TEMPORARY TABLE {table} (
            measurement_id INTEGER AUTO_INCREMENT PRIMARY KEY,
            phase TINYINT NOT NULL,
            mass VARCHAR(24){collation} NOT NULL,
            slot_band VARCHAR(24){collation} NOT NULL,
            INDEX phase_bands (phase, mass, slot_band)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    else:
        # SQLite 等轻量引擎用于无 MySQL 的单元测试。
        ddl = f"""
        CREATE TEMPORARY TABLE {table} (
            measurement_id INTEGER PRIMARY KEY AUTOINCREMENT,
            phase INTEGER NOT NULL,
            mass VARCHAR(24) NOT NULL,
            slot_band VARCHAR(24) NOT NULL
        )
        """
    db.execute(text(ddl))
    if _dialect_name(db) != "mysql":
        db.execute(text(f"CREATE INDEX {table}_phase_bands ON {table} (phase, mass, slot_band)"))
    try:
        insert = text(f"INSERT INTO {table} (phase, mass, slot_band) VALUES (:phase, :mass, :slot)")
        for phase, cells in enumerate((calibration, inspection)):
            for cell in cells:
                db.execute(insert, [dict(phase=phase, mass=cell.mass, slot=cell.slot) for _ in range(cell.count)])
        yield table
    finally:
        keyword = "DROP TEMPORARY TABLE IF EXISTS" if _dialect_name(db) == "mysql" else "DROP TABLE IF EXISTS"
        drop_sql = text(f"{keyword} {table}")
        try:
            db.execute(drop_sql)
        except Exception:
            # 查库语句可能已使当前事务失效。回滚到可执行状态后再清理一次；
            # 清理失败不应覆盖业务结果，临时表也会在连接会话结束时消失。
            try:
                db.rollback()
                db.execute(drop_sql)
            except Exception:
                pass


def joint_frequencies(db, table):
    rows = db.execute(text(f"""
        SELECT mass, slot_band, COUNT(*) AS pieces
        FROM {table} WHERE phase = 0 GROUP BY mass, slot_band
    """))
    return {(row.mass, row.slot_band): row.pieces for row in rows}


def _side_values(value):
    if value is None:
        return ()
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(value)
    return (value,)


_UNSET = object()


def actual_count(db, table, check=None, slot=_UNSET, *, mass=None, timeout_ms=None):
    """COUNT 一个复检条件。

    兼容三种调用：``actual_count(db, table, check)``、
    ``actual_count(db, table, mass, slot)`` 和关键字 ``mass=..., slot=...``。
    多档位/空侧使用 IN 与省略侧条件。
    """
    if isinstance(check, str):
        mass_values = (check,)
        slot_values = () if slot is _UNSET else _side_values(slot)
    elif check is not None and (mass is not None or slot is not _UNSET):
        mass_values = _side_values(mass if mass is not None else getattr(check, "mass", None))
        slot_values = _side_values(slot if slot is not _UNSET else getattr(check, "slot", None))
    elif check is not None:
        mass_values = tuple(getattr(check, "masses", None) or _side_values(getattr(check, "mass", None)))
        slot_values = tuple(getattr(check, "slots", None) or _side_values(getattr(check, "slot", None)))
    else:
        mass_values = _side_values(mass)
        slot_values = () if slot is _UNSET else _side_values(slot)

    clauses = ["phase = 1"]
    params = {}
    if mass_values:
        if len(mass_values) == 1:
            clauses.append("mass = :mass")
            params["mass"] = mass_values[0]
        else:
            names = []
            for index, value in enumerate(mass_values):
                name = f"mass_{index}"
                names.append(f":{name}")
                params[name] = value
            clauses.append(f"mass IN ({', '.join(names)})")
    if slot_values:
        if len(slot_values) == 1:
            clauses.append("slot_band = :slot")
            params["slot"] = slot_values[0]
        else:
            names = []
            for index, value in enumerate(slot_values):
                name = f"slot_{index}"
                names.append(f":{name}")
                params[name] = value
            clauses.append(f"slot_band IN ({', '.join(names)})")

    hint = ""
    if timeout_ms is not None and _dialect_name(db) == "mysql":
        hint = f"/*+ MAX_EXECUTION_TIME({int(timeout_ms)}) */ "
    sql = f"SELECT {hint}COUNT(*) FROM {table} WHERE " + " AND ".join(clauses)
    return db.execute(text(sql), params).scalar_one()


_DEFAULT_ACTUAL_COUNT = actual_count


def actual_counts(
    db,
    table,
    pairs,
    batch_size=MAX_CONDITIONS_PER_QUERY,
    *,
    limit=None,
    max_conditions=None,
):
    """按每批最多十个精确组合条件取回件数。

    ``pairs`` 是 ``(mass, slot)`` 可迭代对象；返回每个唯一组合的 COUNT。
    每条批量语句用条件聚合一次取回该批十件数，数据库仍只返回件数。
    """
    if limit is not None:
        batch_size = limit
    if max_conditions is not None:
        batch_size = max_conditions
    unique_pairs = list(dict.fromkeys(pairs))
    if actual_count is not _DEFAULT_ACTUAL_COUNT:
        # 兼容直接替换 lot_table.actual_count 的旧测试桩。
        from .inputs import Check

        return {
            pair: int(actual_count(db, table, Check("", pair[0], pair[1])) or 0)
            for pair in unique_pairs
        }
    result = {}
    for batch_index, batch in enumerate(chunk_conditions(unique_pairs, batch_size), 1):
        columns = []
        params = {}
        for condition_index, (mass, slot) in enumerate(batch):
            mass_key = f"m{condition_index}"
            slot_key = f"s{condition_index}"
            columns.append(
                f"SUM(CASE WHEN mass = :{mass_key} AND slot_band = :{slot_key} "
                f"THEN 1 ELSE 0 END) AS c{condition_index}"
            )
            params[mass_key] = mass
            params[slot_key] = slot
        sql = f"SELECT {', '.join(columns)} FROM {table} WHERE phase = 1"
        try:
            # SAVEPOINT 保证某一批真实 SQL 失败后，外层 worker 事务仍可写入
            # “估算照给、整单实测失败”的结果。
            if callable(getattr(db, "begin_nested", None)):
                with db.begin_nested():
                    row = db.execute(text(sql), params).mappings().one()
            else:
                row = db.execute(text(sql), params).mappings().one()
        except Exception as exc:
            raise QueryBatchError(batch_index, batch, exc) from exc
        for condition_index, pair in enumerate(batch):
            value = row[f"c{condition_index}"]
            result[pair] = int(value or 0)
    return result


# 语义化别名。
fetch_counts = actual_counts
count_pairs = actual_counts


def actual_union_count(db, table, pairs, batch_size=MAX_CONDITIONS_PER_QUERY, **kwargs):
    """命中任一精确条件的并集件数。

    条件已经是去重后的精确 ``(mass, slot)``，因此各组合互不重叠，直接求和
    就是 SQL 中 OR/UNION 的并集 COUNT。
    """
    return sum(actual_counts(db, table, pairs, batch_size=batch_size, **kwargs).values())


fetch_union_count = actual_union_count
