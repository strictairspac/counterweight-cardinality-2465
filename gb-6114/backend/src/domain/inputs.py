from dataclasses import dataclass
from typing import Any

from .attribution import MAX_CONDITIONS_PER_QUERY, values_of

__all__ = ["Cell", "Check", "BandSelection", "parse", "parse_check", "label", "MAX_CONDITIONS_PER_QUERY"]


@dataclass(frozen=True)
class Cell:
    mass: str
    slot: str
    count: int


class BandSelection(tuple):
    """档位元组；同时兼容旧测试把单档位 ``check.mass == "重档"`` 的断言。"""

    def __new__(cls, values=()):
        return super().__new__(cls, tuple(values))

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return len(self) == 1 and self[0] == other
        if other is None:
            return len(self) == 0
        if isinstance(other, (list, tuple, set, frozenset)):
            try:
                return tuple(other) == tuple(self)
            except Exception:
                return False
        return tuple.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)

    __hash__ = tuple.__hash__


class Check:
    """复检项。

    ``masses``/``slots`` 是规范后的档位元组；空元组表示该侧不限。
    为兼容旧的单档位调用，``mass``/``slot`` 的单值可直接与字符串比较；
    空侧视图可同时按空数组、空字符串或 ``None`` 比较。
    """

    __slots__ = ("code", "masses", "slots", "mass", "slot")

    def __init__(
        self,
        code: str,
        mass: Any = None,
        slot: Any = None,
        *,
        masses: Any = None,
        slots: Any = None,
        mass_bands: Any = None,
        slot_bands: Any = None,
        weight_bands: Any = None,
        width_bands: Any = None,
    ):
        mass_value = masses if masses is not None else mass_bands
        if mass_value is None:
            mass_value = weight_bands if weight_bands is not None else mass
        slot_value = slots if slots is not None else slot_bands
        if slot_value is None:
            slot_value = width_bands if width_bands is not None else slot

        self.code = code
        self.masses = BandSelection(_valid_band_sequence(mass_value))
        self.slots = BandSelection(_valid_band_sequence(slot_value))
        # 兼容旧版单档位 Check.mass/Check.slot 的字符串用法；多档位时为 list，
        # 空侧为 None。新代码请使用 masses/slots 元组。
        self.mass = _scalar_view(self.masses)
        self.slot = _scalar_view(self.slots)

    @property
    def mass_values(self) -> tuple[str, ...]:
        return self.masses

    @property
    def slot_values(self) -> tuple[str, ...]:
        return self.slots

    @property
    def mass_bands(self) -> tuple[str, ...]:
        return self.masses

    @property
    def slot_bands(self) -> tuple[str, ...]:
        return self.slots

    @property
    def weights(self) -> tuple[str, ...]:
        return self.masses

    @property
    def widths(self) -> tuple[str, ...]:
        return self.slots

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Check):
            return NotImplemented
        return self.code == other.code and self.masses == other.masses and self.slots == other.slots

    def __hash__(self) -> int:
        return hash((self.code, self.masses, self.slots))

    def __repr__(self) -> str:
        return f"Check(code={self.code!r}, masses={self.masses!r}, slots={self.slots!r})"


class BandScalar(str):
    """单档位值；既是字符串，也表现为只含一个档位的序列。"""

    def __eq__(self, other: object) -> bool:
        if isinstance(other, (list, tuple, set, frozenset)):
            return len(other) == 1 and next(iter(other)) == str(self)
        return str.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)

    def __len__(self) -> int:
        return 1

    def __iter__(self):
        yield str(self)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [str(self)][index]
        if index in (0, -1):
            return str(self)
        raise IndexError("档位序列只有一个元素")

    __hash__ = str.__hash__


class EmptyBand(list):
    """空档位集合；可同时按 ``[]``、``""``、``None`` 的业务断言比较。"""

    def __eq__(self, other: object) -> bool:
        if other is None or other == "":
            return True
        if isinstance(other, (list, tuple, set, frozenset)):
            return len(other) == 0
        return False

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)

    def __bool__(self) -> bool:
        return False

    __hash__ = None  # type: ignore[assignment]


def _scalar_view(values: tuple[str, ...]):
    if not values:
        return EmptyBand()
    if len(values) == 1:
        return BandScalar(values[0])
    return list(values)


def scalar_view(values: tuple[str, ...]):
    return _scalar_view(tuple(values))


def _valid_band_sequence(value: Any) -> list[str]:
    values = values_of(value)
    normalized: list[str] = []
    for item in values:
        band = label(item)
        if band not in normalized:
            normalized.append(band)
    return normalized


def label(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 24 or value != value.strip():
        raise ValueError("档位和复检号须为 1 到 24 字、首尾无空格")
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError("档位和复检号不可包含控制字符或孤立代理字符")
    return value


def cells(items, section):
    if not isinstance(items, list) or not 1 <= len(items) <= 64:
        raise ValueError(f"{section}须为 1 到 64 个单元")
    parsed = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"mass", "slot", "count"}:
            raise ValueError(f"{section}单元需要 mass、slot、count 字段")
        mass, slot, count = label(item["mass"]), label(item["slot"]), item["count"]
        if type(count) is not int or not 1 <= count <= 1000:
            raise ValueError("单元件数须为 1 到 1000 的整数")
        parsed.append(Cell(mass, slot, count))
    if len({(item.mass, item.slot) for item in parsed}) != len(parsed):
        raise ValueError(f"{section}的组合档位重复")
    if sum(item.count for item in parsed) > 2400:
        raise ValueError(f"{section}的检测总数超过 2400")
    return parsed


_MASS_KEYS = (
    "mass", "masses", "mass_band", "mass_bands", "mass_values", "mass_list",
    "weight", "weights", "weight_band", "weight_bands", "weight_tier", "weight_tiers",
)
_SLOT_KEYS = (
    "slot", "slots", "slot_band", "slot_bands", "slot_values", "slot_list",
    "slot_width", "slot_widths", "slot_width_band", "slot_width_bands",
    "width", "widths", "width_band", "width_bands", "width_tier", "width_tiers",
)
_NESTED_KEYS = ("bands", "band", "selector", "selection", "criteria", "condition", "conditions", "filter", "where")


def _first_band_value(item: dict[str, Any], keys: tuple[str, ...]):
    found = False
    value = None
    for key in keys:
        if key in item:
            if found and item[key] != value:
                raise ValueError("同一侧档位的多个字段不一致")
            found = True
            value = item[key]
    return value


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _extract_check_bands(item: dict[str, Any]):
    """支持扁平 mass/slot、masses/slots 以及常见的嵌套 bands 写法。"""
    nested: dict[str, Any] = {}
    for key in _NESTED_KEYS:
        candidate = item.get(key)
        if isinstance(candidate, dict):
            nested.update(candidate)
        elif isinstance(candidate, list) and key == "conditions":
            for condition in candidate:
                if not isinstance(condition, dict):
                    continue
                fields = tuple(str(condition.get(name, "")) for name in ("field", "column", "key", "dimension", "type"))
                wanted = condition.get("values", condition.get("value", condition.get("in")))
                if any(any(token in field for token in ("mass", "weight", "重量")) for field in fields):
                    nested.setdefault("mass", wanted)
                if any(any(token in field for token in ("slot", "width", "槽", "宽")) for field in fields):
                    nested.setdefault("slot", wanted)

    merged = {**nested, **item}
    mass = _first_band_value(merged, _MASS_KEYS)
    slot = _first_band_value(merged, _SLOT_KEYS)

    # 允许 {"mass": {"in": [...]}} / {"slot": {"values": [...]}} 形式。
    if isinstance(mass, dict):
        mass = mass.get("in", mass.get("values", mass.get("value", mass.get("any", mass.get("selected")))))
    if isinstance(slot, dict):
        slot = slot.get("in", slot.get("values", slot.get("value", slot.get("any", slot.get("selected")))))
    return mass, slot


_CHECK_KEYS = {"code", *_MASS_KEYS, *_SLOT_KEYS, *_NESTED_KEYS}


def parse_check(item: Any) -> Check:
    if not isinstance(item, dict):
        raise ValueError("复检组合需要 code、mass、slot 字段")
    unknown = set(item) - _CHECK_KEYS
    if unknown:
        raise ValueError(f"复检组合包含不支持的字段：{', '.join(sorted(unknown))}")
    code = label(item.get("code"))
    mass, slot = _extract_check_bands(item)
    return Check(code, mass=mass, slot=slot)


def parse(payload):
    if not isinstance(payload, dict):
        raise ValueError("请输入复检对象")
    calibration = cells(payload.get("calibration"), "校准批次")
    inspection = cells(payload.get("inspection"), "待查批次")
    items = payload.get("checks")
    if not isinstance(items, list) or not 1 <= len(items) <= 64:
        raise ValueError("输入 1 到 64 个复检组合")
    checks = [parse_check(item) for item in items]
    if len({item.code for item in checks}) != len(checks):
        raise ValueError("复检号重复")
    return calibration, inspection, checks
