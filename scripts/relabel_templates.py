#!/usr/bin/env python3
"""
relabel_templates.py — пересчитать подписи вариантов под текущую форму.

Зачем. Каталог хранит темп **зоны Дэниэлса + смещение** (`daniels_zone` +
`pace_offset_sec`), и конкретный темп считается при планировании — так
форма растёт, а вся работа ускоряется сама.

Но **подпись варианта** («8К long tempo @ 4:12») — это зашитое число.
После смены формы оно перестаёт соответствовать структуре: при VDOT 49
тот же вариант бежится на 4:07, а подпись обещает 4:12. На экране одно,
в ногах другое.

Скрипт пересчитывает подписи по текущему VDOT из
`state/daniels_profile.json` — тем же кодом, что и планировщик
(`lib/daniels.pace_for`), поэтому подпись и структура считаются
одинаково.

Что НЕ трогается:
- `pace_legacy` — запасное значение на случай, когда VDOT неизвестен;
- `daniels_zone` и `pace_offset_sec` — структура работы;
- подписи без темпов («Темповый тест», «3К на максимум»).

Запуск:
    python3 scripts/relabel_templates.py [--dry]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from lib import daniels  # noqa: E402

TPL_PATH = REPO / "state" / "workout_templates.json"
PROFILE = REPO / "state" / "daniels_profile.json"

# Ключи темпа в блоке → суффикс ключей зоны и смещения.
_PACE_SUFFIX = {
    "pace": "",
    "from_pace": "_from",
    "to_pace": "_to",
    "easy_pace": "_easy",
    "hard_pace": "_hard",
}

# Времена в подписи: «4:12», «1:03:05».
_TIME_RE = re.compile(r"\d+:\d{2}(?::\d{2})?")


def current_vdot() -> float:
    """Текущая форма — из профиля по таблице Дэниэлса."""
    try:
        data = json.loads(PROFILE.read_text(encoding="utf-8"))
        return float(data.get("vdot") or 48.0)
    except (OSError, ValueError, KeyError, TypeError):
        return 48.0


def block_paces(block: dict[str, Any], vdot: float) -> list[str]:
    """Темпы блока для текущей формы — в порядке появления.

    Порядок важен: подпись «3×800 с прогрессией 4:15→3:50 + 4×200 @ 3:45»
    перечисляет темпы именно в этом порядке.
    """
    out: list[str] = []

    # Прогрессия: список темпов, у каждого своя зона и смещение.
    zones = block.get("daniels_zones") or []
    offs = block.get("pace_offsets_sec") or []
    legacy_list = block.get("paces") or []
    for index, _legacy in enumerate(legacy_list):
        zone = zones[index] if index < len(zones) else None
        offset = offs[index] if index < len(offs) else 0
        if zone:
            pace = daniels.pace_for(zone, float(offset), vdot)
            if pace:
                out.append(pace)
                continue
        out.append(str(_legacy))

    # Пирамида: у каждого шага своя зона.
    for step in block.get("steps") or []:
        zone = step.get("daniels_zone")
        offset = step.get("pace_offset_sec")
        if zone:
            pace = daniels.pace_for(zone, float(offset or 0), vdot)
            out.append(pace or str(step.get("pace_legacy") or ""))
        else:
            out.append(str(step.get("pace_legacy") or ""))

    # Фартлек: два темпа — лёгкий и быстрый.
    for key in ("easy_pace", "hard_pace"):
        zone = block.get("daniels_zone" + _PACE_SUFFIX[key])
        offset = block.get("pace_offset_sec" + _PACE_SUFFIX[key])
        if zone:
            pace = daniels.pace_for(zone, float(offset or 0), vdot)
            out.append(pace or str(block.get("pace_legacy_" + key) or ""))

    # Обычный блок: один темп.
    zone = block.get("daniels_zone")
    offset = block.get("pace_offset_sec")
    if zone and not block.get("daniels_zones"):
        pace = daniels.pace_for(zone, float(offset or 0), vdot)
        if pace:
            out.append(pace)

    return [p for p in out if p]


def relabel(label: str, blocks: list[dict[str, Any]], vdot: float) -> str:
    """Пересчитать подпись: старые времена → новые, по порядку.

    Времена в подписи идут в том же порядке, что и темпы блоков, — поэтому
    замена идёт по позиции, а не по совпадению строки.
    """
    found = _TIME_RE.findall(label)
    if not found:
        return label

    paces: list[str] = []
    for block in blocks:
        paces.extend(block_paces(block, vdot))
    if not paces:
        return label

    # Если времён в подписи больше, чем темпов в блоках, — не трогаем:
    # нечего подставить, а выдумывать нельзя.
    if len(paces) < len(found):
        return label

    result = label
    for old, new in zip(found, paces):
        result = result.replace(old, new, 1)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry", action="store_true",
                        help="показать, что изменится, ничего не писать")
    args = parser.parse_args()

    vdot = current_vdot()
    data = json.loads(TPL_PATH.read_text(encoding="utf-8"))
    templates = data.get("templates") or {}

    changed = 0
    for template in templates.values():
        if not isinstance(template, dict):
            continue
        for variant in template.get("variants") or []:
            label = variant.get("label")
            blocks = variant.get("blocks") or []
            if not label or not blocks:
                continue
            new_label = relabel(label, blocks, vdot)
            if new_label != label:
                changed += 1
                print(f"  {template.get('id')}/{variant.get('id')}: "
                      f"{label!r} → {new_label!r}")
                if not args.dry:
                    variant["label"] = new_label

    print(f"подписей пересчитано: {changed} (VDOT {vdot:g}, "
          f"{'сухой' if args.dry else 'запись'} режим)")
    if not args.dry and changed:
        TPL_PATH.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
