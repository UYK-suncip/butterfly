import discord
from discord import app_commands
from discord.ext import commands, tasks
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import random
import asyncio
import time
import copy
import os
import re
import json
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)


# ==================================
# 데이터 저장소 (JSON)
# ==================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CHAR_FILE = DATA_DIR / "characters.json"     # 사용자 ID -> 캐릭터 정보
BATTLE_FILE = DATA_DIR / "active_battles.json" # 진행 중인 전투 상태
EQUIP_FILE = DATA_DIR / "equipment.json"     # 무기/방어구/아티팩트 목록 (직접 수정 가능)
SKILL_FILE = DATA_DIR / "skills.json"        # 스킬 목록 (직접 수정 가능)
SKILL_TIER_FILE = DATA_DIR / "skill_tiers.json" # 스킬 급수 목록
FORGOTTEN_SKILLS_FILE = DATA_DIR / "forgotten_skills.json" # 캐릭터별 잊어버린 스킬 기록
LIBRARY_LOANS_FILE = DATA_DIR / "library_loans.json" # 도서관 대여 현황 및 일일 대여 기록
LIBRARY_CHANNEL_ID = 1583466499174305862
LIBRARY_TZ = ZoneInfo("Asia/Seoul")
LIBRARY_BOOK_NAMES = ("생존비법 전서", "합을 이기는 법", "후드에서 살아남기", "무리 영웅전", "지도자를 앞에 두고 뒤에서 실권을 잡는 법(저자: 아라)", "고전 동화 - 5%를 5번 뚫은 불쌍한 아이")
ENEMY_PRESET_FILE = DATA_DIR / "enemy_presets.json" # 전생 스테이지 적 프리셋

# 스킬 한 줄 = "이름: N코인 / 코인값 +V 합산값 [효과...] [코스트]"
DEFAULT_SKILLS = {
    "skills": [
        "주먹질: 3코인 / 코인값 +1 합산값 [3]",
    ]
}

ITEM_FILE = DATA_DIR / "items.json"          # 아이템 목록 (직접 수정 가능)
CURRENCY_FILE = DATA_DIR / "currencies.json" # 재화 목록
STATUS_FILE = DATA_DIR / "statuses.json"     # 상태이상 키워드 목록 (직접 수정 가능)

DEFAULT_ITEMS = {
    "items": [
        {"name": "붕대", "desc": "예시 - 자유롭게 수정하세요"},
        {"name": "응급 키트", "desc": "예시 - 자유롭게 수정하세요"},
    ]
}
DEFAULT_STATUSES = {
    "keywords": [
        {"name": "화상", "desc": "매턴 1데미지"},
        {"name": "마비", "desc": "20% 확률로 위력 코인 누락"},
        {"name": "마나", "desc": "마나 필요 스킬의 사용 조건"},
    ]
}

DEFAULT_EQUIPMENT = {
    "weapons": [
        {"name": "단검", "desc": "예시 - 자유롭게 수정하세요"},
        {"name": "장검", "desc": "예시 - 자유롭게 수정하세요"},
    ],
    "armors": [
        {"name": "평상복", "desc": "기본 방어구"},
        {"name": "가죽 갑옷", "desc": "예시 - 자유롭게 수정하세요"},
        {"name": "판금 갑옷", "desc": "예시 - 자유롭게 수정하세요"},
    ],
    "artifacts": [
        {"name": "낡은 반지", "desc": "예시 - 자유롭게 수정하세요"},
        {"name": "부서진 시계", "desc": "예시 - 자유롭게 수정하세요"},
    ],
}

# 슬롯 키 -> (표시 이름, equipment.json 의 키)
EQUIP_SLOTS = {
    "weapon": ("무기", "weapons"),
    "armor": ("방어구", "armors"),
    "artifact": ("아티팩트", "artifacts"),
}
NONE_VALUE = "__none__"


def _atomic_write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_utf8(path: Path) -> str:
    """UTF-8 데이터 파일의 손상된 바이트 때문에 명령어 전체가 중단되지 않게 읽습니다."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        print(f"{path.name} UTF-8 인코딩 오류 (byte {exc.start}) — 잘못된 바이트를 대체해 읽습니다.")
        return raw.decode("utf-8", errors="replace")


def load_forgotten_skills() -> dict:
    if not FORGOTTEN_SKILLS_FILE.exists():
        return {}
    try:
        data = json.loads(_read_utf8(FORGOTTEN_SKILLS_FILE))
        return {
            str(uid): list(dict.fromkeys(str(name) for name in names if name))
            for uid, names in data.items()
            if isinstance(names, list)
        } if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        print("forgotten_skills.json 형식 오류 - 빈 기록으로 시작합니다.")
        return {}


FORGOTTEN_SKILLS = load_forgotten_skills()


def save_forgotten_skills() -> None:
    _atomic_write(FORGOTTEN_SKILLS_FILE, FORGOTTEN_SKILLS)


def record_forgotten_skills(uid: str, names) -> None:
    entries = FORGOTTEN_SKILLS.setdefault(str(uid), [])
    changed = False
    for name in names:
        if name and name not in entries:
            entries.append(name)
            changed = True
    if changed:
        save_forgotten_skills()


def clamp_mentality(value: int) -> int:
    return max(-30, min(30, int(value)))


def load_skill_tiers() -> dict:
    if not SKILL_TIER_FILE.exists():
        return {}
    try:
        return json.loads(_read_utf8(SKILL_TIER_FILE)).get("tiers", {})
    except (json.JSONDecodeError, OSError):
        print("skill_tiers.json 형식 오류 - 빈 급수 목록을 사용합니다.")
        return {}


def load_characters() -> dict:
    if CHAR_FILE.exists():
        try:
            data = json.loads(_read_utf8(CHAR_FILE))
        except json.JSONDecodeError:
            print("characters.json 이 손상되어 빈 데이터로 시작합니다.")
            return {}
        # 이전 버전(스킬 전체를 저장) -> 스킬 이름 목록으로 변환
        for ch in data.values():
            # 구형 장비명으로 저장된 캐릭터도 새 이름으로 자동 이전합니다.
            if ch.get("weapon") == "쌍 쐐기 창":
                ch["weapon"] = "한쌍의 쐐기"
            inventory = ch.setdefault("equipment_inventory", {})
            if "쌍 쐐기 창" in inventory:
                inventory["한쌍의 쐐기"] = int(inventory.get("한쌍의 쐐기", 0)) + int(inventory.pop("쌍 쐐기 창", 0))
            recipes = set(ch.get("crafted_recipes", []))
            if "쌍 쐐기 창" in recipes:
                recipes.discard("쌍 쐐기 창")
                recipes.add("한쌍의 쐐기")
                ch["crafted_recipes"] = list(recipes)
            ch.setdefault("max_cost", 10)
            ch.setdefault("clash_settings", {})
            ch.setdefault("ego_gift_hp", None)
            ch.setdefault("ego_gift_clash", None)
            previous_skills = [s["name"] if isinstance(s, dict) else s for s in ch.get("skills", [])]
            previous_skills = ["Furioso-Replica" if n == "푸리오소-레플리카" else n for n in previous_skills]
            temporary = ["Furioso-Replica" if n == "푸리오소-레플리카" else n for n in ch.get("temporary_skills", [])]
            for granted in ("처분", "Furioso-Replica"):
                if granted in previous_skills and granted not in temporary:
                    temporary.append(granted)
            ch["temporary_skills"] = temporary
            old_expiry = ch.get("temporary_skill_expiry", {})
            ch["temporary_skill_expiry"] = {
                ("Furioso-Replica" if n == "푸리오소-레플리카" else n): expiry
                for n, expiry in old_expiry.items()
            }
            weapon_state = ch.setdefault("weapon_state", {})
            # 사소취대는 구버전에서 무기로 저장되었으므로 아티팩트로 이전합니다.
            if ch.get("weapon") == "사소취대(捨小取大)":
                if not ch.get("artifact"):
                    ch["artifact"] = "사소취대(捨小取大)"
                else:
                    gear_inventory = ch.setdefault("equipment_inventory", {})
                    gear_inventory["사소취대(捨小取大)"] = int(gear_inventory.get("사소취대(捨小取大)", 0)) + 1
                ch["weapon"] = None
            if weapon_state.get("directive_marked_skill") == "푸리오소-레플리카":
                weapon_state["directive_marked_skill"] = "Furioso-Replica"
            ch["skills"] = [name for name in previous_skills if name not in ("처분", "Furioso-Replica")][:4]
            saved_tiers = ch.setdefault("skill_tiers", {})
            tier_catalog = load_skill_tiers()
            ch["skill_tiers"] = {n: saved_tiers.get(n, tier_catalog.get(n)) for n in ch["skills"] if saved_tiers.get(n, tier_catalog.get(n))}
            # 이전 버전(아이템 이름 목록) -> {이름: 개수}
            if isinstance(ch.get("items"), list):
                counted = {}
                for n in ch["items"]:
                    counted[n] = counted.get(n, 0) + 1
                ch["items"] = counted
            # 이전 버전(상태이상 문자열 목록) -> {키워드: 수치}
            if isinstance(ch.get("statuses"), list):
                ch["statuses"] = {k: 1 for k in ch["statuses"]}
            # 밀랍 양초는 수량이 없는 영구 보유 아이템입니다.
            if int(ch.setdefault("items", {}).get("밀랍 양초", 0)) > 0:
                ch["items"]["밀랍 양초"] = 1
            else:
                ch["items"].pop("밀랍 양초", None)
            ch.setdefault("max_cost", 10)
            ch.setdefault("max_hp", 100)
            ch.setdefault("mentality", 0)
            ch["max_hp"] = max(1, int(ch["max_hp"]))
            ch["hp"] = min(max(0, int(ch.get("hp", 0))), ch["max_hp"])
            ch.setdefault("currencies", {})
            ch.setdefault("equipment_inventory", {})
            # 구버전은 장착 중인 장비도 제작 장비 수량에 포함했으므로,
            # 슬롯에 장착된 각 장비 1개를 인벤토리 수량에서 분리합니다.
            if not ch.get("equipment_inventory_separates_equipped", False):
                gear_inventory = ch["equipment_inventory"]
                for equipped_name in (ch.get("weapon"), ch.get("armor"), ch.get("artifact")):
                    if equipped_name and int(gear_inventory.get(equipped_name, 0)) > 0:
                        gear_inventory[equipped_name] = int(gear_inventory[equipped_name]) - 1
                        if gear_inventory[equipped_name] <= 0:
                            gear_inventory.pop(equipped_name, None)
                ch["equipment_inventory_separates_equipped"] = True
            ch.setdefault("weapon_state", {})
            known_recipes = set(ch.get("crafted_recipes", []))
            known_recipes.update(
                name for name, count in ch.get("equipment_inventory", {}).items()
                if int(count) > 0
            )
            known_recipes.update(
                name for name in (ch.get("weapon"), ch.get("armor"), ch.get("artifact"))
                if name
            )
            known_recipes.update(
                name for name, count in ch.get("items", {}).items()
                if int(count) > 0
            )
            ch["crafted_recipes"] = list(known_recipes)
        persisted = copy.deepcopy(data)
        for character in persisted.values():
            character.pop("mentality", None)
        _atomic_write(CHAR_FILE, persisted)
        return data
    return {}


CHARACTERS: dict = load_characters()


def ego_gift_entry(name: Optional[str]) -> dict:
    if not name:
        return {}
    return next((entry for entry in load_items() if str(entry.get("name", "")) == str(name)), {})


def ego_gift_stats_from_entry(entry: dict) -> dict:
    passive = entry.get("passive", {})
    extra = entry.get("ego_gift_stats", {})
    if not isinstance(passive, dict):
        passive = {}
    if not isinstance(extra, dict):
        extra = {}
    return {**passive, **extra}


def ego_gift_stats(name: Optional[str]) -> dict:
    return ego_gift_stats_from_entry(ego_gift_entry(name))


def ego_gift_category_from_entry(entry: dict) -> Optional[str]:
    if not entry or entry.get("library_book"):
        return None
    stats = ego_gift_stats_from_entry(entry)
    # 두 능력치를 모두 가진 에깊은 합 위력 슬롯을 우선 사용합니다.
    if int(stats.get("clash_power", 0)) > 0:
        return "clash"
    if int(stats.get("max_hp", 0)) > 0:
        return "hp"
    return None


def ego_gift_category(name: str) -> Optional[str]:
    return ego_gift_category_from_entry(ego_gift_entry(name))


def is_ego_gift_item(name: str) -> bool:
    return ego_gift_category(name) is not None


def equipped_ego_gift_passive(ch: dict, slot: str = "ego_gift_clash") -> dict:
    return ego_gift_stats(ch.get(slot))


def equipped_ego_gift_is(ch: dict, name: str) -> bool:
    return name in (ch.get("ego_gift_hp"), ch.get("ego_gift_clash"))


def equipped_ego_gift_max_hp(ch: dict) -> int:
    return sum(
        int(ego_gift_stats(ch.get(slot)).get("max_hp", 0))
        for slot in ("ego_gift_hp", "ego_gift_clash")
    )


def item_max_hp_bonus(ch: dict) -> int:
    """장착한 에고기프트, 대여 도서 및 슬롯 대상이 아닌 기존 패시브 아이템의 최대 체력 보너스."""
    gift_bonus = equipped_ego_gift_max_hp(ch)
    catalog = {str(entry.get("name", "")): entry for entry in load_items()}
    legacy_bonus = 0
    for name, amount in ch.get("items", {}).items():
        entry = catalog.get(str(name), {})
        if entry.get("library_book") or is_ego_gift_item(str(name)):
            continue
        passive = entry.get("passive", {})
        if isinstance(passive, dict):
            legacy_bonus += int(passive.get("max_hp", 0)) * max(0, int(amount))
    return gift_bonus + legacy_bonus + library_item_passive_total(ch, "max_hp")


def legacy_item_max_hp_bonus(ch: dict) -> int:
    """슬롯 도입 전 인벤토리 보유만으로 적용되던 최대 체력 보너스."""
    catalog = {str(entry.get("name")): entry for entry in load_items()}
    total = 0
    for name, amount in ch.get("items", {}).items():
        passive = catalog.get(str(name), {}).get("passive", {})
        if isinstance(passive, dict):
            total += int(passive.get("max_hp", 0)) * max(0, int(amount))
    return total


def sync_item_max_hp(ch: dict) -> int:
    """아이템 최대 체력 보너스의 획득·제거 차이를 캐릭터 능력치에 반영한다."""
    current_bonus = item_max_hp_bonus(ch)
    if "_item_max_hp_applied" not in ch:
        ch["_item_max_hp_applied"] = current_bonus
        return 0
    previous_bonus = int(ch.get("_item_max_hp_applied", 0))
    delta = current_bonus - previous_bonus
    if delta > 0:
        increase_max_hp(ch, delta)
    elif delta < 0:
        ch["max_hp"] = max(1, int(ch.get("max_hp", 100)) + delta)
        ch["hp"] = min(max(0, int(ch.get("hp", 0))), ch["max_hp"])
    ch["_item_max_hp_applied"] = current_bonus
    return delta


def increase_max_hp(ch: dict, amount: int) -> int:
    """최대 체력 증가와 동일한 양의 현재 체력 회복을 함께 적용한다."""
    amount = max(0, int(amount))
    if amount <= 0:
        return 0
    ch["max_hp"] = max(1, int(ch.get("max_hp", 100))) + amount
    ch["hp"] = min(int(ch.get("hp", 0)) + amount, ch["max_hp"])
    return amount


# 기존 캐릭터는 현재 최대 체력 상태를 기준으로 삼고 이후 아이템 변동분만 반영합니다.
# load_items 정의 이후 실행되도록 초기화는 아래 데이터 로더 구간에서 수행합니다.


def save_characters() -> None:
    for character in CHARACTERS.values():
        character.setdefault("ego_gift_hp", None)
        character.setdefault("ego_gift_clash", None)
        character.setdefault("_ego_gift_slot_migrated", True)
        sync_item_max_hp(character)
        character["mentality"] = clamp_mentality(character.get("mentality", 0))
        character["max_hp"] = max(1, int(character.get("max_hp", 100)))
        character["hp"] = min(max(0, int(character.get("hp", 0))), character["max_hp"])
    for character in CHARACTERS.values():
        if character.get("ego_ever_awakened"):
            mentality = int(character.get("mentality", 0))
            if mentality > -30:
                character["ego_corrosion_armed"] = True
            elif character.get("ego_corrosion_armed", True) and not character.get("ego_corrosion_pending", False):
                character["ego_corrosion_pending"] = True
                character["ego_corrosion_armed"] = False
    persisted_characters = copy.deepcopy(CHARACTERS)
    for character in persisted_characters.values():
        character.pop("mentality", None)
    _atomic_write(CHAR_FILE, persisted_characters)
    if "ACTIVE_BATTLES" in globals():
        _atomic_write(BATTLE_FILE, ACTIVE_BATTLES)


def classify_equipment_entry(entry: dict, fallback_group: str) -> str:
    """명시된 슬롯을 우선 보존하고, 구형 데이터는 능력치로 슬롯을 판별합니다."""
    explicit_slot = str(entry.get("slot", "")).lower()
    explicit_group = {"weapon": "weapons", "armor": "armors", "artifact": "artifacts"}.get(explicit_slot)
    if explicit_group:
        return explicit_group
    if "incoming_power_reduction" in entry or "받는 위력" in str(entry.get("effect", "")):
        return "armors"
    if any(str(key).endswith("_power") and int(value or 0) != 0
           for key, value in entry.items()):
        return "weapons"
    if int(entry.get("cost_modifier", 0)) != 0 or "코스트" in str(entry.get("effect", "")):
        return "artifacts"
    return fallback_group


def normalize_equipment_groups(data: dict) -> dict:
    """효과란에 명시된 장비 종류가 현재 목록 위치와 다르면 올바른 슬롯으로 이동합니다."""
    groups = ("weapons", "armors", "artifacts")
    normalized = {group: [] for group in groups}
    for group in groups:
        for entry in data.get(group, []):
            if not isinstance(entry, dict):
                continue
            target = classify_equipment_entry(entry, group)
            entry["slot"] = {"weapons": "weapon", "armors": "armor", "artifacts": "artifact"}[target]
            normalized[target].append(entry)
    for group in groups:
        data[group] = normalized[group]
    return data


def load_equipment() -> dict:
    """호출할 때마다 파일을 읽으므로 봇을 끄지 않고도 목록을 수정할 수 있습니다."""
    if not EQUIP_FILE.exists():
        _atomic_write(EQUIP_FILE, DEFAULT_EQUIPMENT)
        return normalize_equipment_groups(copy.deepcopy(DEFAULT_EQUIPMENT))
    try:
        data = json.loads(_read_utf8(EQUIP_FILE))
    except json.JSONDecodeError:
        print("equipment.json 형식 오류 - 기본 목록을 사용합니다.")
        return normalize_equipment_groups(copy.deepcopy(DEFAULT_EQUIPMENT))
    data = normalize_equipment_groups(data)
    curse_artifacts = [
        {
            "name": "저주의 부적", "tier": "3급", "slot": "artifact",
            "cost_modifier": -2,
            "passives": [{"name": "저주", "description": "기존 아티팩트를 강제로 해제하고 장착. 매 턴 정신력 -2, 받는 피해 +1."}],
        },
        {
            "name": "부적인형", "tier": "특급", "slot": "artifact",
            "cost_modifier": 4,
            "materials": [{"name": "저주의 부적", "amount": 3}],
            "passives": [{"name": "저주 역설", "description": "저주 스킬 사용 시 코인값은 유지하고, 그 외 효과 수치의 부호를 반대로 적용."}],
        },
    ]
    known_artifacts = {str(entry.get("name", "")) for entry in data.get("artifacts", [])}
    data["artifacts"].extend(entry for entry in curse_artifacts if entry["name"] not in known_artifacts)
    test_weapon = {
        "name": "테스트::추상", "tier": "1급", "slot": "weapon",
        "slashing_power": 9, "other_power": 3, "keywords": ["테스트"],
        "materials": [
            {"name": "반도체", "amount": 5}, {"name": "운석", "amount": 1},
            {"name": "합금", "amount": 7}, {"name": "철", "amount": 30},
        ],
        "passives": [{
            "name": "이 테스트 버전은...",
            "description": "테스트 키워드 기술 사용 시 코스트 +2, 현재 체력의 10%만큼 추가 피해 및 마비 부여. 테스트 기술을 3턴 사용하면 다음 턴 방전."
        }],
    }
    known_weapons = {str(entry.get("name", "")) for entry in data.get("weapons", [])}
    if test_weapon["name"] not in known_weapons:
        data["weapons"].append(test_weapon)
    return data


def load_catalog(path: Path, default: dict, key: str) -> list:
    """items.json / statuses.json 처럼 [{name, desc}, ...] 목록을 읽습니다. (호출마다 다시 읽음)"""
    if not path.exists():
        _atomic_write(path, default)
        return default[key]
    try:
        data = json.loads(_read_utf8(path))
    except json.JSONDecodeError:
        print(f"{path.name} 형식 오류 - 기본 목록을 사용합니다.")
        return default[key]
    entries = []
    for e in data.get(key, []):
        if isinstance(e, str):
            e = {"name": e}
        if isinstance(e, dict) and str(e.get("name", "")).strip():
            entries.append(e)
    return entries


def load_items() -> list:
    return load_catalog(ITEM_FILE, DEFAULT_ITEMS, "items")


def load_library_loans() -> dict:
    if not LIBRARY_LOANS_FILE.exists():
        return {"daily": {}, "loans": {}}
    try:
        data = json.loads(_read_utf8(LIBRARY_LOANS_FILE))
        return {
            "daily": data.get("daily", {}) if isinstance(data, dict) else {},
            "loans": data.get("loans", {}) if isinstance(data, dict) else {},
        }
    except (json.JSONDecodeError, OSError):
        print("library_loans.json 형식 오류 - 빈 대여 기록으로 시작합니다.")
        return {"daily": {}, "loans": {}}


LIBRARY_LOANS = load_library_loans()

# 구버전에서 별도 책으로 지급된 효과를 후드에서 살아남기에 통합합니다.
LEGACY_UNPREDICTABLE_BOOK = "예측 불가능하게 행동할 것"
for _ch in CHARACTERS.values():
    _items = _ch.setdefault("items", {})
    _legacy_count = max(0, int(_items.pop(LEGACY_UNPREDICTABLE_BOOK, 0)))
    if _legacy_count:
        _hood_count = max(0, int(_items.get("후드에서 살아남기", 0)))
        _items["후드에서 살아남기"] = _hood_count + _legacy_count
_legacy_hood_items_need_save = any(
    int(ch.setdefault("items", {}).get("후드에서 살아남기", 0)) > 0
    for ch in CHARACTERS.values()
)


def save_library_loans() -> None:
    _atomic_write(LIBRARY_LOANS_FILE, LIBRARY_LOANS)


def library_now() -> datetime:
    return datetime.now(LIBRARY_TZ)


def library_service_day(now: Optional[datetime] = None) -> str:
    """도서관의 하루는 오전 7시에 시작합니다."""
    now = now or library_now()
    service_date = now.date() if now.hour >= 7 else (now - timedelta(days=1)).date()
    return service_date.isoformat()


def library_item_passive_total(ch: dict, key: str) -> int:
    catalog = {
        str(entry.get("name", "")): entry.get("passive", {})
        for entry in load_items()
        if entry.get("library_book") and isinstance(entry.get("passive"), dict)
    }
    return sum(
        int(catalog.get(book, {}).get(key, 0)) * max(0, int(ch.setdefault("items", {}).get(book, 0)))
        for book in LIBRARY_BOOK_NAMES
    )


def expire_library_loans(now: Optional[datetime] = None) -> list[str]:
    now = now or library_now()
    changed_users = set()
    loans = LIBRARY_LOANS.setdefault("loans", {})
    loans_changed = False
    for book, loan in list(loans.items()):
        try:
            expiry = datetime.fromisoformat(str(loan.get("expires_at", "")))
            # 이전 버전에서 시간대 정보 없이 저장된 대여 기록도 한국 시간으로 해석합니다.
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=LIBRARY_TZ)
        except (TypeError, ValueError):
            # 만료 시각이 손상된 기록은 무기한 대여 상태로 남기지 않고 즉시 반납합니다.
            expiry = now
        if expiry <= now:
            uid = str(loan.get("uid", ""))
            ch = CHARACTERS.get(uid)
            if ch:
                inventory = ch.setdefault("items", {})
                if book == LEGACY_UNPREDICTABLE_BOOK:
                    # 통합 전 대여 기록은 통합된 책 수량에서 1권만 반납 처리합니다.
                    hood_count = max(0, int(inventory.get("후드에서 살아남기", 0)))
                    if hood_count > 1:
                        inventory["후드에서 살아남기"] = hood_count - 1
                    elif hood_count == 1:
                        inventory.pop("후드에서 살아남기", None)
                    changed_users.add(uid)
                elif int(inventory.get(book, 0)) > 0:
                    inventory.pop(book, None)
                    changed_users.add(uid)
            loans.pop(book, None)
            loans_changed = True
    if loans_changed:
        save_library_loans()
    if changed_users:
        save_characters()
    return list(changed_users)


async def refresh_expired_library_loans() -> None:
    for uid in expire_library_loans():
        await refresh_sheet(uid)

# 기존 캐릭터의 인벤토리 자동 적용 에깊 보너스를 슬롯 장착 방식으로 이전합니다.
_ego_gift_migration_changed = _legacy_hood_items_need_save
for _character in CHARACTERS.values():
    _legacy_equipped_gift = _character.pop("ego_gift", None)
    if _legacy_equipped_gift or not _character.get("_ego_gift_slot_migrated"):
        _ego_gift_migration_changed = True
    _legacy_slot_bonus = 0
    if _legacy_equipped_gift:
        _legacy_category = ego_gift_category(_legacy_equipped_gift)
        _legacy_slot = "ego_gift_clash" if _legacy_category == "clash" else "ego_gift_hp"
        if _legacy_category and not _character.get(_legacy_slot):
            _character[_legacy_slot] = _legacy_equipped_gift
            _legacy_slot_bonus = int(ego_gift_stats(_legacy_equipped_gift).get("max_hp", 0))
        else:
            _character.setdefault("items", {})[_legacy_equipped_gift] = (
                int(_character.setdefault("items", {}).get(_legacy_equipped_gift, 0)) + 1
            )
    if not _character.get("_ego_gift_slot_migrated"):
        _old_bonus = legacy_item_max_hp_bonus(_character) + _legacy_slot_bonus
        _new_bonus = item_max_hp_bonus(_character)
        _delta = _new_bonus - _old_bonus
        if _delta:
            _character["max_hp"] = max(1, int(_character.get("max_hp", 100)) + _delta)
            _character["hp"] = min(max(0, int(_character.get("hp", 0))), _character["max_hp"])
        _character["_ego_gift_slot_migrated"] = True
    _character["_item_max_hp_applied"] = item_max_hp_bonus(_character)

# 마이그레이션 결과와 완료 표식을 저장해 재시작 시 능력치가 중복 차감되지 않게 합니다.
if _ego_gift_migration_changed:
    save_characters()


def item_is_non_stackable(name: str) -> bool:
    entry = next((e for e in load_items() if str(e.get("name", "")) == name), None)
    return bool(entry and entry.get("stackable") is False) or name == "밀랍 양초"


def item_consumed_on_use(name: str) -> bool:
    if name == "밀랍 양초":
        return False
    entry = next((e for e in load_items() if str(e.get("name", "")) == name), None)
    # 명시적으로 소모 대상으로 지정된 아이템만 사용 시 차감합니다.
    return bool(entry.get("consume_on_use", False)) if entry else False


def load_status_keywords() -> list:
    entries = load_catalog(STATUS_FILE, DEFAULT_STATUSES, "keywords")
    additions = {
        "진동-붕괴": "4스택당 받는 피해 +1.",
        "흐트선 당김": "수치 1당 흐트러짐선이 최대 체력의 1%만큼 위로 당겨진다.",
        "과부하": "받는 피해 +2, 합 위력 -3. 다음 턴 종료 시 소멸.",
        "방전": "다음 턴 동안 무기 효과 발동 불가.",
        "마이크로칩": "다음 턴 테스트 키워드 공격을 받을 때 추가 피해를 받는다.",
        "복수": "아군 사망 수만큼 레볼루시옹의 코인값 증가. 턴 종료 시 소멸.",
        "서리": "3스택당 주는 위력 -2.",
        "동상": "턴 종료 시 체력 -2, 정신력 -5.",
        "자의식": "받는 정신력 감소를 침잠으로 변환.",
        "내면": "턴 종료 시 정신력 -3.",
        "재판": "받는 위력 +3, 주는 위력 -3.",
        "징역": "받는 위력 +1, 주는 위력 -5.",
        "벌금": "받는 위력 +5, 주는 위력 -1.",
        "사형": "받는 위력 +10, 주는 위력 -5.",
        "유죄": "공격 적중 시 체력 -7, 정신력 -2.",
        "로직 아틀리에제 고속분쇄탄": "로직 아틀리에제 소총/저격총의 특수 탄약. 사용 시 1발 소모.",
        "탄환": "로직 아틀리에 계열 기술 사용 시 소모되는 탄약.",
        "시간 결손": "매 턴 정신력 -5. 천살성도-아라야시키의 시간 동화로 시간 얽힘으로 전환될 수 있다.",
        "시간 얽힘": "매 턴 정신력 +5.",
        "잔상보": "천살성도-아라야시키의 필연쇄 발동 조건.",
        "검흔": "천살성도-아라야시키를 장착한 자에게 공격받으면 해당 상대에게 천살성도 10 부여.",
        "천살성도": "최대 50. 한 턴에 최대 20 획득 가능. 50에 도달하면 턴 종료 시 공간참-연 발동.",
        "잔": "공간참 사용 시 공간참-잔으로 발동하게 하는 조건 자원.",
        "극": "3 보유 시 공간참 사용 시 극공간참-절연으로 발동하게 하는 조건 자원.",
        "새어나가는 달빛": "받는 피해량 +4. 육참 합 패배 시 받는 피해량 -2, 육참 합 위력 -2, 육참 코스트 +1.",
        "월광": "수치 1당 받는 피해량 -4, 합 위력 +1, 가중치 +1.",
        "푸른 달빛": "받는 피해량 -2. 육참 합 패배 시 받는 피해량 -3, 육참 합 위력 -4, 육참 코스트 +3.",
        "절연": "수치 1당 주는 위력 +5.",
        "죄": "원죄의 내 탓이오. 공격 코인마다 수치의 절반만큼 추가 피해를 주며, 이 추가 피해로 체력을 1 미만으로 낮출 수 없다.",
        "죄악감": "수치 1당 주는 피해와 받는 피해가 각각 5% 증가한다.",
        "신체관극": "2턴이 지난 후 소멸. 상대의 합 위력 -2.",
        "기법": "낙상(落想)의 격법·자법·세법 또는 제독살검의 세법(勢法).",
        "제독검세(提督劍勢)": "베기 스킬의 합 위력 +1, 베기 스킬의 코인 위력 +4.",
        "제독일검(提督一劍)": "치명타 피해량 +20%.",
        "심검합일(心劍合一)": "제독검보 장착 시 수치당 합 위력 +1, 치명타 피해량 +5%.",
        "制": "수치 2당 베기 스킬의 코인 위력 +1.",
        "獨": "수치 4당 받는 피해 -1.",
        "회(廻)": "제독검보의 회법 자원. 3당 위력 +1.",
        "애(埃)": "수치 2당 받는 피해 +1. 10 도달 시 전부 소모하고 1턴 행동 불능.",
        "空間示": "낙상(落想)의 최후종일섬 이후 공간참 - 진(眞) 장검고용세 강화 자원."
    }
    known = {str(entry.get("name", "")) for entry in entries}
    entries.extend({"name": name, "desc": desc} for name, desc in additions.items() if name not in known)
    return entries


def load_currencies() -> list:
    return load_catalog(CURRENCY_FILE, {"currencies": []}, "currencies")


def load_currency_options() -> list:
    """기존 재화 전체와 모든 제작법의 재료(재화·아이템·장비)를 통합합니다."""
    entries = list(load_currencies())
    by_name = {
        str(entry.get("name", "")).strip(): entry
        for entry in entries
        if str(entry.get("name", "")).strip()
    }
    recipe_material_names = set()

    equipment = load_equipment()
    for group in ("weapons", "armors", "artifacts"):
        for recipe in equipment.get(group, []):
            for material in recipe.get("materials", []):
                name = str(material.get("name", "")).strip()
                if name and name != "체력":
                    recipe_material_names.add(name)

    for recipe in load_items():
        for material in recipe.get("materials", []):
            name = str(material.get("name", "")).strip()
            if name and name != "체력":
                recipe_material_names.add(name)

    # 제작 재료가 재화 목록·아이템 목록·장비 목록 중 어디에 등록되어 있든
    # /재화변경에서 동일한 이름으로 검색하고 지급할 수 있게 합니다.
    for name in recipe_material_names:
        if name not in by_name:
            by_name[name] = {"name": name, "category": "제작 재료"}

    # Discord 자동완성은 한 번에 최대 25개만 표시하므로,
    # 제작 재료를 먼저 배치하고 전체 목록은 검색어로 필터링할 수 있게 합니다.
    return (
        [by_name[name] for name in sorted(recipe_material_names)]
        + [entry for name, entry in by_name.items() if name not in recipe_material_names]
    )


def has_weapon(ch: dict) -> bool:
    """장착한 무기가 equipment.json 의 무기 목록에 있어야 '무기 있음'으로 인정"""
    names = {str(e.get("name", "")) for e in load_equipment().get("weapons", [])}
    return bool(ch.get("weapon")) and ch["weapon"] in names

def skill_can_be_used_without_weapon(skill: dict) -> bool:
    """무기 미장착 상태에서도 사용할 수 있는 예외 기술"""
    return str(skill.get("name", "")) in {"무형검", "조법"}


def equipped_weapon_has_keyword(ch: dict, keyword: str) -> bool:
    entry = equipped_weapon_entry(ch)
    keywords = entry.get("keywords", [])
    if isinstance(keywords, str):
        keywords = [keywords]
    return keyword in keywords or (keyword == "테스트" and str(entry.get("name", "")).startswith("테스트"))


def weapon_effects_enabled(ch: dict) -> bool:
    return int(ch.setdefault("statuses", {}).get("방전", 0)) <= 0


def ego_is_active(ch: dict) -> bool:
    state = ch.get("ego_state", {})
    return bool(state.get("permanent")) or int(state.get("turns", 0)) > 0


EGO_CHARACTER_CONFIG = {
    "SnowBall": {"name": "만년빙괴", "clash_bonus": 2, "mental_drain": 6},
    "seotive": {"name": "자의선풍", "clash_bonus": 1, "mental_drain": 4},
    "뉴갓": {"name": "집행권고", "clash_bonus": 4, "mental_drain": 8},
    "NewGod": {"name": "집행권고", "clash_bonus": 4, "mental_drain": 8},
    "므양": {"name": "나침반극", "clash_bonus": 2, "mental_drain": 0, "activation_mental_cost": 6},
}


def ego_config_for(ch: dict) -> Optional[dict]:
    return EGO_CHARACTER_CONFIG.get(str(ch.get("name", "")).strip())


def activate_character_ego(ch: dict, battle: Optional[dict] = None,
                            lines: Optional[list[str]] = None) -> bool:
    config = ego_config_for(ch)
    if not config or is_dead(ch) or ego_is_active(ch):
        return False
    ch["ego_state"] = {"name": config["name"], "turns": 3,
                       "clash_bonus": config["clash_bonus"], "mental_drain": config["mental_drain"]}
    ch["ego_ever_awakened"] = True
    ch["ego_awakened_name"] = config["name"]
    ch["ego_corrosion_armed"] = True
    ch["ego_corrosion_pending"] = False
    cost = int(config.get("activation_mental_cost", 0))
    if cost:
        before = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before - cost)
        if lines is not None:
            lines.append(f"{config['name']}: 정신력 -{before - ch['mentality']}")
    if battle is not None:
        uid = next((x for x in battle.get("players", []) + battle.get("enemies", [])
                    if CHARACTERS.get(x) is ch), None)
        if uid:
            used = battle.setdefault("ego_used", [])
            if uid not in used:
                used.append(uid)
    if lines is not None:
        lines.append(f"E.G.O 개화: {config['name']} — 합 위력 +{config['clash_bonus']} (3턴)")
    return True


def try_first_ego_awakening(ch: dict, trigger: str, lines: Optional[list[str]] = None) -> bool:
    if is_dead(ch) or ch.get("ego_ever_awakened") or ego_is_active(ch):
        return False
    config = ego_config_for(ch)
    if not config:
        return False
    statuses = ch.setdefault("statuses", {})
    mental = int(ch.get("mentality", 0))
    if config["name"] == "만년빙괴":
        if trigger != "ally_death" or mental > -20:
            return False
        ch["mentality"] = 15
    elif config["name"] == "자의선풍":
        if mental > -20 or int(statuses.get("화상", 0)) < 15:
            return False
        statuses.pop("화상", None)
        ch["mentality"] = 15
    elif config["name"] == "집행권고":
        if trigger != "survived_overkill":
            return False
        healed = apply_healing(ch, max(1, int(ch.get("max_hp", 100)) // 2))
        if lines is not None:
            lines.append(f"집행권고 최초 개화 조건: 체력 +{healed}")
    elif config["name"] == "나침반극":
        if int(ch.get("hp", 0)) <= 0 or int(ch.get("hp", 0)) > int(ch.get("max_hp", 100)) * 0.10 or mental < 20:
            return False
    battle = next((b for b in ACTIVE_BATTLES.values()
                   if any(CHARACTERS.get(x) is ch for x in b.get("players", []) + b.get("enemies", []))), None)
    ok = activate_character_ego(ch, battle, lines)
    if ok and lines is not None and config["name"] in ("만년빙괴", "자의선풍", "나침반극"):
        lines.append(f"{config['name']} 최초 개화 조건 충족")
    return ok


def end_character_ego(ch: dict, lines: Optional[list[str]] = None) -> None:
    ego_state = ch.get("ego_state", {})
    if ego_state.get("name") == "집행권고":
        removed = set()
        targets = [ch]
        targets.extend(CHARACTERS[uid] for uid in ego_state.get("verdict_targets", [])
                       if uid in CHARACTERS and CHARACTERS[uid] is not ch)
        for target in targets:
            statuses = target.setdefault("statuses", {})
            removed.update(k for k in ("재판", "징역", "벌금", "사형") if statuses.pop(k, None))
        if removed and lines is not None:
            lines.append("집행권고 종료: " + ", ".join(sorted(removed)) + " 제거")
    ch.pop("ego_state", None)
    if lines is not None:
        lines.append("E.G.O 각성 상태 종료")


TENSHOUSEI_SKILL_SET = ["삼연", "삼연-잔", "절명", "공간참"]


def available_character_skills(ch: dict) -> list[str]:
    """E.G.O 활성 시 전용 스킬 목록을 고정 표시하고, 천생연분은 전용 스킬 4종을 표시합니다."""
    if ego_is_active(ch):
        names = ego_skill_names(ch)
        if names:
            return names
    if ch.get("weapon") == "천살성도-아라야시키" and weapon_effects_enabled(ch):
        catalog = load_skills()
        if all(name in catalog for name in TENSHOUSEI_SKILL_SET):
            return list(TENSHOUSEI_SKILL_SET)
    return list(ch.get("skills", []))


def new_character(name: str) -> dict:
    # 초기 세팅: 체력 100, 정신력 0
    return {
        "name": name,
        "hp": 100,
        "mentality": 0,
        "cost": 0,
        "max_cost": 10,
        "max_hp": 100,
        "currencies": {},
        "equipment_inventory": {},
        "weapon_state": {},
        "crafted_recipes": [],
        "weapon": None,
        "armor": None,
        "artifact": None,
        "items": {},     # 아이템 이름 -> 개수
        "statuses": {},  # 키워드 -> 수치
        "clash_settings": {},  # 합 주사위 개수/코인 위력/합 위력 보정
        "skills": [],
        "skill_tiers": {},
        "sheet": None,   # 시공록 메시지 위치 {"channel_id", "message_id"}
    }



def configure_projection_form(uid: str, ch: dict, battle: dict, mode: str,
                              lines: Optional[list[str]] = None) -> None:
    """현상된 물체에 전생 적의 패턴과 패시브를 입히되 체력/합 설정은 보존합니다."""
    presets = load_enemy_presets()
    excluded_presets = {
        "현상소",
        "낙상", "낙상(落想)",
        "네임리스", "놀아줄래", "소지 아비 마리",
        "응룡", "벽새", "지혜의 뱀", "그리운 얼굴의 죽음",
        "붉은 두건의 용병", "커다랗고 나쁠 늑대",
        "노동과 헌신", "지난 날의 침낭",
        "오만", "탐식",
    }
    candidates = [name for name in presets if name not in excluded_presets]
    if not candidates:
        return
    selected = random.choice(candidates)
    preset = presets[selected]
    state = ch.setdefault("weapon_state", {})
    statuses = ch.setdefault("statuses", {})
    statuses.pop("투영", None)
    statuses.pop("반투영", None)
    state["현상된물체_형태"] = mode
    state["현상된물체_전생프리셋"] = selected
    state["현상된물체_형태시작턴"] = int(battle.get("round", 1))
    ch["enemy_preset"] = selected
    ch["name"] = f"현상된 물체 ({mode}: {selected})"
    ch["enemy_type"] = "현상된 물체"
    ch["enemy_grade"] = "TETH"
    ch["enemy_weapon"] = preset.get("weapon")
    ch["weapon"] = preset.get("weapon")
    ch["enemy_weapon_bonus"] = copy.deepcopy(preset.get("weapon_bonus", {}))
    ch["enemy_passive"] = preset.get("passive")
    ch["skills"] = [
        parse_skill(str(entry.get("line", entry) if isinstance(entry, dict) else entry))["name"]
        for entry in preset.get("skills", [])
    ]
    ch["max_hp"] = 80
    ch["hp"] = min(80, max(0, int(ch.get("hp", 80))))
    ch["clash_settings"] = {"coins": 6, "coin_value": 1, "power_bonus": 0}
    statuses[mode] = 1
    battle.setdefault("enemy_ai", {})[uid] = {"preset": selected}
    if lines is not None:
        lines.append(f"{ch['name']}: 전생 기믹 적용 (체력 80, 합 6코인/코인값 +1 유지)")


def spawn_photocopied_objects(owner_uid: str, battle: dict,
                              lines: Optional[list[str]] = None) -> list[str]:
    """현상소가 소환한 투영체를 3개 생성하거나 기존 투영체를 교체합니다."""
    removed = []
    for uid in list(battle.get("enemies", [])):
        ch = CHARACTERS.get(uid)
        if ch and ch.setdefault("weapon_state", {}).get("현상된물체_소환주"):
            battle["enemies"].remove(uid)
            battle.setdefault("enemy_ai", {}).pop(uid, None)
            battle.setdefault("queues", {}).pop(uid, None)
            # 이미 이번 턴 행동 목록에 들어간 객체가 있을 수 있으므로 즉시 삭제하지 않고
            # 전투불능 처리합니다. 남은 예약 행동은 액션 루프에서 안전하게 건너뜁니다.
            ch["hp"] = 0
            ch.setdefault("weapon_state", {})["현상된물체_퇴장"] = True
            removed.append(uid)
    if removed and lines is not None:
        lines.append(f"재상영: 기존 현상된 물체 {len(removed)}개 제거")
    created = []
    for index in range(3):
        uid = f"projection:{owner_uid}:{time.time_ns()}:{index}"
        obj = new_character("현상된 물체")
        obj.update({
            "hp": 80, "max_hp": 80, "cost": 0, "min_cost": 0, "max_cost": 0,
            "clash_settings": {"coins": 6, "coin_value": 1, "power_bonus": 0},
            "enemy_type": "현상된 물체", "enemy_grade": "TETH",
            "weapon_state": {"현상된물체_소환주": owner_uid}, "statuses": {},
        })
        CHARACTERS[uid] = obj
        battle.setdefault("enemies", []).append(uid)
        battle.setdefault("temporary_participants", []).append(uid)
        battle.setdefault("queues", {})[uid] = []
        configure_projection_form(uid, obj, battle, "투영", lines)
        created.append(uid)
    if lines is not None:
        lines.append(f"현상소: 현상된 물체 {len(created)}개 소환")
    return created


def advance_projection_modes(battle: dict, lines: list[str]) -> None:
    """투영/반투영을 각각 3턴 유지한 뒤 반대 형태로 전환합니다."""
    for uid in list(battle.get("enemies", [])):
        ch = CHARACTERS.get(uid)
        if not ch:
            continue
        state = ch.setdefault("weapon_state", {})
        if not state.get("현상된물체_소환주"):
            continue
        mode = str(state.get("현상된물체_형태", "투영"))
        started = int(state.get("현상된물체_형태시작턴", battle.get("round", 1)))
        if int(battle.get("round", 1)) - started >= 3:
            configure_projection_form(uid, ch, battle, "반투영" if mode == "투영" else "투영", lines)

def battle_skill_for_action(uid: str, action: dict) -> Optional[dict]:
    """정적 스킬 목록 또는 현상소가 이번 턴 촬영한 임시 스킬을 반환합니다."""
    skill = load_skills().get(action.get("skill"))
    if skill is not None:
        return copy.deepcopy(skill)
    ch = CHARACTERS.get(uid)
    if ch and ch.get("enemy_preset") == "현상소":
        state = ch.setdefault("weapon_state", {})
        copied = state.get("현상소_촬영스킬")
        if copied and state.get("현상소_촬영스킬명") == action.get("skill"):
            return copy.deepcopy(copied)
    return None



# ==================================
# 스킬 파싱 / 굴림
# ==================================

SKILL_HEAD_RE = re.compile(r"^\s*([^:：]+?)\s*[:：]\s*(.+?)\s*$")
SKILL_COINS_RE = re.compile(r"(?:(\d+)\s*\+\s*)?(\d+)\s*코인")
SKILL_VALUE_RE = re.compile(r"코인값\s*([+-]?\s*\d+)")
BRACKET_RE = re.compile(r"\[([^\]]*)\]")
STAT_EFFECT_RE = re.compile(r"(체력|정신력|코스트)\s*([+-]\s*\d+)")
STAT_KEYS = {"체력": "hp", "정신력": "mentality", "코스트": "cost"}

# 개별 스킬 이름으로 구성된 기술 계열. 계열명 자체는 skills.json의 스킬이 아닙니다.
WEDGE_SPEAR_SKILLS = {
    "쐐기 대형 전개", "쾌속찌르기", "섬광의창", "꿰뚫기", "꿰뚫기[연계]",
    "쐐기 찌르기[파멜라]", "쐐기 찌르기[파멜리]",
}


def is_wedge_spear_skill(skill: dict) -> bool:
    """쐐기 창술과 쐐기식 창술은 같은 기술 계열로 판정합니다."""
    name = str(skill.get("base_name", skill.get("name", ""))).strip()
    return (
        name in WEDGE_SPEAR_SKILLS
        or name.startswith("쐐기 창술")
        or name.startswith("쐐기식 창술")
    )
SWORDSMANSHIP_SKILLS = {"비섬보", "비검잔위", "무진검결", "만검귀종", "돌진", "노을빛 검", "낙인", "콜피 소타니", "카치아토레", "세치오나투라 디 체르보", "세치오나투라 디 엘레판테", "세치오나투라 디 코닐리오", "처분"}

PROP_RE = re.compile(r"^성질\s*[:：]\s*(.*)$")                                   # [성질:마법/불]
REQUIRE_RE = re.compile(r"^(.+?)\s*필요$")                                        # [무기 필요]
MULT_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*%\s*확률로\s*딜\s*(\d+(?:\.\d+)?)\s*배")  # [10%확률로 딜 2배 증가]
GRANT_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*%\s*확률로\s*(?:(본인|자신|상대)\s+)?(.+?)\s*부여$")  # [20% 확률로 화상 부여]
KEYWORD_DEF_RE = re.compile(r"^([^:：\d%\s][^:：]*?)\s*[:：]\s*(.+)$")            # [화상: 매턴 1데미지]


def parse_skill(text: str) -> dict:
    """기술 원문을 보존하면서 현재 처리 가능한 공통 속성을 추출합니다."""
    # 이름 구분자는 콜론 2개(::)가 아니라 단일 콜론입니다.
    if text.startswith("테스트::"):
        m = re.match(r"^\s*(테스트::[^:]+)\s*:\s*(.+?)\s*$", text)
    elif text.startswith("테스트:"):
        m = re.match(r"^\s*(테스트:[^:]+)\s*:\s*(.+?)\s*$", text)
    elif text.startswith("연계:타겟 지정:"):
        m = re.match(r"^\s*(연계:타겟 지정)\s*:\s*(.+?)\s*$", text)
    else:
        m = re.match(r"^\s*(.+?)\s*:(?!:)\s*(.+?)\s*$", text)
    if not m:
        raise ValueError("스킬 이름과 설명을 구분하는 콜론이 필요합니다.")
    name = m.group(1).strip().rstrip(":")
    body = m.group(2)
    if not name:
        raise ValueError("스킬 이름이 비어 있습니다.")

    brackets = [b.strip() for b in BRACKET_RE.findall(body)]
    plain = BRACKET_RE.sub(" ", body)
    cost = 0
    if brackets and re.fullmatch(r"\d+", brackets[-1]):
        cost = int(brackets.pop())

    coins = value = flat_power = 0
    coin_m = SKILL_COINS_RE.search(plain)
    if coin_m:
        flat_power = int(coin_m.group(1) or 0)
        coins = int(coin_m.group(2))
        value_m = SKILL_VALUE_RE.search(plain)
        value = int(value_m.group(1).replace(" ", "")) if value_m else 1
        if not 0 <= coins <= 100 or not -10000 <= value <= 10000:
            raise ValueError("코인 수 또는 코인값 범위를 벗어났습니다.")

    stat_effects = [
        {"stat": STAT_KEYS[k], "label": k, "amount": int(v.replace(" ", ""))}
        for k, v in STAT_EFFECT_RE.findall(plain)
    ]
    props, requires, effects, keyword_defs, notes = [], [], [], {}, []
    multiplier = None
    clash_modifier_bonus = 0
    conditional_no_clash_status = None
    conditional_defenses = []
    defense = {"incoming_power_reduction": 0, "incoming_damage_reduction": 0, "outgoing_power_reduction": 0, "counter_damage": 0}
    for tok in brackets:
        if not tok:
            continue
        for stat_match in re.finditer(r"(?:자신의\s*)?(체력|정신력)\s*([+-]\s*\d+)", tok):
            label, amount = stat_match.groups()
            stat_effects.append({
                "stat": STAT_KEYS[label], "label": label,
                "amount": int(amount.replace(" ", "")),
            })
        heal_match = re.search(r"체력\s*(\d+)\s*회복", tok)
        if heal_match:
            stat_effects.append({"stat": "hp", "label": "체력", "amount": int(heal_match.group(1))})
        clash_match = re.search(r"합\s*위력\s*([+-]\s*\d+)", tok)
        if clash_match:
            clash_modifier_bonus += int(clash_match.group(1).replace(" ", ""))
        no_clash_match = re.search(r"자신에게\s*(.+?)\s*(?:이|가)\s*있다면\s*합\s*불가능", tok)
        if no_clash_match:
            conditional_no_clash_status = no_clash_match.group(1).strip()
        conditional_defense_match = re.search(
            r"자신에게\s*(.+?)\s*(?:이|가)\s*있다면.*?받는\s*피해\s*[-−]\s*(\d+)", tok
        )
        if conditional_defense_match:
            conditional_defenses.append({
                "status": conditional_defense_match.group(1).strip(),
                "kind": "incoming_damage_reduction",
                "amount": int(conditional_defense_match.group(2)),
            })
        received_match = re.search(r"(?:자신의\s*)?받는\s*피해량\s*([+-]\s*\d+)", tok)
        if received_match:
            defense["incoming_damage_reduction"] = -int(received_match.group(1).replace(" ", ""))
        dealt_match = re.search(r"(?:자신의\s*)?주는\s*피해량\s*([+-]\s*\d+)", tok)
        if dealt_match:
            defense["outgoing_power_reduction"] = -int(dealt_match.group(1).replace(" ", ""))
        pm = PROP_RE.match(tok)
        if pm:
            prop_text = pm.group(1).strip()
            # 마법/속성은 하나의 복합 성질로 보존하고, 상위 분류인 마법만 함께 기록합니다.
            # 그 외 복수 성질(예: 베기/타격)은 각각 독립 성질로 취급합니다.
            if prop_text.startswith("마법/"):
                compound = prop_text.replace(" ", "")
                props.extend([compound, "마법"])
            else:
                props += [x.strip() for x in prop_text.split("/") if x.strip() and x.strip() != "없음"]
            continue
        # [베기], [타격], [마법], [불]처럼 성질 이름만 단독으로 적은 표기도 인식합니다.
        # 기존 [성질:...] 형식과 동일한 props 데이터로 통합하되, 참격은 별도 성질로 보존합니다.
        if tok in {"베기", "참격", "타격", "마법", "불", "전기", "물", "얼음"}:
            props.append(tok)
            continue
        rm = REQUIRE_RE.match(tok)
        if rm:
            requires.append(rm.group(1).strip())
            continue
        mm = MULT_RE.match(tok)
        if mm:
            multiplier = {"chance": float(mm.group(1)), "mult": float(mm.group(2)), "floor": "소수점 버림" in tok}
            continue
        gm = GRANT_RE.match(tok)
        if gm:
            who = gm.group(2) or "상대"
            effects.append({"chance": float(gm.group(1)), "target": "본인" if who in ("본인", "자신") else "상대", "keyword": gm.group(3).strip()})
            continue
        # 확률 표기 없이 [상대에게 검흔 부여] 또는 [상대에게 검흔 2 부여]로 적힌 효과도 인식합니다.
        target_grant_amount_match = re.match(r"^(?:상대에게|적에게)\s*(.+?)\s+(\d+)\s*부여$", tok)
        target_grant_match = re.match(r"^(?:상대에게|적에게)\s*(.+?)\s*부여$", tok)
        if target_grant_amount_match or target_grant_match:
            match = target_grant_amount_match or target_grant_match
            effects.append({
                "chance": 100.0,
                "target": "상대",
                "keyword": match.group(1).strip(),
                "amount": int(match.group(2)) if target_grant_amount_match else 1,
            })
            continue
        self_grant_match = re.match(r"^(?:자신에게|본인에게)\s*(.+?)\s*(\d+)\s*부여$", tok)
        if self_grant_match:
            effects.append({
                "chance": 100.0,
                "target": "본인",
                "keyword": self_grant_match.group(1).strip(),
                "amount": int(self_grant_match.group(2)),
            })
            continue
        self_gain_match = re.match(r"^(?:자신에게|본인에게)\s*(.+?)\s*(\d+)\s*(?:얻음|획득)$", tok)
        if self_gain_match:
            effects.append({
                "chance": 100.0,
                "target": "본인",
                "keyword": self_gain_match.group(1).strip(),
                "amount": int(self_gain_match.group(2)),
            })
            continue
        plain_grant_match = re.match(r"^(.+?)\s*(\d+)\s*부여$", tok)
        if plain_grant_match:
            effects.append({
                "chance": 100.0,
                "target": "상대",
                "keyword": plain_grant_match.group(1).strip(),
                "amount": int(plain_grant_match.group(2)),
            })
            continue
        km = KEYWORD_DEF_RE.match(tok)
        if km:
            keyword_defs[km.group(1).strip()] = km.group(2).strip()
            continue
        notes.append(tok)

    # 원문에 명시된 방어/반격 수치는 현재 턴 한정으로 보관합니다.
    for source in [plain]:
        for match in re.finditer(r"받는\s*위력\s*[-−]\s*(\d+)", source):
            defense["incoming_power_reduction"] = max(defense["incoming_power_reduction"], int(match.group(1)))
        for match in re.finditer(r"받는\s*피해\s*[-−]\s*(\d+)", source):
            defense["incoming_damage_reduction"] = max(defense["incoming_damage_reduction"], int(match.group(1)))
        for match in re.finditer(r"상대\s*위력\s*[-−]\s*(\d+)", source):
            defense["outgoing_power_reduction"] = max(defense["outgoing_power_reduction"], int(match.group(1)))
        for match in re.finditer(r"(\d+)\s*데미지\s*반격", source):
            defense["counter_damage"] = max(defense["counter_damage"], int(match.group(1)))

    for description in keyword_defs.values():
        km = re.search(r"받는\s*위력\s*[-−]\s*(\d+)", description)
        if km:
            defense["incoming_power_reduction"] = max(defense["incoming_power_reduction"], int(km.group(1)))

    ammo_cost_match = re.search(r"탄환\s*(\d+)\s*소모", body)
    ammo_cost = int(ammo_cost_match.group(1)) if ammo_cost_match else 0
    ammo_penalty_match = re.search(
        r"탄환\s*부족\s*시\s*(?:부족분만큼\s*)?코인\s*위력\s*[-−]\s*(\d+)", body
    )
    ammo_shortage_power_penalty = int(ammo_penalty_match.group(1)) if ammo_penalty_match else 0

    weight_match = re.search(r"가중치\s*\+\s*(\d+)", body)
    weight = int(weight_match.group(1)) if weight_match else 0
    support = ("합값으로 계산" not in body and "상대 위력" not in body) and (any(x in body for x in ("아군 전체", "자신에게", "본인에게", "자신의 정신력", "자신의 체력", "자신에게 질풍", "자신에게 용의 기운")) or defense["incoming_power_reduction"] > 0 or defense["incoming_damage_reduction"] > 0 or defense["counter_damage"] > 0)
    if not coins and not stat_effects and not defense["incoming_power_reduction"] and not defense["incoming_damage_reduction"] and not defense["counter_damage"] and "합값으로 계산" not in body:
        # 코인이 없는 버프/상태 기술도 원문을 보존해 카탈로그에서 누락하지 않습니다.
        support = True

    return {
        "name": name, "raw": text.strip(), "coins": coins, "value": value, "flat_power": flat_power,
        "sum": "합산값" in body or "합값으로 계산" in body,
        "cost": cost, "props": props, "requires": requires, "effects": effects,
        "multiplier": multiplier, "keyword_defs": keyword_defs, "stat_effects": stat_effects,
        "no_clash": any(n in ("합 불가", "합 불가능", "상대의 합을 무시하고 발동") for n in notes) or ("상대 위력" in body and coins == 0),
        "notes": notes, "defense": defense, "support": support,
        "clash_modifier_bonus": clash_modifier_bonus,
        "ammo_cost": ammo_cost,
        "ammo_shortage_power_penalty": ammo_shortage_power_penalty,
        "conditional_no_clash_status": conditional_no_clash_status,
        "conditional_defenses": conditional_defenses,
        "curse": "저주" in notes,
        "test_keyword": name in ("테스트::마이크로", "테스트:오버클럭", "테스트::최종 버전"),
        "unbreakable_coin": any(n.replace(" ", "") == "파괴불가코인" for n in notes), "weight": weight,
    }

def skill_bits(sk: dict) -> str:
    """스킬 요약 한 줄: 0+3d1 · 마법/불 · 마나 필요 · 코스트 3"""
    bits = []
    if sk["coins"]:
        bits.append(f"0+{sk['coins']}d{sk['value']}")
    for e in sk["stat_effects"]:
        bits.append(f"{e['label']} {e['amount']:+d}")
    if sk["props"]:
        display_props = [prop for prop in sk["props"]
                         if not (prop == "마법" and any(str(other).startswith("마법/") for other in sk["props"]))]
        bits.append("/".join(display_props))
    if sk["multiplier"]:
        bits.append(f"{sk['multiplier']['chance']:g}% 딜 {sk['multiplier']['mult']:g}배")
    for e in sk["effects"]:
        who = "본인 " if e["target"] == "본인" else ""
        bits.append(f"{e['chance']:g}% {who}{e['keyword']} 부여")
    bits += [f"{r} 필요" for r in sk["requires"]]
    bits.append(f"코스트 {sk['cost']}")
    return " · ".join(bits)


def chance_hit(percent: float) -> bool:
    return random.random() * 100 < percent


def is_magic_fire_skill(skill: dict) -> bool:
    """마법/불 성질을 복합 표기와 분리 표기 모두 인식합니다."""
    props = {str(prop).replace(" ", "") for prop in skill.get("props", [])}
    return "마법/불" in props or {"마법", "불"}.issubset(props)


PALERMO_SWORDSMANSHIP_SKILLS = {"콜피 소타니", "카치아토레", "세치오나투라 디 체르보", "세치오나투라 디 엘레판테", "세치오나투라 디 코닐리오", "처분"}


def is_palermo_skill(skill: dict) -> bool:
    name = str(skill.get("base_name", skill.get("name", "")))
    return name in PALERMO_SWORDSMANSHIP_SKILLS


def skill_group_power_bonus(skill: dict, statuses: dict) -> int:
    if not is_wedge_spear_skill(skill):
        return 0
    return max(0, int(statuses.get("승기", 0)))


def roll_skill(skill: dict, mentality: int, statuses: Optional[dict] = None, is_clash: bool = False, artifact: Optional[str] = None):
    """각 위력 코인을 굴립니다. 마비는 코인별 20% 확률로 해당 코인을 누락시키며 소모되지 않습니다."""
    mentality = clamp_mentality(mentality)
    rate = max(0, min(100, 50 + mentality))
    statuses = statuses or {}
    fate_penalty = max(0, int(statuses.get("운명의 수레바퀴_최댓값확률감소", 0)))
    rate = max(0, min(100, rate - fate_penalty))
    tearing = skill.get("enemy_preset") == "찢긴 아르얀로드"
    if tearing:
        rate = 50
    if skill.get("ignore_external_power_modifiers"):
        value = int(skill.get("value", 0))
        skill["_rolled_coin_max"] = value
        return [value] * max(0, int(skill.get("coins", 0))), 100, 0
    reduction_scale = max(0.0, min(1.0, float(skill.get("power_reduction_resistance", 1.0))))
    value = int(skill["value"]) + int(statuses.get("신속", 0)) + 2 * int(statuses.get("질풍", 0)) + 6 * int(statuses.get("낭랑검법", 0)) - int(int(statuses.get("둔화", 0)) * reduction_scale) + skill_group_power_bonus(skill, statuses)
    value += int(statuses.get("금강초롱 아귀 위력", 0))
    if statuses.get("기법") == "세법(勢法)" and "베기" in skill.get("props", []):
        value += 2

    value -= int(((max(0, int(statuses.get("서리", 0))) // 3) * 2) * reduction_scale)
    value -= int(int(statuses.get("주는 위력 감소", 0)) * reduction_scale)
    value += 5 * int(statuses.get("절연", 0))
    value += 2 * int(statuses.get("레바테인 절연", 0))
    if int(statuses.get("티비아 절연", 0)) > 0:
        # 사망한 티비아 보유자의 잃은 체력 2%당 위력 +1을 매 코인에 반영
        value += int(statuses.get("티비아 위력", 0))
    for verdict in ("재판", "징역", "벌금", "사형"):
        if int(statuses.get(verdict, 0)) > 0:
            value -= int({"재판": 3, "징역": 5, "벌금": 1, "사형": 5}[verdict] * reduction_scale)
    if "베기" in skill.get("props", []):
        value += 4 * int(int(statuses.get("제독검세(提督劍勢)", 0)) > 0)
        value += int(statuses.get("制", 0)) // 2
    if not is_clash:
        value += int(skill.get("attack_value_bonus", 0))
    if is_clash:
        value += int(skill.get("clash_value_bonus", 0))
    if artifact == "일격시(一擊弑)":
        artifact_coin_count = int(skill.get("artifact_coin_count_override", skill.get("coins", 0)))
        if artifact_coin_count:
            value += int(skill.get("artifact_coin_bonus", 10 if artifact_coin_count == 1 else -5))
    if value < 0 and not skill.get("allow_negative_coin_value", False):
        value = 0
    value_magnitude = value
    skill["_rolled_coin_max"] = value_magnitude
    results, omitted = [], 0
    eat_omissions = max(0, int(statuses.get("먹", 0)))
    if skill.get("always_max"):
        skill["_rolled_coin_max"] = value_magnitude
        results = [value_magnitude] * int(skill["coins"])
        return results, rate, 0
    for _ in range(skill["coins"]):
        if int(statuses.get("마비", 0)) > 0 and chance_hit(20):
            results.append(0)
            omitted += 1
        elif eat_omissions > 0:
            results.append(0)
            eat_omissions -= 1
            omitted += 1
        elif tearing and random.random() < 0.5:
            results.append(value_magnitude)
        elif tearing:
            results.append(0)
        elif random.random() < rate / 100:
            results.append(value_magnitude)
        elif value_magnitude < 0:
            results.append(random.randint(value_magnitude + 1, 0))
        else:
            results.append(random.randint(0, max(0, value_magnitude - 1)))
    return results, rate, omitted

def roll_clash(mentality: int) -> tuple[list[int], int]:
    """합 판정: 동률이면 승부가 날 때까지 양측이 6d1을 다시 굴립니다."""
    mentality = clamp_mentality(mentality)
    rate = max(0, min(100, 50 + mentality))
    rolls = [1 if chance_hit(rate) else 0 for _ in range(6)]
    return rolls, rate


def roll_decisive_clash(attacker_mentality: int, defender_mentality: int, attack_modifier: int = 0, defend_modifier: int = 0, attack_force_zero: bool = False, attack_coin_reduction: int = 0, defend_coin_reduction: int = 0):
    """합산값이 같으면 양측 모두 새 6d1을 굴려 다시 비교합니다."""
    rounds = []
    remaining_attack_reduction = max(0, attack_coin_reduction)
    remaining_defend_reduction = max(0, defend_coin_reduction)
    while True:
        attack, attack_rate = roll_clash(attacker_mentality)
        defend, defend_rate = roll_clash(defender_mentality)
        removed_attack = 0
        removed_defend = 0
        for _ in range(remaining_attack_reduction):
            candidates = [i for i, value in enumerate(attack) if value > 0]
            if not candidates:
                break
            attack[random.choice(candidates)] = 0
            removed_attack += 1
        for _ in range(remaining_defend_reduction):
            candidates = [i for i, value in enumerate(defend) if value > 0]
            if not candidates:
                break
            defend[random.choice(candidates)] = 0
            removed_defend += 1
        remaining_attack_reduction = 0
        remaining_defend_reduction = 0
        attack_sum = 0 if attack_force_zero else sum(attack) + attack_modifier
        defend_sum = sum(defend) + defend_modifier
        rounds.append({
            "attack": attack, "defend": defend,
            "attack_rate": attack_rate, "defend_rate": defend_rate,
            "attack_sum": attack_sum, "defend_sum": defend_sum,
            "removed_attack": removed_attack, "removed_defend": removed_defend,
        })
        if attack_sum != defend_sum:
            return rounds, attack_sum > defend_sum
        if len(rounds) >= 20:
            if random.choice((True, False)):
                attack_sum += 1
                rounds[-1]["attack_sum"] = attack_sum
                rounds[-1]["tiebreak"] = "attack"
            else:
                defend_sum += 1
                rounds[-1]["defend_sum"] = defend_sum
                rounds[-1]["tiebreak"] = "defend"
            return rounds, attack_sum > defend_sum

def flow_line_threshold(ch: dict) -> float:
    """기본 흐트러짐선 50%에 누적된 당김 수치를 반영합니다."""
    maximum = max(1, int(ch.get("max_hp", 100)))
    pull = max(0, int(ch.setdefault("statuses", {}).get("흐트선 당김", 0)))
    return maximum * min(100, 50 + pull) / 100


def mark_flow_line_stagger(ch: dict) -> bool:
    """흐트러짐선 도달을 기록하고 해당 캐릭터의 남은 예약 행동을 취소합니다."""
    state = ch.setdefault("weapon_state", {})
    if state.get("flow_line_broken"):
        return False
    state["flow_line_broken"] = True
    if state.get("turn_boundary_processing"):
        state["staggered_next_turn"] = True
    else:
        state["staggered_this_turn"] = True
    ch.setdefault("statuses", {})["흐트러짐"] = 1
    for uid, candidate in CHARACTERS.items():
        if candidate is ch:
            for battle in ACTIVE_BATTLES.values():
                battle.setdefault("queues", {})[uid] = []
            state["flow_line_notice"] = True
            break
    return True


def fate_team(ch: dict):
    for battle in ACTIVE_BATTLES.values():
        for side, other in ((battle.get("players", []), battle.get("enemies", [])),
                            (battle.get("enemies", []), battle.get("players", []))):
            for uid in side:
                if CHARACTERS.get(uid) is ch:
                    return battle, uid, side, other
    return None, None, [], []


def trigger_ring_on_ally_death(dead_ch: dict) -> list[str]:
    battle, dead_uid, own_team, _ = fate_team(dead_ch)
    if not battle:
        return []
    dead_gear = equipped_names(dead_ch)
    lines = []
    for ally_uid in own_team:
        ally = CHARACTERS.get(ally_uid)
        if ally_uid == dead_uid or not ally or is_dead(ally) or ally.get("artifact") != "실 반지":
            continue
        healed = apply_healing(ally, 10)
        before = int(ally.get("mentality", 0))
        ally["mentality"] = clamp_mentality(before + 10)
        add_keyword(ally, "절연", 1)
        lines.append(f"{ally['name']} 실 반지: 체력 +{healed}, 정신력 +{ally['mentality'] - before}, 절연 +1")
        if "예지안" in dead_gear:
            add_keyword(ally, "예지안", 1)
            lines.append(f"{ally['name']} 실 반지: 예지안 효과 — 합 위력 +2")
        if "카두세우스" in dead_gear:
            add_keyword(ally, "카두세우스 절연", 1)
            lines.append(f"{ally['name']} 실 반지: 카두세우스 효과 — 모든 스킬 파괴불가코인")
        if "레바테인" in dead_gear:
            add_keyword(ally, "레바테인 절연", 1)
            lines.append(f"{ally['name']} 실 반지: 레바테인 효과 — 받는 위력 -2, 주는 위력 +2")
        if "티비아" in dead_gear:
            add_keyword(ally, "티비아 절연", 1)
            max_hp = max(1, int(ally.get("max_hp", 100)))
            lost_hp = max(0, max_hp - int(ally.get("hp", 0)))
            bonus = (lost_hp * 2) // max_hp
            ally.setdefault("statuses", {})["티비아 위력"] = int(ally["statuses"].get("티비아 위력", 0)) + bonus
            lines.append(f"{ally['name']} 실 반지: 티비아 효과 — 위력 +{bonus} (잃은 체력 2%당 +1)")
    return lines


def trigger_fate_chain(attacker_uid: str, target_uid: str, lines: list[str]) -> None:
    attacker, target = CHARACTERS[attacker_uid], CHARACTERS[target_uid]
    if attacker.get("weapon") != "천살성도-아라야시키" or int(target.setdefault("statuses", {}).get("잔상보", 0)) <= 0:
        return
    target["statuses"].pop("잔상보", None)
    skill = load_skills().get("필연쇄")
    if not skill:
        return
    rolls, _, omitted = roll_skill(skill, attacker.get("mentality", 0), attacker.setdefault("statuses", {}), artifact=attacker.get("artifact"))
    power = sum(rolls) + weapon_attack_bonus(attacker, skill, lines)
    mark_stacks = max(0, int(target.setdefault("statuses", {}).get("검흔", 0)))
    if mark_stacks:
        power += mark_stacks
        lines.append(f"필연쇄: 대상 검흔 {mark_stacks}스택 — 위력 +{mark_stacks}")
    lines.append(f"필연쇄: 합 시작 전 선제 공격 {' + '.join(map(str, rolls))} = {power}")
    if omitted:
        lines.append(f"필연쇄: 누락 코인 {omitted}")
    apply_unopposed_hit(attacker, target, skill, power, lines, "필연쇄")


WEAPON_DURABILITY_MAX = {"티비아": 206, "파시아": 90}


def get_weapon_durability(ch: dict, weapon: Optional[str] = None) -> Optional[dict]:
    """티비아·파시아의 개별 내구도를 캐릭터 데이터에 보존합니다."""
    name = weapon or ch.get("weapon")
    maximum = WEAPON_DURABILITY_MAX.get(name)
    if maximum is None:
        return None
    durability = ch.setdefault("weapon_state", {}).setdefault("weapon_durability", {})
    entry = durability.setdefault(name, {"hp": maximum, "max_hp": maximum})
    entry["max_hp"] = maximum
    entry["hp"] = min(max(0, int(entry.get("hp", maximum))), maximum)
    return entry


def adjust_weapon_durability(ch: dict, delta: int, lines: Optional[list[str]] = None,
                             reason: str = "") -> int:
    """장비 내구도를 조정합니다. 0이 되면 해당 장비를 파괴하고 인벤토리에서도 제거합니다."""
    weapon = ch.get("weapon")
    entry = get_weapon_durability(ch, weapon)
    if entry is None or int(entry["hp"]) <= 0 or delta == 0:
        return 0
    before = int(entry["hp"])
    entry["hp"] = min(int(entry["max_hp"]), max(0, before + int(delta)))
    changed = abs(int(entry["hp"]) - before)
    if changed <= 0:
        return 0
    messages = lines if lines is not None else ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", [])
    if delta < 0:
        message = f"{weapon}: {reason or ('체력 감소' if weapon in ('티비아', '파시아') else '내구도 감소')} — 체력 {before} → {entry['hp']} / {entry['max_hp']}"
        if weapon == "티비아":
            total_lost = max(0, int(ch.setdefault("weapon_state", {}).get("티비아 잃은 체력 누적", 0)))
            message += f" (누적 체력 소모: {total_lost})"
        messages.append(message)
    else:
        messages.append(f"{weapon}: {reason or ('체력 회복' if weapon in ('티비아', '파시아') else '내구도 회복')} — 체력 {before} → {entry['hp']} / {entry['max_hp']}")
    if int(entry["hp"]) <= 0:
        ch["weapon"] = None
        messages.append(f"{weapon}: {'체력' if weapon in ('티비아', '파시아') else '내구도'} 소진 — 장비가 파괴되었습니다.")
    return changed


def find_battle_for_character(ch: dict) -> tuple[Optional[str], Optional[dict]]:
    for battle_key, battle in ACTIVE_BATTLES.items():
        if any(CHARACTERS.get(uid) is ch for uid in battle.get("players", []) + battle.get("enemies", [])):
            return battle_key, battle
    return None, None


def activate_burning_field(battle: dict, uid: str) -> None:
    field = battle.setdefault("field_effects", {}).setdefault(
        "작열 지대", {"burn_total": 0, "tiers": 0, "applied_tiers": 0, "owners": []}
    )
    if uid not in field["owners"]:
        field["owners"].append(uid)


def activate_dog_wolf_field(battle: dict, owner_uid: str, lines: list[str]) -> None:
    """개와 늑대의 시간 필드: 참가자에게 무작위 역할을 배정하되 발동자는 늑대가 된다."""
    field = battle.setdefault("field_effects", {})
    field["개와 늑대의 시간"] = {
        "active": True,
        "owner_uid": owner_uid,
        "round_activated": int(battle.get("round", 1)),
    }
    assigned = {"개": 0, "늑대": 0}
    for member_uid in battle.get("players", []) + battle.get("enemies", []):
        member = CHARACTERS.get(member_uid)
        if not member or is_dead(member):
            continue
        role = "늑대" if member_uid == owner_uid else random.choice(("개", "늑대"))
        statuses = member.setdefault("statuses", {})
        statuses.pop("개", None)
        statuses.pop("늑대", None)
        statuses[role] = 1
        assigned[role] += 1
        lines.append(f"개와 늑대의 시간: {member['name']} — {role}")
    lines.append(f"개와 늑대의 시간 필드 활성화 (개 {assigned['개']} / 늑대 {assigned['늑대']})")


def record_field_burn(ch: dict, amount: int) -> None:
    if amount <= 0:
        return
    _, battle = find_battle_for_character(ch)
    if battle:
        field = battle.get("field_effects", {}).get("작열 지대")
        if field:
            field["burn_total"] = max(0, int(field.get("burn_total", 0))) + int(amount)


def field_damage_bonus(attacker: dict) -> int:
    _, battle = find_battle_for_character(attacker)
    if not battle:
        return 0
    return max(0, int(battle.get("field_effects", {}).get("작열 지대", {}).get("tiers", 0)))


def process_field_effects(battle: dict) -> tuple[list[str], set[str]]:
    lines, touched = [], set()
    enemy_ids = battle.get("enemies", [])
    for boss_uid in [uid for uid in enemy_ids if CHARACTERS.get(uid, {}).get("enemy_preset") == "놀아줄래"]:
        children = [(uid, CHARACTERS[uid]) for uid in enemy_ids
                    if uid in CHARACTERS and str(CHARACTERS[uid].get("enemy_preset", "")).startswith("놀아줄래 - ")]
        tagged = [(uid, child) for uid, child in children
                  if not is_dead(child) and int(child.setdefault("statuses", {}).get("술래", 0)) > 0]
        expired = False
        for uid, child in tagged:
            remaining = max(0, int(child["statuses"].get("술래", 0)) - 1)
            if remaining:
                child["statuses"]["술래"] = remaining
            else:
                child["statuses"].pop("술래", None)
                child["hp"] = 0
                expired = True
                lines.append(f"{child['name']}: 술래 0 — 탈락!")
            touched.add(uid)
        if expired:
            players = [uid for uid in battle.get("players", []) if uid in CHARACTERS and not is_dead(CHARACTERS[uid])]
            if players:
                chosen = random.choice(players)
                CHARACTERS[chosen]["mentality"] = -30
                touched.add(chosen)
                lines.append(f"{CHARACTERS[chosen]['name']}: 정신력 -100 (최저치 -30 적용)")
                for player_uid in players:
                    player = CHARACTERS[player_uid]
                    amount = max(1, int(max(1, int(player.get("max_hp", 100))) * 0.4))
                    dealt = apply_status_damage(player, amount)
                    lines.append(f"{player['name']}: 최대 체력 40% 피해 ({dealt})")
                    touched.add(player_uid)
            for member_uid in battle.get("players", []) + enemy_ids:
                if member_uid in CHARACTERS:
                    CHARACTERS[member_uid].setdefault("statuses", {}).pop("깍두기", None)
                    touched.add(member_uid)
            lines.append("술래 폭발: 모든 깍두기 제거")
        living = [(uid, child) for uid, child in children if not is_dead(child)]
        if living and not any(int(child.setdefault("statuses", {}).get("술래", 0)) > 0 for _, child in living):
            ordered = sorted(living, key=lambda pair: int(pair[1].get("hp", 0)))
            selected = {uid for uid, _ in ordered[:2]}
            for uid, child in living:
                child.setdefault("statuses", {}).pop("깍두기", None)
                if uid in selected:
                    child["statuses"]["술래"] = 2
                else:
                    child["statuses"]["깍두기"] = 1
                touched.add(uid)
            lines.append("놀이: 다음 술래 2명 지정, 나머지 아이는 깍두기")
    field = battle.get("field_effects", {}).get("작열 지대")
    if not field:
        return lines, touched
    total = max(0, int(field.get("burn_total", 0)))
    tiers = total // 30
    previous = max(0, int(field.get("applied_tiers", 0)))
    field["tiers"] = tiers
    gained = max(0, tiers - previous)
    if not gained:
        lines.append(f"작열 지대: 누적 화상 발동량 {total}/30 — 피해량 증가 +{tiers}%")
        return lines, touched
    lines.append(f"작열 지대: 누적 화상 발동량 {total} → 단계 {tiers} (+{gained})")
    for uid in battle.get("players", []) + battle.get("enemies", []):
        ch = CHARACTERS.get(uid)
        if not ch or is_dead(ch):
            continue
        if ch.get("enemy_preset") == "놀아줄래":
            ch["mentality"] = 25
        if ch.get("enemy_preset") == "응룡":
            ch["mentality"] = 15
            continue
        before = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before + gained)
        restored = int(ch["mentality"]) - before
        if restored:
            lines.append(f"{ch['name']}: 작열 지대 정신력 +{restored}")
        touched.add(uid)
    field["applied_tiers"] = tiers
    lines.append(f"작열 지대: 전장 전체 피해량 +{tiers}%")
    return lines, touched


def deactivate_wax_ego(ch: dict, lines: Optional[list[str]] = None) -> bool:
    if ch.get("ego_state", {}).get("name") != "밀랍날개":
        return False
    previous = ch.setdefault("weapon_state", {}).pop("wax_ego_previous_equipment", None)
    ch.pop("ego_state", None)
    ch.pop("ego_awakened_name", None)
    if previous:
        for slot in ("weapon", "armor", "artifact"):
            ch[slot] = previous.get(slot)
    if lines is not None:
        lines.append("추락: 정신력 0 미만 — 개화 E.G.O 밀랍날개 해제")
    return True


def adjust_combat_event_mentality(ch: dict, amount: int, reason: str) -> None:
    """아군 사망 및 적 처치에 따른 공통 정신력 변동을 적용합니다."""
    if ch.get("enemy_preset") == "놀아줄래":
        ch["mentality"] = 25
        return
    if ch.get("enemy_preset") == "응룡":
        ch["mentality"] = 15
        return
    if is_dead(ch):
        return
    before = int(ch.get("mentality", 0))
    after = clamp_mentality(before + int(amount))
    actual = after - before
    if actual == 0:
        return
    ch["mentality"] = after
    ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", []).append(
        f"{reason}: 정신력 {actual:+d} ({before} → {after})"
    )


def apply_damage(ch: dict, amount: int, can_stagger: bool = True, ignore_naksang_bonus: bool = False, damage_type: str = "direct") -> int:
    """피해 적용. 화상 외 피해가 흐트러짐선을 넘으면 행동 불가를 발생시킵니다."""
    current_hp = max(0, int(ch.get("hp", 0)))
    requested = max(0, int(amount))
    fruit = max(0, int(ch.setdefault("statuses", {}).get("첫 죄의 과실", 0)))
    if fruit:
        requested = int(requested * (1 + 0.10 * fruit))
    if damage_type == "status" and ch.get("enemy_preset") == "지혜의 뱀":
        requested //= 2
    if requested > 0 and not ignore_naksang_bonus:
        incoming = 0
        if ch.get("enemy_preset") == "낙상(落想)":
            incoming += max(0, int(ch.setdefault("statuses", {}).get("애(埃)", 0))) // 2
        if ch.setdefault("statuses", {}).get("기법") == "세법(勢法)":
            incoming += 2
        requested += incoming
    shield = max(0, int(ch.get("shield", 0)))
    if requested > 0 and shield:
        absorbed = min(shield, requested)
        ch["shield"] = shield - absorbed
        requested -= absorbed
        ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", []).append(
            f"보호막: 피해 {absorbed} 흡수 (잔여 {ch['shield']})"
        )
    damage = min(current_hp, requested)
    if ch.get("enemy_preset") == "놀아줄래" and current_hp > 0:
        _, active_battle = find_battle_for_character(ch)
        alive_children = [
            CHARACTERS.get(member_uid) for member_uid in (active_battle or {}).get("enemies", [])
            if CHARACTERS.get(member_uid)
            and str(CHARACTERS[member_uid].get("enemy_preset", "")).startswith("놀아줄래 - ")
            and not is_dead(CHARACTERS[member_uid])
        ]
        if alive_children:
            damage = min(damage, max(0, current_hp - 1))
    # 인연: 사망에 이를 피해를 가장 체력이 많은 아군에게 절반 전가합니다.
    if current_hp > 0 and damage >= current_hp and ch.get("weapon") == "천살성도-아라야시키":
        _, uid, own_team, _ = fate_team(ch)
        if uid and not ch.setdefault("weapon_state", {}).get("fate_link_redirecting"):
            allies = [CHARACTERS[x] for x in own_team if x != uid and not is_dead(CHARACTERS[x])]
            if allies:
                recipient = max(allies, key=lambda ally: int(ally.get("hp", 0)))
                ch["weapon_state"]["fate_link_redirecting"] = True
                redirected = apply_damage(recipient, max(1, requested // 2), can_stagger, damage_type=damage_type)
                ch["weapon_state"].pop("fate_link_redirecting", None)
                ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", []).append(
                    f"인연: 사망 피해 방지, {recipient['name']}에게 피해 {redirected} 전가"
                )
                return 0
    indomitable_triggered = False
    if (damage >= current_hp and current_hp > 0 and ch.get("armor") == "하얀 트리코튼"
            and not ch.setdefault("weapon_state", {}).get("하얀 트리코튼_불굴_발동")):
        ch.setdefault("weapon_state", {})["하얀 트리코튼_불굴_발동"] = True
        damage = current_hp
        indomitable_triggered = True
    ch["hp"] = current_hp - damage
    if (damage > 0 and ch.get("enemy_preset") == "고치의 과거"
            and current_hp > int(ch["hp"]) and int(ch["hp"]) <= max(1, int(ch.get("max_hp", 180)) * 0.10)):
        state = ch.setdefault("weapon_state", {})
        if not state.get("고치의 과거_나생회귀_발동"):
            state["고치의 과거_나생회귀_발동"] = True
            state["고치의 과거_나생회귀_대기"] = True
            _, return_battle = find_battle_for_character(ch)
            if return_battle:
                state["고치의 과거_나생회귀_발동턴"] = int(return_battle.get("round", 1))
                return_uid = next((member_uid for member_uid in return_battle.get("enemies", []) + return_battle.get("players", []) if CHARACTERS.get(member_uid) is ch), None)
                if return_uid:
                    return_battle.setdefault("queues", {})[return_uid] = []
            state.setdefault("pending_turn_result_lines", []).append("과거의 나생: 체력 10% 이하 — 모든 예약 행동 취소, 나생-회귀 발동 예약")
    if indomitable_triggered:
        healed = apply_healing(ch, max(1, int(ch.get("max_hp", 100)) // 2))
        ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", []).append(
            f"하얀 트리코튼 [불굴]: 사망 피해 1회 무시, 체력 +{healed}"
        )
    if (damage > 0 and ch.get("enemy_preset") == "현상소"
            and int(ch.get("hp", 0)) > 0
            and int(ch.get("hp", 0)) * 2 < max(1, int(ch.get("max_hp", 250)))
            and not ch.setdefault("weapon_state", {}).get("현상소_재상영_발동")):
        _, projection_battle = find_battle_for_character(ch)
        if projection_battle:
            ch["weapon_state"]["현상소_재상영_발동"] = True
            transition_lines = []
            boss_uid = next((x for x in projection_battle.get("enemies", []) if CHARACTERS.get(x) is ch), None)
            if boss_uid:
                spawn_photocopied_objects(boss_uid, projection_battle, transition_lines)
                ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", []).extend(transition_lines)
    if damage > 0 and ch.get("enemy_preset") == "낙상(落想)" and int(ch.setdefault("statuses", {}).get("공간시_활성", 0)) > 0:
        ch["statuses"]["공간시_획득량"] = max(0, int(ch["statuses"].get("공간시_획득량", 3)) - 1)
    if damage > 0 and ch.get("weapon") == "티비아":
        state = ch.setdefault("weapon_state", {})
        state["티비아 잃은 체력 누적"] = max(0, int(state.get("티비아 잃은 체력 누적", 0))) + damage
    try_first_ego_awakening(ch, "hp_change")
    if damage > 0 and ch.get("weapon") in ("티비아", "파시아"):
        adjust_weapon_durability(ch, damage, reason="사용자 체력 손실에 따른 공명 회복")
    if (can_stagger and not indomitable_triggered and ch.get("enemy_preset") != "놀아줄래"
            and damage > 0 and ch["hp"] <= flow_line_threshold(ch)):
        mark_flow_line_stagger(ch)
    if current_hp > 0 and ch["hp"] <= 0 and ch.get("enemy_preset") == "응룡":
        state = ch.setdefault("weapon_state", {})
        if int(state.get("응룡_phase", 1)) == 1:
            state["응룡_phase"] = 2
            _, active_battle = find_battle_for_character(ch)
            state["응룡_phase_start_round"] = int((active_battle or {}).get("round", 1))
            ch["max_hp"] = 1600
            ch["hp"] = 1600
            ch["statuses"] = {}
            ch["turn_defenses"] = []
            ch["shield"] = 0
            ch["mentality"] = 15
            state["응룡_maehwacheom"] = 0
            state.pop("응룡_pending_maehwacheom", None)
            state["응룡_phase_transition"] = True
            state.setdefault("pending_turn_result_lines", []).append("용군: 1페이즈 격파 — 체력 1600 회복, 모든 효과 제거, 2페이즈 진입")
    if current_hp > 0 and ch["hp"] <= 0:
        death_lines = trigger_ring_on_ally_death(ch)
        _, _, own_team, other_team = fate_team(ch)
        for ally_uid in own_team:
            ally = CHARACTERS.get(ally_uid)
            if ally is not None and ally is not ch:
                adjust_combat_event_mentality(ally, -10, f"아군 {ch.get('name', '캐릭터')} 사망")
                try_first_ego_awakening(ally, "ally_death", death_lines)
        for enemy_uid in other_team:
            enemy = CHARACTERS.get(enemy_uid)
            if enemy is not None:
                adjust_combat_event_mentality(enemy, 10, f"적 {ch.get('name', '캐릭터')} 처치")
        if death_lines:
            _, _, own_team, other_team = fate_team(ch)
            for ally_uid in own_team + other_team:
                if ally_uid in CHARACTERS and CHARACTERS[ally_uid] is not ch:
                    CHARACTERS[ally_uid].setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", []).extend(death_lines)
    return damage


def apply_status_damage(ch: dict, amount: int, can_stagger: bool = False) -> int:
    """상태이상으로 발생한 체력 피해. 지혜의 뱀은 상태이상 피해를 절반만 받습니다."""
    return apply_damage(ch, amount, can_stagger=can_stagger, damage_type="status")


def apply_mental_damage(ch: dict, amount: int, lines: list[str], source: str) -> int:
    """정신력 피해를 적용하고 십자가의 첫 턴 보호를 처리합니다."""
    if ch.get("enemy_preset") in ("붉은 두건의 용병", "커다랗고 나쁠 늑대"):
        ch["mentality"] = 30
        return 0
    requested = max(0, int(amount))
    if ch.get("enemy_preset") != "그리운 얼굴의 죽음":
        requested += max(0, int(ch.setdefault("statuses", {}).get("그리움", 0))) // 3
    if ch.get("enemy_preset") == "놀아줄래":
        ch["mentality"] = 25
        return 0
    if ch.get("enemy_preset") == "응룡":
        ch["mentality"] = 15
        return 0
    if requested <= 0:
        return 0
    state = ch.setdefault("weapon_state", {})
    if ch.get("artifact") == "십자가" and state.get("holy_first_turn_protection"):
        lines.append(f"십자가 [신성]: 첫 턴 정신력 피해 무효 ({source})")
        return 0
    if ch.get("enemy_preset") == "벽새" and "침잠" in str(source):
        reduced = requested // 2
        if reduced < requested:
            lines.append(f"벽에 대고 대화하기: 침잠 정신력 피해 {requested} → {reduced} (-50%)")
        requested = reduced
        if requested <= 0:
            return 0
    before = int(ch.get("mentality", 0))
    if int(ch.setdefault("statuses", {}).get("자의식", 0)) > 0:
        converted = add_keyword(ch, "침잠", requested)
        lines.append(f"자의식: 정신력 피해 {requested}를 침잠 {converted}로 변환")
        return 0
    ch["mentality"] = clamp_mentality(before - requested)
    actual = before - ch["mentality"]
    if actual > 0:
        talisman_count = max(0, int(ch.setdefault("items", {}).get("액막이 부적", 0)))
        if talisman_count:
            recovery = min(2, 30 - int(ch.get("mentality", 0)))
            if recovery > 0:
                ch["mentality"] = clamp_mentality(int(ch.get("mentality", 0)) + recovery)
                lines.append(f"액막이 부적: 정신력 감소 반응 — 정신력 +{recovery}")
    try_first_ego_awakening(ch, "mental_loss", lines)
    if ch.get("artifact") == "e.g.o::밀랍날개 - 추락" and int(ch.get("mentality", 0)) < 0:
        deactivate_wax_ego(ch, lines)
    if actual > 0 and ch.get("armor") == "리우 제식 도복":
        ch.setdefault("weapon_state", {})["mental_decreased_this_turn"] = True
    return actual


def apply_healing(ch: dict, amount: int) -> int:
    """최대 체력을 넘지 않도록 회복하고 실제 회복량을 반환합니다."""
    maximum = max(1, int(ch.get("max_hp", 100)))
    current = min(maximum, max(0, int(ch.get("hp", 0))))
    healed = min(maximum - current, max(0, int(amount)))
    ch["hp"] = current + healed
    if ch["hp"] > flow_line_threshold(ch):
        ch.setdefault("weapon_state", {}).pop("flow_line_broken", None)
    return healed


def is_dead(ch: dict) -> bool:
    """체력이 0이면 사망 상태입니다."""
    return int(ch.get("hp", 0)) <= 0


def calculate_damage(final_power: int, attacker: dict, defender: dict, skill: dict) -> int:
    """최종 위력에서 방어 기술의 턴 한정 감소량을 차감합니다."""
    defenses = defender.setdefault("turn_defenses", [])
    reduction = 0 if skill.get("ignore_incoming_reductions") else sum(
        int(effect.get("amount", 0))
        for effect in defenses
        if effect.get("kind") in ("incoming_power_reduction", "incoming_damage_reduction")
    )
    outgoing = sum(int(effect.get("amount", 0)) for effect in attacker.setdefault("turn_defenses", []) if effect.get("kind") == "outgoing_power_reduction")
    if not skill.get("ignore_incoming_reductions"):
        reduction += int(defender.setdefault("statuses", {}).get("금강", 0))
        reduction += int(defender.setdefault("statuses", {}).get("보호", 0))
        reduction += 4 * int(defender.setdefault("statuses", {}).get("월광", 0))
    reduction += int(defender.setdefault("statuses", {}).get("獨", 0)) // 4
    armor_entry = equipped_armor_entry(defender)
    reduction += int(armor_entry.get("incoming_power_reduction", 0))
    reduction += int(armor_entry.get("incoming_damage_reduction", 0))
    if "베기" in skill.get("props", []):
        if armor_entry.get("name") == "판금 갑옷":
            reduction += 5
        elif armor_entry.get("name") == "사슬 갑옷" and chance_hit(50):
            reduction += 2
        elif armor_entry.get("name") == "사파이어 갑주":
            reduction += 1
    if defender.get("artifact") == "당신의 이름은?":
        reduction += 2
    if defender.get("artifact") == "시계태엽 오렌지":
        reduction += 2
    if defender.get("artifact") == "따뜻한 바다 사진":
        reduction += 1
    if weapon_effects_enabled(defender):
        if defender.get("weapon") == "무리의 주먹(Replica)":
            reduction += 10
        elif defender.get("weapon") == "모글레이":
            reduction += 2
    fate_hope_count = 1 if equipped_ego_gift_is(defender, "천살성-희") else 0
    fate_stacks = max(0, int(defender.setdefault("statuses", {}).get("천살성도", 0)))
    fate_reduction = fate_hope_count * (fate_stacks // 10) * 2
    reduction += fate_reduction
    reduction += 2 * int(defender.setdefault("statuses", {}).get("레바테인 절연", 0))
    karma = int(defender.setdefault("statuses", {}).get("카르마", 0))
    reduction += 2 * int(defender.setdefault("statuses", {}).get("강제 각성", 0))
    if skill.get("ignore_incoming_reductions"):
        reduction = 0
    if "reunion" in skill.get("special_effects", []):
        reduction = 0
        outgoing = 0
    elif attacker.get("enemy_preset") == "그리운 얼굴의 죽음":
        reduction = int(reduction * 0.5)
    damage = max(0, int(final_power) - reduction - outgoing)
    if attacker.get("enemy_preset") == "고치의 과거":
        nasaeng = max(0, int(attacker.setdefault("statuses", {}).get("나생", 0)))
        if nasaeng:
            damage = int(damage * (1 + 0.05 * (nasaeng // 111)))
    if defender.get("enemy_preset") == "고치의 과거":
        future = max(0, int(defender.setdefault("statuses", {}).get("다가오는 미래", 0)))
        if future:
            damage = int(damage * (1 + 0.03 * future))
    if attacker.get("artifact") == "쐐기 창날" and weapon_effects_enabled(attacker) and is_wedge_spear_skill(skill):
        silver = max(0, int(defender.setdefault("statuses", {}).get("은색 표식", 0))) // 2
        defender_state = defender.setdefault("weapon_state", {})
        is_staggered = (
            int(defender.setdefault("statuses", {}).get("흐트러짐", 0)) > 0
            or bool(defender_state.get("staggered_this_turn"))
            or bool(defender_state.get("staggered_next_turn"))
        )
        gold = max(0, int(defender.setdefault("statuses", {}).get("금색 표식", 0))) if is_staggered else 0
        if silver or gold:
            damage += silver + gold
    if defender.get("enemy_preset") == "응룡":
        scale = max(0, min(20, int(defender.setdefault("statuses", {}).get("뒤덮은비늘", 20))))
        damage = int(damage * (2.0 - scale * 0.05))
    skill_props = {str(prop).replace(" ", "") for prop in skill.get("props", [])}
    if defender.get("enemy_preset") == "지혜의 뱀" and ("마법" in skill_props or "마법/불" in skill_props):
        damage = int(damage * 0.5)
    defender_statuses = defender.setdefault("statuses", {})
    if is_palermo_skill(skill) and int(defender_statuses.get("결투 고조", 0)) > 0:
        damage += 3
    if int(defender_statuses.get("깍두기", 0)) > 0:
        return 0
    if int(defender_statuses.get("새어나가는 달빛", 0)) > 0:
        damage += 4
    if int(defender.setdefault("statuses", {}).get("푸른 달빛", 0)) > 0:
        damage = max(0, damage - 2)
    if defender.get("artifact") == "저주의 부적":
        damage += 1
    damage += int(defender.setdefault("statuses", {}).get("예지안 과열", 0)) * 7
    damage += 3 * int(defender.setdefault("statuses", {}).get("위기", 0))
    for verdict in ("재판", "징역", "벌금", "사형"):
        if int(defender.setdefault("statuses", {}).get(verdict, 0)) > 0:
            damage += {"재판": 3, "징역": 1, "벌금": 5, "사형": 10}[verdict]
    damage += 2 * int(defender.setdefault("statuses", {}).get("과부하", 0))
    damage += karma // 10
    damage += max(0, int(defender.setdefault("statuses", {}).get("진동-붕괴", 0))) // 4
    if attacker.get("weapon") == "샌즈뼈":
        damage += 1
    if defender.get("weapon") == "샌즈뼈":
        damage += 1
    fracture = int(attacker.setdefault("statuses", {}).get("골절", 0))
    damage = max(0, damage - fracture)
    if equipped_ego_gift_is(defender, "용옥") and int(defender.get("hp", 0)) >= int(defender.get("max_hp", 100)) * 0.70:
        damage += 5

    if int(defender.setdefault("statuses", {}).get("울림", 0)) and "타격" in skill.get("props", []):
        damage += 3 * int(defender["statuses"]["울림"])
    if karma >= 20:
        damage = int(damage * (1 + 0.05 * (karma // 20)))
    if int(defender.setdefault("statuses", {}).get("흐트러짐", 0)) > 0:
        damage = (damage * 3 + 1) // 2
    withdrawal = int(attacker.setdefault("statuses", {}).get("금단증상", 0))
    if withdrawal:
        damage = int(damage * (1 + withdrawal / 100))
    if int(attacker.setdefault("statuses", {}).get("찜", 0)) > 0:
        damage = int(damage * 0.5)
    if int(defender.setdefault("statuses", {}).get("술래", 0)) > 0:
        damage = int(damage * 1.8)

    # 피로는 받는 피해를, 근로는 가하는 피해를 각각 스택/3%만큼 보정합니다.
    attacker_labor = max(0, int(attacker.setdefault("statuses", {}).get("근로", 0)))
    defender_fatigue = max(0, int(defender_statuses.get("피로", 0)))
    if attacker_labor:
        damage = damage * max(0, 300 - attacker_labor) // 300
    if defender_fatigue:
        damage = damage * (300 + defender_fatigue) // 300
    if defender.get("armor") == "우라노스":
        _, active_battle = find_battle_for_character(defender)
        current_round = max(1, int(active_battle.get("round", 1))) if active_battle else 1
        armor_state = defender.setdefault("weapon_state", {})
        if int(armor_state.get("우라노스_아크모니데스_턴", 0)) != current_round:
            damage = int(damage * 0.25)
            armor_state["우라노스_아크모니데스_턴"] = current_round
    return max(0, damage)


def calculate_attack_damage(final_power: int, attacker: dict, defender: dict,
                            skill: dict, lines: list[str], label: str, unopposed: bool = False) -> int:
    """아티팩트 피해 보정과 호흡/확정 크리티컬을 적용합니다."""
    final_power += max(0, int(defender.setdefault("statuses", {}).get("대상", 0)))
    identity_stacks = max(0, int(defender.setdefault("statuses", {}).get("흐려지는 정체성", 0)))
    if identity_stacks:
        enhanced = defender.get("enemy_preset") == "네임리스"
        reduction = 3 if enhanced else 2
        evasion = 10 if enhanced else 5
        if chance_hit(evasion):
            lines.append(f"{label}: 흐려지는 정체성 발동 — 피해 무효 ({evasion}%)")
            return 0
        final_power = max(0, int(final_power) - reduction)
        lines.append(f"{label}: 흐려지는 정체성 — 받는 피해량 -{reduction}")
    if defender.get("artifact") == "당신의 이름은?" and not identity_stacks and chance_hit(5):
        lines.append(f"{label}: 흐려지는 정체성 발동 — 피해 무효 (5%)")
        return 0
    if attacker.get("artifact") == "제독검보(提督劒譜)" and not skill.get("_admiral_revolving_power_applied"):
        revolving = max(0, int(attacker.setdefault("statuses", {}).get("회(廻)", 0)))
        if revolving // 3:
            final_power += revolving // 3
            lines.append(f"{label}: 제독검보 [회법] — 회(廻) {revolving}, 최종 위력 +{revolving // 3}")
    if equipped_ego_gift_is(attacker, "용옥") and int(attacker.get("hp", 0)) >= int(attacker.get("max_hp", 100)) * 0.70:
        final_power += 5
        lines.append(f"{label}: 용옥 [매화] — 주는 위력 +5")
    book_power_bonus = library_item_passive_total(attacker, "power_bonus")
    if book_power_bonus:
        final_power += book_power_bonus
        lines.append(f"{label}: 대여 도서 효과 — 최종 위력 {book_power_bonus:+d}")
    awakened_stacks = max(0, int(attacker.setdefault("statuses", {}).get("강제 각성", 0)))
    if awakened_stacks:
        final_power += awakened_stacks * 3
        lines.append(f"{label}: 강제 각성 {awakened_stacks} — 주는 위력 +{awakened_stacks * 3}")
    serpent_skill = str(skill.get("base_name", skill.get("name", "")))
    if attacker.get("enemy_preset") == "지혜의 뱀" and serpent_skill == "먹어보고 싶지 않나?":
        fruit = max(0, int(defender.setdefault("statuses", {}).get("첫 죄의 과실", 0)))
        final_power = max(0, int(final_power) - 3 * fruit)
        if fruit:
            lines.append(f"먹어보고 싶지 않나?: 첫 죄의 과실 {fruit} — 최종 위력 -{3 * fruit}")
    bird_skill = str(skill.get("base_name", skill.get("name", "")))
    if (attacker.get("enemy_preset") == "벽새" and bird_skill == "새의 발버둥"
            and skill.get("_wallbird_bonus_allowed", True)):
        sinking = max(0, int(defender.setdefault("statuses", {}).get("침잠", 0)))
        power_bonus = min(5, sinking // 2)
        final_power += power_bonus
        if power_bonus:
            lines.append(f"새의 발버둥: 침잠 {sinking} — 최종 위력 +{power_bonus}")
    damage = calculate_damage(final_power, attacker, defender, skill)
    if defender.get("enemy_preset") == "찢긴 아르얀로드" and not skill.get("_aryan_attack_max", False):
        before_adjustment = damage
        damage = int(damage * 0.2)
        if before_adjustment:
            lines.append(f"조정: 최댓값이 아닌 스킬 — 받는 피해 80% 감소 ({before_adjustment} → {damage})")
    if attacker.get("enemy_preset") == "그리운 얼굴의 죽음" and skill.get("base_name", skill.get("name", "")).endswith("회고") and int(defender.setdefault("statuses", {}).get("그리움", 0)) > 0:
        before_reminiscence = damage
        damage = int(damage * 1.3)
        lines.append(f"{label}: 회고 — 그리움 보유 대상 피해량 +30% ({before_reminiscence} → {damage})")
    if attacker.get("enemy_preset") == "지혜의 뱀" and serpent_skill == "먹어보고 싶지 않나?" and int(defender.setdefault("statuses", {}).get("첫 죄의 과실", 0)) <= 0:
        damage = int(damage * 1.5)
        lines.append("먹어보고 싶지 않나?: 첫 죄의 과실이 없는 대상 — 피해량 +50%")
    if defender.get("enemy_preset") == "지혜의 뱀" and int(defender.setdefault("statuses", {}).get("조롱", 0)) > 0 and int(attacker.setdefault("statuses", {}).get("첫 죄의 과실", 0)) > 0:
        damage = int(damage * 0.34)
        lines.append("조롱: 첫 죄의 과실 보유자에게 받는 피해 -66%")
    bird_skill = str(skill.get("base_name", skill.get("name", "")))
    if attacker.get("enemy_preset") == "벽새" and bird_skill in ("새의 발버둥", "모조된 날개") and skill.get("_wallbird_bonus_allowed", True):
        sinking = max(0, int(defender.setdefault("statuses", {}).get("침잠", 0)))
        bonus = int(sinking * (1.5 if bird_skill == "새의 발버둥" else (2 if skill.get("_wallbird_loss_extra_damage") else 5)))
        if bonus:
            if skill.get("_wallbird_loss_extra_damage"):
                skill["_wallbird_extra_after_percent"] = bonus
            else:
                damage += bonus
            lines.append(f"벽새 [{bird_skill}]: 침잠 {sinking} 비례 추가 피해 +{bonus}")
    damage += int(skill.get("damage_flat_bonus", 0))
    if attacker.get("enemy_preset") == "낙상(落想)":
        before_trial = damage
        damage //= 2
        if before_trial:
            lines.append(f"{label}: 낙상 [시험] 피해량 절반 ({before_trial} → {damage})")
    attacker_statuses = attacker.setdefault("statuses", {})
    defender_statuses = defender.setdefault("statuses", {})
    if int(attacker_statuses.get("늑대", 0)) > 0 and int(defender_statuses.get("개", 0)) > 0:
        before_role = damage
        damage = int(damage * 1.15)
        if damage != before_role:
            lines.append(f"{label}: 늑대 — 개 대상 피해량 +15% ({before_role} → {damage})")
    elif int(attacker_statuses.get("개", 0)) > 0 and int(defender_statuses.get("늑대", 0)) > 0:
        before_role = damage
        damage = max(0, int(damage * 0.90))
        if damage != before_role:
            lines.append(f"{label}: 개 — 늑대 대상 피해량 -10% ({before_role} → {damage})")
    if damage > 0 and attacker.get("artifact") == "마탄" and is_magic_fire_skill(skill):
        attack_state = attacker.setdefault("weapon_state", {})
        devil_bullets = max(0, int(attack_state.get("devil_bullet_attack_stacks", attacker_statuses.get("악마의 탄환", 0))))
        if devil_bullets:
            bonus_percent = devil_bullets * 7
            damage = int(damage * (1 + bonus_percent / 100))
            if devil_bullets >= 7:
                damage += 2
            lines.append(f"{label}: 악마의 탄환 {devil_bullets} — 피해량 +{bonus_percent}%" + (" 및 추가 피해 +2" if devil_bullets >= 7 else ""))
    if damage > 0 and attacker.get("artifact") == "사소취대(捨小取大)" and skill.get("unbreakable_coin", False):
        before_bonus = damage
        damage = int(damage * 1.10)
        lines.append(f"{label}: 사소취대 [파죽지세] — 파괴불가코인 피해량 +10% ({before_bonus} → {damage})")
    if damage > 0:
        outgoing_guilt = max(0, int(attacker_statuses.get("죄악감", 0))) * 5
        incoming_guilt = max(0, int(defender_statuses.get("죄악감", 0))) * 5
        if outgoing_guilt:
            before_guilt = damage
            damage = int(damage * (100 + outgoing_guilt) / 100)
            lines.append(f"{label}: 죄악감 — 주는 피해 +{outgoing_guilt}% ({before_guilt} → {damage})")
        if incoming_guilt:
            before_guilt = damage
            damage = int(damage * (100 + incoming_guilt) / 100)
            lines.append(f"{label}: 죄악감 — 받는 피해 +{incoming_guilt}% ({before_guilt} → {damage})")
    if damage > 0 and skill.get("test_keyword") and int(defender.setdefault("statuses", {}).get("마이크로칩", 0)) > 0:
        chip_bonus = 2 if equipped_weapon_has_keyword(attacker, "테스트") and weapon_effects_enabled(attacker) else 1
        damage += chip_bonus
        lines.append(f"마이크로칩: 테스트 공격 추가 피해 +{chip_bonus}")
    if damage > 0 and skill.get("test_keyword") and attacker.get("weapon") == "테스트::추상" and weapon_effects_enabled(attacker):
        extra = max(1, int(int(attacker.get("hp", 0)) * 0.10))
        damage += extra
        lines.append(f"테스트::추상: 현재 체력의 10% 추가 피해 +{extra}")
    bonus_percent = int(skill.get("damage_bonus_percent", 0))
    if damage > 0 and bonus_percent:
        damage = max(0, int(damage * (1 + bonus_percent / 100)))
        lines.append(f"{label}: 피해량 {bonus_percent:+d}%")
    wallbird_extra = max(0, int(skill.pop("_wallbird_extra_after_percent", 0)))
    if wallbird_extra:
        damage += wallbird_extra
        lines.append(f"모조된 날개: 합 패배 추가 피해 +{wallbird_extra} (피해량 감소 적용 후)")
    field_bonus = field_damage_bonus(attacker)
    if damage > 0 and field_bonus:
        damage = max(0, int(damage * (1 + field_bonus / 100)))
        lines.append(f"작열 지대: 전장 공통 피해량 +{field_bonus}%")
    damage_multiplier = float(skill.get("damage_multiplier", 1.0))
    if damage > 0 and damage_multiplier != 1.0:
        damage = max(0, int(damage * damage_multiplier))
        lines.append(f"{label}: 다음 턴 효과 피해량 {damage_multiplier:.0%} 적용")
    max_hp = max(1, int(defender.get("max_hp", 100)))
    if (damage > 0 and attacker.get("artifact") == "일격시(一擊弑)"
            and int(skill.get("coins", 0)) > 0
            and int(defender.get("hp", 0)) >= max_hp):
        damage = int(damage * 1.5)
        lines.append(f"{label}: 일격시 — 체력 100% 대상 피해량 +50%")
    base_name = skill.get("base_name", skill.get("name", ""))
    if base_name == "장검고용세" and damage > 0:
        lost_hp = max(0, max_hp - int(defender.get("hp", 0)))
        bonus_percent = lost_hp / 2
        damage = int(damage * (1 + bonus_percent / 100))
        if bonus_percent:
            lines.append(f"{label}: 잃은 체력 비례 피해량 +{bonus_percent:.1f}%")
    breath = max(0, int(attacker.setdefault("statuses", {}).get("호흡", 0)))
    forced_critical = bool(skill.get("force_critical"))
    critical = damage > 0 and (forced_critical or (breath > 0 and chance_hit(min(100, breath * 5))))
    skill["_last_hit_critical"] = bool(critical)
    if critical:
        if attacker.get("artifact") == "쐐기 창날" and weapon_effects_enabled(attacker):
            bonus_percent += max(0, int(attacker.setdefault("statuses", {}).get("전장 파악", 0)))
        if int(defender.setdefault("statuses", {}).get("주살[독]", 0)) > 0:
            damage += 2
            lines.append(f"{label}: 주살[독] — 크리티컬 피해 +2")
        reduced_breath = breath // 2
        lost_breath = breath - reduced_breath
        restored = 0
        if not forced_critical:
            attacker["statuses"]["호흡"] = reduced_breath
            if attacker.get("armor") == "생체 적응형 자가 호흡 산소 포집 반 자율 동적형 갈고리 의수 - 트루디스(trŭdis)":
                restored = lost_breath // 2
                if restored:
                    restored = add_keyword(attacker, "호흡", restored, lines=lines)
            if attacker["statuses"]["호흡"] <= 0:
                attacker["statuses"].pop("호흡", None)
        bonus_percent = max(0, int(skill.get("critical_damage_bonus_percent", 0)))
        if attacker.get("artifact") == "제독검보(提督劒譜)" and not skill.get("_admiral_crit_passives_applied"):
            heart = max(0, int(attacker.setdefault("statuses", {}).get("심검합일(心劍合一)", 0)))
            bonus_percent += 25 + heart * 5
        if (attacker.get("enemy_preset") == "낙상(落想)"
                or (attacker.get("weapon") == "제독살검(提督殺劍)" and weapon_effects_enabled(attacker))):
            if int(attacker.setdefault("statuses", {}).get("제독일검(提督一劍)", 0)) > 0:
                bonus_percent += 20
        multiplier = 1.5 + bonus_percent / 100
        damage = int(damage * multiplier)
        lines.append(f"{label}: 크리티컬! 피해 {multiplier:.2f}배")
        if not forced_critical:
            detail = f"호흡 {breath} → {int(attacker.setdefault('statuses', {}).get('호흡', 0))}"
            if restored:
                detail += f" (순환 호흡 +{restored})"
            lines.append(detail)
        elif bonus_percent:
            lines.append(f"식검사적세: 치명타 피해량 +{bonus_percent}%")
    if damage > 0 and skill.get("_unbreakable_coin_destroyed"):
        before_reduction = damage
        damage //= 2
        lines.append(f"{label}: 파괴불가코인 파괴 — 피해량 절반 감소 ({before_reduction} → {damage})")
    bait = max(0, int(defender.setdefault("statuses", {}).get("미끼", 0)))
    if unopposed and bait:
        before_bait = damage
        damage = max(0, damage - 2 * bait)
        lines.append(f"미끼 {bait}: 일방 공격 피해 -{before_bait - damage}")
    paradise_bonus = (max(0, int(attacker_statuses.get("죄", 0))) // 3
                      if attacker.get("weapon") == "원죄" and weapon_effects_enabled(attacker) else 0)
    if paradise_bonus:
        damage += paradise_bonus
        lines.append(f"{label}: 원죄 [실낙원] — 추가 피해 +{paradise_bonus}")
    sin_stacks = max(0, int(attacker_statuses.get("죄", 0)))
    sin_damage = (sin_stacks // 2) * max(0, int(skill.get("coins", 0)))
    if sin_damage:
        redirected_to_ally = False
        if int(attacker_statuses.get("이기심", 0)) > 0:
            _, attacker_uid, own_team, _ = fate_team(attacker)
            allies = [CHARACTERS[x] for x in own_team if x in CHARACTERS and x != attacker_uid and not is_dead(CHARACTERS[x])]
            if allies:
                recipient = random.choice(allies)
                recipient_room = max(0, int(recipient.get("hp", 0)) - 1)
                actual_sin_damage = min(sin_damage, recipient_room)
                redirected = apply_status_damage(recipient, actual_sin_damage, can_stagger=False) if actual_sin_damage else 0
                lines.append(f"{label}: 이기심 — 원죄의 죄 피해 {actual_sin_damage}를 아군 {recipient['name']}에게 전가 (실제 {redirected})")
                redirected_to_ally = True
        if not redirected_to_ally:
            nonlethal_room = max(0, int(defender.get("hp", 0)) - 1 - damage)
            actual_sin_damage = min(sin_damage, nonlethal_room)
            damage += actual_sin_damage
            lines.append(f"{label}: 원죄 [죄] — 코인당 추가 피해 {sin_damage}, 실제 적용 {actual_sin_damage} (체력 1 미만 방지)")
    return max(0, damage)


def apply_turn_boundary_effects(uid: str) -> list[str]:
    """양 팀의 행동이 모두 끝난 턴 경계에서 보유 키워드 효과를 처리합니다."""
    ch = CHARACTERS[uid]
    if is_dead(ch):
        return []
    statuses = ch.setdefault("statuses", {})
    if str(ch.get("enemy_preset", "")).startswith("놀아줄래 - "):
        ch.setdefault("weapon_state", {})["toy_counter_charges"] = 2
    defenses = ch.setdefault("turn_defenses", [])
    for effect in list(defenses):
        effect["turns"] = int(effect.get("turns", 1)) - 1
        if effect["turns"] <= 0:
            defenses.remove(effect)
    lines = []
    state = ch.setdefault("weapon_state", {})
    timers = state.get("consumable_timers", [])
    remaining_timers = []
    for timer in timers:
        timer["remaining"] = int(timer.get("remaining", 1)) - 1
        if timer.get("periodic_heal") or timer.get("periodic_mentality"):
            healed = apply_healing(ch, int(timer.get("periodic_heal", 0)))
            mental_delta = int(timer.get("periodic_mentality", 0))
            before = int(ch.get("mentality", 0))
            ch["mentality"] = clamp_mentality(before + mental_delta)
            lines.append(f"{timer.get('label', '지속 효과')}: 체력 +{healed}, 정신력 {ch['mentality']-before:+d}")
        if timer["remaining"] <= 0:
            if timer.get("delayed_mentality"):
                before = int(ch.get("mentality", 0))
                ch["mentality"] = clamp_mentality(before + int(timer["delayed_mentality"]))
                lines.append(f"{timer.get('label', '지연 효과')}: 정신력 {ch['mentality']-before:+d}")
        else:
            remaining_timers.append(timer)
    state["consumable_timers"] = remaining_timers
    forced_awaken = max(0, int(statuses.get("강제 각성", 0)))
    if forced_awaken:
        if forced_awaken >= 2:
            actual = apply_damage(ch, int(ch.get("hp", 0)), can_stagger=False)
            lines.append(f"강제 각성 {forced_awaken}: 수치 2 이상 — 사망 처리 (체력 -{actual})")
        else:
            before = int(ch.get("mentality", 0))
            ch["mentality"] = clamp_mentality(before + forced_awaken * 5)
            lines.append(f"강제 각성: 정신력 +{ch['mentality']-before}")
    if state.get("disabled_skill_next_turn"):
        state["disabled_skill_turns"] = max(0, int(state.get("disabled_skill_turns", 2)) - 1)
        if state["disabled_skill_turns"] <= 0:
            state.pop("disabled_skill_next_turn", None)
            state.pop("disabled_skill_turns", None)
    state.pop("consumable_clash_bonus", None)
    if ch.get("enemy_preset") in ("붉은 두건의 용병", "커다랗고 나쁠 늑대"):
        ch["mentality"] = 30
    for temporary_status in ("힘", "허약", "대상"):
        if statuses.pop(temporary_status, 0):
            lines.append(f"{temporary_status}: 이번 턴 종료로 소멸")
    meal = max(0, int(state.get("식사_대기", 0)))
    if meal:
        meal -= 1
        state["식사_대기"] = meal
        if meal <= 0:
            actual = apply_status_damage(ch, 10, can_stagger=False)
            statuses.pop("식사", None)
            state.pop("식사_대기", None)
            lines.append(f"식사: 2턴 경과 — 체력 -{actual}, 식사 소멸")
    for mark in ("금색 표식", "은색 표식"):
        mark_stacks = max(0, int(statuses.get(mark, 0)))
        if mark_stacks:
            remaining = mark_stacks - 1
            if remaining:
                statuses[mark] = remaining
            else:
                statuses.pop(mark, None)
            lines.append(f"{mark}: 턴 종료로 1 감소 ({remaining})")
    if ch.get("weapon") == "원죄" and weapon_effects_enabled(ch):
        guilt_gain = add_keyword(ch, "죄악감", 1)
        lines.append(f"원죄 [낙원의 종결]: 죄악감 +{guilt_gain}")
        max_hp = max(1, int(ch.get("max_hp", 100)))
        weapon_state = ch.setdefault("weapon_state", {})
        fractional = float(weapon_state.get("원죄 참회 누적", 0.0)) + max_hp * 0.005
        repentance_damage = int(fractional)
        weapon_state["원죄 참회 누적"] = fractional - repentance_damage
        if repentance_damage:
            actual = apply_damage(ch, repentance_damage, can_stagger=False)
            lines.append(f"원죄 [참회]: 체력 -{actual} (턴당 최대 체력의 0.5%)")
    if ch.get("enemy_preset") == "낙상(落想)":
        statuses.pop("이번턴_위력", None)
    if ch.get("enemy_preset") == "낙상(落想)" and int(statuses.get("공간시_활성", 0)) > 0:
        gained = max(0, int(statuses.get("공간시_획득량", 3)))
        if gained:
            add_keyword(ch, "空間示", gained)
        statuses.pop("공간시_활성", None)
        statuses.pop("공간시_획득량", None)
        lines.append(f"개안시세: 공간시(空間示) +{gained}")
    if ch.get("weapon") == "레바테인" and weapon_effects_enabled(ch):
        removed = min(2, max(0, int(statuses.get("출혈", 0))))
        if removed:
            remaining = int(statuses.get("출혈", 0)) - removed
            if remaining:
                statuses["출혈"] = remaining
            else:
                statuses.pop("출혈", None)
            lines.append(f"레바테인 해방: 턴 종료 출혈 {removed} 제거")
    if statuses.pop("행동불가", 0):
        lines.append("판돌리기: 행동불가 효과 종료")
    weapon_state = ch.setdefault("weapon_state", {})
    if ch.get("weapon") == "금강초롱" and weapon_effects_enabled(ch):
        hit_count = max(0, int(weapon_state.pop("금강초롱 이번턴 피격", 0)))
        if hit_count:
            statuses["금강초롱 아귀 위력"] = hit_count
            lines.append(f"금강초롱 [아귀]: 이번 턴 피격 {hit_count}회 → 다음 턴 위력 +{hit_count}")
        else:
            statuses.pop("금강초롱 아귀 위력", None)
    else:
        weapon_state.pop("금강초롱 이번턴 피격", None)
        statuses.pop("금강초롱 아귀 위력", None)
    charmed_sources = weapon_state.pop("금강초롱 매혹 출처", [])
    if charmed_sources:
        lines.append("금강초롱 [매혹]: 턴 종료, 매혹 소멸")
    pending_result_lines = weapon_state.pop("pending_turn_result_lines", [])
    if pending_result_lines:
        lines.extend(str(message) for message in pending_result_lines)
    if statuses.pop("과부하", 0):
        lines.append("과부하 효과 종료")
    if statuses.pop("방전", 0):
        lines.append("방전 종료: 무기 효과 재활성화")
    if statuses.pop("마이크로칩", 0):
        lines.append("마이크로칩 효과 종료")
    weapon_state["test_overclock_clash_bonus"] = 0
    weapon_state["turn_boundary_processing"] = True
    if ch.setdefault("weapon_state", {}).pop("turn_evasion_bonus", 0):
        lines.append("향우격적세: 다음 턴 회피 위력 보정 종료")
    armor = equipped_armor_entry(ch)
    burn_reduction = int(armor.get("burn_damage_reduction", 0))
    if ch.get("weapon") in ("라미에르[여명]", "라미에르[황혼]"):
        burn_reduction += 2
    if statuses.pop("흐트러짐", 0):
        lines.append("흐트러짐 소멸")
    fruit_stacks = max(0, int(statuses.get("첫 죄의 과실", 0)))
    if fruit_stacks:
        mental_loss = apply_mental_damage(ch, fruit_stacks, lines, "첫 죄의 과실")
        lines.append(f"첫 죄의 과실: 정신력 -{mental_loss}")
    if int(statuses.get("유혹", 0)) > 0:
        statuses.pop("유혹", None)
        lines.append("유혹: 턴 종료로 소멸")
    if int(statuses.get("이기심", 0)) > 0:
        state = ch.setdefault("weapon_state", {})
        _, active_battle = find_battle_for_character(ch)
        current_round = int((active_battle or {}).get("round", 1))
        applied_round = int(state.get("이기심_적용턴", current_round))
        if current_round > applied_round:
            remaining = int(state.get("이기심_남은턴", 2)) - 1
            if remaining <= 0:
                statuses.pop("이기심", None)
                state.pop("이기심_남은턴", None)
                state.pop("이기심_적용턴", None)
                lines.append("이기심: 효과 소멸")
            else:
                state["이기심_남은턴"] = remaining
    sulfur = max(0, int(statuses.get("유황불", 0)))
    if sulfur:
        actual = apply_status_damage(ch, sulfur, can_stagger=False)
        pull = int(sulfur / 10)
        if pull:
            add_keyword(ch, "흐트선 당김", pull)
        lines.append(f"유황불: 피해 {actual}, 흐트선 {pull}% 당김")
    if int(statuses.get("죽음의 먹잇감", 0)) > 0 and int(state.get("죽음의 먹잇감_대기", 0)) > 0:
        state["죽음의 먹잇감_대기"] = int(state.get("죽음의 먹잇감_대기", 0)) - 1
        lines.append("죽음의 먹잇감: 다음 턴부터 발동 대기")
    elif int(statuses.get("죽음의 먹잇감", 0)) > 0 and (int(ch.get("hp", 0)) <= 10 or int(statuses.get("죄", 0)) >= 66):
        carried_burn = max(0, int(statuses.get("화상", 0)))
        carried_sulfur = max(0, int(statuses.get("유황불", 0)))
        carried_blackflame = max(0, int(statuses.get("흑염", 0)))
        execution_target = ch
        sin_triggered = int(statuses.get("죄", 0)) >= 66 and int(statuses.get("이기심", 0)) > 0
        if sin_triggered:
            _, ch_uid, own_team, _ = fate_team(ch)
            sin_allies = [CHARACTERS[x] for x in own_team if x in CHARACTERS and x != ch_uid and not is_dead(CHARACTERS[x])]
            if sin_allies:
                execution_target = random.choice(sin_allies)
                lines.append(f"이기심: 죄 66 이상으로 발생한 죽음의 먹잇감 피해를 {execution_target['name']}에게 전가")
        actual = apply_status_damage(execution_target, 6666, can_stagger=False)
        lines.append(f"죽음의 먹잇감: {execution_target['name']}에게 고정 피해 {actual}")
        if execution_target is ch and is_dead(ch) and (carried_burn or carried_sulfur or carried_blackflame):
            _, _, _, opponents = fate_team(ch)
            living = [CHARACTERS[x] for x in opponents if x in CHARACTERS and not is_dead(CHARACTERS[x])]
            if living:
                for keyword, total in (("화상", carried_burn), ("유황불", carried_sulfur), ("흑염", carried_blackflame)):
                    if total <= 0:
                        continue
                    base, remainder = divmod(total, len(living))
                    for index, target in enumerate(living):
                        amount = base + (1 if index < remainder else 0)
                        if amount:
                            add_keyword(target, keyword, amount)
                lines.append(
                    f"죽음의 먹잇감: 화상 {carried_burn}, 유황불 {carried_sulfur}, 흑염 {carried_blackflame}을 "
                    f"생존 적 {len(living)}명에게 분배"
                )
        statuses.pop("죽음의 먹잇감", None)
        state.pop("죽음의 먹잇감_대기", None)
    for keyword, stacks in list(statuses.items()):
        if is_dead(ch):
            break
        try:
            stacks = max(0, int(stacks))
        except (TypeError, ValueError):
            # 낙상(落想)의 기법처럼 수치가 아닌 선택형 상태는 턴 종료 감소/소멸 대상이 아닙니다.
            lines.append(f"{keyword}: {stacks} 유지")
            continue
        if stacks <= 0:
            statuses.pop(keyword, None)
            continue
        if keyword == "화상":
            record_field_burn(ch, stacks)
            damage = max(0, stacks - burn_reduction)
            sadness = max(0, int(statuses.get("불확실한 슬픔의 감정", 0)))
            if damage and sadness:
                damage = int(damage * (1 + sadness / 100))
            if ch.get("enemy_preset") != "고치의 과거":
                _, past_battle = find_battle_for_character(ch)
                if past_battle and any(CHARACTERS.get(x, {}).get("enemy_preset") == "고치의 과거" for x in past_battle.get("enemies", [])):
                    current_round = max(1, int(past_battle.get("round", 1)))
                    damage = int(damage * (1 + 2 / current_round))
            actual = apply_status_damage(ch, damage, can_stagger=False)
            lines.append(f"화상 {stacks}스택: 체력 -{actual}" +
                         (f" (불확실한 슬픔의 감정 +{sadness}%)" if sadness else ""))
        elif keyword == "흑염":
            burn_stacks = max(0, int(statuses.get("화상", 0)))
            requested = stacks * burn_stacks
            actual = apply_status_damage(ch, requested, can_stagger=False)
            statuses.pop("흑염", None)
            lines.append(f"흑염 {stacks} × 화상 {burn_stacks}: 체력 -{actual}, 흑염 소멸")
        elif keyword == "흑역사":
            loss = random.randint(1, 6) * stacks
            actual = apply_mental_damage(ch, loss, lines, f"흑역사 {stacks}스택")
            lines.append(f"흑역사 {stacks}: 정신력 -{actual}")
        elif keyword == "공포":
            actual = apply_mental_damage(ch, 3 * stacks, lines, f"공포 {stacks}스택")
            lines.append(f"공포 {stacks}스택: 정신력 -{actual}")
        elif keyword == "붕괴":
            actual = apply_mental_damage(ch, 3 * stacks, lines, f"붕괴 {stacks}스택")
            lines.append(f"붕괴 {stacks}스택: 정신력 -{actual}")
        elif keyword == "오감":
            change = 5 * stacks
            ch["mentality"] = clamp_mentality(ch["mentality"] + change)
            lines.append(f"오감 {stacks}스택: 정신력 +{change}")
        elif keyword == "회전":
            triggered = sum(1 for _ in range(stacks) if chance_hit(30))
            if triggered:
                actual = apply_mental_damage(ch, 5 * triggered, lines, f"회전 {triggered}회")
                lines.append(f"회전: 정신력 -{actual} ({triggered}회 발동)")
        elif keyword == "동상":
            actual = apply_status_damage(ch, 2 * stacks)
            mental = apply_mental_damage(ch, 5 * stacks, lines, f"동상 {stacks}스택")
            lines.append(f"동상 {stacks}스택: 체력 -{actual}, 정신력 -{mental}")
        elif keyword == "내면":
            mental = apply_mental_damage(ch, 3 * stacks, lines, f"내면 {stacks}스택")
            lines.append(f"내면 {stacks}스택: 정신력 -{mental}")
        elif keyword == "수해":
            requested = sum(1 for _ in range(stacks) if chance_hit(50)) * 3
            healed = apply_healing(ch, requested)
            if healed:
                lines.append(f"수해: 체력 +{healed}")
        elif keyword == "방사능":
            damage = stacks * 2
            actual = apply_status_damage(ch, damage)
            lines.append(f"방사능 {stacks}스택: 체력 -{actual}")
        elif keyword == "밀랍 날개":
            cost = stacks * 3
            actual = apply_mental_damage(ch, cost, lines, f"밀랍 날개 {stacks}스택")
            lines.append(f"밀랍 날개 {stacks}스택: 정신력 -{actual}")
        elif keyword == "격정의 마음":
            healed = apply_healing(ch, stacks)
            lines.append(f"격정의 마음 {stacks}: 턴 종료 체력 +{healed}")
        elif keyword == "열정":
            remaining = max(0, stacks - 1)
            if remaining:
                statuses["열정"] = remaining
            else:
                statuses.pop("열정", None)
            lines.append(f"열정: {stacks} → {remaining} (턴 종료 감소)")
        elif keyword == "보호":
            remaining = max(0, stacks - 1)
            if remaining:
                statuses["보호"] = remaining
            else:
                statuses.pop("보호", None)
            lines.append(f"보호: {stacks} → {remaining} (턴 종료 감소)")
        elif keyword == "호흡":
            remaining = max(0, stacks - 1)
            if remaining:
                statuses["호흡"] = remaining
            else:
                statuses.pop("호흡", None)
            lines.append(f"호흡: {stacks} → {remaining} (턴 종료 감소)")

    if ch.get("artifact") == "e.g.o::밀랍날개 - 추락" and int(ch.get("mentality", 0)) < 0:
        deactivate_wax_ego(ch, lines)
    if ch.get("weapon") == "혈겁마도-업(業)" and weapon_effects_enabled(ch):
        if int(ch.get("hp", 0)) <= int(ch.get("max_hp", 100)) * 0.40:
            actual = apply_damage(ch, 2)
            lines.append(f"갈망: 체력 40% 이하, 턴 종료 체력 -{actual}")
    if (ch.get("weapon") == "천살성도-아라야시키"
            and weapon_effects_enabled(ch)
            and int(statuses.get("천살성도", 0)) >= 50):
        statuses["천살성도"] = int(statuses.get("천살성도", 0)) - 50
        if statuses["천살성도"] <= 0:
            statuses.pop("천살성도", None)
        add_keyword(ch, "잔", 1)
        _, uid, _, opposing = fate_team(ch)
        targets = [x for x in opposing if x in CHARACTERS and not is_dead(CHARACTERS[x])]
        skill = load_skills().get("공간참-연")
        if uid and targets and skill:
            target_uid = random.choice(targets)
            rolls, _, omitted = roll_skill(skill, ch.get("mentality", 0), statuses, artifact=ch.get("artifact"))
            power = sum(rolls) + weapon_attack_bonus(ch, skill, lines)
            lines.append(f"공간참-연: {' + '.join(map(str, rolls))} = {power}")
            if omitted:
                lines.append(f"공간참-연: 누락 코인 {omitted}")
            apply_unopposed_hit(ch, CHARACTERS[target_uid], skill, power, lines, "공간참-연")
        else:
            lines.append("공간참-연: 공격할 상대가 없어 발동 취소")
    if weapon_state.pop("test_overload_next_turn", False):
        statuses["과부하"] = 1
        lines.append("과부하: 받는 피해 +2, 합 위력 -3")
    if weapon_state.pop("microchip_next_turn", False):
        statuses["마이크로칩"] = 1
        lines.append("마이크로칩: 다음 턴 테스트 키워드 공격에 추가 피해를 받음")
    if weapon_state.pop("test_discharge_next_turn", False):
        statuses["방전"] = 1
        lines.append("방전: 다음 턴 무기 효과 발동 불가")
    weapon_state["turn_boundary_processing"] = False
    weapon_state["staggered_this_turn"] = False
    if weapon_state.pop("holy_first_turn_protection", False):
        lines.append("십자가 [신성]: 첫 턴 보호 종료 (전투당 1회)")

    for keyword, temporary in state.pop("brick_temporary_statuses", {}).items():
        current = max(0, int(statuses.get(keyword, 0)))
        if isinstance(temporary, dict):
            baseline = max(0, int(temporary.get("baseline", 0)))
            added = max(0, int(temporary.get("added", 0)))
            remaining = max(0, current - added) if current > baseline else current
        else:
            remaining = max(0, current - int(temporary))
        if remaining:
            statuses[keyword] = remaining
        else:
            statuses.pop(keyword, None)
        lines.append(f"모든 것이 들어있는 벽돌: {keyword} 효과 종료")
    if weapon_state.pop("flow_line_notice", False):
        lines.append("흐트러짐선 도달: 행동 불가 및 예약 스킬 취소 처리")
    if ch.get("armor") == "리우 제식 도복":
        turn_start_mentality = weapon_state.pop("mental_at_turn_start", int(ch.get("mentality", 0)))
        current_mentality = int(ch.get("mentality", 0))
        if weapon_state.pop("mental_decreased_this_turn", False) or current_mentality < turn_start_mentality:
            before_recovery = current_mentality
            ch["mentality"] = clamp_mentality(current_mentality + 10)
            recovered = ch["mentality"] - before_recovery
            lines.append(f"리우 방진: 턴 중 정신력 감소 감지, 정신력 +{recovered} ({before_recovery} → {ch['mentality']})")
    else:
        weapon_state.pop("mental_at_turn_start", None)
    return lines


def record_lebatain_burn(ch: dict, amount: int, lines: list[str], source: str) -> None:
    """레바테인이 전투 중 직접 부여한 화상 누적량을 기록하고 봉인을 갱신합니다."""
    if amount <= 0 or ch.get("weapon") != "레바테인" or not weapon_effects_enabled(ch):
        return
    state = ch.setdefault("weapon_state", {})
    total = max(0, int(state.get("레바테인 누적 화상", 0))) + int(amount)
    state["레바테인 누적 화상"] = total
    statuses = ch.setdefault("statuses", {})
    old_stage = 3 if int(statuses.get("레바테인 해방", 0)) else 2 if int(statuses.get("2단계 봉인 해제", 0)) else 1 if int(statuses.get("1단계 봉인 해제", 0)) else 0
    new_stage = 3 if total >= 45 else 2 if total >= 30 else 1 if total >= 15 else 0
    if new_stage > old_stage:
        for key in ("1단계 봉인 해제", "2단계 봉인 해제", "레바테인 해방"):
            statuses.pop(key, None)
        if new_stage == 1:
            add_keyword(ch, "1단계 봉인 해제", 1)
            lines.append(f"레바테인 [봉인 해제]: 누적 화상 {total} — 1단계 봉인 해제")
        elif new_stage == 2:
            add_keyword(ch, "2단계 봉인 해제", 1)
            lines.append(f"레바테인 [봉인 해제]: 누적 화상 {total} — 1단계 제거, 2단계 봉인 해제")
        else:
            add_keyword(ch, "레바테인 해방", 1)
            lines.append(f"레바테인 [해방]: 누적 화상 {total} — 2단계 제거, 레바테인 해방")
    # 누적량은 내부적으로만 추적합니다. 실제 화상 부여는 해당 패시브 호출부에서 한 번만 출력합니다.


def grant_burn(source: dict, target: dict, amount: int, lines: list[str], label: str) -> int:
    """화상을 부여하고, 부여자의 레바테인 누적 화상에 반영합니다."""
    gained = add_keyword(target, "화상", amount)
    record_lebatain_burn(source, gained, lines, label)
    if gained and source.get("artifact") == "마탄":
        blackflame = add_keyword(source, "흑염", 1)
        lines.append(f"마탄 [악마의 화염]: 흑염 +{blackflame}")
    if gained:
        try_first_ego_awakening(target, "burn_gain", lines)
    return gained


def apply_turn_start_effects(uid: str) -> list[str]:
    ch = CHARACTERS[uid]
    if is_dead(ch):
        return []
    statuses = ch.setdefault("statuses", {})
    lines = []
    _, start_battle = find_battle_for_character(ch)
    item_inventory = ch.setdefault("items", {})
    if equipped_ego_gift_is(ch, "C6H12O6"):
        healed = apply_healing(ch, 10)
        if healed:
            lines.append(f"광합성: 체력 +{healed}")
    salt = max(0, int(statuses.get("소금", 0)))
    if salt:
        actual = apply_damage(ch, 2, can_stagger=False)
        remaining = salt - 1
        if remaining:
            statuses["소금"] = remaining
        else:
            statuses.pop("소금", None)
        lines.append(f"소금: 턴 시작 피해 {actual}, 수치 {salt} → {remaining}")
    if ch.get("armor") == "우라노스":
        gained_burn = add_keyword(ch, "화상", 1)
        mental_loss = apply_mental_damage(ch, 3, lines, "우라노스 [방사성 피폭]")
        lines.append(f"우라노스 [방사성 피폭]: 화상 +{gained_burn}, 정신력 -{mental_loss}")
        if start_battle:
            opponents = start_battle.get("enemies", []) if uid in start_battle.get("players", []) else start_battle.get("players", [])
            for opponent_uid in opponents:
                opponent = CHARACTERS.get(opponent_uid)
                if not opponent or is_dead(opponent):
                    continue
                requested_loss = random.randint(1, 3)
                actual_loss = apply_mental_damage(opponent, requested_loss, lines, "우라노스 [거세]")
                if actual_loss:
                    damage = apply_status_damage(opponent, actual_loss, can_stagger=False)
                    lines.append(f"우라노스 [거세]: {opponent['name']} 정신력 -{actual_loss}, 피해 {damage}")
                else:
                    lines.append(f"우라노스 [거세]: {opponent['name']} 정신력 감소 없음")
    if ch.get("enemy_preset") == "벽새" and start_battle:
        bird_state = ch.setdefault("weapon_state", {})
        current_round = int(start_battle.get("round", 1))
        if int(bird_state.get("벽새_기시감_턴", 0)) != current_round:
            everyone = list(dict.fromkeys(start_battle.get("players", []) + start_battle.get("enemies", [])))
            for target_uid in everyone:
                target = CHARACTERS.get(target_uid)
                if target and not is_dead(target):
                    gained = add_keyword(target, "침잠", 2)
                    lines.append(f"기시감: {target.get('name', target_uid)} 침잠 +{gained}")
            bird_state["벽새_기시감_턴"] = current_round
    if (ch.get("armor") == "하얀 트리코튼" and start_battle
            and int(start_battle.get("round", 1)) == 1):
        ch.setdefault("weapon_state", {}).pop("하얀 트리코튼_불굴_발동", None)
    if ch.get("enemy_preset") == "찢긴 아르얀로드" and start_battle:
        current_round = max(1, int(start_battle.get("round", 1)))
        aryan_state = ch.setdefault("weapon_state", {})
        if int(aryan_state.get("아르얀로드_턴시작기록", 0)) == current_round:
            current_round += 1
        aryan_state["아르얀로드_턴시작기록"] = current_round
        opponents = start_battle.get("players", []) if uid in start_battle.get("enemies", []) else start_battle.get("enemies", [])
        doubled = random.random() < min(100, 25 + current_round / 2) / 100
        penalty = current_round * (2 if doubled else 1)
        for opponent_uid in opponents:
            opponent = CHARACTERS.get(opponent_uid)
            if opponent and not is_dead(opponent):
                opponent.setdefault("statuses", {})["운명의 수레바퀴_최댓값확률감소"] = penalty
        lines.append(f"수레바퀴: 모든 적 최댓값 확률 -{penalty}% " + ("(변주 발동)" if doubled else ""))
        if int(statuses.get("운명", 0)) >= 12:
            ch.setdefault("weapon_state", {})["아르얀로드_강제행동"] = "찢긴 아르얀로드 - 운명의 수레바퀴"
            lines.append("은의 바퀴: 운명 12 — 기존 행동을 취소하고 운명의 수레바퀴 예약")
    if ch.get("enemy_preset") == "고치의 과거" and start_battle:
        current_round = max(1, int(start_battle.get("round", 1)))
        if current_round <= 12:
            gained = add_keyword(ch, "과거 얽힘", 1, cap=12)
            if gained:
                lines.append(f"과거로부터 얽힌 실: 과거 얽힘 +{gained} ({int(statuses.get('과거 얽힘', 0))}/13)")
        else:
            gained = add_keyword(ch, "다가오는 미래", 1)
            lines.append(f"과거로부터 얽힌 실: 다가오는 미래 +{gained}")
    if ch.get("artifact") == "쐐기 창날" and weapon_effects_enabled(ch):
        gained = add_keyword(ch, "전장 파악", 1)
        lines.append(f"도시의 사냥꾼: 전장 파악 +{gained}")
    if ch.get("weapon") == "팔레르모식 절삭도" and weapon_effects_enabled(ch) and start_battle:
        owner_state = ch.setdefault("weapon_state", {})
        old_target_uid = owner_state.pop("팔레르모_사냥표적_uid", None)
        if old_target_uid and old_target_uid in CHARACTERS:
            old_marks = CHARACTERS[old_target_uid].setdefault("weapon_state", {}).setdefault("팔레르모_사냥표적_소유자", [])
            if uid in old_marks:
                old_marks.remove(uid)
        opposing_uids = start_battle.get("enemies", []) if uid in start_battle.get("players", []) else start_battle.get("players", [])
        candidates = [target_uid for target_uid in opposing_uids if target_uid in CHARACTERS and not is_dead(CHARACTERS[target_uid])]
        if candidates:
            target_uid = random.choice(candidates)
            target_state = CHARACTERS[target_uid].setdefault("weapon_state", {})
            owners = target_state.setdefault("팔레르모_사냥표적_소유자", [])
            if uid not in owners:
                owners.append(uid)
            owner_state["팔레르모_사냥표적_uid"] = target_uid
            lines.append(f"팔레르모식 절삭도 [사냥]: {CHARACTERS[target_uid]['name']}에게 사냥 표적 부여")
    if ch.get("weapon") == "한쌍의 쐐기" and weapon_effects_enabled(ch):
        gained = add_keyword(ch, "신속", 1)
        lines.append(f"한쌍의 쐐기 [신속한 쐐기]: 신속 +{gained}")
    if ch.get("weapon") == "벤티쿠네오스" and weapon_effects_enabled(ch):
        gained = add_keyword(ch, "원호방어", 1)
        lines.append(f"벤티쿠네오스 [파악]: 원호방어 +{gained}")
    if ch.get("armor") == "하얀 트리코튼":
        _, active_battle = find_battle_for_character(ch)
        if active_battle and int(active_battle.get("round", 1)) == 1:
            activate_tricotton_wedge_formation(ch, lines, empowered=False)
        allies = (active_battle.get("players", []) if uid in active_battle.get("players", []) else active_battle.get("enemies", [])) if active_battle else []
        staggered_allies = [ally_uid for ally_uid in allies if ally_uid != uid and ally_uid in CHARACTERS and (int(CHARACTERS[ally_uid].setdefault("statuses", {}).get("흐트러짐", 0)) > 0 or CHARACTERS[ally_uid].setdefault("weapon_state", {}).get("staggered_this_turn") or CHARACTERS[ally_uid].setdefault("weapon_state", {}).get("staggered_next_turn"))]
        if staggered_allies:
            gained = add_keyword(ch, "원호방어", 2)
            lines.append(f"쐐기 원호: 흐트러진 아군 감지 — 원호방어 +{gained}")
    if ch.get("enemy_preset") == "지난 날의 침낭":
        state = ch.setdefault("weapon_state", {})
        if not state.get("침낭_전투시작패시브"):
            _, active_battle = find_battle_for_character(ch)
            if active_battle:
                everyone = list(dict.fromkeys(active_battle.get("players", []) + active_battle.get("enemies", [])))
                for target_uid in everyone:
                    target = CHARACTERS.get(target_uid)
                    if target and not is_dead(target):
                        gained = add_keyword(target, "호흡", 2)
                        lines.append(f"가급적인 호흡: {target.get('name', target_uid)} 호흡 +{gained}")
                state["침낭_전투시작패시브"] = True
    # 천살성도는 턴마다 최대 20만 획득할 수 있습니다.
    ch.setdefault("weapon_state", {})["천살성도_이번턴획득량"] = 0
    # 연장 근로는 턴 시작 시 피로 10을 얻고 즉시 소멸합니다.
    overtime = max(0, int(statuses.pop("연장 근로", 0)))
    if overtime:
        gained_fatigue = add_keyword(ch, "피로", 10 * overtime, lines=lines)
        lines.append(f"연장 근로: 피로 +{gained_fatigue}, 연장 근로 소멸")

    weapon_state = ch.setdefault("weapon_state", {})
    start_timers = weapon_state.get("turn_start_timers", [])
    remaining_start_timers = []
    for timer in start_timers:
        if int(timer.get("remaining", 0)) > 0:
            status_name = str(timer.get("status", ""))
            amount = max(0, int(timer.get("amount", 0)))
            if status_name and amount:
                gained = add_keyword(ch, status_name, amount, lines=lines)
                lines.append(f"{timer.get('label', '지속 아이템')}: {status_name} +{gained}")
            timer["remaining"] = int(timer.get("remaining", 0)) - 1
        if int(timer.get("remaining", 0)) > 0:
            remaining_start_timers.append(timer)
    weapon_state["turn_start_timers"] = remaining_start_timers
    if ch.get("enemy_preset") == "노동과 헌신":
        fatigue = max(0, int(statuses.get("피로", 0)))
        if fatigue >= 15:
            _, active_battle = find_battle_for_character(ch)
            if active_battle:
                queued = active_battle.setdefault("queues", {}).setdefault(uid, [])
                if not any(a.get("skill") == "노동과 헌신 - 사직서 던지기" for a in queued):
                    opposing = active_battle.get("players", []) if uid in active_battle.get("enemies", []) else active_battle.get("enemies", [])
                    living = [x for x in opposing if x in CHARACTERS and not is_dead(CHARACTERS[x])]
                    if living:
                        queued.append({"skill": "노동과 헌신 - 사직서 던지기", "target_uid": random.choice(living), "enemy_ai": True})
                        lines.append("만성 피로: 사직서 던지기 추가 사용 예약")
    if equipped_ego_gift_is(ch, "비자유노동"):
        state = ch.setdefault("weapon_state", {})
        state["비자유노동_윤허되지_않은_사직_합보정"] = 0
        if int(ch.get("hp", 0)) * 2 >= max(1, int(ch.get("max_hp", 100))):
            actual = apply_damage(ch, 10, can_stagger=False)
            state["비자유노동_윤허되지_않은_사직_합보정"] = int(state.get("비자유노동_윤허되지_않은_사직_합보정", 0)) + 1
            lines.append(f"비자유노동 [윤허되지 않은 사직]: 체력 -{actual}, 합 위력 +1")
        else:
            state["비자유노동_윤허되지_않은_사직_합보정"] = 0
    if ch.get("enemy_preset") in ("붉은 두건의 용병", "커다랗고 나쁠 늑대"):
        ch["mentality"] = 30
    if ch.get("enemy_preset") == "그리운 얼굴의 죽음":
        _, active_battle = find_battle_for_character(ch)
        if active_battle:
            opposing = active_battle.get("players", []) if uid in active_battle.get("enemies", []) else active_battle.get("enemies", [])
            living = [x for x in opposing if x in CHARACTERS and not is_dead(CHARACTERS[x])]
            selected = random.sample(living, random.randint(0, min(5, len(living)))) if living else []
            for target_uid in selected:
                add_keyword(CHARACTERS[target_uid], "그리움", 1)
                lines.append(f"그리운 나날: {CHARACTERS[target_uid]['name']}에게 그리움 +1")
    if ch.get("enemy_preset") == "지혜의 뱀":
        base_clash = weapon_state.setdefault("지혜의 뱀_기본합설정", copy.deepcopy(ch.get("clash_settings", {"coins": 1, "coin_value": 15, "power_bonus": 0})))
        extra = random.randint(0, 4)
        ch["clash_settings"] = {"coins": max(1, int(base_clash.get("coins", 1)) + extra), "coin_value": max(0, int(base_clash.get("coin_value", 15)) - int(extra * 3.5)), "power_bonus": int(base_clash.get("power_bonus", 0))}
        lines.append(f"간교함: 합 코인 +{extra}, 코인값 -{int(extra * 3.5)}")
        _, active_battle = find_battle_for_character(ch)
        if active_battle:
            opponents = active_battle.get("players", []) if uid in active_battle.get("enemies", []) else active_battle.get("enemies", [])
            living = [x for x in opponents if x in CHARACTERS and not is_dead(CHARACTERS[x])]
            if living:
                chosen = random.choice(living)
                add_keyword(CHARACTERS[chosen], "유혹", 1, cap=1)
                CHARACTERS[chosen]["cost"] = max(int(CHARACTERS[chosen].get("cost", 0)), int(CHARACTERS[chosen].get("max_cost", 10)))
                lines.append(f"뱀의 유혹: {CHARACTERS[chosen]['name']}에게 유혹 부여, 코스트 최댓값 고정")
            total_fruit = sum(max(0, int(CHARACTERS[x].setdefault("statuses", {}).get("첫 죄의 과실", 0))) for x in active_battle.get("players", []) + active_battle.get("enemies", []) if x in CHARACTERS)
            for x in living:
                add_keyword(CHARACTERS[x], "죄", 1 + total_fruit)
            if living:
                lines.append(f"대죄: 모든 적에게 죄 +{1 + total_fruit}")
    if ch.get("enemy_preset") == "응룡":
        pending = int(weapon_state.pop("응룡_pending_maehwacheom", 0))
        if pending:
            weapon_state["응룡_maehwacheom"] = min(3, int(weapon_state.get("응룡_maehwacheom", 0)) + pending)
            lines.append(f"용지첨: 매화첨 +{pending}")
        vulnerable = int(weapon_state.pop("응룡_vulnerable_next", 0))
        if vulnerable:
            add_keyword(ch, "취약", vulnerable, lines=lines)
            lines.append(f"용루성도: 취약 +{vulnerable}")
        ch["mentality"] = 15
    for delayed in weapon_state.pop("next_turn_statuses", []):
        delayed_name = str(delayed.get("name", ""))
        delayed_amount = max(0, int(delayed.get("amount", 1)))
        if delayed_name and delayed_amount:
            add_keyword(ch, delayed_name, delayed_amount, lines=lines)
            lines.append(f"예약 효과: {delayed_name} +{delayed_amount}")
    _, active_battle = find_battle_for_character(ch)
    theater_expiry = int(weapon_state.get("신체관극 만료 라운드", 0))
    if theater_expiry and active_battle and int(active_battle.get("round", 1)) >= theater_expiry:
        statuses.pop("신체관극", None)
        weapon_state.pop("신체관극 만료 라운드", None)
        lines.append("신체관극 효과 종료")
    if int(statuses.get("유혹", 0)) > 0:
        ch["cost"] = max(int(ch.get("cost", 0)), int(ch.get("max_cost", 10)))
        lines.append("유혹: 이번 턴 코스트 최댓값 고정")
    weapon_state["mental_at_turn_start"] = int(ch.get("mentality", 0))
    weapon_state["mental_decreased_this_turn"] = False
    if ch.get("artifact") in ("이카루스", "e.g.o::밀랍날개 - 추락"):
        _, active_battle = find_battle_for_character(ch)
        if active_battle:
            uid = next((member_uid for member_uid in active_battle.get("players", []) + active_battle.get("enemies", [])
                        if CHARACTERS.get(member_uid) is ch), None)
            if uid:
                activate_burning_field(active_battle, uid)
    if ch.get("artifact") == "이카루스" and int(ch.get("mentality", 0)) >= 20 and not ego_is_active(ch):
        weapon_state["wax_ego_previous_equipment"] = {
            "weapon": ch.get("weapon"), "armor": ch.get("armor"), "artifact": ch.get("artifact")
        }
        ch["weapon"] = "e.g.o::밀랍날개 - 이글거리는 검"
        ch["armor"] = "e.g.o::밀랍날개 - 깃털방패"
        ch["artifact"] = "e.g.o::밀랍날개 - 추락"
        ch["ego_state"] = {"name": "밀랍날개", "permanent": True, "clash_bonus": 0, "mental_drain": 0}
        ch["ego_awakened_name"] = "밀랍날개"
        _, active_battle = find_battle_for_character(ch)
        if active_battle:
            uid = next(member_uid for member_uid in active_battle.get("players", []) + active_battle.get("enemies", [])
                       if CHARACTERS.get(member_uid) is ch)
            activate_burning_field(active_battle, uid)
        lines.append("이카루스 [밀랍날개]: 정신력 20 이상 — E.G.O 개화, 전용 장비 장착")
    if equipped_ego_gift_is(ch, "그리움"):
        actual = apply_mental_damage(ch, 10, lines, "아릿함")
        lines.append(f"아릿함: 정신력 -{actual}")
    if ch.get("artifact") == "따뜻한 바다 사진":
        before = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before + 2)
        lines.append("따뜻한 바다 사진 [늦여름]: 정신력 +{}".format(ch["mentality"] - before))
    if ch.get("artifact") == "작은 소망":
        if chance_hit(40):
            weapon_state["small_wish_bonus_next_cost"] = True
            lines.append("작은 소망 [소망]: 40% 발동 — 이번 턴 코스트 +1")
        else:
            weapon_state.pop("small_wish_bonus_next_cost", None)
            lines.append("작은 소망 [소망]: 발동하지 않음 (40%)")
    try_first_ego_awakening(ch, "turn_start", lines)
    if ch.get("weapon") == "제독살검(提督殺劍)" and weapon_effects_enabled(ch):
        if chance_hit(50):
            weapon_state["je_dok_sword_dance_pending"] = True
            lines.append("제독살검 [칼에 취한 채 내딛는 걸음]: 칼춤 사용 기회 발생 (50%)")
        else:
            weapon_state.pop("je_dok_sword_dance_pending", None)
            lines.append("제독살검 [칼에 취한 채 내딛는 걸음]: 칼춤 미발동 (50%)")
    if ch.get("weapon") == "레바테인" and weapon_effects_enabled(ch):
        stage = 3 if int(statuses.get("레바테인 해방", 0)) else 2 if int(statuses.get("2단계 봉인 해제", 0)) else 1 if int(statuses.get("1단계 봉인 해제", 0)) else 0
        burn = 1 + (1 if stage in (1, 2) else 2 if stage == 3 else 0)
        gained = grant_burn(ch, ch, burn, lines, "뜨겁게 타오르는 검")
        lines.append(f"레바테인 [뜨겁게 타오르는 검]: 자신에게 화상 {gained} 부여")
    if weapon_effects_enabled(ch) and ch.get("weapon") == "무리의 주먹(Replica)":
        max_hp = max(1, int(ch.get("max_hp", 100)))
        drain = max(1, (max_hp * 2) // 100)
        actual = apply_damage(ch, drain, can_stagger=False)
        lines.append(f"무리의 주먹 [허락되지 않은 힘]: 체력 -{actual} (최대 체력의 2%)")
    if weapon_effects_enabled(ch) and ch.get("weapon") == "심검(心劍)":
        before = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before + 3)
        lines.append(f"심검 [일청정념]: 정신력 +{ch['mentality'] - before}")
    if ch.get("weapon") == "금강초롱" and weapon_effects_enabled(ch):
        _, _, _, opposing = fate_team(ch)
        candidates = [target_uid for target_uid in opposing if not is_dead(CHARACTERS[target_uid])]
        if candidates and chance_hit(20):
            target_uid = random.choice(candidates)
            target_state = CHARACTERS[target_uid].setdefault("weapon_state", {})
            sources = target_state.setdefault("금강초롱 매혹 출처", [])
            if uid not in sources:
                sources.append(uid)
            lines.append(f"금강초롱 [매혹]: {CHARACTERS[target_uid]['name']}에게 매혹 부여 (20%)")
        else:
            lines.append("금강초롱 [매혹]: 발동하지 않음 (20%)")
    if ch.get("weapon") == "천살성도-아라야시키":
        if int(statuses.get("시간 결손", 0)) > 0:
            removed = int(statuses.pop("시간 결손", 0))
            gained = add_keyword(ch, "시간 얽힘", removed)
            lines.append(f"시간 동화: 시간 결손 {removed} 제거, 시간 얽힘 +{gained}")
        _, _, _, opposing = fate_team(ch)
        candidates = [x for x in opposing if not is_dead(CHARACTERS[x])]
        if candidates:
            target_uid = random.choice(candidates)
            add_keyword(CHARACTERS[target_uid], "잔상보", 1)
            lines.append(f"필연: {CHARACTERS[target_uid]['name']}에게 잔상보 부여")
    if ch.get("armor") == "하얀 베일" and int(statuses.get("시간 결손", 0)) > 0:
        actual = apply_mental_damage(ch, 5, lines, "하얀 베일")
        lines.append(f"시간 결손: 정신력 -{actual}")
    if int(statuses.get("시간 얽힘", 0)) > 0:
        before = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before + 5)
        lines.append(f"시간 얽힘: 정신력 +{ch['mentality'] - before}")
    if ch.get("armor") == "미끼 초롱" and int(statuses.get("도발", 0)) > 0:
        gained_bait = add_keyword(ch, "미끼")
        lines.append(f"미끼 초롱 [낚시]: 미끼 {gained_bait} 획득")
    ego_state = ch.get("ego_state", {})
    if ego_is_active(ch) and int(ego_state.get("turns", 0)) > 0:
        drain = int(ego_state.get("mental_drain", 0))
        before = int(ch.get("mentality", 0))
        actual_drain = apply_mental_damage(ch, drain, lines, "E.G.O 유지")
        if int(ch.setdefault("statuses", {}).get("자의식", 0)) > 0:
            lines.append(f"E.G.O 유지: 정신력 감소 {drain}를 침잠으로 변환")
        else:
            lines.append(f"E.G.O 유지: 정신력 {before} → {ch['mentality']} (-{actual_drain})")
        ego_state["turns"] = int(ego_state["turns"]) - 1
        if ego_state["turns"] <= 0:
            end_character_ego(ch, lines)
    if ch.get("enemy_passive") == "envy":
        before = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before + 5)
        lines.append(f"질투심: 정신력 +{ch['mentality'] - before}")
    if ch.get("artifact") == "저주의 부적":
        ch["mentality"] = clamp_mentality(int(ch.get("mentality", 0)) - 2)
        lines.append(f"저주의 부적: 매 턴 정신력 -2 → {ch['mentality']}")
    if ch.get("artifact") == "당신의 이름은?":
        before = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before - 2)
        lines.append(f"흐려지는 정체성: 매 턴 정신력 -{before - ch['mentality']} → {ch['mentality']}")
    pending_swap = weapon_state.pop("pandolligi_swap_uid", None)
    if pending_swap in CHARACTERS and not is_dead(CHARACTERS[pending_swap]):
        opponent = CHARACTERS[pending_swap]
        own_mental = int(ch.get("mentality", 0))
        opponent_mental = int(opponent.get("mentality", 0))
        ch["mentality"] = clamp_mentality(opponent_mental)
        opponent["mentality"] = clamp_mentality(own_mental)
        lines.append(f"판돌리기 [정신력 교체]: {opponent['name']}와 정신력을 교체 ({own_mental} ↔ {opponent_mental})")
    elif pending_swap:
        lines.append("판돌리기 [정신력 교체]: 상대가 전투 불능이라 효과 취소")
    if weapon_state.pop("pandolligi_disable_next_turn", False):
        statuses["행동불가"] = 1
        lines.append("판돌리기: 다음 턴 행동불가")

    if weapon_state.pop("test_overload_next_turn", False):
        statuses["과부하"] = 1
        lines.append("과부하: 받는 피해 +2, 합 위력 -3 (다음 턴)")
    if ch.get("weapon") == "요자쿠라" and chance_hit(80):
        gained_card = random.choice(HAND_CARD_KEYWORDS)
        add_keyword(ch, gained_card, lines=lines)
        lines.append(f"요자쿠라 [밑장]: {gained_card} 1 획득 (80%)")
    if has_equipped_gear(ch, "카두세우스"):
        owned_skills = ch.get("skills", [])
        temporary_skills = ch.get("temporary_skills", [])
        furioso_available = "Furioso-Replica" in owned_skills or "Furioso-Replica" in temporary_skills
        selected = (
            "Furioso-Replica" if furioso_available
            else random.choice(owned_skills) if owned_skills
            else None
        )
        weapon_state["directive_marked_skill"] = selected
        if selected:
            lines.append(f"카두세우스 [지령]: {selected}")
    else:
        weapon_state.pop("directive_marked_skill", None)
    if ch.get("artifact") == "e.g.o::밀랍날개 - 추락" and int(ch.get("mentality", 0)) < 0:
        deactivate_wax_ego(ch, lines)
    wax = int(statuses.get("밀랍 날개", 0))
    if wax > 0 and int(ch.get("mentality", 0)) < 0:
        gain = wax * 3
        ch["mentality"] = clamp_mentality(ch["mentality"] + gain)
        statuses.pop("밀랍 날개", None)
        lines.append(f"밀랍 날개: 정신력 +{gain}, 밀랍 날개 {wax}스택 소모")
    if ch.get("armor") == "생체 적응형 자가 호흡 산소 포집 반 자율 동적형 갈고리 의수 - 트루디스(trŭdis)":
        add_keyword(ch, "호흡", 2)
        lines.append(f"생체 호흡: 호흡 +2 ({int(statuses.get('호흡', 0))})")
    if ch.get("weapon") == "혈겁마도-업(業)" and ch["hp"] <= int(ch.get("max_hp", 100)) * 0.40:
        statuses["갈망"] = 1
    if ch.get("weapon") == "물병":
        healed = min(3, max(0, int(ch.get("max_hp", 100)) - int(ch.get("hp", 0))))
        ch["hp"] = int(ch.get("hp", 0)) + healed
        lines.append(f"물 마시기: 체력 +{healed}")
    if ch.get("weapon") == "물?병":
        opposing_team = []
        for battle in ACTIVE_BATTLES.values():
            if uid in battle.get("players", []):
                opposing_team = battle.get("enemies", [])
                break
            if uid in battle.get("enemies", []):
                opposing_team = battle.get("players", [])
                break
        targets = [CHARACTERS[target_uid] for target_uid in opposing_team if not is_dead(CHARACTERS[target_uid])]
        if targets:
            target = random.choice(targets)
            actual = apply_damage(target, 6)
            effect = f"물 끼얹기: {target['name']} 체력 -{actual}"
            if chance_hit(50):
                add_keyword(target, "둔화")
                effect += " / 둔화 1 부여 (50%)"
            else:
                effect += " / 둔화 부여 실패 (50%)"
            lines.append(effect)
        gained = random.randint(1, 9)
        add_keyword(ch, "금단증상", gained)
        total_withdrawal = int(statuses.get("금단증상", 0))
        lines.append(f"수상한 액체: 금단증상 +{gained} ({total_withdrawal})")
        if total_withdrawal >= 100:
            ch["hp"] = 0
            _, _, own_team, _ = fate_team(ch)
            for ally_uid in own_team:
                ally = CHARACTERS.get(ally_uid)
                if ally is not None and ally is not ch:
                    try_first_ego_awakening(ally, "ally_death", lines)
            lines.append("금단증상 100 도달: 즉사")
    if ch.get("armor") == "도깨비팔":
        bonus = random.randint(1, 2)
        ch.setdefault("weapon_state", {})["turn_power_bonus"] = bonus
        lines.append(f"추력: 이번 턴 위력 +{bonus}")
    evasion_bonus = int(weapon_state.pop("next_turn_evasion_bonus", 0))
    if evasion_bonus:
        weapon_state["turn_evasion_bonus"] = evasion_bonus
        lines.append(f"향우격적세: 회피 위력 +{evasion_bonus} (이번 턴)")
    if ch.get("weapon") == "원죄" and weapon_effects_enabled(ch):
        max_hp = max(1, int(ch.get("max_hp", 100)))
        guilt = max(0, int(statuses.get("죄악감", 0)))
        if int(ch.get("hp", 0)) * 2 <= max_hp and guilt >= 7:
            _, active_battle = find_battle_for_character(ch)
            if active_battle and add_temporary_skill(ch, "단악(斷惡)", active_battle):
                lines.append("원죄 [고해]: 체력 50% 이하 및 죄악감 7 이상 — 단악을 이번 턴 임시 스킬 슬롯에 추가")
    return lines


def load_enemy_presets() -> dict:
    if not ENEMY_PRESET_FILE.exists():
        return {}
    try:
        data = json.loads(_read_utf8(ENEMY_PRESET_FILE))
        if not isinstance(data, dict):
            raise ValueError("최상위 데이터가 객체가 아닙니다.")
        enemies = data.get("enemies", {})
        if not isinstance(enemies, dict):
            raise ValueError("'enemies'가 객체가 아닙니다.")
        # 잘못된 null/비객체 프리셋 하나가 전체 턴 진행을 중단시키지 않도록 제외
        return {
            name: preset for name, preset in enemies.items()
            if isinstance(preset, dict)
        }
    except (json.JSONDecodeError, OSError, ValueError):
        print("enemy_presets.json 형식 오류 - 적 프리셋을 불러오지 못했습니다.")
        return {}


EGO_SKILL_LINES = {
    "밀랍날개": [
        "서글픈 노을: 2코인/코인값 +5 [성질:베기] [화상 8 부여] [사용 시 정신력 +10] [정신력 25 이상일 시 합 최종위력 +1] [5]",
        "깃털 방패: 2코인/코인값 +5 [성질:베기] [화상 6 부여] [사용 시 보호 2 획득, 대상에게 화상이 있을 시 보호 추가 +2] [5]",
        "이글거리는 검: 3코인/코인값 +4 [성질:베기] [파괴불가코인] [파괴되지 않고 적중 시 화상 10, 불확실한 슬픔의 감정 3 부여] [정신력 25 이상일 시 가중치 +1, 30 이상일 시 +2] [5]",
        "맹렬한 돌진: 1코인/코인값 +7 [성질:타격] [앞면 적중 시 코인 수 +1 (최대 2)] [화상 (코인 수×4), 불확실한 슬픔의 감정 (코인 수×2) 부여] [5]",
        "타오르는 일격: 1코인/코인값 +30 [성질:베기] [파괴불가코인] [정신력 15 이상이면 피해량 +50%, 25 이상이면 +100%] [화상 5+(격정의 마음/2) 부여, 파괴되지 않고 적중 시 화상 2회 발동] [정신력을 최대 5 소모하여 격정의 마음 획득] [5]",
        "작열하는 열망: 2코인/코인값 +16 [성질:베기] [파괴불가코인] [정신력 15 이상이면 피해량 +50%, 25 이상이면 +100%] [화상 10 부여, 파괴되지 않고 적중 시 화상 3회 발동] [정신력을 최대 10 소모하여 격정의 마음 획득] [격정의 마음 최대 20 소모하여 최종위력 +(소모량/4)] [5]",
    ],
    "만년빙괴": [
        "서리쇄도: 4코인/코인값+4 [성질:마법/빙결] [상대에게 서리 2 부여] [상대에게 침잠 2 부여] [5]",
        "만년설: 3코인/코인값+6 [성질:마법/빙결] [상대의 서리 2당 위력 +2] [5]",
        "빙괴낙하: 2코인/코인값+10 [성질:마법/빙결] [상대에게 침잠 2 부여] [5]",
        "절대영도: 1코인/코인값+2 [성질:마법/빙결] [상대에게 동상 부여] [5]",
    ],
    "자의선풍": [
        "수월풍가: 5코인/코인값+5 [성질:seotive] [자신에게 호흡 3 부여] [파괴불가코인] [5]",
        "열원차단: 4코인/코인값+3 [성질:seotive] [자신에게 자의식 부여] [5]",
        "연쇄선신: 2코인/코인값+9 [성질:seotive] [상대에게 둔화 부여] [5]",
        "강호낭만: 2코인/코인값+8 [성질:seotive] [자신의 침잠 1당 위력 +1] [5]",
    ],
    "집행권고": [
        "심판선고: 1코인/코인값+2 [성질:집행] [상대에게 재판 부여] [5]",
        "재판진행: 3코인/코인값+5 [성질:집행] [상대에게 재판이 있을 경우 징역, 벌금, 사형 중 하나로 변경] [징역: 받는 위력 +1, 주는 위력 -5] [벌금: 받는 위력 +5, 주는 위력 -1] [사형: 받는 위력 +10, 주는 위력 -5] [5]",
        "죄형집행: 6코인/코인값+0 [성질:집행] [상대에게 징역, 벌금이 있다면 코인값 +5] [상대의 징역, 벌금을 제거] [5]",
        "사형집행: 1코인/코인값+0 [성질:집행] [상대에게 사형이 있다면 최종위력 +50] [상대의 사형을 제거] [5]",
    ],
    "나침반극": [
        "탐험시작: 4코인/코인값+4 [성질:모험] [자신에게 열정 5 부여] [5]",
        "휴식시간: 아군 전체의 정신력/체력 +10 [성질:모험] [5]",
        "역경돌파: 5코인/코인값+4 [성질:모험] [5]",
        "보물탐색: 4코인/코인값+3 [성질:모험] [자신에게 보물 부여] [5]",
    ],
}

EGO_CORROSION_LINES = {
    "만년빙괴": "영겁빙쇄: 3코인/코인값+5 [성질:마법/빙결] [상대에게 서리 3 부여] [전체 범위, 피아식별불가] [파괴불가코인] [0]",
    "자의선풍": "과의식증: 5코인/코인값+4 [성질:seotive] [상대에게 내면 부여] [전체 범위, 피아식별불가] [파괴불가코인] [0]",
    "집행권고": "무죄부정: 5코인/코인값+5 [성질:집행] [상대에게 유죄 부여] [전체 범위, 피아식별불가] [파괴불가코인] [0]",
    "나침반극": "절체절명: 7코인/코인값+3 [성질:모험] [상대에게 위기 부여] [전체 범위, 피아식별불가] [파괴불가코인] [0]",
}


def ego_skill_lines_for(ch: dict) -> list[str]:
    lines = list(EGO_SKILL_LINES.get(ch.get("ego_state", {}).get("name"), []))
    if ch.get("artifact") != "e.g.o::밀랍날개 - 추락":
        lines = [line for line in lines if parse_skill(line)["name"] != "활공"]
    return lines


def ego_skill_names(ch: dict) -> list[str]:
    return [parse_skill(line)["name"] for line in ego_skill_lines_for(ch)]


def load_skills() -> dict:
    """skills.json -> {스킬 이름: 파싱된 스킬}. 호출할 때마다 읽으므로 봇을 끄지 않고 수정 가능."""
    if not SKILL_FILE.exists():
        _atomic_write(SKILL_FILE, DEFAULT_SKILLS)
    try:
        data = json.loads(_read_utf8(SKILL_FILE))
        lines = data.get("skills", []) if isinstance(data, dict) else []
        if not isinstance(lines, list):
            lines = []
        if not lines:
            lines = DEFAULT_SKILLS["skills"]
    except (json.JSONDecodeError, OSError):
        print("skills.json 형식 오류 - 기본 목록을 사용합니다.")
        lines = DEFAULT_SKILLS["skills"]

    curse_skills = [
        "테스트::마이크로: 3코인 / 코인값 +6 [성질:타격] [마이크로칩 부여] [무기 필요] [6] {2급}",
        "테스트:오버클럭: 4코인 / 코인값 +5 [성질:베기] [합 치기 전, 오버클럭으로 돌입] [받는 위력 +2, 합 위력 +2] [테스트 키워드 무기 사용 시 받는 위력 +5, 합 위력 +3] [사용 턴 종료 시 다음 턴 과부하] [7] {2급}",
        "테스트::최종 버전: 4코인 / 코인값 +8 [성질:베기] [테스트 키워드 무기 사용 시 체력 60% 미만이면 최종 위력 +2, 정신력 -5] [합 패배 시 다음 턴 과부하] [무기 필요] [파괴불가코인] [8] {1급}",
        "저주못: 4코인/코인값 +3 [성질:타격] [자신의 정신력 -5] [저주] [5] {3급}",
        "저주세례: 6코인/코인값 +3 [성질:타격] [자신의 받는 피해량 +1, 자신의 주는 피해량 -1] [저주] [6] {2급}",
        "저주폭주: 3코인/코인값 +9 [성질:타격] [자신의 체력 -5, 정신력 -5, 받는 피해량 +2] [저주] [8] {1급}",
    ]
    for curse_skill in curse_skills:
        try:
            curse_name = parse_skill(curse_skill)["name"]
        except ValueError:
            continue
        # 테스트::처럼 이름 자체에 콜론이 들어가는 스킬도 전체 이름으로 중복 여부를 확인합니다.
        existing_names = set()
        for existing_line in lines:
            try:
                existing_names.add(parse_skill(str(existing_line))["name"])
            except ValueError:
                continue
        if curse_name not in existing_names:
            lines.append(curse_skill)
    existing_skill_names = set()
    for existing_line in lines:
        try:
            existing_skill_names.add(parse_skill(str(existing_line))["name"])
        except ValueError:
            continue
    for ego_name, ego_lines in EGO_SKILL_LINES.items():
        for ego_line in ego_lines:
            ego_skill_name = parse_skill(ego_line)["name"]
            if ego_name == "밀랍날개" and ego_skill_name == "타오르는 일격":
                continue
            if ego_skill_name not in existing_skill_names:
                lines.append(ego_line)
                existing_skill_names.add(ego_skill_name)
    for corrosion_line in EGO_CORROSION_LINES.values():
        corrosion_name = parse_skill(corrosion_line)["name"]
        if corrosion_name not in existing_skill_names:
            lines.append(corrosion_line)
            existing_skill_names.add(corrosion_name)

    skills = {}
    for line in lines:
        try:
            skill = parse_skill(str(line))
        except ValueError as e:
            print(f"skills.json 스킬 건너뜀: {line!r} ({e})")
            continue
        skills[skill["name"]] = skill

    # 적 전용 스킬은 이름 충돌을 막기 위해 '적 이름 - 스킬명'으로 등록합니다.
    for preset_name, preset in load_enemy_presets().items():
        for entry in preset.get("skills", []):
            if isinstance(entry, str):
                entry = {"line": entry}
            line = str(entry.get("line", ""))
            try:
                skill = parse_skill(line)
            except ValueError as e:
                print(f"적 스킬 건너뜀: {line!r} ({e})")
                continue
            skill["enemy_preset"] = preset_name
            if preset_name in ("소지 아비 마리", "응룡", "지혜의 뱀", "그리운 얼굴의 죽음", "붉은 두건의 용병", "커다랗고 나쁠 늑대", "지난 날의 침낭", "고치의 과거", "찢긴 아르얀로드", "케미컬") and " - " in skill["name"]:
                skill["base_name"] = skill["name"].split(" - ", 1)[1]
            skill["allow_negative_coin_value"] = True
            skill["enemy_effects"] = copy.deepcopy(entry.get("effects", []))
            skill["special_effects"] = copy.deepcopy([e.get("special") for e in entry.get("effects", []) if e.get("special")])
            if "reunion" in skill["special_effects"]:
                skill["always_max"] = True
                skill["ignore_external_power_modifiers"] = True
            if entry.get("defense"):
                skill["defense"].update(entry["defense"])
            for effect in skill["enemy_effects"]:
                if effect.get("trigger") == "received_hit" and effect.get("stat") == "mentality":
                    skill["defense"]["counter_mental_damage"] = max(
                        int(skill["defense"].get("counter_mental_damage", 0)),
                        abs(int(effect.get("amount", 0))),
                    )
            skill["repeatable"] = bool(entry.get("repeatable", False))
            skills[skill["name"]] = skill
    return skills


# ==================================
# 공용 헬퍼
# ==================================

def clip(text: str, limit: int = 1024) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def is_server_admin(interaction: discord.Interaction) -> bool:
    """관리자 전용 명령어의 실행 권한을 서버 측에서도 확인합니다."""
    permissions = getattr(interaction.user, "guild_permissions", None)
    return bool(interaction.guild and permissions and permissions.administrator)


def can_manage(interaction: discord.Interaction, uid: str) -> bool:
    """본인 캐릭터이거나, 서버 관리 권한이 있는 사람만 조작 가능"""
    if str(interaction.user.id) == uid:
        return True
    perms = getattr(interaction.user, "guild_permissions", None)
    return bool(perms and perms.manage_guild)


async def reply_error(interaction: discord.Interaction, message: str):
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


def build_sheet_embed(uid: str) -> discord.Embed:
    ch = CHARACTERS[uid]
    embed = discord.Embed(title=f"⏳ 시공록 — {ch['name']}", color=discord.Color.blurple())

    embed.add_field(name="체력", value=f"`{max(0, int(ch['hp']))} / {max(1, int(ch.get('max_hp', 100)))}`" + (" (사망)" if is_dead(ch) else ""), inline=True)
    embed.add_field(name="정신력", value=f"`{clamp_mentality(ch['mentality']):+d} / 30`", inline=True)
    embed.add_field(name="코스트", value=f"`{ch['cost']} / {ch.get('max_cost', 10)}`", inline=True)

    weapon_label = (
        f"**{ch['weapon']}**"
        if ch.get("weapon") == "무리의 주먹(Replica)"
        else ch["weapon"] or "없음"
    )
    if ch.get("weapon") in WEAPON_DURABILITY_MAX:
        durability = get_weapon_durability(ch, ch["weapon"])
        weapon_label += f"\n{'체력' if ch.get('weapon') in ('티비아', '파시아') else '내구도'}: {durability['hp']} / {durability['max_hp']}"
    embed.add_field(name="무기", value=weapon_label, inline=True)
    embed.add_field(name="방어구", value=ch["armor"] or "없음", inline=True)
    embed.add_field(name="아티팩트", value=ch["artifact"] or "없음", inline=True)
    embed.add_field(name="체력 에고기프트", value=ch.get("ego_gift_hp") or "없음", inline=True)
    embed.add_field(name="합 위력 에고기프트", value=ch.get("ego_gift_clash") or "없음", inline=True)
    clash = ch.get("clash_settings", {})
    embed.add_field(
        name="합 설정",
        value=(
            f"코인 개수: {int(clash.get('coins', 6))}\n"
            f"코인 위력: {int(clash.get('coin_value', 1))}\n"
            f"합 위력 보정: {int(clash.get('power_bonus', 0)):+d}"
        ),
        inline=True,
    )

    embed.add_field(
        name="아이템",
        value=clip("\n".join(
            f"• {k}" if item_is_non_stackable(k) else f"• {k} ×{v}"
            for k, v in ch["items"].items() if int(v) > 0
        ) or "없음"),
        inline=False,
    )
    embed.add_field(
        name="재화",
        value=clip("\n".join(f"• {k} ×{v}" for k, v in ch.get("currencies", {}).items()) or "없음"),
        inline=False,
    )
    embed.add_field(
        name="제작 장비",
        value=clip("\n".join(f"• {k} ×{v}" for k, v in ch.get("equipment_inventory", {}).items()) or "없음"),
        inline=False,
    )
    embed.add_field(
        name="상태이상",
        value=clip("\n".join(f"• {k} {v}" for k, v in ch["statuses"].items()) or "없음"),
        inline=False,
    )
    catalog = load_skills()
    marked_skill = ch.setdefault("weapon_state", {}).get("directive_marked_skill")
    skill_tiers = ch.get("skill_tiers", {})
    tier_catalog = load_skill_tiers()
    displayed_skills = available_character_skills(ch)
    skill_lines = [
        f"• **{n}** ({skill_tiers.get(n, tier_catalog.get(n, '급수 미등록'))}){' [지령]' if n == marked_skill else ''} — {skill_bits(catalog[n])}" if n in catalog else f"• {n}{' [지령]' if n == marked_skill else ''} (skills.json 에 없음)"
        for n in displayed_skills
    ]
    embed.add_field(
        name="보유 스킬 (최대 4개)",
        value=clip("\n".join(skill_lines) or "없음"),
        inline=False,
    )
    temporary_lines = [
        f"• **{n}** — {skill_bits(catalog[n])}" if n in catalog else f"• {n} (skills.json 에 없음)"
        for n in ch.get("temporary_skills", [])
    ]
    embed.add_field(
        name="임시 스킬",
        value=clip("\n".join(temporary_lines) or "없음"),
        inline=False,
    )
    embed.set_footer(text=f"사용자 ID: {uid}")
    return embed


async def refresh_sheet(uid: str):
    """시공록 메시지가 있으면 최신 상태로 수정합니다."""
    ch = CHARACTERS.get(uid)
    sheet = ch.get("sheet") if ch else None
    if not sheet:
        return
    try:
        channel = bot.get_channel(sheet["channel_id"]) or await bot.fetch_channel(sheet["channel_id"])
        await channel.get_partial_message(sheet["message_id"]).edit(embed=build_sheet_embed(uid))
    except (discord.NotFound, discord.Forbidden):
        # 메시지가 삭제되었거나 접근 불가 -> 연결 해제
        ch["sheet"] = None
        save_characters()
    except discord.HTTPException:
        pass


async def delete_sheet_message(ch: dict):
    sheet = ch.get("sheet")
    if not sheet:
        return
    try:
        channel = bot.get_channel(sheet["channel_id"]) or await bot.fetch_channel(sheet["channel_id"])
        await channel.get_partial_message(sheet["message_id"]).delete()
    except discord.HTTPException:
        pass


# ==================================
# 전투 상태 (서버별 단일 전투, 재시작 후 복구)
# ==================================

def load_active_battles() -> dict:
    if not BATTLE_FILE.exists():
        return {}
    try:
        data = json.loads(_read_utf8(BATTLE_FILE))
    except (json.JSONDecodeError, OSError):
        print("active_battles.json 을 읽지 못해 진행 중인 전투를 복구하지 못했습니다.")
        return {}
    restored = {}
    for key, battle in data.items():
        participants = battle.get("players", []) + battle.get("enemies", [])
        if not participants or any(uid not in CHARACTERS for uid in participants):
            print(f"전투 {key}: 참가자 정보가 없어 복구를 건너뜁니다.")
            continue
        battle.setdefault("queues", {})
        for uid in participants:
            battle["queues"].setdefault(uid, [])
        battle.setdefault("round", 1)
        restored[str(key)] = battle
    return restored


ACTIVE_BATTLES: dict = load_active_battles()
ENEMY_SKILL_TARGETS: dict[str, tuple[str, str, str]] = {}
ENEMY_SKILL_TARGET_COUNTER = 0
BATTLE_STARTING_PARTICIPANTS: set[str] = set()


def find_battle_for_interaction(interaction: discord.Interaction, uid: Optional[str] = None):
    """스레드에서는 해당 전투를, 상위 채널에서는 참가자 기준의 전투를 찾습니다."""
    channel_id = str(getattr(interaction, "channel_id", "") or "")
    exact = ACTIVE_BATTLES.get(channel_id)
    if exact is not None:
        return channel_id, exact

    if uid is None:
        # 턴 진행은 반드시 해당 전투 스레드 안에서 실행해 로그가 원본 채널에 쌓이지 않게 합니다.
        return None, None

    candidates = [
        (battle_key, battle)
        for battle_key, battle in ACTIVE_BATTLES.items()
        if str(uid) in battle.get("players", []) + battle.get("enemies", [])
    ]
    return candidates[0] if len(candidates) == 1 else (None, None)


def battle_team_for(ch: dict) -> list[str]:
    for battle in ACTIVE_BATTLES.values():
        for team in (battle.get("players", []), battle.get("enemies", [])):
            if any(CHARACTERS.get(uid) is ch for uid in team):
                return team
    return []


async def close_battle_thread(battle: dict, reason: str = "전투가 종료되었습니다.") -> None:
    """전투 로그 스레드를 잠그고 보관합니다."""
    thread_id = battle.get("thread_id")
    if not thread_id:
        return
    thread = bot.get_channel(int(thread_id))
    if thread is None:
        try:
            thread = await bot.fetch_channel(int(thread_id))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
    if isinstance(thread, discord.Thread):
        try:
            if not thread.archived:
                await thread.send(reason)
            await thread.edit(locked=True, archived=True, reason="전투 종료")
        except (discord.Forbidden, discord.HTTPException):
            pass


async def force_end_battle(interaction: discord.Interaction, key: str, battle: dict) -> None:
    """관리자 강제 종료. 승패 판정과 보상 없이 전투 상태만 정리합니다."""
    players = list(battle.get("players", []))
    enemies = list(battle.get("enemies", []))
    temporary_ids = set(battle.get("temporary_participants", []))
    for uid in players + enemies:
        ch = CHARACTERS.get(uid)
        if ch is None:
            continue
        # 전투 종료 시 생존자는 회복하지만, 전투 중 사망한 캐릭터는 사망 상태를 유지합니다.
        if int(ch.get("hp", 0)) > 0:
            ch["hp"] = max(1, int(ch.get("max_hp", 100)))
        else:
            ch["hp"] = 0
        ch["mentality"] = 0
        ch["statuses"] = {}
        ch["turn_defenses"] = []
        ch["shield"] = 0
        state = ch.setdefault("weapon_state", {})
        for state_key in (
            "next_turn_evasion_bonus", "turn_evasion_bonus",
            "staggered_this_turn", "staggered_next_turn",
            "flow_line_broken", "flow_line_notice",
        ):
            state.pop(state_key, None)
    ACTIVE_BATTLES.pop(key, None)
    for uid in temporary_ids:
        CHARACTERS.pop(uid, None)
    save_characters()
    for uid in players + enemies:
        if uid not in temporary_ids and uid in CHARACTERS:
            await refresh_sheet(uid)
    await interaction.followup.send(
        "관리자에 의해 전투가 강제 종료되었습니다. 승패 판정 및 전투 보상은 적용되지 않았습니다.",
        ephemeral=False,
    )
    await close_battle_thread(battle, "🛑 관리자가 전투를 강제 종료했습니다. 이 스레드는 잠금 및 보관됩니다.")


def special_vibration_keywords(statuses: dict) -> list[str]:
    return [
        keyword for keyword, value in statuses.items()
        if str(keyword).startswith("진동-") and int(value) > 0
    ]


def explode_vibration(target: dict) -> tuple[int, int, bool]:
    """일반 진동 10 이상 도달 시 1회 폭발시키고 흐트선 당김을 적용합니다."""
    statuses = target.setdefault("statuses", {})
    vibration = max(0, int(statuses.pop("진동", 0)))
    if vibration < 10:
        if vibration:
            statuses["진동"] = vibration
        return 0, 0, False
    pull = (vibration // 4) * 5
    if pull:
        statuses["흐트선 당김"] = max(0, int(statuses.get("흐트선 당김", 0))) + pull
    staggered = int(target.get("hp", 0)) <= flow_line_threshold(target)
    if staggered:
        mark_flow_line_stagger(target)
    return vibration, pull, staggered


def add_vibration(target: dict, amount: int = 1, explode_on_threshold: bool = False) -> tuple[int, int, bool]:
    statuses = target.setdefault("statuses", {})
    amount = max(0, int(amount))
    if amount <= 0:
        return 0, 0, False
    if equipped_armor_entry(target).get("name") == "판금 갑옷":
        amount += 2
    special = special_vibration_keywords(statuses)
    if special:
        keyword = special[0]
        statuses[keyword] = int(statuses.get(keyword, 0)) + amount
        return 0, 0, False
    statuses["진동"] = max(0, int(statuses.get("진동", 0))) + amount
    if explode_on_threshold:
        return explode_vibration(target)
    return 0, 0, False


def vibration_application_label(target: dict, staggered: bool) -> str:
    """진동 부여 결과를 일반/특수 진동에 맞춰 표시합니다."""
    if staggered:
        return "흐트러짐"
    statuses = target.setdefault("statuses", {})
    special = special_vibration_keywords(statuses)
    if special:
        keyword = special[0]
        return f"{keyword} {int(statuses.get(keyword, 0))}"
    vibration = int(statuses.get("진동", 0))
    return f"진동 {vibration}" if vibration else "진동 폭발"


def status_is_active(value) -> bool:
    """상태값이 숫자 스택이거나 문자열형 상태(예: 낙상의 기법)여도 안전하게 표시합니다."""
    try:
        return float(value) != 0
    except (TypeError, ValueError):
        return bool(value)


def parse_member_ids(raw: str, allow_names: bool = False) -> list[str]:
    selected = []
    for part in raw.split(","):
        token = part.strip().strip("<@!>")
        if not token:
            continue
        if token.isdigit():
            uid = token
        elif allow_names:
            matches = [uid for uid, ch in CHARACTERS.items()
                       if str(ch.get("name", "")).casefold() == token.casefold()]
            if len(matches) != 1:
                raise ValueError(f"적 캐릭터 이름을 하나로 확인할 수 없습니다: {token}")
            uid = matches[0]
        else:
            raise ValueError("플레이어는 Discord 사용자 ID(숫자)로 입력하세요.")
        selected.append(uid)
    if not selected or len(selected) > 20 or len(set(selected)) != len(selected):
        raise ValueError("참가자는 중복 없이 1~20명까지 쉼표로 구분해 입력하세요.")
    return selected


def combat_cost_modifier(ch: dict) -> int:
    """장비의 cost_modifier는 스킬 비용이 아닌 전투 코스트 배정량에 적용합니다."""
    equipment = load_equipment()
    modifier = 0
    all_entries = [entry for group in ("weapons", "armors", "artifacts") for entry in equipment.get(group, [])]
    for slot in ("weapon", "armor", "artifact"):
        name = ch.get(slot)
        if name:
            entry = next((e for e in all_entries if e.get("name") == name), {})
            modifier += int(entry.get("cost_modifier", 0))
    # 주먹도끼 목걸이는 아티팩트이며, 소지 중에도 코스트 효과가 적용됩니다.
    if not has_equipped_gear(ch, "주먹도끼 목걸이") and int(ch.get("equipment_inventory", {}).get("주먹도끼 목걸이", 0)) > 0:
        necklace = next((e for e in equipment.get("artifacts", []) if e.get("name") == "주먹도끼 목걸이"), {})
        modifier += int(necklace.get("cost_modifier", 0))
    team = battle_team_for(ch)
    if team and any(
        CHARACTERS[ally_uid].get("weapon") == "레볼루시옹(Révolution)"
        and not is_dead(CHARACTERS[ally_uid])
        and int(CHARACTERS[ally_uid].get("hp", 0)) < int(CHARACTERS[ally_uid].get("max_hp", 100)) * 0.5
        for ally_uid in team
    ):
        modifier += 1
    if ch.get("artifact") == "혈서" and int(ch.get("hp", 0)) < int(ch.get("max_hp", 100)) * 0.5:
        modifier += 1
    if ch.get("armor") == "생체 적응형 자가 호흡 산소 포집 반 자율 동적형 갈고리 의수 - 트루디스(trŭdis)":
        modifier += min(3, max(0, int(ch.setdefault("statuses", {}).get("호흡", 0)) // 10))
    return modifier


def randomize_combat_cost(uid: str) -> int:
    ch = CHARACTERS[uid]
    if ch.get("enemy_preset"):
        minimum = max(0, int(ch.get("min_cost", 0)))
        maximum = max(minimum, int(ch.get("max_cost", minimum)))
        base_cost = random.randint(minimum, maximum)
    else:
        maximum = max(5, int(ch.get("max_cost", 10)))
        base_cost = random.randint(5, maximum)
    modifier = combat_cost_modifier(ch)
    wish_bonus = 1 if ch.setdefault("weapon_state", {}).pop("small_wish_bonus_next_cost", False) else 0
    advance_modifier = int(ch.setdefault("weapon_state", {}).pop("next_turn_cost_modifier", 0))
    ch["cost"] = max(0, base_cost + modifier + wish_bonus + advance_modifier)
    return ch["cost"]


def prepare_naksang_turn(uid: str, battle: dict) -> list[str]:
    ch = CHARACTERS.get(uid)
    if not ch or ch.get("enemy_preset") != "낙상(落想)" or is_dead(ch):
        return []
    state, st = ch.setdefault("weapon_state", {}), ch.setdefault("statuses", {})
    rnd = int(battle.get("round", 1))
    if int(state.get("낙상_준비라운드", 0)) == rnd:
        return []
    state["낙상_준비라운드"] = rnd
    lines = []
    if state.pop("낙상_다음턴_제독일검", False):
        st["제독일검(提督一劍)"] = 1
        lines.append("제독일검(提督一劍) 획득: 치명타 피해량 +20%")
    if rnd == 1 or (rnd - 1) % 4 == 0:
        st["기법"] = random.choice(("격법(擊法)", "자법(刺法)", "세법(勢法)"))
        lines.append(f"형세 벼리기: {st['기법']} 선택")
    loss = random.randint(1, 5)
    actual = apply_mental_damage(ch, loss, lines, "추풍낙엽")
    lines.append(f"추풍낙엽: 정신력 -{actual}")
    if state.pop("낙상_극의_예약", False):
        ch["cost"] = 20
        state["낙상_강제행동"] = "낙상 - 공간참 - 진(眞) 장검고용세"
    elif not state.get("낙상_최후종일섬_발동") and (rnd >= 20 or int(ch["hp"]) * 2 <= int(ch.get("max_hp", 1))):
        state["낙상_최후종일섬_발동"] = True
        state["낙상_극의_예약"] = True
        state["낙상_강제행동"] = "낙상 - 개안시세(開眼示世)"
        st.pop("흐트러짐", None)
        for k in ("flow_line_broken", "flow_line_notice", "staggered_this_turn", "staggered_next_turn"):
            state.pop(k, None)
        lines.append("최후종일섬: 흐트러짐 해제, 개안시세 발동")
    elif not int(st.get("제독일검(提督一劍)", 0)):
        hp_cost = max(1, (int(ch.get("max_hp", 1)) + 99) // 100)
        actual_hp = apply_damage(ch, hp_cost, can_stagger=False, ignore_naksang_bonus=True)
        state["낙상_강제행동"] = "낙상 - 제독검류 패검(佩劍)"
        ch["cost"] = max(6, int(ch.get("cost", 0)))
        lines.append(f"불안정: 제독일검 부재, 체력 -{actual_hp}, 패검 사용")
        if rnd % 3 == 0:
            state["낙상_추가행동"] = "낙상 - 칼춤"
            lines.append("기예검무: 같은 턴 칼춤 추가 사용")
    elif rnd % 3 == 0:
        state["낙상_강제행동"] = "낙상 - 칼춤"
        lines.append("기예검무: 3턴 주기 칼춤 사용")
    return lines


def schedule_je_dok_sword_dance(battle: dict) -> dict[str, list[str]]:
    """제독살검의 턴 시작 자동 칼춤을 코스트 배정 직후 큐 맨 앞에 예약합니다."""
    messages = {}
    skills = load_skills()
    dance_name = "낙상 - 칼춤"
    dance_skill = skills.get(dance_name)
    if not dance_skill:
        return messages
    for player_uid in battle.get("players", []):
        player = CHARACTERS.get(player_uid)
        if not player:
            continue
        state = player.setdefault("weapon_state", {})
        if not state.pop("je_dok_sword_dance_pending", False):
            continue
        if (is_dead(player) or player.get("weapon") != "제독살검(提督殺劍)"
                or not weapon_effects_enabled(player)
                or player.get("ego_corrosion_pending")
                or state.get("staggered_next_turn") or state.get("staggered_this_turn")
                or int(player.setdefault("statuses", {}).get("흐트러짐", 0)) > 0):
            messages.setdefault(player_uid, []).append("제독살검 칼춤: 침식·행동 불능 또는 무기 비활성으로 발동 취소")
            continue
        targets = [
            enemy_uid for enemy_uid in battle.get("enemies", [])
            if enemy_uid in CHARACTERS and not is_dead(CHARACTERS[enemy_uid])
        ]
        if not targets:
            messages.setdefault(player_uid, []).append("제독살검 칼춤: 공격할 대상이 없어 발동 취소")
            continue
        cost = effective_skill_cost(player, dance_skill)
        current_cost = int(player.get("cost", 0))
        if current_cost < cost:
            messages.setdefault(player_uid, []).append(
                f"제독살검 칼춤: 코스트 부족 (필요 {cost} / 현재 {current_cost})"
            )
            continue
        player["cost"] = current_cost - cost
        target_uid = random.choice(targets)
        battle.setdefault("queues", {}).setdefault(player_uid, []).insert(0, {
            "skill": dance_name, "target_uid": target_uid, "je_dok_weapon_auto": True,
        })
        messages.setdefault(player_uid, []).append(
            f"제독살검 칼춤 자동 예약 — {CHARACTERS[target_uid]['name']} (코스트 -{cost})"
        )
    return messages


def prepare_naksang_clash(ch: dict, skill: dict, lines: list[str]) -> None:
    if ch.get("weapon") == "미련 서린 칼끝" and weapon_effects_enabled(ch):
        penalty = random.randint(0, 1)
        ch.setdefault("weapon_state", {})["mi_reon_clash_penalty"] = penalty
        lines.append(f"미련 서린 칼끝 [미련]: 합 위력 -{penalty}")
    if ch.get("enemy_preset") != "낙상(落想)":
        return
    st = ch.setdefault("statuses", {})
    if chance_hit(20) and st.pop("제독일검(提督一劍)", None):
        lines.append("불안정: 제독일검 상실 (20%)")
    if st.get("기법") == "자법(刺法)":
        gained = add_keyword(ch, "호흡", 2)
        lines.append(f"자법: 합 시작 호흡 +{gained}")
    if (skill.get("name", "").endswith("공간참 - 진(眞) 장검고용세")
            and int(ch.get("mentality", 0)) <= 0
            and int(st.get("制", 0)) >= 2 and int(st.get("獨", 0)) >= 2):
        st["制"] = int(st.get("制", 0)) - 2
        st["獨"] = int(st.get("獨", 0)) - 2
        before = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before + 20)
        lines.append(f"제독검식 극의: 정신력 {before}→{ch['mentality']}, 制 -2, 獨 -2")


def resolve_naksang_clash(winner: dict, loser: dict, lines: list[str]) -> None:
    if winner.get("enemy_preset") == "낙상(落想)":
        gained = add_keyword(winner, "호흡", 3)
        lines.append(f"기예검무: 합 승리, 호흡 +{gained}")
    if loser.get("enemy_preset") == "낙상(落想)":
        st = loser.setdefault("statuses", {})
        bleed, dust = add_keyword(loser, "출혈", 2), add_keyword(loser, "애(埃)", 1)
        lines.append(f"추풍낙엽: 합 패배, 출혈 +{bleed}, 애(埃) +{dust}")
        if int(st.get("애(埃)", 0)) >= 10:
            spent = int(st.pop("애(埃)", 0))
            loser.setdefault("weapon_state", {})["staggered_this_turn"] = True
            lines.append(f"애(埃) {spent} 소모: 1턴 행동 불능")


def next_actor(team: list[str], queues: dict, cursor: int) -> tuple[Optional[str], int]:
    if not team:
        return None, cursor
    for offset in range(len(team)):
        index = (cursor + offset) % len(team)
        uid = team[index]
        if queues.get(uid) and not is_dead(CHARACTERS[uid]):
            return uid, (index + 1) % len(team)
    return None, cursor


def battle_outcome(battle: dict) -> Optional[str]:
    """한쪽 팀이 전멸했으면 승리 팀을 반환하며 늑대 사냥의 2단계 전환도 처리합니다."""
    participants = battle.get("players", []) + battle.get("enemies", [])
    merc_uid = next((uid for uid in participants if CHARACTERS.get(uid, {}).get("enemy_preset") == "붉은 두건의 용병"), None)
    wolf_uid = next((uid for uid in participants if CHARACTERS.get(uid, {}).get("enemy_preset") == "커다랗고 나쁠 늑대"), None)
    if merc_uid and wolf_uid:
        merc = CHARACTERS[merc_uid]
        wolf = CHARACTERS[wolf_uid]
        state = battle.setdefault("wolf_hunt_state", {})
        if state.get("mercenary_fell_first"):
            return "enemies"
        if state.get("wolf_killed_by_mercenary"):
            return "players"
        if (is_dead(merc) and not state.get("mercenary_fell_first")
                and (not is_dead(wolf) or wolf.setdefault("weapon_state", {}).get("last_damage_source_uid") != merc_uid)):
            state["mercenary_fell_first"] = True
            for ally_uid in list(battle.get("players", [])):
                if ally_uid == merc_uid or ally_uid not in CHARACTERS or is_dead(CHARACTERS[ally_uid]):
                    continue
                actual = apply_damage(CHARACTERS[ally_uid], 30, can_stagger=False)
                battle.setdefault("ai_setup_lines", []).append(f"악몽의 끝: 용병이 늑대보다 먼저 쓰러짐 — {CHARACTERS[ally_uid]['name']} 체력 -{actual}")
            return "enemies"
        if is_dead(wolf) and not state.get("phase_two"):
            killer_uid = wolf.setdefault("weapon_state", {}).get("last_damage_source_uid")
            if killer_uid == merc_uid:
                state["wolf_killed_by_mercenary"] = True
                return "players"
            if not is_dead(merc):
                state["phase_two"] = True
                if wolf_uid in battle.get("enemies", []):
                    battle["enemies"].remove(wolf_uid)
                if merc_uid in battle.get("players", []):
                    battle["players"].remove(merc_uid)
                if merc_uid not in battle.get("enemies", []):
                    battle["enemies"].append(merc_uid)
                merc.setdefault("statuses", {})["갈 곳 잃은 분노"] = 1
                healed = apply_healing(merc, max(1, int(merc.get("max_hp", 800)) // 2))
                merc.setdefault("statuses", {}).pop("흐트러짐", None)
                merc.setdefault("weapon_state", {}).pop("staggered_this_turn", None)
                merc.setdefault("weapon_state", {}).pop("staggered_next_turn", None)
                battle.setdefault("queues", {})[merc_uid] = []
                battle.setdefault("ai_setup_lines", []).append(f"갈 곳 잃은 분노: 플레이어가 늑대를 처치 — 용병이 적으로 전환, 체력 +{healed}, 흐트러짐 회복")
                return None
    players_alive = any(not is_dead(CHARACTERS[uid]) for uid in battle["players"])
    enemies_alive = any(not is_dead(CHARACTERS[uid]) for uid in battle["enemies"])
    if players_alive and enemies_alive:
        return None
    if players_alive:
        return "players"
    if enemies_alive:
        return "enemies"
    return "draw"


# ==================================
# TRPG 주사위
# ==================================

@bot.tree.command(
    name="roll",
    description="관리자용 TRPG 주사위를 굴립니다. (예: 5+3d6)"
)
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    name="판정할 캐릭터의 이름",
    formula="주사위 공식 (예: 5+3d6)",
    mentality="정신력 (-30 ~ 30)"
)
async def roll(
    interaction: discord.Interaction,
    name: str,
    formula: str,
    mentality: app_commands.Range[int, -30, 30]
):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return

    # 공식 파싱
    match = re.fullmatch(
        r"\s*(-?\d+)\s*\+\s*(\d+)\s*[dD]\s*(\d+)\s*",
        formula
    )

    if not match:
        await interaction.response.send_message(
            "잘못된 주사위 공식입니다.\n"
            "올바른 형식: `n+adc` (예: `5+3d6`)",
            ephemeral=True
        )
        return

    # n, a, c 추출
    n = int(match.group(1))
    a = int(match.group(2))
    c = int(match.group(3))

    # 입력 범위 확인
    if not -100000 <= n <= 100000:
        await interaction.response.send_message(
            "보정값 n은 -100000~100000 사이여야 합니다.",
            ephemeral=True
        )
        return

    if not 1 <= a <= 100:
        await interaction.response.send_message(
            "주사위 개수는 1~100개여야 합니다.",
            ephemeral=True
        )
        return

    if not 1 <= c <= 1000:
        await interaction.response.send_message(
            "주사위 최댓값은 1~1000이어야 합니다.",
            ephemeral=True
        )
        return

    # 정신력에 따른 최댓값 출현 확률
    success_rate = 50 + mentality
    probability = success_rate / 100

    # 주사위 굴리기
    results = []

    for _ in range(a):
        if random.random() < probability:
            result = c
        else:
            result = random.randint(0, c - 1)

        results.append(result)

    # 합계 계산
    dice_total = sum(results)
    total = n + dice_total

    # 결과 임베드
    embed = discord.Embed(
        title=f"{name} 님의 주사위 결과",
        description=f"# {total}",
        color=discord.Color.blurple()
    )

    embed.add_field(
        name="주사위 공식",
        value=f"`{n}+{a}d{c}`",
        inline=True
    )

    embed.add_field(
        name="정신력",
        value=f"`{mentality:+d}`",
        inline=True
    )

    embed.add_field(
        name="최댓값 출현 확률",
        value=f"`{success_rate}%`",
        inline=True
    )

    embed.add_field(
        name="개별 주사위",
        value=" · ".join(map(str, results)),
        inline=False
    )

    embed.add_field(
        name="계산식",
        value=f"`{n} + {' + '.join(map(str, results))} = {total}`",
        inline=False
    )

    await interaction.response.send_message(embed=embed)



# ==================================
# 재화 / 제작 / 아이템 사용
# ==================================

def crafting_recipes() -> list[dict]:
    equipment = load_equipment()
    recipes = []
    # 무기·방어구·아티팩트는 재료 레시피가 등록된 모든 장비를 제작 대상으로 취급합니다.
    # 일부 장비만 이름으로 허용하던 기존 제한 때문에 목검 등 다수의 레시피가 누락되었습니다.
    for group in ("weapons", "armors", "artifacts"):
        recipes.extend(
            entry for entry in equipment.get(group, [])
            if entry.get("name") and entry.get("materials")
        )
    allowed_items = {"일회용 괴언어 해독 장치", "제독살검(提督殺劍)"}
    recipes.extend(
        entry for entry in load_items()
        if entry.get("name") in allowed_items and entry.get("materials")
    )
    knot_names = {"흰 매듭", "붉은 매듭", "주홍 매듭"}
    recipes.extend(
        entry for entry in load_currencies()
        if entry.get("name") in knot_names and entry.get("materials")
    )
    return recipes


def recipe_display_name(ch: dict, entry: dict) -> str:
    """한 번도 제작하지 않은 레시피는 이름을 숨깁니다."""
    return str(entry["name"]) if entry["name"] in ch.setdefault("crafted_recipes", []) else "???"


def material_count(ch: dict, name: str) -> int:
    if name == "체력":
        return int(ch.get("hp", 0))
    return (
        int(ch.setdefault("currencies", {}).get(name, 0))
        + int(ch.setdefault("items", {}).get(name, 0))
        + int(ch.setdefault("equipment_inventory", {}).get(name, 0))
    )


def can_craft(ch: dict, recipe: dict) -> bool:
    for material in recipe.get("materials", []):
        name, amount = str(material.get("name", "")), int(material.get("amount", 0))
        if material_count(ch, name) < amount:
            return False
    return True


async def craft_recipe_autocomplete(interaction: discord.Interaction, current: str):
    uid = str(interaction.user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        return []
    matches = []
    for entry in crafting_recipes():
        display_name = recipe_display_name(ch, entry)
        if not can_craft(ch, entry):
            continue
        if current.lower() not in display_name.lower():
            continue
        materials = entry.get("materials", [])
        material_text = ", ".join(
            f"{material.get('name', '알 수 없음')} ×{material.get('amount', 0)}"
            for material in materials
        ) or "재료 정보 없음"
        option_name = f"{display_name} ({entry.get('tier', '제작')}) — {material_text}"
        matches.append(app_commands.Choice(
            name=option_name[:100],
            value=str(entry["name"])[:100],
        ))
    return matches[:25]


@bot.tree.command(name="제작", description="보유 재료로 제작 가능한 장비나 아이템을 제작합니다.")
@app_commands.describe(recipe="현재 재료로 제작 가능한 항목")
@app_commands.autocomplete(recipe=craft_recipe_autocomplete)
async def craft(interaction: discord.Interaction, recipe: Optional[str] = None):
    uid = str(interaction.user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다. /등록을 먼저 해주세요.")
        return
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터만 제작할 수 있습니다.")
        return
    available = [e for e in crafting_recipes() if can_craft(ch, e)]
    if recipe is None:
        if not available:
            await interaction.response.send_message("현재 보유 재료로 제작할 수 있는 장비나 아이템이 없습니다.", ephemeral=True)
            return
        lines = []
        for entry in available:
            costs = ", ".join(f"{m['name']} ×{m['amount']}" for m in entry.get("materials", []))
            lines.append(f"• **{recipe_display_name(ch, entry)}** — {costs}")
        embed = discord.Embed(
            title="현재 제작 가능한 목록",
            description=clip("\n".join(lines), 4000),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="제작하려면 /제작 명령어에서 항목을 선택하세요.")
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return
    entry = next((e for e in crafting_recipes() if e.get("name") == recipe), None)
    if not entry:
        await reply_error(interaction, "해당 제작법을 찾을 수 없습니다.")
        return
    if not can_craft(ch, entry):
        await reply_error(interaction, "재료가 부족합니다. /시공록에서 보유 재화를 확인하세요.")
        return

    spent = []
    for material in entry.get("materials", []):
        name, amount = str(material["name"]), int(material["amount"])
        if name == "체력":
            ch["hp"] -= amount
        elif item_is_non_stackable(name):
            spent.append(f"{name} (소모되지 않음)")
            continue
        else:
            remaining = amount
            for inventory_key in ("currencies", "items", "equipment_inventory"):
                inventory = ch.setdefault(inventory_key, {})
                take = min(remaining, int(inventory.get(name, 0)))
                if take:
                    inventory[name] -= take
                    remaining -= take
                    if inventory[name] <= 0:
                        inventory.pop(name, None)
                if remaining <= 0:
                    break
        spent.append(f"{name} ×{amount}")
        if name != "체력" and int(ch.setdefault("equipment_inventory", {}).get(name, 0)) <= 0:
            for slot in ("weapon", "armor", "artifact"):
                if ch.get(slot) == name:
                    ch[slot] = None
                    if name == "예지안":
                        ch.setdefault("statuses", {}).pop("예지안", None)

    item_names = {e["name"] for e in load_items()}
    currency_names = {e["name"] for e in load_currencies()}
    if entry["name"] in currency_names:
        inventory = ch.setdefault("currencies", {})
    elif entry["name"] in item_names:
        inventory = ch.setdefault("items", {})
    else:
        inventory = ch.setdefault("equipment_inventory", {})
    inventory[entry["name"]] = 1 if item_is_non_stackable(entry["name"]) else int(inventory.get(entry["name"], 0)) + 1
    discovered = ch.setdefault("crafted_recipes", [])
    if entry["name"] not in discovered:
        discovered.append(entry["name"])
    save_characters()
    await refresh_sheet(uid)
    embed = discord.Embed(
        title=f"제작 완료 — {entry['name']}",
        description="소모 재료\n" + "\n".join(f"• {x}" for x in spent),
        color=discord.Color.green(),
    )
    embed.add_field(
        name="보유 여부" if item_is_non_stackable(entry["name"]) else "보유 수량",
        value="보유 중" if item_is_non_stackable(entry["name"]) else str(inventory[entry["name"]]),
        inline=True,
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def grant_asset_autocomplete(interaction: discord.Interaction, current: str):
    category = getattr(interaction.namespace, "category", None)
    category = getattr(category, "value", category)
    if category == "아이템":
        names = [str(entry.get("name", "")) for entry in load_items()]
    elif category == "재화":
        names = [str(entry.get("name", "")) for entry in load_currency_options()]
    elif category in ("무기", "방어구", "아티팩트"):
        group = {"무기": "weapons", "방어구": "armors", "아티팩트": "artifacts"}[category]
        names = [str(entry.get("name", "")) for entry in load_equipment().get(group, [])]
    else:
        return []
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name in names
        if name and current.lower() in name.lower()
    ][:25]


@bot.tree.command(name="물품지급", description="대상 캐릭터에게 아이템, 재화 또는 장비를 지급/차감합니다. (관리용)")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    user="지급받을 사용자",
    category="지급할 물품 종류",
    asset="지급할 아이템, 재화 또는 장비",
    amount="수량 (양수는 지급, 음수는 차감, 기본 1)",
)
@app_commands.choices(category=[
    app_commands.Choice(name="아이템", value="아이템"),
    app_commands.Choice(name="재화", value="재화"),
    app_commands.Choice(name="무기", value="무기"),
    app_commands.Choice(name="방어구", value="방어구"),
    app_commands.Choice(name="아티팩트", value="아티팩트"),
])
@app_commands.autocomplete(asset=grant_asset_autocomplete)
async def grant_asset(
    interaction: discord.Interaction,
    user: discord.User,
    category: app_commands.Choice[str],
    asset: str,
    amount: app_commands.Range[int, -100000000, 100000000] = 1,
):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return

    uid = str(user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다. 먼저 `/등록` 을 해주세요.")
        return

    kind = category.value
    if kind == "아이템":
        valid_names = {str(entry.get("name", "")) for entry in load_items()}
        inventory = ch.setdefault("items", {})
        if asset not in valid_names:
            await reply_error(interaction, "아이템 목록에 없는 항목입니다.")
            return
        if item_is_non_stackable(asset) and amount > 0:
            if amount != 1:
                await reply_error(interaction, f"{asset}은(는) 개수를 지정할 수 없는 아이템입니다. 지급 수량은 1로만 설정할 수 있습니다.")
                return
            if int(inventory.get(asset, 0)) > 0:
                await reply_error(interaction, f"대상 캐릭터가 이미 {asset}을(를) 보유하고 있습니다.")
                return
    elif kind == "재화":
        valid_names = {str(entry.get("name", "")) for entry in load_currency_options()}
        inventory = ch.setdefault("currencies", {})
        if asset not in valid_names:
            await reply_error(interaction, "재화 목록에 없는 항목입니다.")
            return
    elif kind in ("무기", "방어구", "아티팩트"):
        group = {"무기": "weapons", "방어구": "armors", "아티팩트": "artifacts"}[kind]
        valid_names = {str(entry.get("name", "")) for entry in load_equipment().get(group, [])}
        inventory = ch.setdefault("equipment_inventory", {})
        if asset not in valid_names:
            await reply_error(interaction, f"{kind} 목록에 없는 항목입니다.")
            return
    else:
        await reply_error(interaction, "올바르지 않은 물품 종류입니다.")
        return

    before = int(inventory.get(asset, 0))
    removed_equipped = []
    if amount > 0:
        after = before + (1 if kind == "아이템" and item_is_non_stackable(asset) else amount)
        action_text = f"×{amount} 지급"
    elif amount < 0:
        requested = abs(amount)
        slot_by_kind = {"무기": "weapon", "방어구": "armor", "아티팩트": "artifact"}
        equipped_slot = slot_by_kind.get(kind)
        equipped_count = 1 if equipped_slot and ch.get(equipped_slot) == asset else 0
        actual_removed = min(requested, before + equipped_count)
        from_inventory = min(before, actual_removed)
        after = before - from_inventory
        if actual_removed > from_inventory and equipped_count:
            ch[equipped_slot] = None
            removed_equipped.append(equipped_slot)
            if asset == "예지안":
                ch.setdefault("statuses", {}).pop("예지안", None)
        action_text = f"×{actual_removed} 차감"
    else:
        after = before
        action_text = "수량 변경 없음"

    if after > 0:
        inventory[asset] = after
    else:
        inventory.pop(asset, None)
    if kind in ("무기", "방어구", "아티팩트") and amount > 0:
        discovered = ch.setdefault("crafted_recipes", [])
        if asset not in discovered:
            discovered.append(asset)

    save_characters()
    await refresh_sheet(uid)
    await interaction.response.send_message(
        f"**{ch['name']}**의 {kind} **{asset}** {action_text} 완료. (변경 전: {before} → 변경 후: {after})"
        + (f" / 장착 해제: {asset}" if removed_equipped else ""),
        ephemeral=True,
    )


async def currency_autocomplete(interaction: discord.Interaction, current: str):
    return [
        app_commands.Choice(name=str(entry["name"])[:100], value=str(entry["name"])[:100])
        for entry in load_currency_options()
        if current.lower() in str(entry.get("name", "")).lower()
    ][:25]


@bot.tree.command(name="재화변경", description="캐릭터의 재화 보유량을 설정합니다. (관리용)")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(currency="변경할 재화", amount="보유할 수량 (0이면 제거)", user="대상 사용자 (생략 시 본인)")
@app_commands.autocomplete(currency=currency_autocomplete)
async def change_currency(
    interaction: discord.Interaction,
    currency: str,
    amount: app_commands.Range[int, 0, 100000000],
    user: Optional[discord.User] = None,
):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return

    uid = str((user or interaction.user).id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다.")
        return
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터이거나 서버 관리 권한이 있어야 합니다.")
        return
    if currency not in {str(e["name"]) for e in load_currency_options()}:
        await reply_error(interaction, "재화 목록에 없는 항목입니다.")
        return
    inventory = ch.setdefault("currencies", {})
    if amount == 0:
        inventory.pop(currency, None)
    else:
        inventory[currency] = amount
    save_characters()
    await refresh_sheet(uid)
    await interaction.response.send_message(
        f"**{ch['name']}** — {currency}: ×{amount}", ephemeral=True
    )



# ==================================
# 재화 탐색
# ==================================
CURRENCY_EXPLORATION_TABLES = {
    "기본 탐색": {
        "cost": 1,
        "currency": "주홍 매듭",
        "unlock": None,
        "weights": {"특급": 0.5, "1급": 2.5, "2급": 7.0, "3급": 15.0, "4급": 30.0, "5급": 45.0},
    },
    "고급 탐색": {
        "cost": 2,
        "currency": "주홍 매듭",
        "unlock": "past_life",
        "weights": {"특급": 1.0, "1급": 4.0, "2급": 15.0, "3급": 30.0, "4급": 50.0},
    },
    "심화 탐색": {
        "cost": 5,
        "currency": "주홍 매듭",
        "unlock": "current_life",
        "weights": {"특급": 1.0, "1급": 9.0, "2급": 20.0, "3급": 70.0},
    },
}


@bot.tree.command(name="재화탐색해금", description="캐릭터의 전생·현생 클리어에 따른 탐색을 해금하거나 잠급니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="대상 캐릭터", stage="변경할 클리어 조건", status="해금 또는 잠금")
@app_commands.choices(
    stage=[
        app_commands.Choice(name="전생 클리어 (고급 탐색 / 고급수련)", value="past_life"),
        app_commands.Choice(name="현생 클리어 (심화 탐색 / 심화수련)", value="current_life"),
        app_commands.Choice(name="전생 클리어 (고급수련)", value="training_past_life"),
        app_commands.Choice(name="현생 클리어 (심화수련)", value="training_current_life"),
    ],
    status=[
        app_commands.Choice(name="해금", value="unlock"),
        app_commands.Choice(name="잠금", value="lock"),
    ],
)
async def set_currency_exploration_unlock(
    interaction: discord.Interaction,
    user: discord.User,
    stage: app_commands.Choice[str],
    status: app_commands.Choice[str],
):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return

    uid = str(user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다.")
        return

    unlocks = ch.setdefault("currency_exploration_unlocks", {})
    unlocked = status.value == "unlock"
    unlocks[stage.value] = unlocked
    save_characters()
    await refresh_sheet(uid)

    stage_names = {
        "past_life": "전생 클리어 (고급 탐색)",
        "current_life": "현생 클리어 (심화 탐색)",
        "training_past_life": "전생 클리어 (고급수련)",
        "training_current_life": "현생 클리어 (심화수련)",
    }
    stage_name = stage_names[stage.value]
    status_name = "해금" if unlocked else "잠금"
    await interaction.response.send_message(
        f"**{ch['name']}**의 {stage_name} 조건을 **{status_name}** 처리했습니다.",
        ephemeral=True,
    )


@bot.tree.command(name="재화탐색", description="주홍 매듭을 사용해 급수에 맞는 재화를 탐색합니다.")
@app_commands.describe(exploration="탐색 단계")
@app_commands.choices(exploration=[
    app_commands.Choice(name="기본 탐색 (주홍 매듭 ×1)", value="기본 탐색"),
    app_commands.Choice(name="고급 탐색 (주홍 매듭 ×2)", value="고급 탐색"),
    app_commands.Choice(name="심화 탐색 (주홍 매듭 ×5)", value="심화 탐색"),
])
async def currency_exploration(
    interaction: discord.Interaction,
    exploration: app_commands.Choice[str],
):
    uid = str(interaction.user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다.")
        return
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터만 재화 탐색을 진행할 수 있습니다.")
        return

    config = CURRENCY_EXPLORATION_TABLES[exploration.value]
    unlock_key = config["unlock"]
    if unlock_key and not ch.get("currency_exploration_unlocks", {}).get(unlock_key, False):
        required = "전생 클리어" if unlock_key == "past_life" else "현생 클리어"
        await reply_error(interaction, f"{exploration.value}은(는) {required} 시 해금됩니다. 관리자에게 해금을 요청하세요.")
        return

    inventory = ch.setdefault("currencies", {})
    currency = config["currency"]
    held = int(inventory.get(currency, 0))
    if held < config["cost"]:
        await reply_error(
            interaction,
            f"{currency}가 부족합니다. 필요 ×{config['cost']} / 보유 ×{held}",
        )
        return

    currency_catalog = load_currencies()
    pools = {
        tier: [
            str(entry.get("name", "")).strip()
            for entry in currency_catalog
            if entry.get("category", "재화") == "재화"
            and entry.get("tier") == tier
            and str(entry.get("name", "")).strip()
            and str(entry.get("name", "")).strip() not in {
                "제독검보(提督劒譜)", "미련 서린 칼끝",
                "제독살검(提督殺劍)", "제독비책",
            }
        ]
        for tier in config["weights"]
    }
    reward_amounts = {
        "돌": 4, "나무": 3, "흙": 10, "뼈": 5, "고무": 4,
        "유리 조각": 3, "플라스틱": 4, "가죽": 3,
        "철": 2, "청동": 2, "수정": 3, "주석": 2, "화약": 3, "구리": 3,
        "마나석": 1, "금강석": 1, "백옥": 1, "루비": 1, "사파이어": 1,
        "에메랄드": 1, "미스릴": 1, "흑요석": 1, "합금": 2, "월석": 1,
        "진공간척": 1, "반도체": 2,
        "강화석": 1, "운석": 1, "도깨비석": 1, "마법석(원하는 속성)": 1,
        "용의 정수": 1, "새벽석": 1, "차원 파편": 1, "노을석": 1, "청춘석": 1,
        "조커석(원하는 재화)": 1,
        "우라늄": 1, "옥타나이트로큐베인": 1, "플루오로안티몬산": 1,
        "디메틸수은": 1, "폴로늄-210": 1, "보툴리눔 독소": 1, "어느 변수": 1,
    }
    # 한 번의 탐색 비용으로 서로 독립적인 보상 추첨을 2회 진행합니다.
    draws = []
    for _ in range(2):
        selected_tier = random.choices(
            list(config["weights"].keys()),
            weights=list(config["weights"].values()),
            k=1,
        )[0]
        if not pools.get(selected_tier):
            await reply_error(
                interaction,
                f"{selected_tier} 재화 목록이 비어 있어 탐색을 진행하지 않았습니다. 주홍 매듭은 차감되지 않았습니다.",
            )
            return
        reward = random.choice(pools[selected_tier])
        reward_amount = int(reward_amounts.get(reward, 1))
        draws.append((reward, reward_amount, selected_tier))

    inventory[currency] = held - config["cost"]
    if inventory[currency] <= 0:
        inventory.pop(currency, None)
    for reward, reward_amount, _ in draws:
        inventory[reward] = int(inventory.get(reward, 0)) + reward_amount

    save_characters()
    await refresh_sheet(uid)
    result_lines = [
        f"{index}. **{reward} ×{reward_amount}** ({tier})"
        for index, (reward, reward_amount, tier) in enumerate(draws, 1)
    ]
    await interaction.response.send_message(
        f"**{ch['name']}**의 {exploration.value} 결과 (2회 추첨)\n"
        + "\n".join(result_lines)
        + f"\n소모 재화: {currency} ×{config['cost']}"
        + f"\n남은 {currency}: ×{int(inventory.get(currency, 0))}",
    )



# ==================================
# 이화 수련장 - 스킬 추첨
# ==================================
TRAINING_TABLES = {
    "기본수련": {"cost": 1, "currency": "흰 매듭", "unlock": None, "weights": {"특급": 0.5, "1급": 2.5, "2급": 7.0, "3급": 15.0, "4급": 30.0, "5급": 45.0}},
    "고급수련": {"cost": 2, "currency": "흰 매듭", "unlock": "training_past_life", "weights": {"특급": 1.0, "1급": 4.0, "2급": 15.0, "3급": 30.0, "4급": 50.0}},
    "심화수련": {"cost": 5, "currency": "흰 매듭", "unlock": "training_current_life", "weights": {"특급": 1.0, "1급": 9.0, "2급": 30.0, "3급": 60.0}},
}

# 다른 스킬의 효과로 연계·후속 발동되거나 전투 중 생성되는 스킬은 수련 대상이 아닙니다.
NON_TRAINABLE_SKILLS = {
    "서글픈 노을", "깃털 방패", "이글거리는 검", "맹렬한 돌진", "타오르는 일격", "작열하는 열망", "활공",
    "폐장 - 설치 미술 제1호 ‘여러분들이 흩뿌린 살과 뼈가 객석이 되어’", "즉결처형[레바테인]",
    "골단",
    "필연쇄",
    "공간참-연",
    "삼연",
    "삼연-잔",
    "헤드샷",
    "로직 아틀리에제 고속분쇄탄",
    "처분",
    "Furioso-Replica",
    "비섬보",
    "비검잔위",
    "무진검결",
    "만검귀종",
    "츠루기리",
    "오혈읍루",
    "오혈읍루-종",
    "공간참",
    "극공간참 절연",
    "억새흘리기",
    "사쿠라센",
    "코오쟌",
    "쐐기 대형 전개",
    "쾌속찌르기",
    "섬광의창",
    "꿰뚫기",
    "아지랑이",
    "태양의섬광",
    "태양빛검",
    "양력일참",
    "대적출검세",
    "진전살적세",
    "향우격적세",
    "우회신향전",
    "용약일자세",
    "초퇴방적세",
    "식검사적세",
    "장검고용세",
    "낙상 - 기법일검",
    "낙상 - 제독검류 패검(佩劍)",
    "낙상 - 칼춤",
    "낙상 - 진전살적세-殺",
    "낙상 - 향우격적세-殺",
    "낙상 - 초퇴방적세-殺",
    "낙상 - 우회신향전-殺",
    "낙상 - 개안시세(開眼示世)",
    "낙상 - 공간참 - 진(眞) 장검고용세",
    "세치오나투라 디 코닐리오",
}


class SkillReplacementSelect(discord.ui.Select):
    def __init__(self, owner_view):
        self.owner_view = owner_view
        ch = CHARACTERS[owner_view.uid]
        options = [
            discord.SelectOption(label=name[:100], value=name[:100])
            for name in ch.get("skills", [])
        ]
        super().__init__(
            placeholder="대체할 기존 기술을 선택하세요",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        view = self.owner_view
        ch = CHARACTERS.get(view.uid)
        if not ch or view.current_skill is None:
            await reply_error(interaction, "캐릭터 또는 습득 대기 중인 기술을 찾을 수 없습니다.")
            return
        old_skill = self.values[0]
        if old_skill not in ch.get("skills", []):
            await reply_error(interaction, "선택한 기존 기술을 찾을 수 없습니다. 다시 선택해주세요.")
            return
        index = ch["skills"].index(old_skill)
        ch["skills"][index] = view.current_skill[0]
        tiers = ch.setdefault("skill_tiers", {})
        tiers.pop(old_skill, None)
        tiers[view.current_skill[0]] = view.current_skill[1]
        record_forgotten_skills(view.uid, [old_skill])
        view.results.append(f"{view.current_skill[0]} 획득 — {old_skill} 대체")
        view.current_skill = None
        save_characters()
        await refresh_sheet(view.uid)
        await view.show_next(interaction)


class SkillReplacementView(discord.ui.View):
    """기술 슬롯이 가득 찬 상태에서 새 기술을 습득할 때 대체 여부를 선택합니다."""

    def __init__(self, uid: str, owner_id: int, pending_skills: list[tuple[str, str]]):
        super().__init__(timeout=180)
        self.uid = uid
        self.owner_id = int(owner_id)
        self.pending_skills = list(pending_skills)
        self.current_skill = None
        self.results = []
        self.show_initial()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("이 기술 습득 선택은 요청한 관리자 또는 사용자만 진행할 수 있습니다.", ephemeral=True)
            return False
        return True

    def show_initial(self):
        ch = CHARACTERS.get(self.uid)
        while ch and self.pending_skills and len(ch.get("skills", [])) < 4:
            name, tier = self.pending_skills.pop(0)
            if name not in ch.get("skills", []):
                ch.setdefault("skills", []).append(name)
                ch.setdefault("skill_tiers", {})[name] = tier
                self.results.append(f"{name} 획득")
        if self.pending_skills:
            self.current_skill = self.pending_skills.pop(0)
            self.add_item(SkillReplacementSelect(self))
            skip = discord.ui.Button(label="이 기술은 습득하지 않기", style=discord.ButtonStyle.secondary, row=1)
            skip.callback = self.skip_current
            self.add_item(skip)

    async def skip_current(self, interaction: discord.Interaction):
        if self.current_skill:
            skipped_skill = self.current_skill[0]
            record_forgotten_skills(self.uid, [skipped_skill])
            ch = CHARACTERS.get(self.uid)
            if ch:
                ch.setdefault("skill_tiers", {}).pop(skipped_skill, None)
            self.results.append(f"{skipped_skill} 습득하지 않음 — 잊은 기술 목록에 기록")
        self.current_skill = None
        await self.show_next(interaction)

    async def show_next(self, interaction: discord.Interaction):
        self.clear_items()
        self.show_initial()
        if self.current_skill is None:
            save_characters()
            await refresh_sheet(self.uid)
            await interaction.response.edit_message(
                content="기술 습득 처리 완료\n" + "\n".join(self.results),
                view=None,
            )
            return
        await interaction.response.edit_message(
            content=(
                f"**{CHARACTERS[self.uid]['name']}**의 새 기술: **{self.current_skill[0]}** "
                f"({self.current_skill[1]})\n보유 기술이 최대 4개입니다. 대체할 기술을 선택하거나 습득하지 않을 수 있습니다."
            ),
            view=self,
        )


class ForgottenSkillSelect(discord.ui.Select):
    def __init__(self, owner_view):
        self.owner_view = owner_view
        forgotten = FORGOTTEN_SKILLS.get(owner_view.uid, [])
        options = [
            discord.SelectOption(label=name[:100], value=name[:100])
            for name in forgotten[:25]
        ]
        super().__init__(
            placeholder="다시 배우고 싶은 스킬을 선택하세요",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        view = self.owner_view
        view.selected_skill = self.values[0]
        view.clear_items()
        ch = CHARACTERS.get(view.uid)
        if ch and len(ch.get("skills", [])) >= 4:
            view.add_item(ForgottenSkillReplacementSelect(view))
        confirm = discord.ui.Button(label="수련복기 확정", style=discord.ButtonStyle.success, row=1)
        confirm.callback = view.confirm_recovery
        view.add_item(confirm)
        cancel = discord.ui.Button(label="취소", style=discord.ButtonStyle.secondary, row=1)
        cancel.callback = view.cancel_recovery
        view.add_item(cancel)
        note = (
            f"**{view.selected_skill}**을(를) 복기할까요? 흰 실 1개를 소모합니다."
            if ch and len(ch.get("skills", [])) < 4
            else f"**{view.selected_skill}**을(를) 복기합니다. 보유 기술이 4개이므로 대체할 기술도 선택한 뒤 확정하세요. 흰 실 1개를 소모합니다."
        )
        await interaction.response.edit_message(content=note, view=view)


class ForgottenSkillReplacementSelect(discord.ui.Select):
    def __init__(self, owner_view):
        self.owner_view = owner_view
        ch = CHARACTERS[owner_view.uid]
        options = [
            discord.SelectOption(label=name[:100], value=name[:100])
            for name in ch.get("skills", [])
        ]
        super().__init__(
            placeholder="대체할 현재 보유 기술을 선택하세요",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        self.owner_view.replace_skill = self.values[0]
        await interaction.response.edit_message(
            content=(
                f"복기할 기술: **{self.owner_view.selected_skill}**\n"
                f"대체할 기술: **{self.owner_view.replace_skill}**\n"
                "수련복기를 확정하면 흰 실 1개를 소모합니다."
            ),
            view=self.owner_view,
        )


class ForgottenSkillRecoveryView(discord.ui.View):
    def __init__(self, uid: str, owner_id: int):
        super().__init__(timeout=180)
        self.uid = str(uid)
        self.owner_id = int(owner_id)
        self.selected_skill = None
        self.replace_skill = None
        self.add_item(ForgottenSkillSelect(self))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("이 수련복기는 요청한 사용자만 진행할 수 있습니다.", ephemeral=True)
            return False
        return True

    async def cancel_recovery(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(content="수련복기를 취소했습니다. 재화는 소모되지 않았습니다.", view=None)

    async def confirm_recovery(self, interaction: discord.Interaction):
        ch = CHARACTERS.get(self.uid)
        if not ch or not self.selected_skill:
            await reply_error(interaction, "캐릭터 또는 복기할 스킬을 찾을 수 없습니다.")
            return
        forgotten = FORGOTTEN_SKILLS.get(self.uid, [])
        if self.selected_skill not in forgotten:
            await reply_error(interaction, "선택한 스킬의 잊어버린 기록을 찾을 수 없습니다. 다시 시도해주세요.")
            return
        if self.selected_skill in ch.get("skills", []):
            await reply_error(interaction, "이미 보유 중인 스킬입니다. 복기할 수 없습니다.")
            return
        inventory = ch.setdefault("currencies", {})
        if int(inventory.get("흰 실", 0)) < 1:
            await reply_error(interaction, "흰 실이 부족합니다. 필요 ×1")
            return

        skills = ch.setdefault("skills", [])
        replaced = None
        if len(skills) >= 4:
            if self.replace_skill not in skills:
                await reply_error(interaction, "보유 기술이 가득 찼습니다. 대체할 기술을 선택해주세요.")
                return
            index = skills.index(self.replace_skill)
            replaced = skills[index]
            skills[index] = self.selected_skill
            ch.setdefault("skill_tiers", {}).pop(replaced, None)
        else:
            skills.append(self.selected_skill)

        tier = load_skill_tiers().get(self.selected_skill)
        if tier:
            ch.setdefault("skill_tiers", {})[self.selected_skill] = tier
        if replaced:
            record_forgotten_skills(self.uid, [replaced])
        FORGOTTEN_SKILLS[self.uid].remove(self.selected_skill)
        if not FORGOTTEN_SKILLS[self.uid]:
            FORGOTTEN_SKILLS.pop(self.uid, None)
        inventory["흰 실"] = int(inventory.get("흰 실", 0)) - 1
        if inventory["흰 실"] <= 0:
            inventory.pop("흰 실", None)

        save_forgotten_skills()
        save_characters()
        await refresh_sheet(self.uid)
        self.stop()
        result = f"**{ch['name']}**이(가) **{self.selected_skill}**을(를) 수련복기했습니다. 흰 실 ×1 소모."
        if replaced:
            result += f"\n대체된 기술 **{replaced}**은(는) 잊어버린 기술 목록에 기록했습니다."
        await interaction.response.edit_message(content=result, view=None)


@bot.tree.command(name="기술수련", description="이화 수련장에서 스킬을 무작위로 습득합니다.")
@app_commands.describe(training="수련 단계", user="수련할 캐릭터 (생략 시 본인, 타인 지정은 관리자 전용)")
@app_commands.choices(training=[
    app_commands.Choice(name="기본수련 (흰 매듭 ×1)", value="기본수련"),
    app_commands.Choice(name="고급수련 (흰 매듭 ×2)", value="고급수련"),
    app_commands.Choice(name="심화수련 (흰 매듭 ×5)", value="심화수련"),
    app_commands.Choice(name="수련복기 (흰 실 ×1)", value="수련복기"),
])
async def skill_training(interaction: discord.Interaction, training: app_commands.Choice[str], user: Optional[discord.User] = None):
    target = user or interaction.user
    uid = str(target.id)
    if uid != str(interaction.user.id) and not is_server_admin(interaction):
        await reply_error(interaction, "다른 사용자를 대상으로 기술수련을 진행하려면 서버 관리자 권한이 필요합니다.")
        return
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다.")
        return
    if training.value == "수련복기":
        forgotten = FORGOTTEN_SKILLS.get(uid, [])
        if not forgotten:
            await reply_error(interaction, "복기할 수 있는 잊어버린 스킬이 없습니다.")
            return
        if int(ch.setdefault("currencies", {}).get("흰 실", 0)) < 1:
            await reply_error(interaction, "흰 실이 부족합니다. 필요 ×1")
            return
        await interaction.response.send_message(
            f"**{ch['name']}** — 복기할 스킬을 선택하세요. (흰 실 ×1)",
            view=ForgottenSkillRecoveryView(uid, interaction.user.id),
            ephemeral=True,
        )
        return
    config = TRAINING_TABLES[training.value]
    unlock_key = config.get("unlock")
    if unlock_key and not ch.get("currency_exploration_unlocks", {}).get(unlock_key, False):
        required = "전생 클리어" if unlock_key == "training_past_life" else "현생 클리어"
        await reply_error(interaction, f"{training.value}은(는) {required} 시 해금됩니다. 관리자에게 해금을 요청하세요.")
        return
    inventory = ch.setdefault("currencies", {})
    currency = config["currency"]
    if int(inventory.get(currency, 0)) < config["cost"]:
        await reply_error(interaction, f"{currency}가 부족합니다. 필요 ×{config['cost']} / 보유 ×{int(inventory.get(currency, 0))}")
        return
    tier_map = load_skill_tiers()
    catalog = load_skills()
    pools = {
        tier: [name for name in catalog if tier_map.get(name) == tier and name not in ch["skills"] and name not in ch.get("temporary_skills", []) and name not in NON_TRAINABLE_SKILLS and not name.endswith("[연계]")]
        for tier in config["weights"]
    }
    selected_tier = random.choices(
        list(config["weights"].keys()),
        weights=list(config["weights"].values()),
        k=1,
    )[0]
    if not pools.get(selected_tier):
        await reply_error(interaction, f"{selected_tier} 스킬 중 현재 습득 가능한 항목이 없어 수련을 진행하지 않았습니다. 재화는 차감되지 않았습니다.")
        return
    selected_skill = random.choice(pools[selected_tier])
    inventory[currency] = int(inventory.get(currency, 0)) - config["cost"]
    if inventory[currency] <= 0:
        inventory.pop(currency, None)
    result_text = (
        f"**{ch['name']}**의 {training.value} 결과\n"
        f"습득 시도 기술: **{selected_skill}** ({selected_tier})\n"
        f"소모 재화: {currency} ×{config['cost']}\n남은 {currency}: ×{int(inventory.get(currency, 0))}"
    )
    if len(ch.setdefault("skills", [])) >= 4:
        save_characters()
        view = SkillReplacementView(uid, interaction.user.id, [(selected_skill, selected_tier)])
        await interaction.response.send_message(
            result_text + "\n\n" + skill_acquisition_description(selected_skill)
            + "\n\n보유 기술이 최대 4개입니다. 기존 기술을 대체할까요?",
            view=view,
            ephemeral=True,
        )
        return
    ch["skills"].append(selected_skill)
    ch.setdefault("skill_tiers", {})[selected_skill] = selected_tier
    save_characters()
    await refresh_sheet(uid)
    await interaction.response.send_message(
        result_text + "\n기술을 습득했습니다.\n\n" + skill_acquisition_description(selected_skill),
        ephemeral=True,
    )


async def transfer_skill_autocomplete(interaction: discord.Interaction, current: str):
    ch = CHARACTERS.get(str(interaction.user.id))
    if not ch:
        return []
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name in ch.get("skills", [])
        if current.casefold() in str(name).casefold()
    ][:25]


@bot.tree.command(name="기술양도", description="보유한 기술 하나를 다른 캐릭터에게 즉시 양도합니다.")
@app_commands.describe(target_user="기술을 받을 사용자", skill="양도할 보유 기술")
@app_commands.autocomplete(skill=transfer_skill_autocomplete)
async def transfer_skill(interaction: discord.Interaction, target_user: discord.User, skill: str):
    sender_uid = str(interaction.user.id)
    receiver_uid = str(target_user.id)
    sender = CHARACTERS.get(sender_uid)
    receiver = CHARACTERS.get(receiver_uid)
    if not sender or not receiver:
        await reply_error(interaction, "양도자와 수령자 모두 등록된 캐릭터가 있어야 합니다.")
        return
    if sender_uid == receiver_uid:
        await reply_error(interaction, "자기 자신에게는 기술을 양도할 수 없습니다.")
        return
    if skill not in sender.get("skills", []):
        await reply_error(interaction, "양도할 기술을 보유하고 있지 않습니다.")
        return
    if skill in receiver.get("skills", []) or skill in receiver.get("temporary_skills", []):
        await reply_error(interaction, "받는 캐릭터가 이미 해당 기술을 보유하고 있습니다.")
        return
    if any(
        sender_uid in battle.get("players", []) + battle.get("enemies", [])
        or receiver_uid in battle.get("players", []) + battle.get("enemies", [])
        for battle in ACTIVE_BATTLES.values()
    ):
        await reply_error(interaction, "전투 중인 캐릭터는 기술을 양도하거나 받을 수 없습니다.")
        return

    sender["skills"].remove(skill)
    tier = sender.setdefault("skill_tiers", {}).pop(skill, None)
    receiver_tier = tier or load_skill_tiers().get(skill)
    save_characters()
    await refresh_sheet(sender_uid)

    if len(receiver.setdefault("skills", [])) >= 4:
        view = SkillReplacementView(receiver_uid, target_user.id, [(skill, receiver_tier or "미분류")])
        if interaction.channel:
            await interaction.channel.send(
                f"**{sender['name']}**이(가) **{receiver['name']}**에게 **{skill}**을(를) 양도했습니다.\n"
                f"{target_user.mention} 보유 기술이 가득 찼습니다. 아래에서 대체할 기술을 선택하거나 습득하지 않을 수 있습니다.\n\n"
                + skill_acquisition_description(skill),
                view=view,
            )
        await interaction.response.send_message("기술을 양도했습니다. 수령자에게 기술 선택 메시지를 보냈습니다.", ephemeral=True)
        return

    receiver.setdefault("skills", []).append(skill)
    if receiver_tier:
        receiver.setdefault("skill_tiers", {})[skill] = receiver_tier
    save_characters()
    await refresh_sheet(receiver_uid)
    await interaction.response.send_message(
        f"**{sender['name']}** → **{receiver['name']}** 기술 양도 완료: **{skill}**\n\n"
        + skill_acquisition_description(skill),
        ephemeral=False,
    )


async def item_skill_autocomplete(interaction: discord.Interaction, current: str):
    if getattr(interaction.namespace, "item", None) != "제독비책":
        return []
    names = ["대적출검세","진전살적세","향우격적세","우회신향전","용약일자세","초퇴방적세","식검사적세"]
    return [
        app_commands.Choice(name=name, value=name)
        for name in names if current.lower() in name.lower()
    ][:25]


async def item_use_autocomplete(interaction: discord.Interaction, current: str):
    ch = CHARACTERS.get(str(interaction.user.id))
    if not ch:
        return []
    usable = {e["name"] for e in load_items() if e.get("type") == "usable"}
    options = [
        app_commands.Choice(
            name=(name if item_is_non_stackable(name) else f"{name} ×{count}")[:100],
            value=name[:100],
        )
        for name, count in ch.setdefault("items", {}).items()
        if name in usable and count > 0 and current.lower() in name.lower()
    ]
    if (ch.get("artifact") == "e.g.o::밀랍날개 - 추락"
            and ego_is_active(ch) and "활공".startswith(current.lower())):
        options.append(app_commands.Choice(name="활공", value="활공"))
    return options[:25]


class LibraryBookBorrowView(discord.ui.View):
    def __init__(self, requester_id: int):
        super().__init__(timeout=180)
        self.requester_id = requester_id

    @discord.ui.button(label="책 대여", style=discord.ButtonStyle.primary, row=0)
    async def borrow_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("책 대여를 요청한 사용자만 버튼을 사용할 수 있습니다.", ephemeral=True)
            return
        if interaction.channel_id != LIBRARY_CHANNEL_ID:
            await interaction.response.send_message("도서관에서 책을 대여할 수 있습니다. 도서관 채널에서 이용해주세요.", ephemeral=True)
            return
        await refresh_expired_library_loans()
        now = library_now()
        if now.hour < 7:
            await interaction.response.edit_message(content="책 대여는 오전 7시 이후부터 가능합니다.", embed=None, view=None)
            return
        uid = str(interaction.user.id)
        if LIBRARY_LOANS.setdefault("daily", {}).get(uid) == library_service_day(now):
            await interaction.response.edit_message(content="오늘은 이미 책을 대여했습니다. 책 대여는 하루 1회만 가능합니다.", embed=None, view=None)
            return
        borrowed = set(LIBRARY_LOANS.setdefault("loans", {}).keys())
        ch = CHARACTERS.get(uid)
        if not ch:
            await interaction.response.edit_message(content="등록된 캐릭터가 없습니다. 먼저 /등록을 해주세요.", embed=None, view=None)
            return
        available = [
            entry for entry in load_items()
            if entry.get("library_book") and entry.get("name") in LIBRARY_BOOK_NAMES
            and entry.get("name") not in borrowed
            and int(ch.setdefault("items", {}).get(entry.get("name", ""), 0)) <= 0
        ]
        if not available:
            await interaction.response.edit_message(content="현재 대여할 수 있는 책이 없습니다. 다음 날 오전 7시 이후 다시 확인해주세요.", embed=None, view=None)
            return

        book = random.choice(available)
        book_name = str(book["name"])
        expiry = now.replace(hour=7, minute=0, second=0, microsecond=0) + timedelta(days=1)
        ch.setdefault("items", {})[book_name] = 1
        LIBRARY_LOANS["daily"][uid] = library_service_day(now)
        LIBRARY_LOANS["loans"][book_name] = {
            "uid": uid, "borrowed_at": now.isoformat(), "expires_at": expiry.isoformat()
        }
        save_library_loans()
        save_characters()
        await refresh_sheet(uid)
        embed = discord.Embed(
            title="도서 대여 완료",
            description=f"오늘의 책은 **{book_name}**입니다.\n\n{book.get('desc', '책의 효과가 적용됩니다.')}\n\n대여한 책은 다음 날 오전 7시에 반납 처리됩니다.",
            color=discord.Color.green(),
        )
        await interaction.response.edit_message(embed=embed, view=None)


@bot.tree.command(name="책대여", description="도서관에서 오늘의 책을 하루 동안 무작위로 대여합니다.")
async def borrow_library_book(interaction: discord.Interaction):
    if interaction.channel_id != LIBRARY_CHANNEL_ID:
        await reply_error(interaction, "여기는 도서관이 아닙니다. 도서관 채널에서 책을 대여해주세요.")
        return
    uid = str(interaction.user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다. 먼저 /등록을 해주세요.")
        return
    await refresh_expired_library_loans()
    now = library_now()
    if now.hour < 7:
        await reply_error(interaction, "책 대여는 오전 7시 이후부터 가능합니다. 오전 7시가 지난 뒤 다시 이용해주세요.")
        return
    if LIBRARY_LOANS.setdefault("daily", {}).get(uid) == library_service_day(now):
        await reply_error(interaction, "오늘은 이미 책을 대여했습니다. 책 대여는 하루 1회만 가능합니다.")
        return
    borrowed = set(LIBRARY_LOANS.setdefault("loans", {}).keys())
    available = [
        entry for entry in load_items()
        if entry.get("library_book") and entry.get("name") in LIBRARY_BOOK_NAMES
        and entry.get("name") not in borrowed
        and int(ch.setdefault("items", {}).get(entry.get("name", ""), 0)) <= 0
    ]
    if not available:
        await reply_error(interaction, "현재 대여할 수 있는 책이 없습니다. 다음 날 오전 7시 이후 다시 확인해주세요.")
        return
    embed = discord.Embed(
        title="도서관 — 오늘의 책 대여",
        description="당신이 빌릴 오늘의 책은 무엇일까요?",
        color=discord.Color.blurple(),
    )
    await interaction.response.send_message(
        embed=embed, view=LibraryBookBorrowView(interaction.user.id), ephemeral=True
    )


@bot.tree.command(name="아이템사용", description="보유한 사용 아이템 또는 활공 효과를 사용합니다.")
@app_commands.describe(item="사용할 아이템 또는 활공", amount="활공 시 소모할 정신력 (최대 20)", skill="제독비책으로 다시 획득할 기술")
@app_commands.autocomplete(item=item_use_autocomplete, skill=item_skill_autocomplete)
async def use_item(interaction: discord.Interaction, item: str, amount: Optional[int] = None, skill: Optional[str] = None):
    uid = str(interaction.user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다.")
        return
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터만 아이템을 사용할 수 있습니다.")
        return
    if item == "활공":
        if ch.get("artifact") != "e.g.o::밀랍날개 - 추락" or not ego_is_active(ch):
            await reply_error(interaction, "밀랍날개 개화 상태에서만 활공을 사용할 수 있습니다.")
            return
        if amount is None or amount < 1 or amount > 20:
            await reply_error(interaction, "소모할 정신력을 1~20 사이로 입력해주세요.")
            return
        current_mentality = int(ch.get("mentality", 0))
        if current_mentality < amount:
            await reply_error(interaction, f"정신력이 부족합니다. (필요 {amount} / 현재 {current_mentality})")
            return
        ch["mentality"] = current_mentality - amount
        healed = apply_healing(ch, amount)
        save_characters()
        await refresh_sheet(uid)
        await interaction.response.send_message(
            f"**활공** 사용 완료 — 정신력 -{amount}, 체력 +{healed} "
            f"({ch['hp']}/{ch.get('max_hp', 100)})",
            ephemeral=True,
        )
        return
    if amount is not None:
        await reply_error(interaction, "정신력 소모량은 활공을 선택했을 때만 입력할 수 있습니다.")
        return
    if item != "제독비책" and skill is not None:
        await reply_error(interaction, "기술 선택은 제독비책을 사용할 때만 입력할 수 있습니다.")
        return
    if item == "제독비책":
        inventory = ch.setdefault("items", {})
        if int(inventory.get(item, 0)) <= 0:
            await reply_error(interaction, "제독비책을 보유하고 있지 않습니다.")
            return
        if skill not in ["대적출검세","진전살적세","향우격적세","우회신향전","용약일자세","초퇴방적세","식검사적세"]:
            await reply_error(interaction, "제독비책으로 획득할 제독검술 기술을 선택해주세요.")
            return
        if skill in ch["skills"]:
            await reply_error(interaction, "이미 보유한 기술입니다.")
            return
        # 제독비책은 소모 아이템이 아닙니다.
        if len(ch.setdefault("skills", [])) >= 4:
            save_characters()
            view = SkillReplacementView(uid, interaction.user.id, [(skill, "특급")])
            await interaction.response.send_message(
                f"**제독비책** 사용 — 새 기술 **{skill}**을(를) 획득할 수 있습니다.\n"
                "보유 기술이 최대 4개입니다. 대체할 기술을 선택하거나 습득하지 않을 수 있습니다.",
                view=view,
                ephemeral=True,
            )
            return
        ch["skills"].append(skill)
        ch.setdefault("skill_tiers", {})[skill] = "특급"
        save_characters()
        await refresh_sheet(uid)
        await interaction.response.send_message(f"**제독비책** 사용 완료 — **{skill}** 획득.", ephemeral=True)
        return
    if item == "일회용 괴언어 해독 장치":
        inventory = ch.setdefault("items", {})
        if int(inventory.get(item, 0)) <= 0:
            await reply_error(interaction, "해독 장치를 보유하고 있지 않습니다.")
            return
        current_doc = next((name for name in ["알 수 없는 언어로 적힌 고서","■■■■","■■검■","제■검■","제■검보"] if int(inventory.get(name, 0)) > 0), None)
        if not current_doc:
            await reply_error(interaction, "해독할 고서 또는 해독 단계 문서를 보유하고 있지 않습니다.")
            return
        document_stages = ["알 수 없는 언어로 적힌 고서", "■■■■", "■■검■", "제■검■", "제■검보"]
        current_index = document_stages.index(current_doc)
        next_doc = document_stages[current_index + 1] if current_index < len(document_stages) - 1 else None
        if current_doc == "제■검보":
            weapon_state = ch.setdefault("weapon_state", {})
            if weapon_state.get("naksang_battle_completed"):
                await reply_error(interaction, "이미 낙상(落想)을 격파했습니다. 제독검보 해석은 완료된 상태입니다.")
                return
            if weapon_state.get("naksang_unlocked"):
                await reply_error(interaction, "제■검보 해석은 이미 성공했습니다. 관리자에게 낙상(落想) 1대1 보스전을 시작해 달라고 요청하세요.")
                return
            # 최종 문서는 보존하고, 일회용 해독 장치는 아래에서 사용 성공 시 1개 소모합니다.
            weapon_state["naksang_unlocked"] = True
        else:
            # 고서는 다음 단계 문서로 변환됩니다.
            inventory[current_doc] = int(inventory.get(current_doc, 0)) - 1
            if inventory[current_doc] <= 0:
                inventory.pop(current_doc, None)
        # 일회용 괴언어 해독 장치는 해독이 정상 진행된 경우에만 1개 소모합니다.
        inventory[item] = int(inventory.get(item, 0)) - 1
        if inventory[item] <= 0:
            inventory.pop(item, None)
        reward_names = {"■■■■":["대적출검세"],"■■검■":["진전살적세","향우격적세"],"제■검■":["우회신향전","용약일자세"],"제■검보":["초퇴방적세"]}.get(next_doc, []) if next_doc else []
        overflow_rewards = []
        for skill_name in reward_names:
            if skill_name in ch.setdefault("skills", []):
                continue
            if len(ch["skills"]) >= 4:
                overflow_rewards.append((skill_name, "특급"))
            else:
                ch["skills"].append(skill_name)
                ch.setdefault("skill_tiers", {})[skill_name] = "특급"
        result_lines = []
        if next_doc:
            inventory[next_doc] = int(inventory.get(next_doc, 0)) + 1
            result_lines.append(f"해독 결과: **{next_doc}**")
        else:
            result_lines.append("제■검보 해석 성공 — **낙상(落想) 1대1 보스전 개방**")
            result_lines.append("관리자에게 /전투시작으로 도전을 시작해 달라고 요청하세요.")
            result_lines.append("제독검보와 나머지 보상은 낙상 격파 후 획득합니다.")
        if reward_names:
            result_lines.append("획득 기술: " + ", ".join(f"**{n}**" for n in reward_names))
        save_characters()
        await refresh_sheet(uid)
        if overflow_rewards:
            view = SkillReplacementView(uid, interaction.user.id, overflow_rewards)
            await interaction.response.send_message(
                "**일회용 괴언어 해독 장치** 사용 완료 — " + "\n".join(result_lines)
                + "\n\n추가 기술을 습득할 수 있지만 보유 기술이 최대 4개입니다. 각 기술마다 대체 여부를 선택해주세요.",
                view=view,
                ephemeral=True,
            )
        else:
            await interaction.response.send_message("**일회용 괴언어 해독 장치** 사용 완료 — " + "\n".join(result_lines), ephemeral=True)
        return
    catalog = next((e for e in load_items() if e.get("name") == item), None)
    if not catalog or catalog.get("type") != "usable":
        await reply_error(interaction, "사용할 수 있는 아이템이 아닙니다.")
        return
    inventory = ch.setdefault("items", {})
    if int(inventory.get(item, 0)) <= 0:
        await reply_error(interaction, "아이템을 보유하고 있지 않습니다.")
        return
    special_effect = catalog.get("consumable_effect")
    if special_effect:
        state = ch.setdefault("weapon_state", {})
        result = []
        random_currency_rewards = special_effect.get("random_currency_rewards", {})
        for currency_name, reward_range in random_currency_rewards.items():
            minimum = int(reward_range.get("min", 0))
            maximum = int(reward_range.get("max", 5))
            if maximum < minimum:
                minimum, maximum = maximum, minimum
            amount_gained = random.randint(minimum, maximum)
            if amount_gained > 0:
                ch.setdefault("currencies", {})[currency_name] = (
                    int(ch.setdefault("currencies", {}).get(currency_name, 0)) + amount_gained
                )
            result.append(f"{currency_name} +{amount_gained}")
        heal = int(special_effect.get("heal", 0))
        if special_effect.get("heal_lost_divisor"):
            lost = max(0, int(ch.get("max_hp", 100)) - int(ch.get("hp", 0)))
            heal += int(special_effect.get("heal_base", 0)) + lost // max(1, int(special_effect["heal_lost_divisor"]))
        if special_effect.get("snowball_heal") and (
            ch.get("ego_awakened_name") == "SnowBall" or ch.get("name") == "SnowBall"
            or ch.get("ego_state", {}).get("name") == "만년빙괴"
        ):
            heal = int(special_effect["snowball_heal"])
            before = int(ch.get("mentality", 0))
            ch["mentality"] = clamp_mentality(before + int(special_effect.get("snowball_mentality", 0)))
            result.append(f"정신력 {ch['mentality']-before:+d}")
        if heal:
            actual_heal = apply_healing(ch, heal)
            result.append(f"체력 +{actual_heal}")
        if special_effect.get("mentality"):
            before = int(ch.get("mentality", 0))
            ch["mentality"] = clamp_mentality(before + int(special_effect["mentality"]))
            result.append(f"정신력 {ch['mentality']-before:+d}")
        if special_effect.get("nonlethal_damage"):
            requested = int(special_effect["nonlethal_damage"])
            actual = min(requested, max(0, int(ch.get("hp", 0)) - 1))
            ch["hp"] = max(0, int(ch.get("hp", 0)) - actual)
            result.append(f"체력 -{actual} (사망 방지)")
        if special_effect.get("cost_hp"):
            cost_hp = int(special_effect["cost_hp"])
            if int(ch.get("hp", 0)) < cost_hp:
                await reply_error(interaction, f"체력이 부족합니다. (필요 {cost_hp} / 현재 {ch.get('hp', 0)})")
                return
            ch["hp"] = int(ch.get("hp", 0)) - cost_hp
            result.append(f"체력 -{cost_hp}")
        if special_effect.get("burn"):
            gained = add_keyword(ch, "화상", int(special_effect["burn"]))
            result.append(f"화상 +{gained}")
        for status_name, reduction in special_effect.get("reduce_status", {}).items():
            before_status = max(0, int(ch.setdefault("statuses", {}).get(status_name, 0)))
            removed = min(before_status, max(0, int(reduction)))
            if before_status - removed:
                ch["statuses"][status_name] = before_status - removed
            else:
                ch["statuses"].pop(status_name, None)
            result.append(f"{status_name} -{removed}")
        if special_effect.get("turn_start_status"):
            state.setdefault("turn_start_timers", []).append({
                "label": item, "status": str(special_effect["turn_start_status"]),
                "amount": int(special_effect.get("turn_start_amount", 1)),
                "remaining": int(special_effect.get("duration", 1)),
            })
            result.append(f"{int(special_effect.get('duration', 1))}턴간 턴 시작 시 {special_effect['turn_start_status']} +{int(special_effect.get('turn_start_amount', 1))}")
        if special_effect.get("random_status"):
            candidates = [str(entry.get("name")) for entry in load_status_keywords()
                          if entry.get("name") and entry.get("name") not in ("기법", "진동")]
            if candidates:
                chosen = random.choice(candidates)
                baseline = max(0, int(ch.setdefault("statuses", {}).get(chosen, 0)))
                gained = add_keyword(ch, chosen, int(special_effect.get("random_status", 1)))
                previous = state.setdefault("brick_temporary_statuses", {}).get(chosen)
                if isinstance(previous, dict):
                    previous["added"] = int(previous.get("added", 0)) + gained
                else:
                    state["brick_temporary_statuses"][chosen] = {"baseline": baseline, "added": gained}
                result.append(f"무작위 상태이상: {chosen} +{gained} (이번 턴)")
        if special_effect.get("current_cost") or special_effect.get("next_turn_cost"):
            _, active_battle = find_battle_for_character(ch)
            if not active_battle:
                await reply_error(interaction, "이 아이템은 전투 중에만 사용할 수 있습니다.")
                return
            current_gain = int(special_effect.get("current_cost", 0))
            if current_gain:
                ch["cost"] = max(0, int(ch.get("cost", 0)) + current_gain)
                result.append(f"이번 턴 코스트 +{current_gain}")
            next_gain = int(special_effect.get("next_turn_cost", 0))
            if next_gain:
                state["next_turn_cost_modifier"] = int(state.get("next_turn_cost_modifier", 0)) + next_gain
                result.append(f"다음 턴 코스트 {next_gain:+d}")
        if special_effect.get("random_opponents_status"):
            _, active_battle = find_battle_for_character(ch)
            if not active_battle:
                await reply_error(interaction, "이 아이템은 전투 중에만 사용할 수 있습니다.")
                return
            own_uid = next((member_uid for member_uid in active_battle.get("players", []) + active_battle.get("enemies", [])
                            if CHARACTERS.get(member_uid) is ch), None)
            own_team = "players" if own_uid in active_battle.get("players", []) else "enemies"
            opponents = [member_uid for member_uid in active_battle.get("enemies" if own_team == "players" else "players", [])
                         if member_uid in CHARACTERS and not is_dead(CHARACTERS[member_uid])]
            if not opponents:
                await reply_error(interaction, "흑역사를 부여할 생존한 적이 없습니다.")
                return
            count = random.randint(int(special_effect.get("min_targets", 1)),
                                   min(int(special_effect.get("max_targets", 3)), len(opponents)))
            chosen_targets = random.sample(opponents, count)
            status_name = str(special_effect["random_opponents_status"])
            for target_uid in chosen_targets:
                gained = add_keyword(CHARACTERS[target_uid], status_name, 1)
                result.append(f"{CHARACTERS[target_uid]['name']}: {status_name} +{gained}")
        if special_effect.get("status"):
            gained = add_keyword(ch, str(special_effect["status"]), int(special_effect.get("status_amount", 1)))
            result.append(f"{special_effect['status']} +{gained}")
        if special_effect.get("clash_bonus"):
            state["consumable_clash_bonus"] = int(special_effect["clash_bonus"])
            result.append(f"이번 턴 합 위력 +{int(special_effect['clash_bonus'])}")
        if special_effect.get("incoming_reduction"):
            ch.setdefault("turn_defenses", []).append({
                "kind": "incoming_damage_reduction",
                "amount": int(special_effect["incoming_reduction"]),
                "turns": 1,
            })
            result.append(f"이번 턴 받는 피해 -{int(special_effect['incoming_reduction'])}")
        if special_effect.get("delayed_mentality"):
            state.setdefault("consumable_timers", []).append({
                "label": item, "remaining": int(special_effect.get("delay", 1)),
                "delayed_mentality": int(special_effect["delayed_mentality"]),
            })
            result.append(f"{int(special_effect.get('delay', 1))}턴 뒤 정신력 {int(special_effect['delayed_mentality']):+d}")
        if special_effect.get("periodic_heal") or special_effect.get("periodic_mentality"):
            state.setdefault("consumable_timers", []).append({
                "label": item, "remaining": int(special_effect.get("duration", 1)),
                "periodic_heal": int(special_effect.get("periodic_heal", 0)),
                "periodic_mentality": int(special_effect.get("periodic_mentality", 0)),
            })
            result.append(f"{int(special_effect.get('duration', 1))}턴간 턴 종료 시 지속 효과")
        if special_effect.get("disable_random_skill"):
            candidates = [name for name in ch.get("skills", []) if name in load_skills()]
            if candidates:
                disabled = random.choice(candidates)
                state["disabled_skill_next_turn"] = disabled
                state["disabled_skill_turns"] = 2
                result.append(f"다음 턴 사용 불가 기술: {disabled}")
            else:
                result.append("사용할 보유 기술이 없어 사용 불가 효과는 발생하지 않음")
        if item_consumed_on_use(item):
            inventory[item] = int(inventory.get(item, 0)) - 1
            if inventory[item] <= 0:
                inventory.pop(item, None)
        save_characters()
        await refresh_sheet(uid)
        await interaction.response.send_message(
            f"**{item}** 사용 완료 — " + " / ".join(result), ephemeral=True
        )
        return
    activation = catalog.get("activation", {})
    condition = activation.get("condition", {})
    stat = condition.get("stat")
    value = int(condition.get("value", 0))
    if stat and int(ch.get(stat, 0)) < value:
        await reply_error(interaction, f"사용 조건을 만족하지 않습니다. (필요 {value} / 현재 {ch.get(stat, 0)})")
        return
    cost = activation.get("cost", {})
    cost_stat, cost_amount = cost.get("stat"), int(cost.get("amount", 0))
    if cost_stat:
        ch[cost_stat] = int(ch.get(cost_stat, 0)) - cost_amount
    grant = activation.get("grant", {})
    grant_lines = []
    if grant.get("status"):
        add_keyword(ch, str(grant["status"]), int(grant.get("amount", 1)), lines=grant_lines)
    if item_consumed_on_use(item):
        inventory[item] -= 1
        if inventory[item] <= 0:
            inventory.pop(item, None)
    save_characters()
    await refresh_sheet(uid)
    await interaction.response.send_message(
        f"**{item}** 사용 완료 — {grant.get('status', '효과')} 적용. "
        f"{cost.get('stat', '')} -{cost_amount}"
        + (("\n" + "\n".join(grant_lines)) if grant_lines else ""),
        ephemeral=True,
    )


def equip_character_item(
    ch: dict, slot: str, selected: Optional[str], *, return_previous: bool = True
) -> None:
    """장착/해제 시 인벤토리와 장착 슬롯의 장비 수량을 각각 관리합니다."""
    previous = ch.get(slot)
    if previous == selected:
        return
    if slot in ("ego_gift_hp", "ego_gift_clash"):
        inventory = ch.setdefault("items", {})
        other_slot = "ego_gift_clash" if slot == "ego_gift_hp" else "ego_gift_hp"
        expected_category = "hp" if slot == "ego_gift_hp" else "clash"
        if selected and (
            int(inventory.get(selected, 0)) <= 0
            or ego_gift_category(selected) != expected_category
            or ch.get(other_slot) == selected
        ):
            return
        if previous and return_previous:
            inventory[previous] = int(inventory.get(previous, 0)) + 1
        if selected:
            inventory[selected] = int(inventory.get(selected, 0)) - 1
            if inventory[selected] <= 0:
                inventory.pop(selected, None)
        ch[slot] = selected
        if slot == "ego_gift_clash":
            state = ch.setdefault("weapon_state", {})
            if previous == "비자유노동" or selected == "비자유노동":
                state.pop("비자유노동_윤허되지_않은_사직_합보정", None)
            if previous == "비디오테이프" or selected == "비디오테이프":
                state.pop("비디오테이프_사용횟수", None)
                state.pop("비디오테이프_할인스킬", None)
        return
    inventory = ch.setdefault("equipment_inventory", {})
    if previous and return_previous:
        inventory[previous] = int(inventory.get(previous, 0)) + 1
    if selected:
        available = int(inventory.get(selected, 0))
        if available > 0:
            inventory[selected] = available - 1
            if inventory[selected] <= 0:
                inventory.pop(selected, None)
    ch[slot] = selected
    # 예지안 키워드는 장착 시가 아니라 전투 시작 시 지급합니다.
    if slot == "weapon" and selected in WEAPON_DURABILITY_MAX:
        get_weapon_durability(ch, selected)
    if slot == "weapon" and selected == "천퇴성도" and previous != "천퇴성도":
        ch.setdefault("weapon_state", {}).setdefault("천퇴성도_uses", 0)


async def equipment_autocomplete(interaction: discord.Interaction, current: str):
    uid = str(interaction.user.id)
    ch = CHARACTERS.get(uid)
    slot = getattr(interaction.namespace, "slot", None)
    # 일부 discord.py 버전/상황에서는 선택값이 Choice 형태로 전달될 수 있습니다.
    slot = getattr(slot, "value", slot)
    if not ch or (slot not in EQUIP_SLOTS and slot not in ("ego_gift_hp", "ego_gift_clash")):
        return []
    if slot in ("ego_gift_hp", "ego_gift_clash"):
        expected_category = "hp" if slot == "ego_gift_hp" else "clash"
        other_slot = "ego_gift_clash" if slot == "ego_gift_hp" else "ego_gift_hp"
        catalog_names = {
            str(entry.get("name", "")).strip()
            for entry in load_items()
            if ego_gift_category(str(entry.get("name", ""))) == expected_category
            and str(entry.get("name", "")) != ch.get(other_slot)
        }
        inventory = ch.get("items", {})
    else:
        _, group = EQUIP_SLOTS[slot]
        catalog = load_equipment().get(group, [])
        catalog_names = {
            str(entry.get("name", "")).strip()
            for entry in catalog if isinstance(entry, dict) and entry.get("name")
        }
        inventory = ch.get("equipment_inventory", {})
    if not isinstance(inventory, dict):
        inventory = {}
    query = str(current or "").strip().casefold()

    # 해제 항목은 검색어와 무관하게 항상 첫 번째에 둡니다.
    options = [
        app_commands.Choice(name="해제 (현재 장비 해제)", value=NONE_VALUE)
    ]
    if query in ("해제", "없음", "없"):
        return options

    for name, raw_count in inventory.items():
        name = str(name).strip()
        try:
            count = int(raw_count)
        except (TypeError, ValueError):
            continue
        if name not in catalog_names or count <= 0 or (query and query not in name.casefold()):
            continue
        options.append(
            app_commands.Choice(name=f"{name} ×{count}"[:100], value=name[:100])
        )
        if len(options) >= 25:
            break
    return options


@bot.tree.command(name="장비해제", description="장착 중인 무기·방어구·아티팩트·에고기프트를 해제합니다.")
@app_commands.describe(slot="해제할 장비 부위")
@app_commands.choices(slot=[
    app_commands.Choice(name="무기", value="weapon"),
    app_commands.Choice(name="방어구", value="armor"),
    app_commands.Choice(name="아티팩트", value="artifact"),
    app_commands.Choice(name="체력 에고기프트", value="ego_gift_hp"),
    app_commands.Choice(name="합 위력 에고기프트", value="ego_gift_clash"),
])
async def unequip(interaction: discord.Interaction, slot: app_commands.Choice[str]):
    uid = str(interaction.user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다. /등록을 먼저 해주세요.")
        return
    if slot.value not in EQUIP_SLOTS and slot.value not in ("ego_gift_hp", "ego_gift_clash"):
        await reply_error(interaction, "올바른 장비 부위가 아닙니다.")
        return
    label = {"ego_gift_hp": "체력 에고기프트", "ego_gift_clash": "합 위력 에고기프트"}.get(slot.value, EQUIP_SLOTS.get(slot.value, ("", ""))[0])
    current = ch.get(slot.value)
    if not current:
        await reply_error(interaction, f"현재 장착 중인 {label}이(가) 없습니다.")
        return
    equip_character_item(ch, slot.value, None)
    save_characters()
    await refresh_sheet(uid)
    await interaction.response.send_message(
        f"**{ch['name']}** — {label} **{current}** 해제 완료.",
        ephemeral=True,
    )


@bot.tree.command(name="장착", description="무기·방어구·아티팩트·체력/합 위력 에고기프트를 장착하거나 해제합니다.")
@app_commands.describe(slot="장비 부위", equipment="장착할 장비를 선택하거나 '해제'를 선택하세요")
@app_commands.choices(slot=[
    app_commands.Choice(name="무기", value="weapon"),
    app_commands.Choice(name="방어구", value="armor"),
    app_commands.Choice(name="아티팩트", value="artifact"),
    app_commands.Choice(name="체력 에고기프트", value="ego_gift_hp"),
    app_commands.Choice(name="합 위력 에고기프트", value="ego_gift_clash"),
])
@app_commands.autocomplete(equipment=equipment_autocomplete)
async def equip(interaction: discord.Interaction, slot: app_commands.Choice[str], equipment: str):
    uid = str(interaction.user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록된 캐릭터가 없습니다. /등록을 먼저 해주세요.")
        return
    if slot.value not in EQUIP_SLOTS and slot.value not in ("ego_gift_hp", "ego_gift_clash"):
        await reply_error(interaction, "올바르지 않은 장비 부위입니다.")
        return
    selected = None if equipment == NONE_VALUE or equipment == "없음" else equipment
    if selected is not None:
        if slot.value in ("ego_gift_hp", "ego_gift_clash"):
            expected_category = "hp" if slot.value == "ego_gift_hp" else "clash"
            other_slot = "ego_gift_clash" if slot.value == "ego_gift_hp" else "ego_gift_hp"
            count = int(ch.setdefault("items", {}).get(selected, 0))
            if ego_gift_category(selected) != expected_category or count <= 0 or ch.get(other_slot) == selected:
                await reply_error(interaction, "해당 에고기프트를 보유하고 있지 않거나 이 슬롯에 장착할 수 없습니다.")
                return
        else:
            _, group = EQUIP_SLOTS[slot.value]
            catalog_names = {str(e.get("name", "")) for e in load_equipment().get(group, [])}
            count = int(ch.setdefault("equipment_inventory", {}).get(selected, 0))
            if selected not in catalog_names or count <= 0:
                await reply_error(interaction, "해당 장비를 보유하고 있지 않습니다. 먼저 제작해야 합니다.")
                return
    equip_character_item(ch, slot.value, selected)
    save_characters()
    await refresh_sheet(uid)
    label = {"ego_gift_hp": "체력 에고기프트", "ego_gift_clash": "합 위력 에고기프트"}.get(slot.value, EQUIP_SLOTS.get(slot.value, ("", ""))[0])
    await interaction.response.send_message(
        f"**{ch['name']}** — {label}: **{selected or '없음'}**",
        ephemeral=True,
    )


async def transfer_asset_autocomplete(interaction: discord.Interaction, current: str):
    uid = str(interaction.user.id)
    ch = CHARACTERS.get(uid)
    category = getattr(interaction.namespace, "category", None)
    if not ch:
        return []
    if category == "아이템":
        inventory = ch.setdefault("items", {})
        valid_names = {str(e.get("name", "")) for e in load_items()}
    elif category == "재화":
        inventory = ch.setdefault("currencies", {})
        valid_names = {str(e.get("name", "")) for e in load_currencies()}
    elif category in ("무기", "방어구", "아티팩트"):
        group = {"무기": "weapons", "방어구": "armors", "아티팩트": "artifacts"}[category]
        inventory = ch.setdefault("equipment_inventory", {})
        valid_names = {str(e.get("name", "")) for e in load_equipment().get(group, [])}
    else:
        return []
    return [
        app_commands.Choice(
            name=(name if category == "아이템" and item_is_non_stackable(name) else f"{name} ×{int(count)}")[:100],
            value=name[:100],
        )
        for name, count in inventory.items()
        if name in valid_names and int(count) > 0 and current.lower() in name.lower()
    ][:25]


@bot.tree.command(name="양도", description="보유한 아이템·재화·장비를 다른 플레이어에게 양도합니다.")
@app_commands.describe(recipient="받을 플레이어", category="양도할 물품 종류", asset="양도할 물품", amount="양도할 수량")
@app_commands.choices(category=[
    app_commands.Choice(name="아이템", value="아이템"),
    app_commands.Choice(name="재화", value="재화"),
    app_commands.Choice(name="무기", value="무기"),
    app_commands.Choice(name="방어구", value="방어구"),
    app_commands.Choice(name="아티팩트", value="아티팩트"),
])
@app_commands.autocomplete(asset=transfer_asset_autocomplete)
async def transfer_asset(interaction: discord.Interaction, recipient: discord.Member, category: app_commands.Choice[str], asset: str, amount: app_commands.Range[int, 1, 100000000] = 1):
    sender_uid = str(interaction.user.id)
    recipient_uid = str(recipient.id)
    if sender_uid == recipient_uid:
        await reply_error(interaction, "자기 자신에게는 양도할 수 없습니다.")
        return
    sender = CHARACTERS.get(sender_uid)
    receiver = CHARACTERS.get(recipient_uid)
    if not sender:
        await reply_error(interaction, "등록된 캐릭터가 없습니다. 먼저 /등록을 해주세요.")
        return
    if not receiver:
        await reply_error(interaction, "받는 플레이어가 캐릭터를 등록하지 않았습니다.")
        return
    kind = category.value
    if kind == "아이템":
        inventory_key = "items"
        valid_names = {str(e.get("name", "")) for e in load_items()}
    elif kind == "재화":
        inventory_key = "currencies"
        valid_names = {str(e.get("name", "")) for e in load_currencies()}
    elif kind in ("무기", "방어구", "아티팩트"):
        inventory_key = "equipment_inventory"
        group = {"무기": "weapons", "방어구": "armors", "아티팩트": "artifacts"}[kind]
        valid_names = {str(e.get("name", "")) for e in load_equipment().get(group, [])}
    else:
        await reply_error(interaction, "올바르지 않은 물품 종류입니다.")
        return
    if asset not in valid_names:
        await reply_error(interaction, "해당 종류에 존재하지 않는 물품입니다.")
        return
    sender_inventory = sender.setdefault(inventory_key, {})
    owned = int(sender_inventory.get(asset, 0))
    if inventory_key == "items" and item_is_non_stackable(asset):
        if amount != 1:
            await reply_error(interaction, f"{asset}은(는) 개수를 지정할 수 없는 아이템입니다. 양도 수량은 1로만 설정할 수 있습니다.")
            return
        if int(receiver.setdefault(inventory_key, {}).get(asset, 0)) > 0:
            await reply_error(interaction, f"받는 캐릭터가 이미 {asset}을(를) 보유하고 있습니다.")
            return
    if owned < amount:
        await reply_error(interaction, f"보유 수량이 부족합니다. (보유 {owned} / 요청 {amount})")
        return
    sender_inventory[asset] = owned - amount
    if sender_inventory[asset] <= 0:
        sender_inventory.pop(asset, None)
    receiver_inventory = receiver.setdefault(inventory_key, {})
    receiver_inventory[asset] = 1 if inventory_key == "items" and item_is_non_stackable(asset) else int(receiver_inventory.get(asset, 0)) + amount
    save_characters()
    await refresh_sheet(sender_uid)
    await refresh_sheet(recipient_uid)
    await interaction.response.send_message(
        f"**{sender['name']}** → **{receiver['name']}**\n{kind} **{asset}**" + ("" if inventory_key == "items" and item_is_non_stackable(asset) else f" ×{amount}") + " 양도 완료.",
        ephemeral=True,
    )

# ==================================
# 캐릭터 관리 UI
# ==================================

PAGE_GEAR = 0   # 장비 · 스킬
PAGE_INV = 1    # 아이템 · 상태이상
PAGE_CLASH = 2  # 합 설정


class EquipSelect(discord.ui.Select):
    """무기 / 방어구 / 아티팩트 드롭다운 (equipment.json 기반)"""

    def __init__(self, uid: str, slot: str, row: int, weapon_page: int = 0):
        label, key = EQUIP_SLOTS[slot]
        self.uid = uid
        self.slot = slot
        current = CHARACTERS[uid].get(slot)
        entries = load_equipment().get(key, [])
        entries = entries[weapon_page * 24:(weapon_page + 1) * 24]

        options = [discord.SelectOption(label="없음", value=NONE_VALUE, default=current is None)]
        seen = set()
        for entry in entries:
            name = str(entry.get("name", ""))[:100]
            if not name or name in seen or len(options) >= 25:
                continue
            seen.add(name)
            options.append(
                discord.SelectOption(
                    label=name,
                    value=name,
                    description=(str(entry.get("desc", ""))[:100] or None),
                    default=(name == current),
                )
            )
        super().__init__(placeholder=f"{label} 선택", options=options, row=row)

    async def callback(self, interaction: discord.Interaction):
        value = self.values[0]
        ch = CHARACTERS[self.uid]
        selected = None if value == NONE_VALUE else value
        equip_character_item(ch, self.slot, selected)
        save_characters()
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid), view=ManageView(self.uid, self.view.page, self.view.skill_page, self.view.weapon_page, self.view.status_page)
        )
        await refresh_sheet(self.uid)


class SkillSelect(discord.ui.Select):
    """스킬 드롭다운 - 여러 개 선택 가능 (skills.json 기반)"""

    def __init__(self, uid: str, row: int, page: int = 0):
        self.uid = uid
        self.page = page
        owned = set(CHARACTERS[uid]["skills"])
        catalog = [
            (name, skill) for name, skill in load_skills().items()
            if not skill.get("enemy_preset")
        ]
        self.page_count = max(1, (len(catalog) + 24) // 25)

        options = []
        for name, sk in catalog[page * 25:(page + 1) * 25]:
            body = skill_bits(sk)
            options.append(
                discord.SelectOption(
                    label=name[:100],
                    value=name[:100],
                    description=body[:100] or None,
                    default=name in owned,
                )
            )

        if options:
            super().__init__(
                placeholder=f"스킬 선택 ({page + 1}/{self.page_count}페이지)",
                min_values=0,
                max_values=max(len(owned.intersection({name for name, _ in catalog[page * 25:(page + 1) * 25]})), min(len(options), max(1, 4 - sum(1 for n in CHARACTERS[uid]["skills"] if n not in {name for name, _ in catalog[page * 25:(page + 1) * 25]})))),
                options=options,
                row=row,
            )
        else:
            # 선택지가 비어 있으면 Discord 가 거부하므로 안내용 비활성 드롭다운
            super().__init__(
                placeholder="skills.json 에 스킬이 없습니다",
                options=[discord.SelectOption(label="없음", value=NONE_VALUE)],
                disabled=True,
                row=row,
            )

    async def callback(self, interaction: discord.Interaction):
        ch = CHARACTERS[self.uid]
        shown = {o.value for o in self.options}
        # 드롭다운에 보이지 않는(25개 초과) 기존 스킬은 그대로 유지
        keep = [n for n in ch["skills"] if n not in shown]
        selected = keep + list(self.values)
        if len(selected) > 4:
            await interaction.response.send_message("플레이어가 보유할 수 있는 스킬은 최대 4개입니다.", ephemeral=True)
            return
        removed_skills = [name for name in ch["skills"] if name not in selected]
        ch["skills"] = selected
        if removed_skills:
            record_forgotten_skills(self.uid, removed_skills)
        tier_map = load_skill_tiers()
        ch.setdefault("skill_tiers", {}).update({n: tier_map[n] for n in selected if n in tier_map})
        for old_name in list(ch["skill_tiers"]):
            if old_name not in selected:
                ch["skill_tiers"].pop(old_name, None)
        save_characters()
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid), view=ManageView(self.uid, self.view.page, self.view.skill_page, self.view.weapon_page, self.view.status_page)
        )
        await refresh_sheet(self.uid)


class ItemAddSelect(discord.ui.Select):
    """지급 · 수정할 아이템 드롭다운 (items.json 기반) -> 고르면 수량 입력창이 열림"""

    def __init__(self, uid: str, row: int, page: int = 0):
        self.uid = uid
        self.page = max(0, int(page))
        owned = CHARACTERS[uid]["items"]
        catalog, seen = [], set()
        for entry in load_items():
            name = str(entry["name"]).strip()
            if name and name not in seen:
                seen.add(name)
                catalog.append(entry)
        self.page_count = max(1, (len(catalog) + 24) // 25)
        options = []
        for entry in catalog[self.page * 25:(self.page + 1) * 25]:
            name = str(entry["name"])[:100]
            desc = str(entry.get("desc", ""))
            if name in owned:
                owned_text = "보유 중" if item_is_non_stackable(name) else f"보유 {owned[name]}개"
                desc = owned_text + (f" · {desc}" if desc else "")
            options.append(
                discord.SelectOption(label=name, value=name, description=(desc[:100] or None))
            )

        if options:
            super().__init__(placeholder=f"아이템 지급 · 수정 ({self.page + 1}/{self.page_count})", options=options, row=row)
        else:
            super().__init__(
                placeholder="items.json 에 아이템이 없습니다",
                options=[discord.SelectOption(label="없음", value=NONE_VALUE)],
                disabled=True,
                row=row,
            )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            ItemQtyModal(self.uid, self.values[0], self.view.page, self.view.status_page, self.view.item_page)
        )


class ItemRemoveSelect(discord.ui.Select):
    """보유 아이템을 골라 제거"""

    def __init__(self, uid: str, row: int, page: int = 0):
        self.uid = uid
        all_items = list(CHARACTERS[uid]["items"].items())
        self.page = max(0, int(page))
        self.page_count = max(1, (len(all_items) + 24) // 25)
        items = all_items[self.page * 25:(self.page + 1) * 25]
        if items:
            super().__init__(
                placeholder=f"아이템 제거 ({self.page + 1}/{self.page_count})",
                min_values=1,
                max_values=len(items),
                options=[
                    discord.SelectOption(label=(k if item_is_non_stackable(k) else f"{k} ×{v}")[:100], value=k[:100])
                    for k, v in items
                ],
                row=row,
            )
        else:
            super().__init__(
                placeholder="제거할 아이템 없음",
                options=[discord.SelectOption(label="없음", value=NONE_VALUE)],
                disabled=True,
                row=row,
            )

    async def callback(self, interaction: discord.Interaction):
        items = CHARACTERS[self.uid]["items"]
        for key in self.values:
            items.pop(key, None)
        save_characters()
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.view.page, status_page=self.view.status_page, item_page=self.view.item_page),
        )
        await refresh_sheet(self.uid)


class ItemQtyModal(discord.ui.Modal):
    """아이템 수량 입력 (입력한 값으로 덮어쓰기, 0 이면 제거)"""

    def __init__(self, uid: str, item: str, page: int, status_page: int = 0, item_page: int = 0):
        super().__init__(title=f"아이템: {item}"[:45])
        self.uid = uid
        self.item = item
        self.page = page
        self.status_page = status_page
        self.item_page = item_page
        current = CHARACTERS[uid]["items"].get(item)
        non_stackable = item_is_non_stackable(item)
        self.amount = discord.ui.TextInput(
            label="보유 여부 (1 = 보유, 0 = 제거)" if non_stackable else "수량 (0 이상의 정수, 0 = 제거)",
            default=("1" if current is not None else "0") if non_stackable else (str(current) if current is not None else None),
            placeholder="1 또는 0" if non_stackable else "예: 3",
            max_length=9,
        )
        self.add_item(self.amount)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount = int(self.amount.value)
            if amount < 0:
                raise ValueError
        except ValueError:
            await reply_error(interaction, "수량은 0 이상의 정수여야 합니다.")
            return

        items = CHARACTERS[self.uid]["items"]
        if amount == 0:
            items.pop(self.item, None)
        elif item_is_non_stackable(self.item):
            items[self.item] = 1
        else:
            items[self.item] = amount
        save_characters()

        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, status_page=self.status_page, item_page=self.item_page),
        )
        await refresh_sheet(self.uid)


class StatusKeywordSelect(discord.ui.Select):
    """부여할 상태이상 키워드 드롭다운. 25개 제한에 맞춰 페이지를 나눕니다."""

    def __init__(self, uid: str, row: int, page: int = 0):
        self.uid = uid
        entries, seen = [], set()
        for entry in load_status_keywords():
            name = str(entry["name"]).strip()
            if name and name not in seen:
                seen.add(name)
                entries.append(entry)
        self.page_count = max(1, (len(entries) + 24) // 25)
        self.page = max(0, int(page))
        page_entries = entries[self.page * 25:(self.page + 1) * 25]
        options = [
            discord.SelectOption(
                label=str(entry["name"])[:100],
                value=str(entry["name"])[:100],
                description=(str(entry.get("desc", ""))[:100] or None),
            )
            for entry in page_entries
        ]
        if options:
            super().__init__(
                placeholder=f"상태이상 부여 ({self.page + 1}/{self.page_count})",
                options=options,
                row=row,
            )
        else:
            super().__init__(
                placeholder="이 페이지에 부여할 상태이상 없음",
                options=[discord.SelectOption(label="없음", value=NONE_VALUE)],
                disabled=True,
                row=row,
            )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            StatusValueModal(self.uid, self.values[0], self.view.page, self.view.status_page)
        )


class StatusRemoveSelect(discord.ui.Select):
    """현재 걸린 상태이상을 페이지별로 골라 해제합니다."""

    def __init__(self, uid: str, row: int, page: int = 0):
        self.uid = uid
        statuses = list(CHARACTERS[uid]["statuses"].items())
        self.page_count = max(1, (len(statuses) + 24) // 25)
        self.page = max(0, int(page))
        page_statuses = statuses[self.page * 25:(self.page + 1) * 25]
        if page_statuses:
            super().__init__(
                placeholder=f"상태이상 해제 ({self.page + 1}/{self.page_count})",
                min_values=1,
                max_values=len(page_statuses),
                options=[
                    discord.SelectOption(label=f"{k} {v}"[:100], value=k[:100])
                    for k, v in page_statuses
                ],
                row=row,
            )
        else:
            super().__init__(
                placeholder="이 페이지에 해제할 상태이상 없음",
                options=[discord.SelectOption(label="없음", value=NONE_VALUE)],
                disabled=True,
                row=row,
            )

    async def callback(self, interaction: discord.Interaction):
        statuses = CHARACTERS[self.uid]["statuses"]
        for key in self.values:
            statuses.pop(key, None)
        save_characters()
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.view.page, status_page=self.view.status_page),
        )
        await refresh_sheet(self.uid)


class StatusValueModal(discord.ui.Modal):
    """상태이상 수치 입력 (입력한 값으로 덮어쓰기, 0 이면 해제)"""

    def __init__(self, uid: str, keyword: str, page: int, status_page: int = 0):
        super().__init__(title=f"상태이상: {keyword}"[:45])
        self.uid = uid
        self.keyword = keyword
        self.page = page
        self.status_page = status_page
        current = CHARACTERS[uid]["statuses"].get(keyword)
        self.amount = discord.ui.TextInput(
            label="부여할 수치 (0 이상의 정수, 0 = 해제)",
            default=str(current) if current is not None else None,
            placeholder="예: 3",
            max_length=9,
        )
        self.add_item(self.amount)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount = int(self.amount.value)
            if amount < 0:
                raise ValueError
        except ValueError:
            await reply_error(interaction, "수치는 0 이상의 정수여야 합니다.")
            return

        statuses = CHARACTERS[self.uid]["statuses"]
        if amount == 0:
            statuses.pop(self.keyword, None)
        elif self.keyword == "잔영":
            statuses[self.keyword] = 1
        else:
            statuses[self.keyword] = amount
        save_characters()

        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, status_page=self.status_page),
        )
        await refresh_sheet(self.uid)


class StatsModal(discord.ui.Modal, title="수치 수정"):
    def __init__(self, uid: str, page: int, status_page: int = 0):
        super().__init__()
        self.uid = uid
        self.page = page
        self.status_page = status_page
        ch = CHARACTERS[uid]
        self.hp = discord.ui.TextInput(label="체력", default=str(ch["hp"]), max_length=9)
        self.mentality = discord.ui.TextInput(label="정신력 (-30~30)", default=str(ch["mentality"]), max_length=9)
        self.cost = discord.ui.TextInput(label="현재 코스트", default=str(ch["cost"]), max_length=9)
        self.max_cost = discord.ui.TextInput(label="최대 코스트 (최소 5)", default=str(ch.get("max_cost", 10)), max_length=4)
        self.max_hp = discord.ui.TextInput(label="최대 체력 (최소 1)", default=str(ch.get("max_hp", 100)), max_length=9)
        for item in (self.hp, self.mentality, self.cost, self.max_cost, self.max_hp):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            hp = int(self.hp.value)
            mentality = int(self.mentality.value)
            cost = int(self.cost.value)
            max_cost = int(self.max_cost.value)
            max_hp = int(self.max_hp.value)
            if max_cost < 5 or max_hp < 1 or hp < 0 or not -30 <= mentality <= 30:
                raise ValueError
        except ValueError:
            await reply_error(interaction, "체력은 0 이상, 정신력은 -30~30, 최대 코스트는 5 이상, 최대 체력은 1 이상인 정수여야 합니다.")
            return

        ch = CHARACTERS[self.uid]
        ch["max_hp"] = max_hp
        ch["hp"] = min(hp, max_hp)
        ch["mentality"], ch["cost"], ch["max_cost"] = mentality, cost, max_cost
        save_characters()

        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, status_page=self.status_page),
        )
        await refresh_sheet(self.uid)


class ClashSettingsModal(discord.ui.Modal):
    """캐릭터별 합 주사위 설정."""

    def __init__(self, uid: str, page: int, status_page: int = 0):
        super().__init__(title="합 설정 수정")
        self.uid = uid
        self.page = page
        self.status_page = status_page
        settings = CHARACTERS[uid].get("clash_settings", {})
        self.coins = discord.ui.TextInput(label="합 코인 개수 (기본 6, 1~100)", default=str(settings.get("coins", 6)), max_length=3)
        self.coin_value = discord.ui.TextInput(label="코인 하나의 위력 (기본 1, 0~1000)", default=str(settings.get("coin_value", 1)), max_length=4)
        self.power_bonus = discord.ui.TextInput(label="합 최종 위력 보정 (기본 0)", default=str(settings.get("power_bonus", 0)), max_length=5)
        for item in (self.coins, self.coin_value, self.power_bonus):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            coins, coin_value, power_bonus = int(self.coins.value), int(self.coin_value.value), int(self.power_bonus.value)
            if not 1 <= coins <= 100 or not 0 <= coin_value <= 1000 or not -1000 <= power_bonus <= 1000:
                raise ValueError
        except ValueError:
            await reply_error(interaction, "코인 개수는 1~100, 코인 위력은 0~1000, 합 위력 보정은 -1000~1000의 정수여야 합니다.")
            return
        settings = CHARACTERS[self.uid].setdefault("clash_settings", {})
        settings.update({"coins": coins, "coin_value": coin_value, "power_bonus": power_bonus})
        save_characters()
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, status_page=self.status_page),
        )
        await refresh_sheet(self.uid)


class EgoAwakenView(discord.ui.View):
    def __init__(self, uid: str, battle_key: str):
        super().__init__(timeout=120)
        self.uid = uid
        self.battle_key = battle_key
        button = discord.ui.Button(label="E.G.O 개화", style=discord.ButtonStyle.primary)
        button.callback = self.awaken
        self.add_item(button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if str(interaction.user.id) != self.uid and not is_server_admin(interaction):
            await interaction.response.send_message("캐릭터 소유자 또는 서버 관리자만 사용할 수 있습니다.", ephemeral=True)
            return False
        return True

    async def awaken(self, interaction: discord.Interaction):
        ch = CHARACTERS.get(self.uid)
        battle = ACTIVE_BATTLES.get(self.battle_key)
        if not ch or not battle or self.uid not in battle.get("players", []) + battle.get("enemies", []):
            await reply_error(interaction, "전투가 종료되었거나 캐릭터를 찾을 수 없습니다.")
            return
        if is_dead(ch):
            await reply_error(interaction, "사망한 캐릭터는 E.G.O를 개화할 수 없습니다.")
            return
        if not ch.get("ego_ever_awakened") or not ego_config_for(ch):
            await reply_error(interaction, "최초 개화 조건을 먼저 충족해야 합니다.")
            return
        if ego_is_active(ch):
            await reply_error(interaction, "이미 E.G.O가 개화 중입니다.")
            return
        if self.uid in battle.setdefault("ego_used", []):
            await reply_error(interaction, "이번 전투에서는 이미 E.G.O를 개화했습니다.")
            return
        config = ego_config_for(ch)
        activate_character_ego(ch, battle)
        save_characters()
        await refresh_sheet(self.uid)
        await interaction.response.edit_message(
            content=f"**{config['name']}** 개화 완료! 3턴 동안 합 위력 +{config['clash_bonus']}가 적용됩니다.",
            view=None,
        )


class ManageView(discord.ui.View):
    """페이지 0: 무기 / 방어구 / 아티팩트 / 스킬
    페이지 1: 아이템 지급 / 아이템 제거 / 상태이상 부여 / 상태이상 해제"""

    def __init__(self, uid: str, page: int = PAGE_GEAR, skill_page: int = 0,
                 weapon_page: int = 0, status_page: int = 0, item_page: int = 0):
        super().__init__(timeout=900)
        self.uid = uid
        self.page = page
        self.skill_page = skill_page
        self.weapon_page = weapon_page
        self.item_page_count = max(1, (len({str(e.get("name", "")).strip() for e in load_items() if str(e.get("name", "")).strip()}) + 24) // 25)
        self.owned_item_page_count = max(1, (len(CHARACTERS[uid].get("items", {})) + 24) // 25)
        self.item_page = max(0, min(int(item_page), max(self.item_page_count, self.owned_item_page_count) - 1))
        add_page_count = max(1, (len(load_status_keywords()) + 24) // 25)
        remove_page_count = max(1, (len(CHARACTERS[uid].get("statuses", {})) + 24) // 25)
        self.status_page_count = max(add_page_count, remove_page_count)
        self.status_page = max(0, min(int(status_page), self.status_page_count - 1))

        if page == PAGE_GEAR:
            for row, slot in enumerate(EQUIP_SLOTS):      # 행 0~2
                self.add_item(EquipSelect(uid, slot, row, weapon_page))
            skill_catalog_count = sum(
                1 for skill in load_skills().values()
                if not skill.get("enemy_preset")
            )
            page_count = max(1, (skill_catalog_count + 24) // 25)
            self.skill_page = max(0, min(int(skill_page), page_count - 1))
            self.add_item(SkillSelect(uid, row=3, page=self.skill_page))
            following = discord.ui.Button(
                label=f"기술 페이지 ▶ ({self.skill_page + 1}/{page_count})",
                style=discord.ButtonStyle.secondary,
                row=4,
                disabled=self.skill_page >= page_count - 1,
            )
            following.callback = self.next_skill_page
            previous = discord.ui.Button(
                label=f"기술 페이지 ◀ ({self.skill_page + 1}/{page_count})",
                style=discord.ButtonStyle.secondary,
                row=4,
                disabled=self.skill_page <= 0,
            )
            previous.callback = self.previous_skill_page
            self.add_item(previous)
            self.add_item(following)
            weapon_page_count = max(
                1,
                max((len(load_equipment().get(group, [])) + 23) // 24 for group in ("weapons", "armors", "artifacts")),
            )
            if weapon_page_count > 1:
                previous_weapon = discord.ui.Button(
                    label=f"장비 ◀ {weapon_page + 1}/{weapon_page_count}",
                    style=discord.ButtonStyle.secondary,
                    row=4,
                    disabled=weapon_page <= 0,
                )
                following_weapon = discord.ui.Button(
                    label=f"장비 {weapon_page + 1}/{weapon_page_count} ▶",
                    style=discord.ButtonStyle.secondary,
                    row=4,
                    disabled=weapon_page >= weapon_page_count - 1,
                )
                previous_weapon.callback = self.previous_weapon_page
                following_weapon.callback = self.next_weapon_page
                self.add_item(previous_weapon)
                self.add_item(following_weapon)
        elif page == PAGE_INV:
            self.add_item(ItemAddSelect(uid, row=0, page=self.item_page))
            self.add_item(ItemRemoveSelect(uid, row=1, page=self.item_page))
            self.add_item(StatusKeywordSelect(uid, row=2, page=self.status_page))
            self.add_item(StatusRemoveSelect(uid, row=3, page=self.status_page))
            previous_status = discord.ui.Button(
                label=f"상태 ◀ {self.status_page + 1}/{self.status_page_count}",
                style=discord.ButtonStyle.secondary,
                row=4,
                disabled=self.status_page <= 0,
            )
            following_status = discord.ui.Button(
                label=f"상태 ▶ {self.status_page + 1}/{self.status_page_count}",
                style=discord.ButtonStyle.secondary,
                row=4,
                disabled=self.status_page >= self.status_page_count - 1,
            )
            previous_status.callback = self.previous_status_page
            following_status.callback = self.next_status_page
            self.add_item(previous_status)
            self.add_item(following_status)
            item_page_count = max(self.item_page_count, self.owned_item_page_count)
            previous_item = discord.ui.Button(label=f"아이템 ◀ {self.item_page + 1}/{item_page_count}", style=discord.ButtonStyle.secondary, row=4, disabled=self.item_page <= 0)
            following_item = discord.ui.Button(label=f"아이템 ▶ {self.item_page + 1}/{item_page_count}", style=discord.ButtonStyle.secondary, row=4, disabled=self.item_page >= item_page_count - 1)
            previous_item.callback = self.previous_item_page
            following_item.callback = self.next_item_page
            self.add_item(previous_item)
            self.add_item(following_item)

        elif page == PAGE_CLASH:
            clash_button = discord.ui.Button(
                label="합 설정",
                style=discord.ButtonStyle.primary,
                row=0,
            )
            clash_button.callback = self.edit_clash_settings
            self.add_item(clash_button)
            stats_button = discord.ui.Button(
                label="수치 수정",
                style=discord.ButtonStyle.primary,
                row=1,
            )
            stats_button.callback = self.edit_stats
            self.add_item(stats_button)

        toggle_label = {
            PAGE_GEAR: "아이템 · 상태이상 ▶",
            PAGE_INV: "합 설정 ▶",
            PAGE_CLASH: "◀ 아이템 · 상태이상",
        }[page]
        toggle = discord.ui.Button(label=toggle_label, style=discord.ButtonStyle.secondary, row=4)
        toggle.callback = self.toggle_page
        self.add_item(toggle)

    async def edit_clash_settings(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ClashSettingsModal(self.uid, self.page, self.status_page))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.uid not in CHARACTERS:
            await interaction.response.send_message("이미 삭제된 캐릭터입니다.", ephemeral=True)
            return False
        return True

    async def previous_skill_page(self, interaction: discord.Interaction):
        await interaction.response.defer()
        target_page = max(0, self.skill_page - 1)
        await interaction.edit_original_response(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, target_page, self.weapon_page, self.status_page),
        )

    async def next_skill_page(self, interaction: discord.Interaction):
        skill_catalog_count = sum(
            1 for skill in load_skills().values()
            if not skill.get("enemy_preset")
        )
        page_count = max(1, (skill_catalog_count + 24) // 25)
        target_page = min(page_count - 1, self.skill_page + 1)
        await interaction.response.defer()
        await interaction.edit_original_response(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, target_page, self.weapon_page, self.status_page),
        )

    async def previous_item_page(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=build_sheet_embed(self.uid), view=ManageView(self.uid, self.page, self.skill_page, self.weapon_page, self.status_page, max(0, self.item_page - 1)))

    async def next_item_page(self, interaction: discord.Interaction):
        page_count = max(self.item_page_count, self.owned_item_page_count)
        await interaction.response.edit_message(embed=build_sheet_embed(self.uid), view=ManageView(self.uid, self.page, self.skill_page, self.weapon_page, self.status_page, min(page_count - 1, self.item_page + 1)))

    async def previous_status_page(self, interaction: discord.Interaction):
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, self.skill_page, self.weapon_page, self.status_page - 1),
        )

    async def next_status_page(self, interaction: discord.Interaction):
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, self.skill_page, self.weapon_page, self.status_page + 1),
        )

    async def toggle_page(self, interaction: discord.Interaction):
        new_page = {
            PAGE_GEAR: PAGE_INV,
            PAGE_INV: PAGE_CLASH,
            PAGE_CLASH: PAGE_INV,
        }[self.page]
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, new_page, self.skill_page, self.weapon_page, self.status_page, self.item_page),
        )

    async def previous_weapon_page(self, interaction: discord.Interaction):
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, self.skill_page, max(0, self.weapon_page - 1), self.status_page),
        )

    async def next_weapon_page(self, interaction: discord.Interaction):
        page_count = max(
            1,
            max((len(load_equipment().get(group, [])) + 23) // 24 for group in ("weapons", "armors", "artifacts")),
        )
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid),
            view=ManageView(self.uid, self.page, self.skill_page, min(page_count - 1, self.weapon_page + 1), self.status_page),
        )

    async def edit_stats(self, interaction: discord.Interaction):
        await interaction.response.send_modal(StatsModal(self.uid, self.page, self.status_page))


class DeleteConfirmView(discord.ui.View):
    def __init__(self, uid: str, requester_id: int):
        super().__init__(timeout=60)
        self.uid = uid
        self.requester_id = requester_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("명령어를 실행한 사람만 누를 수 있습니다.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="삭제", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        ch = CHARACTERS.pop(self.uid, None)
        if ch is None:
            await interaction.response.edit_message(content="이미 삭제된 캐릭터입니다.", view=None)
            return
        save_characters()
        await interaction.response.edit_message(content=f"**{ch['name']}** 캐릭터를 삭제했습니다.", view=None)
        await delete_sheet_message(ch)

    @discord.ui.button(label="취소", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="삭제를 취소했습니다.", view=None)


# ==================================
# 캐릭터 명령어
# ==================================

@bot.tree.command(name="등록", description="본인 또는 지정한 사용자의 캐릭터를 생성합니다. (체력 100 / 정신력 0)")
@app_commands.describe(user="등록할 사용자 (생략 시 본인, 타인 지정은 관리자 전용)", name="캐릭터 이름 (생략 시 디스코드 표시 이름)")
async def register(interaction: discord.Interaction, user: Optional[discord.User] = None, name: Optional[str] = None):
    target = user or interaction.user
    uid = str(target.id)
    if uid != str(interaction.user.id) and not is_server_admin(interaction):
        await reply_error(interaction, "다른 사용자를 등록하려면 서버 관리자 권한이 필요합니다.")
        return
    if uid in CHARACTERS:
        await reply_error(interaction, f"이미 등록된 캐릭터입니다: **{CHARACTERS[uid]['name']}**")
        return

    CHARACTERS[uid] = new_character(name or target.display_name)
    save_characters()
    await interaction.response.send_message(
        f"**{CHARACTERS[uid]['name']}** 등록 완료! (체력 100 / 정신력 0)\n"
        "`/시공록` 으로 상태창을, `/캐릭터관리` 로 장비·스킬을 설정하세요."
    )


@bot.tree.command(name="시공록", description="캐릭터 상태창을 띄웁니다. 변경 시 이 메시지가 자동으로 수정됩니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="대상 사용자 (생략 시 본인)")
async def sheet(interaction: discord.Interaction, user: Optional[discord.User] = None):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return

    uid = str((user or interaction.user).id)
    if uid not in CHARACTERS:
        await reply_error(interaction, "등록되지 않은 사용자입니다. `/등록` 을 먼저 해주세요.")
        return
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터이거나 서버 관리 권한이 있어야 합니다.")
        return

    await interaction.response.send_message(embed=build_sheet_embed(uid))
    msg = await interaction.original_response()
    CHARACTERS[uid]["sheet"] = {"channel_id": msg.channel.id, "message_id": msg.id}
    save_characters()


@bot.tree.command(name="캐릭터관리", description="장비(드롭다운) · 수치 · 스킬을 관리합니다.")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="대상 사용자 (생략 시 본인)")
async def manage(interaction: discord.Interaction, user: Optional[discord.User] = None):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return

    uid = str((user or interaction.user).id)
    if uid not in CHARACTERS:
        await reply_error(interaction, "등록되지 않은 사용자입니다. `/등록` 을 먼저 해주세요.")
        return
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터이거나 서버 관리 권한이 있어야 합니다.")
        return

    await interaction.response.send_message(
        embed=build_sheet_embed(uid), view=ManageView(uid), ephemeral=True
    )


@bot.tree.command(name="캐릭터삭제", description="캐릭터를 삭제합니다. (되돌릴 수 없음)")
@app_commands.default_permissions(administrator=True)
@app_commands.describe(user="삭제할 사용자 (생략 시 본인)")
async def delete_character(interaction: discord.Interaction, user: Optional[discord.User] = None):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return

    uid = str((user or interaction.user).id)
    if uid not in CHARACTERS:
        await reply_error(interaction, "등록되지 않은 사용자입니다.")
        return
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터이거나 서버 관리 권한이 있어야 합니다.")
        return

    await interaction.response.send_message(
        f"**{CHARACTERS[uid]['name']}** 캐릭터를 정말 삭제할까요?\n"
        "체력, 장비, 스킬, 아이템, 상태이상 정보가 모두 사라지고 시공록 메시지도 삭제됩니다.",
        view=DeleteConfirmView(uid, interaction.user.id),
        ephemeral=True,
    )


class BattlePlayerSelect(discord.ui.UserSelect):
    def __init__(self):
        super().__init__(
            placeholder="플레이어를 여러 명 선택하세요",
            min_values=1,
            max_values=20,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        for member in self.values:
            uid = str(member.id)
            if uid not in self.view.selected_players:
                self.view.selected_players.append(uid)
        await interaction.response.edit_message(content=self.view.summary())

class BattlePlayerMonsterSelect(discord.ui.Select):
    def __init__(self, owner_view):
        self.owner_view = owner_view
        options = owner_view.player_monster_options()
        super().__init__(
            placeholder="플레이어 측에 배치할 몹을 선택하세요",
            min_values=0,
            max_values=max(1, min(25, len(options))),
            options=options or [discord.SelectOption(label="등록된 몹 프리셋이 없습니다", value="__none__")],
            disabled=not options,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction):
        self.owner_view.selected_player_monsters = list(self.values)
        await interaction.response.edit_message(
            content=self.owner_view.summary(),
            view=self.owner_view.rebuild(),
        )


class BattleEnemySelect(discord.ui.Select):
    def __init__(self, owner_view):
        self.owner_view = owner_view
        options = owner_view.enemy_options_for_page()
        if not options:
            options = [discord.SelectOption(label="등록된 적이 없습니다", value="__no_enemy__")]
        super().__init__(
            placeholder="현재 페이지에서 적을 여러 명 선택하세요",
            min_values=0,
            max_values=max(1, min(25, len(options))),
            options=options,
            disabled=not owner_view.enemy_entries,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction):
        self.owner_view.set_page_selection([
            option for option in self.values if option != "__no_enemy__"
        ])
        await interaction.response.edit_message(
            content=self.owner_view.summary(),
            view=self.owner_view.rebuild(),
        )


class BattleSetupView(discord.ui.View):
    PAGE_SIZE = 25

    def __init__(self, requester_id: int):
        super().__init__(timeout=600)
        self.requester_id = requester_id
        self.selected_players = []
        self.selected_player_monsters = []
        self.selected_enemies = []
        self.enemy_page = 0
        self.enemy_entries = []
        for name in load_enemy_presets():
            self.enemy_entries.append((f"preset:{name}", f"[프리셋] {name}"))
        for uid, character in CHARACTERS.items():
            name = str(character.get("name", uid))
            self.enemy_entries.append((f"character:{uid}", f"[캐릭터] {name}"))
        self.enemy_page_count = max(1, (len(self.enemy_entries) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self.player_monster_entries = [
            (f"preset:{name}", f"[{load_enemy_presets()[name].get('type', '몹')}] {name}")
            for name in load_enemy_presets()
        ]
        self.player_select = BattlePlayerSelect()
        self.player_monster_select = BattlePlayerMonsterSelect(self)
        self.add_item(self.player_select)
        self.add_item(self.player_monster_select)
        self.add_item(BattleEnemySelect(self))
        self.add_navigation()
        self.add_item(BattleConfirmButton())
        self.add_item(BattleCancelButton())
        self.add_item(BattleClearPlayersButton())
        self.add_item(BattleWolfHuntPresetButton())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("명령어를 실행한 관리자만 편성할 수 있습니다.", ephemeral=True)
            return False
        if not is_server_admin(interaction):
            await interaction.response.send_message("이 명령어는 서버 관리자만 사용할 수 있습니다.", ephemeral=True)
            return False
        return True

    def player_monster_options(self):
        return [
            discord.SelectOption(label=label[:100], value=value,
                                 default=value in self.selected_player_monsters)
            for value, label in self.player_monster_entries[:25]
        ]

    def enemy_options_for_page(self):
        begin = self.enemy_page * self.PAGE_SIZE
        entries = self.enemy_entries[begin:begin + self.PAGE_SIZE]
        return [
            discord.SelectOption(
                label=label[:100],
                value=value,
                default=value in self.selected_enemies,
            )
            for value, label in entries
        ]

    def set_page_selection(self, values):
        begin = self.enemy_page * self.PAGE_SIZE
        page_values = {value for value, _ in self.enemy_entries[begin:begin + self.PAGE_SIZE]}
        self.selected_enemies = [
            value for value in self.selected_enemies if value not in page_values
        ]
        for value in values:
            if value not in self.selected_enemies:
                self.selected_enemies.append(value)

    def add_navigation(self):
        previous = discord.ui.Button(
            label="◀ 이전 적 목록",
            style=discord.ButtonStyle.secondary,
            row=3,
            disabled=self.enemy_page <= 0,
        )
        following = discord.ui.Button(
            label="다음 적 목록 ▶",
            style=discord.ButtonStyle.secondary,
            row=3,
            disabled=self.enemy_page >= self.enemy_page_count - 1,
        )
        previous.callback = self.previous_page
        following.callback = self.next_page
        self.add_item(previous)
        self.add_item(following)

    def rebuild(self):
        self.clear_items()
        self.add_item(self.player_select)
        self.add_item(self.player_monster_select)
        self.add_item(BattleEnemySelect(self))
        self.add_navigation()
        self.add_item(BattleConfirmButton())
        self.add_item(BattleCancelButton())
        self.add_item(BattleClearPlayersButton())
        self.add_item(BattleWolfHuntPresetButton())
        return self

    async def previous_page(self, interaction: discord.Interaction):
        self.enemy_page = max(0, self.enemy_page - 1)
        await interaction.response.edit_message(content=self.summary(), view=self.rebuild())

    async def next_page(self, interaction: discord.Interaction):
        self.enemy_page = min(self.enemy_page_count - 1, self.enemy_page + 1)
        await interaction.response.edit_message(content=self.summary(), view=self.rebuild())

    def summary(self):
        selected_labels = [
            label for value, label in self.enemy_entries if value in self.selected_enemies
        ]
        players = len(self.selected_players)
        if selected_labels:
            shown = selected_labels[:8]
            enemy_text = ", ".join(shown)
            if len(selected_labels) > len(shown):
                enemy_text += f" 외 {len(selected_labels) - len(shown)}명"
        else:
            enemy_text = "선택 안 됨"
        return (
            "**전투 편성**\n"
            f"플레이어: {players}명 + 몹 {len(self.selected_player_monsters)}명 선택\n"
            f"적: {len(selected_labels)}명 ({enemy_text})\n\n"
            f"적 목록 페이지: {self.enemy_page + 1}/{self.enemy_page_count}"
        )


class BattleConfirmButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="전투 시작", style=discord.ButtonStyle.danger, row=3)

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        if not view.selected_players and not view.selected_player_monsters:
            await interaction.response.send_message("플레이어 또는 플레이어 측 몹을 최소 1명 선택하세요.", ephemeral=True)
            return
        if not view.selected_enemies:
            await interaction.response.send_message("적을 최소 1명 선택하세요.", ephemeral=True)
            return
        if len(view.selected_players) + len(view.selected_player_monsters) > 20 or len(view.selected_enemies) > 20:
            await interaction.response.send_message("각 팀은 최대 20명까지 편성할 수 있습니다.", ephemeral=True)
            return
        await interaction.response.edit_message(content="전투 편성을 확정했습니다.", view=None)
        await start_battle_from_selection(interaction, view.selected_players + [f"player_preset:{v.split(':', 1)[1]}" for v in view.selected_player_monsters], view.selected_enemies)


class BattleWolfHuntPresetButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="늑대 사냥 기본 편성", style=discord.ButtonStyle.primary, row=4)

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        view.selected_player_monsters = ["preset:붉은 두건의 용병"]
        view.selected_enemies = ["preset:커다랗고 나쁠 늑대"]
        await interaction.response.edit_message(content=view.summary(), view=view.rebuild())


class BattleClearPlayersButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="플레이어 선택 초기화", style=discord.ButtonStyle.secondary, row=4)

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_players.clear()
        await interaction.response.edit_message(content=self.view.summary())


class BattleCancelButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="취소", style=discord.ButtonStyle.secondary, row=3)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.edit_message(content="전투 편성을 취소했습니다.", view=None)


async def start_battle_from_selection(interaction: discord.Interaction, player_ids, enemy_values):
    if not is_server_admin(interaction):
        await interaction.followup.send("이 명령어는 서버 관리자만 사용할 수 있습니다.", ephemeral=True)
        return
    enemy_tokens = []
    for value in enemy_values:
        kind, token = value.split(":", 1)
        enemy_tokens.append(f"preset:{token}" if kind == "preset" else token)
    await start_battle_flow(
        interaction,
        ",".join(player_ids),
        ",".join(enemy_tokens),
        use_followup=True,
    )


@bot.tree.command(name="전투강제종료", description="현재 전투를 보상 없이 강제로 종료합니다. (관리자용)")
@app_commands.default_permissions(administrator=True)
async def force_end_battle_command(interaction: discord.Interaction):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return
    if not isinstance(interaction.channel, discord.Thread):
        await reply_error(interaction, "강제 종료할 전투 스레드 안에서 명령어를 사용하세요.")
        return
    key = str(interaction.channel.id)
    battle = ACTIVE_BATTLES.get(key)
    if not battle:
        await reply_error(interaction, "이 스레드에는 진행 중인 전투가 없습니다.")
        return
    # 전투원 시트 갱신 등 종료 처리가 길어질 수 있으므로 먼저 응답을 확보합니다.
    await interaction.response.defer(thinking=True, ephemeral=False)
    await force_end_battle(interaction, key, battle)


@bot.tree.command(name="전투시작", description="플레이어와 적을 다중 선택해 전투를 시작합니다.")
@app_commands.default_permissions(administrator=True)
async def start_battle(interaction: discord.Interaction):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return
    if interaction.guild is None:
        await reply_error(interaction, "서버 안에서만 사용할 수 있습니다.")
        return
    view = BattleSetupView(interaction.user.id)
    await interaction.response.send_message(
        content=view.summary(),
        view=view,
        ephemeral=True,
    )


async def start_battle_flow(interaction: discord.Interaction, player_ids: str, enemy_ids: str, use_followup: bool = False):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return

    # 전투마다 독립적인 임시 식별자를 사용합니다. 실제 저장 키는 생성된 스레드 ID입니다.
    key = f"pending:{interaction.guild_id or interaction.channel_id}:{time.time_ns()}"
    temporary_enemies = []
    try:
        player_tokens = [part.strip() for part in player_ids.split(",") if part.strip()]
        player_preset_tokens = [token.split(":", 1)[1] for token in player_tokens if token.startswith("player_preset:")]
        players = parse_member_ids(",".join(token for token in player_tokens if not token.startswith("player_preset:")))
        enemy_tokens = [part.strip() for part in enemy_ids.split(",") if part.strip()]
        if not enemy_tokens or len(enemy_tokens) > 20:
            raise ValueError("적 팀은 1~20명을 쉼표로 구분해 입력하세요.")
        presets = load_enemy_presets()
        enemies = []
        for index, preset_name in enumerate(player_preset_tokens):
            if preset_name not in presets:
                raise ValueError(f"플레이어 측 몹 프리셋을 찾을 수 없습니다: {preset_name}")
            preset = presets[preset_name]
            uid = f"ally_enemy:{key}:{time.time_ns()}:{index}"
            ally_monster = new_character(preset_name)
            ally_monster.update({
                "hp": int(preset["hp"]), "max_hp": int(preset["hp"]),
                "min_cost": int(preset.get("cost_min", 0)), "max_cost": int(preset.get("cost_max", 10)),
                "clash_settings": copy.deepcopy(preset.get("clash", {})),
                "enemy_preset": preset_name, "enemy_type": preset.get("type", "적 프리셋"),
                "enemy_grade": preset.get("grade"), "enemy_weapon": preset.get("weapon"),
                "weapon": preset.get("weapon"), "enemy_weapon_bonus": copy.deepcopy(preset.get("weapon_bonus", {})),
                "enemy_passive": preset.get("passive"), "armor": preset.get("armor"),
                "artifact": preset.get("artifact"), "items": copy.deepcopy(preset.get("items", {})),
                "skills": [parse_skill(str(entry.get("line", entry) if isinstance(entry, dict) else entry))["name"]
                           for entry in preset.get("skills", [])],
            })
            CHARACTERS[uid] = ally_monster
            players.append(uid)
            temporary_enemies.append(uid)
        for index, token in enumerate(enemy_tokens):
            is_preset_token = token.startswith("preset:")
            preset_name = token.split(":", 1)[1] if is_preset_token else token
            if preset_name in presets:
                preset = presets[preset_name]
                uid = f"enemy:{key}:{time.time_ns()}:{index}"
                enemy = new_character(preset_name)
                enemy.update({
                    "hp": int(preset["hp"]), "max_hp": int(preset["hp"]),
                    "min_cost": int(preset.get("cost_min", 0)),
                    "max_cost": int(preset.get("cost_max", 10)),
                    "clash_settings": copy.deepcopy(preset.get("clash", {})),
                    "enemy_preset": preset_name,
                    "enemy_type": preset.get("type", "적 프리셋"),
                    "enemy_grade": preset.get("grade"),
                    "enemy_weapon": preset.get("weapon"),
                    "weapon": preset.get("weapon"),
                    "enemy_weapon_bonus": copy.deepcopy(preset.get("weapon_bonus", {})),
                    "enemy_passive": preset.get("passive"),
                    "armor": preset.get("armor"),
                    "artifact": preset.get("artifact"),
                    "items": copy.deepcopy(preset.get("items", {})),
                    "skills": [parse_skill(str(entry.get("line", entry) if isinstance(entry, dict) else entry))["name"]
                               for entry in preset.get("skills", [])],
                })
                CHARACTERS[uid] = enemy
                enemies.append(uid)
                temporary_enemies.append(uid)
            else:
                normalized_token = token.split(":", 1)[1] if token.startswith("character:") else token
                normalized_token = normalized_token.strip().strip("<@!>")
                matches = [uid for uid, ch in CHARACTERS.items()
                           if str(ch.get("name", "")).casefold() == normalized_token.casefold()]
                uid = (
                    normalized_token if normalized_token in CHARACTERS
                    else matches[0] if len(matches) == 1
                    else None
                )
                if uid is None:
                    raise ValueError(f"적 프리셋 또는 캐릭터를 찾을 수 없습니다: {token}")
                if uid in enemies:
                    raise ValueError(f"같은 캐릭터를 중복 편성할 수 없습니다: {token}")
                enemies.append(uid)
        if any(CHARACTERS[uid].get("enemy_preset") == "놀아줄래" for uid in enemies):
            specs = [("작은 아이",30,5),("작은 아이",30,5),("큰 아이",40,10),("큰 아이",40,10),("큰 형님",50,20)]
            for idx,(nm,hp,counter) in enumerate(specs):
                child_uid = f"enemy:{key}:toy:{time.time_ns()}:{idx}"
                child = new_character(nm)
                child.update({"hp":hp,"max_hp":hp,"min_cost":0,"max_cost":0,"cost":0,
                              "enemy_preset":f"놀아줄래 - {nm}","toy_counter_damage":counter,
                              "weapon_state":{"toy_counter_charges":2}})
                CHARACTERS[child_uid]=child
                enemies.append(child_uid)
                temporary_enemies.append(child_uid)
            if len(enemies) > 20:
                raise ValueError("놀아줄래의 아이 5명이 추가되어 적 팀은 최대 20명을 초과할 수 없습니다. 적을 15명 이하로 편성하세요.")
    except (ValueError, KeyError) as exc:
        for temporary_uid in temporary_enemies:
            CHARACTERS.pop(temporary_uid, None)
        await reply_error(interaction, str(exc))
        return
    if any(CHARACTERS[uid].get("enemy_preset") == "낙상(落想)" for uid in enemies):
        if len(players) != 1 or len(enemies) != 1:
            await reply_error(interaction, "낙상(落想)은 플레이어 1명과 낙상 1명만 참여하는 1대1 전투로 진행해야 합니다.")
            for temporary_uid in temporary_enemies:
                CHARACTERS.pop(temporary_uid, None)
            return
        challenger = CHARACTERS.get(players[0])
        if challenger is not None:
            challenger_state = challenger.setdefault("weapon_state", {})
        else:
            challenger_state = {}
        if challenger is not None and not challenger_state.get("naksang_unlocked"):
            await reply_error(interaction, "제■검보를 먼저 해석해야 낙상(落想) 보스전에 도전할 수 있습니다.")
            for temporary_uid in temporary_enemies:
                CHARACTERS.pop(temporary_uid, None)
            return
        if challenger is not None and challenger_state.get("naksang_battle_completed"):
            await reply_error(interaction, "이미 낙상(落想)을 격파한 캐릭터입니다.")
            for temporary_uid in temporary_enemies:
                CHARACTERS.pop(temporary_uid, None)
            return
    if set(players) & set(enemies):
        await reply_error(interaction, "같은 캐릭터를 양 팀에 동시에 배치할 수 없습니다.")
        for uid in locals().get("temporary_enemies", []):
            CHARACTERS.pop(uid, None)
        return
    missing = [uid for uid in players + enemies if uid not in CHARACTERS]
    if missing:
        for temporary_uid in temporary_enemies:
            CHARACTERS.pop(temporary_uid, None)
        await reply_error(interaction, "등록되지 않은 캐릭터 ID: " + ", ".join(missing))
        return
    if not any(not is_dead(CHARACTERS[uid]) for uid in players):
        for temporary_uid in temporary_enemies:
            CHARACTERS.pop(temporary_uid, None)
        await reply_error(interaction, "플레이어 팀에 생존한 캐릭터가 없습니다.")
        return
    if not any(not is_dead(CHARACTERS[uid]) for uid in enemies):
        for temporary_uid in temporary_enemies:
            CHARACTERS.pop(temporary_uid, None)
        await reply_error(interaction, "적 팀에 생존한 캐릭터가 없습니다.")
        return
    for boss_uid in enemies:
        boss = CHARACTERS.get(boss_uid)
        if boss and boss.get("enemy_preset") == "찢긴 아르얀로드":
            combined_hp = sum(max(1, int(CHARACTERS[player_uid].get("max_hp", 100))) for player_uid in players)
            boss["max_hp"] = max(1, combined_hp // 2)
            boss["hp"] = boss["max_hp"]

    already_fighting = {
        uid
        for active in ACTIVE_BATTLES.values()
        for uid in active.get("players", []) + active.get("enemies", [])
    }
    conflicts = [
        uid for uid in players + enemies
        if uid in already_fighting or uid in BATTLE_STARTING_PARTICIPANTS
    ]
    if conflicts:
        for temporary_uid in temporary_enemies:
            CHARACTERS.pop(temporary_uid, None)
        names = ", ".join(CHARACTERS[uid].get("name", uid) for uid in conflicts if uid in CHARACTERS)
        await reply_error(interaction, f"이미 다른 전투에 참여 중인 캐릭터입니다: {names}")
        return
    # 스레드 생성 중 다른 관리자가 같은 참가자를 편성하지 못하도록 선점합니다.
    BATTLE_STARTING_PARTICIPANTS.update(players + enemies)

    parent_channel = interaction.channel
    if isinstance(parent_channel, discord.Thread):
        parent_channel = parent_channel.parent
    if parent_channel is None or not hasattr(parent_channel, "create_thread"):
        BATTLE_STARTING_PARTICIPANTS.difference_update(players + enemies)
        for temporary_uid in temporary_enemies:
            CHARACTERS.pop(temporary_uid, None)
        await reply_error(interaction, "이 채널에서는 전투 로그 스레드를 생성할 수 없습니다. 일반 텍스트 채널에서 시작하세요.")
        return
    player_label = " · ".join(CHARACTERS[uid].get("name", uid) for uid in players[:3])
    if len(players) > 3:
        player_label += f" 외 {len(players) - 3}명"
    starter_message = None
    try:
        starter_message = await parent_channel.send(f"⚔️ **전투 로그 — {player_label}**\n전투 진행 로그는 이 스레드에 기록됩니다.")
        battle_thread = await parent_channel.create_thread(
            name=f"전투 - {player_label}"[:100],
            message=starter_message,
            auto_archive_duration=1440,
        )
    except (discord.HTTPException, discord.Forbidden) as exc:
        BATTLE_STARTING_PARTICIPANTS.difference_update(players + enemies)
        if starter_message is not None:
            try:
                await starter_message.delete()
            except discord.HTTPException:
                pass
        for temporary_uid in temporary_enemies:
            CHARACTERS.pop(temporary_uid, None)
        await reply_error(interaction, f"전투 로그 스레드를 만들지 못했습니다. 봇의 스레드 생성 권한을 확인하세요. ({type(exc).__name__})")
        return
    BATTLE_STARTING_PARTICIPANTS.difference_update(players + enemies)
    key = str(battle_thread.id)

    start_effects = {}
    for uid in players + enemies:
        ch = CHARACTERS[uid]
        ch.setdefault("weapon_state", {}).pop("비디오테이프_사용횟수", None)
        ch.setdefault("weapon_state", {}).pop("비디오테이프_할인스킬", None)
        ch["temporary_skills"] = []
        ch["temporary_skill_expiry"] = {}
        # 레바테인 해방 단계와 전투 중 누적 화상은 전투마다 새로 시작합니다.
        for stage_status in ("1단계 봉인 해제", "2단계 봉인 해제", "레바테인 해방"):
            ch.setdefault("statuses", {}).pop(stage_status, None)
        ch.setdefault("weapon_state", {}).pop("레바테인 누적 화상", None)
        for tibia_key in ("티비아 잃은 체력 누적", "티비아 폐장 발동"):
            ch.setdefault("weapon_state", {}).pop(tibia_key, None)
        if ch.get("enemy_preset") == "벽새":
            ch.setdefault("weapon_state", {}).pop("벽새_오감획득_위력감소", None)
            ch.setdefault("weapon_state", {}).pop("벽새_기시감_턴", None)
            ch.setdefault("weapon_state", {}).pop("벽새_거울_발동턴", None)
        if ch.get("enemy_preset") == "응룡":
            ch.setdefault("weapon_state", {})["응룡_phase"] = 1
            ch.setdefault("weapon_state", {})["응룡_maehwacheom"] = 0
            ch.setdefault("statuses", {})["뒤덮은비늘"] = 20
            ch["mentality"] = 15
            start_effects.setdefault(uid, []).append("뒤덮은비늘 20, 정신력 15 고정")
        if ch.get("armor") == "하얀 베일":
            gained = add_keyword(ch, "시간 결손", 1)
            start_effects.setdefault(uid, []).append(f"하얀 베일: 전투 시작 시 시간 결손 +{gained}")
        # 흐트러짐 및 흐트러짐선 파괴 상태는 전투 단위이므로 새 전투에서 초기화합니다.
        ch.setdefault("statuses", {}).pop("흐트러짐", None)
        weapon_state = ch.setdefault("weapon_state", {})
        weapon_state.pop("헌종이_이전턴_사용스킬", None)
        weapon_state.pop("헌종이_이번턴_사용스킬", None)
        if ch.get("artifact") == "십자가":
            weapon_state["holy_first_turn_protection"] = True
        else:
            weapon_state.pop("holy_first_turn_protection", None)
        for state_key in (
            "flow_line_broken",
            "flow_line_notice",
            "staggered_this_turn",
            "staggered_next_turn",
            "turn_boundary_processing",
        ):
            weapon_state.pop(state_key, None)
    ACTIVE_BATTLES[key] = {
        "players": players,
        "enemies": enemies,
        "temporary_participants": temporary_enemies,
        "enemy_ai": {
            uid: {"preset": CHARACTERS[uid]["enemy_preset"]}
            for uid in temporary_enemies
            if CHARACTERS.get(uid, {}).get("enemy_preset") in load_enemy_presets()
        },
        "queues": {uid: [] for uid in players + enemies},
        "round": 1,
        "field_effects": {},
        "thread_id": int(battle_thread.id),
        "parent_channel_id": int(parent_channel.id),
        "guild_id": int(interaction.guild_id) if interaction.guild_id else None,
    }
    for boss_uid in list(enemies):
        if CHARACTERS.get(boss_uid, {}).get("enemy_preset") == "현상소":
            spawn_photocopied_objects(boss_uid, ACTIVE_BATTLES[key])
            break
    toy_children = [(uid, CHARACTERS[uid]) for uid in enemies
                    if str(CHARACTERS[uid].get("enemy_preset", "")).startswith("놀아줄래 - ")]
    if toy_children:
        low = min(int(child.get("hp", 0)) for _, child in toy_children)
        first_uid = random.choice([uid for uid, child in toy_children if int(child.get("hp", 0)) == low])
        for uid, child in toy_children:
            child.setdefault("weapon_state", {})["toy_counter_charges"] = 2
            if uid == first_uid:
                child.setdefault("statuses", {})["술래"] = 2
                start_effects.setdefault(uid, []).append("놀이: 술래 2")
            else:
                child.setdefault("statuses", {})["깍두기"] = 1
                start_effects.setdefault(uid, []).append("놀이: 깍두기")
    for uid in enemies:
        if CHARACTERS[uid].get("enemy_preset") == "놀아줄래":
            CHARACTERS[uid]["mentality"] = 25
    for team in (players, enemies):
        dead_count = sum(1 for ally_uid in team if is_dead(CHARACTERS[ally_uid]))
        for ally_uid in team:
            if CHARACTERS[ally_uid].get("weapon") == "레볼루시옹(Révolution)":
                CHARACTERS[ally_uid].setdefault("weapon_state", {})["revenge_deaths"] = dead_count
    for uid in players + enemies:
        ch = CHARACTERS[uid]
        start_effects[uid] = []
        if str(ch.get("enemy_preset", "")).startswith("놀아줄래 - "):
            if int(ch.setdefault("statuses", {}).get("술래", 0)) > 0:
                start_effects[uid].append("놀이: 술래 2")
            elif int(ch.setdefault("statuses", {}).get("깍두기", 0)) > 0:
                start_effects[uid].append("놀이: 깍두기")
        passive_item_effects = [
            entry.get("passive", {})
            for entry in load_items()
            if entry.get("passive")
            for _ in range(
                1 if ego_gift_category_from_entry(entry) is not None and equipped_ego_gift_is(ch, str(entry.get("name", "")))
                else 0 if ego_gift_category_from_entry(entry) is not None
                else max(0, int(ch.setdefault("items", {}).get(entry.get("name", ""), 0)))
            )
        ]
        for effect in passive_item_effects:
            status_name = str(effect.get("battle_start_status", ""))
            status_amount = max(0, int(effect.get("battle_start_status_amount", 0)))
            if status_name and status_amount:
                gained = add_keyword(ch, status_name, status_amount, lines=start_effects[uid])
                start_effects[uid].append(f"보유 아이템: {status_name} +{gained}")
        start_recovery = sum(int(effect.get("battle_start_mentality", 0)) for effect in passive_item_effects)
        if start_recovery:
            before = int(ch.get("mentality", 0))
            ch["mentality"] = clamp_mentality(before + start_recovery)
            start_effects[uid].append(f"보유 아이템: 전투 시작 정신력 +{ch['mentality']-before}")
        if ch.get("armor") == "쿠로후쿠":
            for card in HAND_CARD_KEYWORDS:
                add_keyword(ch, card, lines=start_effects[uid])
            start_effects[uid].append("쿠로후쿠 [탄]: 송학·억새·청벚꽃 각 1 획득")
        if ch.get("artifact") == "예지안":
            ch.setdefault("statuses", {})["예지안"] = 20
            start_effects[uid].append("예지안: 전투 시작 — 예지안 키워드 20 획득")
        if ch.get("weapon") == "제독살검(提督殺劍)" and weapon_effects_enabled(ch):
            ch.setdefault("statuses", {})["기법"] = "세법(勢法)"
            start_effects[uid].append("제독살검 [제독세법]: 세법(勢法) 획득")
        if ch.get("weapon") == "로직 아틀리에제 소총":
            add_keyword(ch, "탄환", 16)
            add_keyword(ch, "로직 아틀리에제 고속분쇄탄", 1)
            start_effects[uid].append("로직 아틀리에제 소총: 탄환 16, 고속분쇄탄 1 획득")
        elif ch.get("weapon") == "로직 아틀리에제 저격총":
            add_keyword(ch, "탄환", 8)
            add_keyword(ch, "로직 아틀리에제 고속분쇄탄", 2)
            start_effects[uid].append("로직 아틀리에제 저격총: 탄환 8, 고속분쇄탄 2 획득")
        elif ch.get("weapon") == "진리의 마법 지팡이 (a.k.a 화력)":
            add_keyword(ch, "탄환", 3)
            start_effects[uid].append("진리의 마법 지팡이: 탄환 3 획득")
        start_effects[uid].extend(apply_turn_start_effects(uid))
    if any(CHARACTERS[x].get("enemy_preset") == "지난 날의 침낭" for x in enemies):
        for uid in players + enemies:
            gained = add_keyword(CHARACTERS[uid], "호흡", 2, lines=start_effects[uid])
            start_effects[uid].append(f"가급적인 호흡: 호흡 +{gained}")
    costs = {}
    for uid in players + enemies:
        costs[uid] = randomize_combat_cost(uid)
    for uid, messages in schedule_je_dok_sword_dance(ACTIVE_BATTLES[key]).items():
        start_effects[uid].extend(messages)
        costs[uid] = int(CHARACTERS[uid].get("cost", 0))
    save_characters()
    for uid in players + enemies:
        await refresh_sheet(uid)

    desc = []
    desc.append("**플레이어 팀**")
    desc.extend(f"• {CHARACTERS[uid]['name']} — 코스트 {costs[uid]}" for uid in players)
    desc.append("")
    desc.append("**적 팀**")
    desc.extend(
        f"• {CHARACTERS[uid]['name']}"
        + (f" ({CHARACTERS[uid].get('enemy_type')}" + (f" · {CHARACTERS[uid].get('enemy_grade')}" if CHARACTERS[uid].get("enemy_grade") else "") + ")" if CHARACTERS[uid].get("enemy_type") else "")
        + f" — 코스트 {costs[uid]}"
        for uid in enemies
    )
    desc.append("")
    for uid, effects in start_effects.items():
        if effects:
            desc.append(f"• {CHARACTERS[uid]['name']} 턴 시작: " + " / ".join(effects))
    desc.append("`/스킬사용`으로 기술을 예약하고 `/턴진행`으로 진행하세요. `/적정보`로 적의 체력·상태·이번 턴 예정 스킬을, `/기믹보기`로 내 장비·아이템·스킬 기믹을 확인할 수 있습니다. 적은 자동으로 행동합니다.")
    battle_embed = discord.Embed(
        title="전투 시작 — 1턴",
        description=clip("\n".join(desc)),
        color=discord.Color.dark_red(),
    )
    await battle_thread.send(embed=battle_embed)
    if use_followup or interaction.response.is_done():
        await interaction.followup.send(f"전투를 시작했습니다. 로그 및 진행은 {battle_thread.mention}에서 확인하세요.", ephemeral=True)
    else:
        await interaction.response.send_message(f"전투를 시작했습니다. 로그 및 진행은 {battle_thread.mention}에서 확인하세요.", ephemeral=True)



def equipped_names(ch: dict) -> set[str]:
    names = {str(ch.get(slot) or "") for slot in ("weapon", "armor", "artifact")}
    names.update(str(name) for name in ch.get("items", {}))
    return {name for name in names if name}


def has_named_gear(ch: dict, *names: str) -> bool:
    equipped = equipped_names(ch)
    return any(token in gear for token in names for gear in equipped)


HAND_CARD_KEYWORDS = ("송학", "억새", "청벚꽃")


def activate_tricotton_wedge_formation(ch: dict, lines: list[str], empowered: bool = False) -> bool:
    """하얀 트리코튼의 자동 쐐기 대형 전개 발동을 처리합니다."""
    uid = next((key for key, value in CHARACTERS.items() if value is ch), None)
    if uid is None or ch.get("armor") != "하얀 트리코튼":
        return False
    battle_key = next(
        (key for key, battle in ACTIVE_BATTLES.items()
         if uid in battle.get("players", []) or uid in battle.get("enemies", [])),
        None,
    )
    if battle_key is None:
        return False
    state = ch.setdefault("weapon_state", {})
    flag = "하얀 트리코튼_격돌준비_승기15" if empowered else "하얀 트리코튼_격돌준비_첫턴"
    if state.get(flag) == battle_key:
        return False
    state[flag] = battle_key
    gained = add_keyword(ch, "질풍", 1, lines=lines)
    lines.append(f"하얀 트리코튼 [...전원 격돌 준비]: 쐐기 대형 전개 자동 사용 — 질풍 +{gained}")
    battle = ACTIVE_BATTLES[battle_key]
    own_team = set(battle.get("players", []) if uid in battle.get("players", []) else battle.get("enemies", []))
    linked = find_ally_with_gear(own_team, uid, "라미에르[여명]", "라미에르[황혼]", "여명", "황혼")
    if linked and linked in CHARACTERS and not is_dead(CHARACTERS[linked]):
        guard = add_keyword(CHARACTERS[linked], "원호방어", 1, lines=lines)
        lines.append(f"{CHARACTERS[linked]['name']}에게 원호방어 +{guard}")
    if empowered:
        # 꿰뚫어오는 쐐기의 코인 3개 추가와 강화형 가중치 +2를
        # 각각 추가 공격 대상 수로 환산합니다. 기본 대상 1명 + 3코인 + 2가중치.
        opposing_team = battle.get("enemies", []) if uid in battle.get("players", []) else battle.get("players", [])
        targets = [
            target_uid for target_uid in opposing_team
            if target_uid in CHARACTERS and not is_dead(CHARACTERS[target_uid])
        ]
        if targets:
            attack_skill = {
                "name": "쐐기 대형 전개",
                "base_name": "쐐기 대형 전개",
                "coins": 3,
                "value": 5,
                "props": ["베기"],
                "raw": "쐐기 대형 전개: 강화형",
            }
            rolls, _, omitted = roll_skill(
                attack_skill, int(ch.get("mentality", 0)),
                ch.setdefault("statuses", {}), artifact=ch.get("artifact")
            )
            attack_power = max(0, sum(rolls) - 5 + weapon_attack_bonus(ch, attack_skill, lines))
            target_count = min(len(targets), 1 + 3 + 2)
            selected_targets = random.sample(targets, target_count)
            lines.append(
                f"하얀 트리코튼 [...전원 격돌 준비]: 승기 15 최초 달성 — "
                f"강화형 쐐기 대형 전개 (코인 {rolls}, 누락 {omitted}, 위력 {attack_power}, "
                f"위력 -5, 공격 대상 +2)"
            )
            for target_uid in selected_targets:
                target = CHARACTERS[target_uid]
                dealt = apply_unopposed_hit(
                    ch, target, attack_skill, attack_power, lines,
                    "하얀 트리코튼 강화형 쐐기 대형 전개"
                )
                lines.append(f"강화형 쐐기 대형 전개: {target.get('name', target_uid)}에게 피해 {dealt}")
        else:
            lines.append("하얀 트리코튼 [...전원 격돌 준비]: 승기 15 최초 달성 — 공격 가능한 적이 없어 강화형 공격 생략")
    return True


def add_keyword(ch: dict, keyword: str, amount: int = 1, cap: Optional[int] = None,
                lines: Optional[list[str]] = None) -> int:
    """상태 키워드를 부여합니다. 카토우의 그리스는 실제 패 획득량마다 별도로 판정합니다."""
    statuses = ch.setdefault("statuses", {})
    amount = max(0, int(amount))
    armor_entry = equipped_armor_entry(ch)
    if amount > 0 and (keyword == "진동" or str(keyword).startswith("진동-")) and armor_entry.get("name") == "판금 갑옷":
        amount += 2
    if keyword == "죄" and amount > 0 and int(statuses.get("이기심", 0)) > 0:
        amount += int(statuses.get("이기심", 0))
    if (keyword == "호흡" and amount > 0
            and ch.get("weapon") == "제독살검(提督殺劍)"
            and weapon_effects_enabled(ch)):
        amount += 1
        message = "제독살검 [제독세법]: 호흡 획득량 +1"
        if lines is not None:
            lines.append(message)
        else:
            ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", []).append(message)
    if keyword == "진동":
        special = special_vibration_keywords(statuses)
        if special:
            keyword = special[0]
    elif str(keyword).startswith("진동-"):
        # 특수 진동은 서로 공존하지 않으며, 새 종류가 부여되면
        # 기존 특수 진동과 일반 진동을 모두 대체합니다.
        for existing in special_vibration_keywords(statuses):
            if existing != keyword:
                statuses.pop(existing, None)
        statuses.pop("진동", None)
    old = max(0, int(statuses.get(keyword, 0)))
    if keyword == "천살성도" and amount > 0:
        state = ch.setdefault("weapon_state", {})
        gained_this_turn = max(0, int(state.get("천살성도_이번턴획득량", 0)))
        amount = min(amount, max(0, 20 - gained_this_turn))
    new = (1 if amount > 0 else old) if keyword == "잔영" else old + amount
    if cap is not None:
        new = min(cap, new)
    gained = new - old
    if keyword == "천살성도" and gained > 0:
        state = ch.setdefault("weapon_state", {})
        state["천살성도_이번턴획득량"] = max(0, int(state.get("천살성도_이번턴획득량", 0))) + gained
    if new:
        statuses[keyword] = new
    else:
        statuses.pop(keyword, None)
    if keyword == "양력" and gained:
        statuses["화상"] = max(0, int(statuses.get("화상", 0))) + gained
    if keyword == "승기" and old < 15 <= new and ch.get("armor") == "하얀 트리코튼":
        pending = lines if lines is not None else ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", [])
        activate_tricotton_wedge_formation(ch, pending, empowered=True)
    if (gained > 0 and keyword == "제독검세(提督劍勢)"
            and ch.get("weapon") == "제독살검(提督殺劍)"
            and weapon_effects_enabled(ch)
            and int(statuses.get("제독일검(提督一劍)", 0)) <= 0):
        statuses["제독일검(提督一劍)"] = 1
        message = "제독살검 [진전전수]: 제독검세 획득 — 제독일검도 획득"
        if lines is not None:
            lines.append(message)
        else:
            ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", []).append(message)

    if gained > 0 and keyword == "오감" and ch.get("enemy_preset") == "벽새":
        state = ch.setdefault("weapon_state", {})
        state["벽새_오감획득_위력감소"] = int(state.get("벽새_오감획득_위력감소", 0)) + gained
        message = f"그려진 날개: 오감 획득 — 최종 위력 -{gained}"
        if lines is not None:
            lines.append(message)
        else:
            state.setdefault("pending_turn_result_lines", []).append(message)
    if gained > 0 and keyword in HAND_CARD_KEYWORDS and ch.get("artifact") == "카토우":
        for _ in range(gained):
            if not chance_hit(20):
                continue
            bonus_card = random.choice(HAND_CARD_KEYWORDS)
            statuses[bonus_card] = max(0, int(statuses.get(bonus_card, 0))) + 1
            message = f"카토우 [그리스]: {bonus_card} 1 추가 획득 (20%)"
            if lines is not None:
                lines.append(message)
            else:
                # 호출 측에서 결과 lines를 전달하지 않은 경우에도 턴 종료 요약에 남깁니다.
                pending = ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", [])
                pending.append(message)
    return gained


def has_equipped_gear(ch: dict, name: str) -> bool:
    return any(ch.get(slot) == name for slot in ("weapon", "armor", "artifact"))


def equipped_weapon_entry(ch: dict) -> dict:
    return next((e for e in load_equipment().get("weapons", []) if e.get("name") == ch.get("weapon")), {})


def equipped_armor_entry(ch: dict) -> dict:
    return next((e for e in load_equipment().get("armors", []) if e.get("name") == ch.get("armor")), {})


def add_temporary_skill(ch: dict, name: str, battle: Optional[dict] = None) -> bool:
    temporary = ch.setdefault("temporary_skills", [])
    if name not in load_skills():
        return False
    if name not in temporary:
        temporary.append(name)
    if battle is not None:
        expiry = ch.setdefault("temporary_skill_expiry", {})
        expiry.setdefault(name, int(battle.get("round", 1)) + 1)
    return True


def apply_mirror_passive(owner: dict, other: dict, lines: list[str], owner_label: str) -> bool:
    if is_dead(owner) or owner.get("weapon") != "거울" or not chance_hit(10):
        return False
    damage = calculate_damage(10, owner, other, {"props": ["베기"]})
    actual = apply_damage(other, damage)
    owner["weapon"] = None
    inv = owner.setdefault("equipment_inventory", {})
    if int(inv.get("거울", 0)) > 0:
        inv["거울"] -= 1
        if inv["거울"] <= 0:
            inv.pop("거울", None)
    lines.append(f"{owner_label} 거울 반사: 베기 피해 {actual}, 거울 파괴")
    return True


def apply_received_hit_passive(defender: dict, lines: list[str], label: str,
                               attacker: Optional[dict] = None) -> None:
    if defender.get("enemy_preset") == "고치의 과거" and attacker is not None and not is_dead(attacker):
        gained_burn = grant_burn(defender, attacker, random.randint(1, 2), lines, "과거[過去]")
        if gained_burn:
            lines.append(f"과거[過去]: 피격 반격 — {attacker['name']} 화상 +{gained_burn}")
    if defender.get("enemy_preset") == "노동과 헌신":
        statuses = defender.setdefault("statuses", {})
        labor = max(0, int(statuses.get("근로", 0)))
        fatigue = max(0, int(statuses.get("피로", 0)))
        removed = min(labor, fatigue)
        if removed:
            statuses["피로"] = fatigue - removed
            if statuses["피로"] <= 0:
                statuses.pop("피로", None)
            lines.append(f"노동과 헌신 [피격]: 근로 {labor} — 피로 {removed} 제거")
    passion = max(0, int(defender.setdefault("statuses", {}).get("격정의 마음", 0)))
    if passion:
        remaining = max(0, passion - 5)
        if remaining:
            defender["statuses"]["격정의 마음"] = remaining
        else:
            defender["statuses"].pop("격정의 마음", None)
        lines.append(f"격정의 마음: 피격, {passion} → {remaining}")
    if (attacker is not None and defender.get("armor") == "e.g.o::밀랍날개 - 깃털방패"
            and not is_dead(attacker)):
        grant_burn(defender, attacker, 2, lines, "깃털방패 [껍질]")
        lines.append(f"깃털방패 [껍질]: {attacker['name']}에게 화상 2 부여")
    if defender.get("weapon") == "금강초롱" and weapon_effects_enabled(defender):
        state = defender.setdefault("weapon_state", {})
        state["금강초롱 이번턴 피격"] = int(state.get("금강초롱 이번턴 피격", 0)) + 1
    if (not is_dead(defender) and defender.get("armor") == "미끼 초롱"
            and int(defender.setdefault("statuses", {}).get("도발", 0)) > 0):
        healed = apply_healing(defender, 3)
        lines.append(f"미끼 초롱 [루어]: 피격 후 체력 +{healed} ({label})")


def apply_fate_sword_target_effects(attacker: dict, defender: dict, skill: dict,
                                    lines: list[str], label: str) -> None:
    skill_name = skill.get("base_name", skill.get("name"))
    if (attacker.get("weapon") == "천살성도-아라야시키"
            and weapon_effects_enabled(attacker)
            and int(defender.setdefault("statuses", {}).get("검흔", 0)) > 0):
        before = int(attacker.setdefault("statuses", {}).get("천살성도", 0))
        add_keyword(attacker, "천살성도", 10, cap=50)
        gained = int(attacker.setdefault("statuses", {}).get("천살성도", 0)) - before
        lines.append(f"천살성도-아라야시키: 검흔 보유 대상 공격 — 천살성도 +{gained} (현재 {attacker['statuses'].get('천살성도', 0)}/50)")
    if skill_name == "절명":
        add_keyword(defender, "출혈", 2)
        grant_burn(attacker, defender, 2, lines, "절명")
        lines.append(f"{label} 절명: {defender['name']}에게 출혈 2, 화상 2 부여")


def apply_fate_sword_self_effects(attacker: dict, skill: dict, lines: list[str]) -> None:
    skill_name = skill.get("base_name", skill.get("name"))
    statuses = attacker.setdefault("statuses", {})
    if skill_name in ("공간참", "공간참-잔", "극공간참-절연"):
        before = int(statuses.get("천살성도", 0))
        add_keyword(attacker, "천살성도", 5, cap=50)
        gained = int(statuses.get("천살성도", 0)) - before
        lines.append(f"공간참: 천살성도 +{gained} (현재 {statuses.get('천살성도', 0)}/50)")
    if skill_name == "공간참-잔":
        statuses.pop("잔", None)
        add_keyword(attacker, "극", 1)
        lines.append("공간참-잔: 잔 제거, 극 +1")
    elif skill_name == "극공간참-절연":
        before = max(0, int(statuses.get("극", 0)))
        spent = min(3, before)
        remaining = before - spent
        if remaining:
            statuses["극"] = remaining
        else:
            statuses.pop("극", None)
        lines.append(f"극공간참-절연: 극 {spent} 제거 (잔여 {remaining})")


def trigger_burn_once(attacker: dict, defender: dict, lines: list[str], label: str) -> int:
    burn = max(0, int(defender.setdefault("statuses", {}).get("화상", 0)))
    if burn <= 0 or is_dead(defender):
        return 0
    record_field_burn(defender, burn)
    burn_reduction = int(equipped_armor_entry(defender).get("burn_damage_reduction", 0))
    if defender.get("weapon") in ("라미에르[여명]", "라미에르[황혼]"):
        burn_reduction += 2
    damage = max(0, burn - burn_reduction)
    if defender.get("enemy_preset") == "소지 아비 마리":
        damage = int(damage * 0.5)
    sadness = max(0, int(defender.setdefault("statuses", {}).get("불확실한 슬픔의 감정", 0)))
    if damage and sadness:
        damage = int(damage * (1 + sadness / 100))
    if defender.get("enemy_preset") != "고치의 과거":
        _, past_battle = find_battle_for_character(defender)
        if past_battle and any(CHARACTERS.get(x, {}).get("enemy_preset") == "고치의 과거" for x in past_battle.get("enemies", [])):
            current_round = max(1, int(past_battle.get("round", 1)))
            damage = int(damage * (1 + 2 / current_round))
    actual = apply_status_damage(defender, damage, can_stagger=False)
    passion = max(0, int(attacker.setdefault("statuses", {}).get("격정의 마음", 0)))
    mental_gain = burn // 5 if passion else 0
    if mental_gain:
        before = int(attacker.get("mentality", 0))
        attacker["mentality"] = clamp_mentality(before + mental_gain)
        mental_gain = int(attacker["mentality"]) - before
    lines.append(f"{label}: 화상 1회 발동 — {defender['name']} 피해 {actual}" +
                 (f", 격정의 마음 정신력 +{mental_gain}" if mental_gain else ""))
    return actual


def trigger_special_burn_once(attacker: dict, defender: dict, lines: list[str], label: str) -> None:
    """유황불·흑염 등 특수 화상을 1회 발동합니다."""
    statuses = defender.setdefault("statuses", {})
    sulfur = max(0, int(statuses.get("유황불", 0)))
    if sulfur and not is_dead(defender):
        actual = apply_status_damage(defender, sulfur, can_stagger=False)
        pull = sulfur // 10
        if pull:
            add_keyword(defender, "흐트선 당김", pull)
        lines.append(f"{label}: 유황불 1회 발동 — 피해 {actual}, 흐트선 {pull}% 당김")
    blackflame = max(0, int(statuses.get("흑염", 0)))
    burn = max(0, int(statuses.get("화상", 0)))
    if blackflame and burn and not is_dead(defender):
        actual = apply_status_damage(defender, blackflame * burn, can_stagger=False)
        statuses.pop("흑염", None)
        lines.append(f"{label}: 흑염 1회 발동 — {blackflame}×화상 {burn}, 피해 {actual}, 흑염 소멸")


def apply_wax_skill_hit_effects(attacker: dict, defender: dict, skill: dict,
                                coin_count: int, lines: list[str], label: str) -> None:
    name = skill.get("base_name", skill.get("name", ""))
    if name == "이글거리는 검" and not skill.get("_unbreakable_coin_destroyed"):
        grant_burn(attacker, defender, 10, lines, "이글거리는 검")
        add_keyword(defender, "불확실한 슬픔의 감정", 3)
        lines.append(f"{label} 이글거리는 검: 화상 10, 불확실한 슬픔의 감정 3")
    elif name == "맹렬한 돌진":
        burn = max(0, int(coin_count)) * 4
        emotion = max(0, int(coin_count)) * 2
        grant_burn(attacker, defender, burn, lines, "맹렬한 돌진")
        add_keyword(defender, "불확실한 슬픔의 감정", emotion)
        lines.append(f"{label} 맹렬한 돌진: 화상 {burn}, 불확실한 슬픔의 감정 {emotion}")
    elif name == "타오르는 일격" and not skill.get("_unbreakable_coin_destroyed"):
        passion = max(0, int(attacker.setdefault("statuses", {}).get("격정의 마음", 0)))
        burn = 5 + passion // 2
        grant_burn(attacker, defender, burn, lines, "타오르는 일격")
        lines.append(f"{label} 타오르는 일격: 화상 {burn}")
        for _ in range(2):
            trigger_burn_once(attacker, defender, lines, "타오르는 일격")
    elif name == "작열하는 열망" and not skill.get("_unbreakable_coin_destroyed"):
        grant_burn(attacker, defender, 10, lines, "작열하는 열망")
        lines.append(f"{label} 작열하는 열망: 화상 10")
        for _ in range(3):
            trigger_burn_once(attacker, defender, lines, "작열하는 열망")


def apply_unopposed_hit(attacker: dict, defender: dict, skill: dict, power: int,
                        lines: list[str], label: str) -> int:
    """합 없이 처리되는 추가 대상/지원 공격의 단일 타격을 적용합니다."""
    if is_dead(defender):
        lines.append(f"{label}: {defender['name']}은(는) 이미 사망해 공격을 건너뜀")
        return 0
    fate_mark_stacks = max(0, int(defender.setdefault("statuses", {}).get("검흔", 0)))
    fate_mark_bonus = (
        fate_mark_stacks // 2
        if attacker.get("weapon") == "천살성도-아라야시키" and weapon_effects_enabled(attacker)
        else 0
    )
    if fate_mark_bonus:
        power += fate_mark_bonus
        lines.append(f"천살성도-아라야시키 [삼생연분]: 상대 검흔 {fate_mark_stacks} — 위력 +{fate_mark_bonus}")
    wedge_skill = is_wedge_spear_skill(skill)
    if str(skill.get("base_name", skill.get("name", ""))).startswith("쐐기 찌르기"):
        statuses = attacker.setdefault("statuses", {})
        if int(statuses.get("질풍", 0)) > 0 or int(statuses.get("신속", 0)) > 0:
            power += 1
            lines.append(f"{label}: 질풍/신속 보유 — 피해량 +1")
    if wedge_skill and attacker.get("artifact") == "쐐기 창날" and weapon_effects_enabled(attacker):
        add_vibration(defender, 2)
        gained_breath = add_keyword(attacker, "호흡", 1, lines=lines)
        lines.append(f"울리는 쐐기: 스킬 사용 — {defender['name']}에게 진동 2 부여, 호흡 +{gained_breath}")
    damage = calculate_attack_damage(power, attacker, defender, skill, lines, label, unopposed=True)
    hp_before = int(defender.get("hp", 0))
    attacker_uid = next((uid for uid, candidate in CHARACTERS.items() if candidate is attacker), None)
    if defender.get("enemy_preset") == "커다랗고 나쁠 늑대" and attacker_uid:
        defender.setdefault("weapon_state", {})["last_damage_source_uid"] = attacker_uid
    actual = apply_damage(defender, damage)
    if actual > 0 and wedge_skill:
        if attacker.get("artifact") == "쐐기 창날" and weapon_effects_enabled(attacker):
            add_vibration(defender, 2)
            gained_breath = add_keyword(attacker, "호흡", 1, lines=lines)
            lines.append(f"울리는 쐐기: 적중 — {defender['name']}에게 진동 2 부여, 호흡 +{gained_breath}")
        if attacker.get("armor") == "하얀 트리코튼":
            mark = random.choice(("금색 표식", "은색 표식"))
            gained_mark = add_keyword(defender, mark, 1, lines=lines)
            lines.append(f"쐐기 표식: {defender['name']}에게 {mark} {gained_mark} 부여")
    named_wedge_skill = str(skill.get("base_name", skill.get("name", "")))
    if named_wedge_skill == "쐐기 찌르기[파멜라]":
        gained_mark = add_keyword(defender, "은색 표식", 1, lines=lines)
        lines.append(f"{label}: 은색 표식 +{gained_mark}")
    elif named_wedge_skill == "쐐기 찌르기[파멜리]":
        gained_mark = add_keyword(defender, "금색 표식", 1, lines=lines)
        lines.append(f"{label}: 금색 표식 +{gained_mark}")
    if attacker.get("enemy_preset") == "커다랗고 나쁠 늑대" and defender.get("hp", 0) > 0 and int(defender.get("hp", 0)) * 20 < max(1, int(defender.get("max_hp", 100))):
        eaten = attacker.setdefault("weapon_state", {}).setdefault("wolf_eaten_targets", [])
        defender_uid = next((uid for uid, candidate in CHARACTERS.items() if candidate is defender), None)
        if defender_uid and defender_uid not in eaten:
            eaten.append(defender_uid)
            defender.setdefault("weapon_state", {}).setdefault("turn_start_timers", []).append({"status": "식사", "amount": 1, "remaining": 1, "label": "잡아먹어버린다!"})
            defender.setdefault("weapon_state", {})["식사_대기"] = 3
            execution_damage = apply_damage(defender, 1, can_stagger=False)
            lines.append(f"잡아먹어버린다!: {defender['name']} — 추가 피해 {execution_damage}, 다음 턴 식사 부여")
    if power > hp_before and damage < hp_before and not is_dead(defender):
        try_first_ego_awakening(defender, "survived_overkill", lines)
    if attacker.get("enemy_preset") == "붉은 두건의 용병" and defender.get("enemy_preset") == "커다랗고 나쁠 늑대":
        anger = max(0, int(attacker.setdefault("statuses", {}).get("분노", 0)))
        if anger:
            attacker["statuses"]["분노"] = anger - 1
            lines.append(f"분노: 늑대에게 공격 적중 — 분노 -1 ({anger - 1})")
    if attacker.get("enemy_preset") == "커다랗고 나쁠 늑대" and defender.get("enemy_preset") == "붉은 두건의 용병":
        amount = 2 if str(skill.get("base_name", skill.get("name", ""))).endswith("포효") else 1
        gained = add_keyword(defender, "분노", amount, lines=lines)
        lines.append(f"분노: 늑대에게 피격 — 분노 +{gained}")
    if not is_dead(defender):
        trigger_rupture_on_hit(defender, lines, label)
    if (is_dead(defender) and int(attacker.setdefault("statuses", {}).get("늑대", 0)) > 0
            and int(defender.setdefault("statuses", {}).get("개", 0)) > 0):
        defender["statuses"].pop("개", None)
        defender["statuses"]["늑대"] = 1
        lines.append(f"개와 늑대의 시간: {defender['name']} — 늑대에게 처치되어 늑대로 변경")
    apply_received_hit_passive(defender, lines, label, attacker)
    apply_fate_sword_target_effects(attacker, defender, skill, lines, label)
    apply_wax_skill_hit_effects(attacker, defender, skill, int(skill.get("coins", 1)), lines, label)
    if attacker.get("weapon") == "천살성도-아라야시키" and weapon_effects_enabled(attacker):
        grant_burn(attacker, defender, 2, lines, "삼생연분")
        add_keyword(defender, "출혈", 2)
        add_keyword(attacker, "호흡", 3)
        lines.append("삼생연분: 대상 화상 2·출혈 2, 자신 호흡 3")
    if label == "가중치 추가 공격":
        # 가중치 공격은 호출부에서 대상별 피해를 한 줄로 묶어 표시합니다.
        pass
    else:
        lines.append(f"{label}: {defender['name']}에게 피해 {actual} (체력 {defender['hp']})")
    trigger_sinking_on_hit(defender, lines, label, attacker)
    if int(attacker.setdefault("items", {}).get("과거의 손길", 0)) > 0 and not is_dead(defender):
        mental = apply_mental_damage(defender, 4 * int(attacker["items"]["과거의 손길"]), lines, "과거의 손길")
        lines.append(f"과거의 손길: {defender['name']} 정신력 -{mental}")
    apply_flower_skill_effects(attacker, defender, skill, lines, label)
    if skill.get("base_name", skill.get("name")) == "장검고용세" and is_dead(defender):
        if int(attacker.get("mentality", 0)) < 30:
            attacker["mentality"] = clamp_mentality(int(attacker.get("mentality", 0)) + 5)
            lines.append("장검고용세: 적 처치, 정신력 +5")
        else:
            healed = apply_healing(attacker, 3)
            lines.append(f"장검고용세: 정신력 회복 불가, 체력 +{healed}")
    apply_weapon_hit_passives(attacker, defender, skill, int(skill.get("coins", 1)), lines)
    apply_blood_calamity(attacker, defender, lines, label)
    if not skill.get("_self_keyword_effects_applied"):
        for effect in skill.get("effects", []):
            if effect.get("target") != "본인":
                continue
            chance = float(effect.get("chance", 100))
            keyword = str(effect.get("keyword", "")).strip()
            if keyword and chance_hit(chance):
                amount = max(1, int(effect.get("amount", 1)))
                gained = add_keyword(attacker, keyword, amount, lines=lines)
                lines.append(f"{label}: 자신에게 {keyword} {gained} 획득")
        skill["_self_keyword_effects_applied"] = True
    for effect in skill.get("effects", []):
        if effect.get("target") == "본인":
            continue
        chance = float(effect.get("chance", 100))
        keyword = str(effect.get("keyword", "")).strip()
        if keyword and chance_hit(chance):
            amount = max(1, int(effect.get("amount", 1)))
            if keyword == "화상":
                grant_burn(attacker, defender, amount, lines, label)
            else:
                add_keyword(defender, keyword, amount, lines=lines)
            lines.append(f"{label}: {keyword} {amount} 부여 ({chance:g}%)")
    wax = int(attacker.setdefault("statuses", {}).get("밀랍 날개", 0))
    if wax:
        grant_burn(attacker, defender, wax * 2, lines, "밀랍 날개")
        attacker["mentality"] = clamp_mentality(attacker["mentality"] + 5)
        lines.append(f"밀랍 날개: 화상 {wax * 2} 부여, 정신력 +5")
    bleed_multiplier = 2 if defender.get("weapon") == "매화첨" else 1
    bleed = int(defender.setdefault("statuses", {}).get("출혈", 0)) * int(skill.get("coins", 1)) * bleed_multiplier
    if bleed and defender.get("enemy_preset") == "소지 아비 마리":
        bleed = int(bleed * 0.5)
    if bleed:
        actual_bleed = apply_status_damage(defender, bleed)
        lines.append(f"{label} 출혈 발동: {actual_bleed}")
    ruin = int(defender.setdefault("statuses", {}).get("괴괴(怪壞)", 0))
    if ruin:
        extra = (int(skill.get("coins", 1)) // 2) * ruin
        actual_ruin = apply_status_damage(defender, extra)
        lines.append(f"{label} 괴괴(怪壞) 피해: {actual_ruin}")
    apply_mirror_passive(attacker, defender, lines, "공격자")
    apply_mirror_passive(defender, attacker, lines, "피격자")
    _, attacker_uid, _, enemy_uids = fate_team(attacker)
    defender_uid = next((x for x in enemy_uids if CHARACTERS.get(x) is defender), None)
    if (defender["hp"] <= 0 and defender_uid is not None
            and attacker.get("weapon") == "혈겁마도-업(業)"):
        healed = apply_healing(attacker, max(1, int(attacker.get("max_hp", 100) * 0.20)))
        lines.append(f"피를 마시는 검: 적 처치, 체력 +{healed}")
    if not is_dead(defender):
        counter = sum(int(e.get("amount", 0)) for e in defender.setdefault("turn_defenses", [])
                      if e.get("kind") == "counter_damage")
        counter_mental = sum(int(e.get("amount", 0)) for e in defender.setdefault("turn_defenses", [])
                             if e.get("kind") == "counter_mental_damage")
        if counter:
            actual_counter = apply_damage(attacker, counter)
            lines.append(f"{label} 반격 피해: {attacker['name']} 체력 -{actual_counter}")
        if counter_mental:
            actual_mental = apply_mental_damage(attacker, counter_mental, lines, f"{label} 반격")
            lines.append(f"{label} 반격: {attacker['name']} 정신력 -{actual_mental}")
    return actual




def trigger_sinking_on_hit(target: dict, lines: list[str], label: str, attacker: Optional[dict] = None) -> None:
    """침잠 수치의 절반만큼 피격 정신력을 감소시키고 개화 회복을 처리합니다."""
    statuses = target.setdefault("statuses", {})
    stacks = max(0, int(statuses.get("침잠", 0)))
    if stacks <= 0:
        return
    if attacker is not None and attacker.get("enemy_preset") == "그리운 얼굴의 죽음":
        extra = apply_status_damage(target, stacks, can_stagger=False)
        lines.append(f"신경 쇠약: 침잠 {stacks} 발동 — 추가 피해 {extra}")
    torn_wing = max(0, int(statuses.get("찢어진 날개", 0)))
    if torn_wing:
        extra = int(stacks * 1.5) * torn_wing
        actual_extra = apply_status_damage(target, extra, can_stagger=False)
        if actual_extra:
            lines.append(f"찢어진 날개: 침잠 {stacks} 비례 추가 피해 {actual_extra}")
    mental_damage = stacks // 2
    if mental_damage > 0 and not (int(statuses.get("자의식", 0)) > 0 and ego_is_active(target)):
        actual = apply_mental_damage(target, mental_damage, lines, f"{label}: 침잠 {stacks}")
        lines.append(f"{label}: 침잠 {stacks} 발동, 정신력 -{actual}")
    bloom = max(0, int(target.setdefault("statuses", {}).get("개화", 0)))
    if bloom:
        recovered = target["mentality"]
        target["mentality"] = clamp_mentality(recovered + bloom * 2)
        lines.append(f"개화: 정신력 +{target['mentality'] - recovered} (개화 {bloom})")
def apply_flower_skill_effects(attacker: dict, defender: dict, skill: dict,
                               lines: list[str], label: str) -> None:
    """신규 꽃 계열 기술의 적중 시 효과."""
    name = skill.get("base_name", skill.get("name", ""))
    breath_gain = max(0, int(skill.get("post_breath_gain", 0)))
    if breath_gain:
        add_keyword(attacker, "호흡", breath_gain)
        lines.append(f"{label}: 호흡 +{breath_gain} 획득")
    haste_gain = max(0, int(skill.get("post_haste_gain", 0)))
    if haste_gain:
        add_keyword(attacker, "신속", haste_gain)
        lines.append(f"{label}: 신속 +{haste_gain} 획득")
    if name == "움트는 봉우리":
        add_keyword(defender, "침잠", 2)
        add_keyword(attacker, "개화", 2)
        lines.append(f"{label}: 침잠 2 부여, 자신에게 개화 2 획득")
    elif name == "피를 머금은 향기":
        add_keyword(defender, "침잠", 2)
        stacks = int(defender.setdefault("statuses", {}).get("침잠", 0))
        mental_damage = stacks * 2
        before_mental = int(defender.get("mentality", 0))
        protected = (
            defender.get("artifact") == "십자가"
            and defender.setdefault("weapon_state", {}).get("holy_first_turn_protection")
        )
        actual_mental = apply_mental_damage(defender, mental_damage, lines, "침잠쇄도")
        overflow = 0 if protected else max(0, -30 - (before_mental - mental_damage))
        lines.append(f"침잠쇄도: 정신력 피해 {actual_mental}")
        if overflow:
            extra = apply_status_damage(defender, overflow)
            lines.append(f"침잠쇄도: 정신력 -30 초과분 추가 피해 {extra}")
    elif name == "찬란한 봄바람":
        actual_mental = apply_mental_damage(defender, 10, lines, "찬란한 봄바람")
        lines.append(f"정신력 피해: {actual_mental}")
    elif name == "섬격":
        add_keyword(defender, "출혈", 2)
        add_keyword(attacker, "호흡", 1)
        lines.append("섬격: 출혈 2 부여, 호흡 1 획득")
    elif name == "극검":
        add_keyword(defender, "출혈", 1)
        add_keyword(attacker, "호흡", 2)
        lines.append("극검: 출혈 1 부여, 호흡 2 획득")
    elif name == "비검":
        add_keyword(attacker, "신속", 1)
        add_keyword(attacker, "호흡", 2)
        lines.append("비검: 신속 1, 호흡 2 획득")


def prepare_new_skill_costs(ch: dict, skill: dict, special: dict, lines: list[str]) -> None:
    """신규 탄환/호흡 기술의 자원 소모와 코인 위력 보정을 적용합니다."""
    name = skill.get("name", "")
    statuses = ch.setdefault("statuses", {})
    if name == "한 점만 노린다" and int(statuses.get("로직 아틀리에제 고속분쇄탄", 0)) > 0:
        statuses["로직 아틀리에제 고속분쇄탄"] -= 1
        if statuses["로직 아틀리에제 고속분쇄탄"] <= 0:
            statuses.pop("로직 아틀리에제 고속분쇄탄", None)
        skill["name"] = "로직 아틀리에제 고속분쇄탄"
        skill["coins"], skill["value"] = 1, 24
        skill["props"] = ["마법", "불"]
        special["highspeed_round"] = True
        name = skill["name"]
        lines.append("고속분쇄탄: 특수 탄약 1 소모, 코인값 +24로 변경")
    if name == "난사":
        spent = min(10, max(0, int(statuses.get("탄환", 0))))
        if spent:
            statuses["탄환"] = int(statuses.get("탄환", 0)) - spent
            if statuses["탄환"] <= 0:
                statuses.pop("탄환", None)
        skill["ammo_spent"] = spent
        special["spray_reuses"] = spent // 2
        if spent >= 5:
            special["spray_area"] = True
        lines.append(
            f"난사: 탄환 {spent}발 소모, 스킬 {spent // 2}회 재사용"
            + (" — 2 가중치 광역 난사" if spent >= 5 else "")
        )

    # 스킬 원문에 고정 탄환 소모량이 적혀 있으면 이름과 무관하게 공통 처리합니다.
    # 고속분쇄탄으로 변환된 경우에는 일반 탄환 소모 효과가 대체되므로 제외합니다.
    ammo_cost = max(0, int(skill.get("ammo_cost", 0)))
    if ammo_cost and name != "로직 아틀리에제 고속분쇄탄":
        available = max(0, int(statuses.get("탄환", 0)))
        spent = min(ammo_cost, available)
        missing = ammo_cost - spent
        if spent:
            remaining = available - spent
            if remaining:
                statuses["탄환"] = remaining
            else:
                statuses.pop("탄환", None)

        if ch.get("artifact") == "마탄" and missing > 0:
            mental_cost = missing * 3
            actual_mental = apply_mental_damage(ch, mental_cost, lines, "마탄 [필연적인 탄환]")
            spent += missing
            lines.append(
                f"마탄 [필연적인 탄환]: 부족한 탄환 {missing}발 보충 — 정신력 {actual_mental} 소모"
            )
            missing = 0

        if missing:
            penalty = max(0, int(skill.get("ammo_shortage_power_penalty", 0)))
            if penalty:
                skill["value"] = max(0, int(skill.get("value", 0)) - penalty * missing)
                lines.append(f"탄환 부족: {missing}발 부족, 코인값 -{penalty * missing}")
            else:
                lines.append(f"탄환 부족: {missing}발 부족")
        else:
            lines.append(f"탄환 {spent} 소모")
        skill["ammo_spent"] = spent

        if spent and ch.get("artifact") == "블루투스 무전기":
            special["flat_power"] = int(special.get("flat_power", 0)) + spent
            skill["post_breath_gain"] = int(skill.get("post_breath_gain", 0)) + 1
            lines.append(f"블루투스 무전기 [격발]: 탄환 {spent} 소모에 따라 최종 위력 +{spent}, 호흡 +1")

        breath_gains = {"삶의 마침표": 5, "연계:타겟 지정": 3, "한 점만 노린다": 8, "응사": 2}
        breath = breath_gains.get(name, 0)
        if breath:
            skill["post_breath_gain"] = int(skill.get("post_breath_gain", 0)) + breath
            lines.append(f"호흡 +{breath} (적중 후 획득)")
        if name == "응사":
            skill["post_haste_gain"] = 1
            lines.append("신속 1 (적중 후 획득)")
    elif name == "로직 아틀리에제 고속분쇄탄":
        if not special.get("highspeed_round"):
            ammo = max(0, int(statuses.get("로직 아틀리에제 고속분쇄탄", 0)))
            if ammo:
                statuses["로직 아틀리에제 고속분쇄탄"] = ammo - 1
                if ammo <= 1:
                    statuses.pop("로직 아틀리에제 고속분쇄탄", None)
        breath = max(0, int(statuses.get("호흡", 0)))
        spent = max(0, breath - 20)
        if spent:
            statuses["호흡"] = 20
            skill["damage_bonus_percent"] = spent
            lines.append(f"고속분쇄탄: 호흡 {spent} 소모, 피해량 +{spent}%")
        skill["post_breath_gain"] = 8
        lines.append("호흡 +8 (적중 후 획득)")
    elif name == "찬란한 봄바람":
        before = int(ch.get("mentality", 0))
        spent = min(15, max(0, before + 30))
        ch["mentality"] = clamp_mentality(before - spent)
        gained = spent // 3
        if gained:
            add_keyword(ch, "개화", gained)
        lines.append(f"정신력 {spent} 소모, 개화 +{gained}")

def resolve_maehwa_followup(uid: str, preferred_target_uid: Optional[str], battle: dict) -> tuple[Optional[discord.Embed], set[str]]:
    """매화첨 사용자의 턴 종료 시 오혈을 소모해 오혈읍루를 합 없이 발동합니다."""
    ch = CHARACTERS[uid]
    statuses = ch.setdefault("statuses", {})
    max_hp = max(1, int(ch.get("max_hp", 100)))
    if (is_dead(ch) or ch.get("weapon") != "매화첨"
            or int(ch.get("hp", 0)) * 100 >= max_hp * 70
            or int(statuses.get("오혈", 0)) <= 0):
        return None, set()

    other_team = battle["enemies"] if uid in battle["players"] else battle["players"]
    if preferred_target_uid not in other_team or is_dead(CHARACTERS[preferred_target_uid]):
        candidates = [target for target in other_team if not is_dead(CHARACTERS[target])]
        if not candidates:
            return None, set()
        preferred_target_uid = random.choice(candidates)
    target_ch = CHARACTERS[preferred_target_uid]

    statuses.pop("오혈", None)
    statuses.pop("출혈", None)
    statuses.pop("오혈읍루", None)
    skill = copy.deepcopy(load_skills()["오혈읍루"])
    rolls, _, omitted = roll_skill(skill, ch["mentality"], statuses, artifact=ch.get("artifact"))
    lines = ["오혈 소모: 오혈/출혈 제거", "합 없이 일방공격으로 발동"]
    if omitted:
        lines.append(f"상태 효과로 위력 코인 {omitted}개 누락")
    bonus = weapon_attack_bonus(ch, skill, lines)
    power = sum(rolls) + bonus
    lines.append(f"주사위: {' + '.join(map(str, rolls))} / 무기 보정 +{bonus} / 총 위력 {power}")
    apply_unopposed_hit(ch, target_ch, skill, power, lines, "오혈읍루")
    actual_self_damage = apply_damage(ch, 10)
    lines.append(f"사용 후 자신의 체력 -{actual_self_damage} (체력 {ch['hp']})")

    embed = discord.Embed(
        title=f"{ch['name']} — 오혈읍루",
        description=f"턴 종료 후 {target_ch['name']}에게 합 없이 발동",
        color=discord.Color.dark_red(),
    )
    embed.add_field(name="코인", value="3코인 / 코인값 +11", inline=True)
    embed.add_field(name="위력", value=str(power), inline=True)
    embed.add_field(name="처리 결과", value=clip("\n".join(lines)), inline=False)
    return embed, {uid, preferred_target_uid}


def weapon_property_power_bonus(entry: dict, props: list[str]) -> int:
    """성질에 대응하는 무기 위력 보정. 복수 기본 성질은 최댓값, 마법 세부 성질은 상위 마법과 합산."""
    props = list(dict.fromkeys(str(prop).replace(" ", "") for prop in props))
    candidates = []
    if "베기" in props or "참격" in props:
        candidates.append(int(entry.get("slashing_power", 0)))
    if "타격" in props:
        candidates.append(int(entry.get("other_power", 0)))
    magic_properties = [prop for prop in props if prop.startswith("마법/")]
    if "마법" in props or magic_properties:
        magic_bonus = int(entry.get("magic_power", 0))
        for prop in magic_properties:
            element = prop.split("/", 1)[1]
            aliases = {
                "불": ("magic_fire_power", "magic_불_power"),
                "전기": ("magic_electric_power", "magic_전기_power"),
                "물": ("magic_water_power", "magic_물_power"),
                "얼음": ("magic_ice_power", "magic_얼음_power"),
                "빙결": ("magic_frost_power", "magic_빙결_power"),
            }
            keys = aliases.get(element, (f"magic_{element}_power",))
            specific = next((key for key in keys if key in entry), None)
            if specific:
                magic_bonus += int(entry.get(specific, 0))
        candidates.append(magic_bonus)
    if not candidates:
        candidates.append(int(entry.get("other_power", 0)))
    return max(candidates)


def weapon_attack_bonus(ch: dict, skill: dict, lines: list[str]) -> int:
    if not weapon_effects_enabled(ch):
        return 0
    weapon = ch.get("weapon") or ch.get("enemy_weapon")
    props = skill.get("props", [])
    if ch.get("enemy_preset"):
        bonus = weapon_property_power_bonus(ch.get("enemy_weapon_bonus", {}), props)
        if ch.get("enemy_preset") == "낙상(落想)" and ch.setdefault("statuses", {}).get("기법") == "격법(擊法)" and ({"베기", "타격"} & set(props)):
            bonus += 1
        if weapon == "미련 서린 칼끝":
            penalty = random.randint(0, 4)
            bonus -= penalty
            lines.append(f"미련 서린 칼끝 [떨리는 검끝]: 위력 -{penalty}")
        if bonus:
            lines.append(f"{weapon}: 무기 위력 {bonus:+d}")
        return bonus
    entry = equipped_weapon_entry(ch)
    if weapon == "주먹도끼" and (
            has_equipped_gear(ch, "주먹도끼 목걸이")
            or int(ch.get("equipment_inventory", {}).get("주먹도끼 목걸이", 0)) > 0
    ):
        bonus = 6
        lines.append("주먹도끼의 신: 주먹도끼 강화, 위력 +6")
    else:
        bonus = weapon_property_power_bonus(entry, props)
    if weapon == "미련 서린 칼끝":
        penalty = random.randint(0, 4)
        bonus -= penalty
        lines.append(f"미련 서린 칼끝 [떨리는 검끝]: 위력 -{penalty}")
    if weapon == "레바테인":
        stage_status = ch.setdefault("statuses", {})
        stage = 3 if int(stage_status.get("레바테인 해방", 0)) else 2 if int(stage_status.get("2단계 봉인 해제", 0)) else 1 if int(stage_status.get("1단계 봉인 해제", 0)) else 0
        slash_bonus, strike_bonus = {0: (0, 0), 1: (1, -1), 2: (3, -2), 3: (6, -6)}[stage]
        if "베기" in props:
            bonus += slash_bonus
        elif "타격" in props:
            bonus += strike_bonus
        if stage:
            lines.append(f"레바테인: 봉인 단계 {stage if stage < 3 else '해방'}, 무기 위력 {slash_bonus if '베기' in props else strike_bonus:+d}")
    # 검왕은 장착 무기의 기본 위력 증가량에 +2를 더합니다.
    if weapon and int(ch.setdefault("statuses", {}).get("검왕", 0)) > 0:
        bonus += 2
        lines.append("검왕: 무기 위력 증가 효과 +2")
    if weapon in ("티비아", "파시아"):
        durability = get_weapon_durability(ch, weapon)
        if durability:
            lost = int(durability["max_hp"]) - int(durability["hp"])
            ten_percent_steps = (lost * 10) // int(durability["max_hp"])
            per_step = 5 if weapon == "티비아" else 3
            durability_bonus = ten_percent_steps * per_step
            bonus += durability_bonus
            if durability_bonus:
                lines.append(
                    f"{weapon}: 잃은 {'체력' if weapon in ('티비아', '파시아') else '내구도'} 10%당 최종 위력 +{per_step} "
                    f"(현재 +{durability_bonus})"
                )
    if ch.get("armor") == "도깨비팔":
        bonus += int(ch.setdefault("weapon_state", {}).get("turn_power_bonus", 1))
    if weapon == "모르겐포이어[섬광]" and chance_hit(30):
        bonus += 4
        lines.append("모르겐포이어[섬광]: 최종 위력 +4 (30%)")
    if weapon == "라미에르[황혼]":
        bonus += 4
    if weapon == "벤티쿠네오스" and chance_hit(20):
        bonus += 4
        lines.append("벤티쿠네오스 [박힌 쐐기]: 최종 위력 +4 (20%)")
    if weapon == "무딘 날 단검" and chance_hit(20):
        bonus += 3
        lines.append("제발 한 번만 발동: 위력 +3")
    if weapon == "코프레 드 샹드르":
        bonus += 2 * int(skill.get("coins", 0))
    if weapon == "천퇴성도":
        uses = int(ch.setdefault("weapon_state", {}).get("천퇴성도_uses", 0))
        if uses < 4:
            bonus += 1
            lines.append("효표탄: 위력 +1")
        elif uses < 8:
            bonus += 2
            lines.append("맹호표탄: 위력 +2")
        else:
            bonus -= 4
            lines.append("오버히트: 위력 -4")
        ch["weapon_state"]["천퇴성도_uses"] = uses + 1
        if ch["weapon_state"]["천퇴성도_uses"] == 4:
            lines.append("효표탄 4회 사용: 맹호표탄으로 변경")
        elif ch["weapon_state"]["천퇴성도_uses"] == 8:
            add_keyword(ch, "오버히트")
            lines.append("맹호표탄 4회 사용: 오버히트")
    return bonus


def apply_blood_calamity(attacker: dict, defender: dict, lines: list[str], label: str) -> None:
    """혈겁마도: 체력 40% 이하에서 출혈 추가 발동과 출혈 비례 회복."""
    if attacker.get("weapon") != "혈겁마도-업(業)" or not weapon_effects_enabled(attacker):
        return
    max_hp = max(1, int(attacker.get("max_hp", 100)))
    if int(attacker.get("hp", 0)) > max_hp * 0.40:
        return
    bleed = max(0, int(defender.setdefault("statuses", {}).get("출혈", 0)))
    if chance_hit(40) and bleed:
        actual = apply_status_damage(defender, bleed)
        lines.append(f"{label} 혈겁: 출혈 {bleed} 1회 발동, 피해 {actual}")
    healed = apply_healing(attacker, bleed // 4)
    if healed:
        lines.append(f"{label} 혈겁: 대상 출혈 {bleed} 기준 체력 +{healed}")


def trigger_rupture_on_hit(defender: dict, lines: list[str], label: str) -> int:
    """피격 시 파열 수치에 에프링고 배율을 적용해 추가 피해를 줍니다. 파열은 별도 소모 규칙이 없어 유지됩니다."""
    statuses = defender.setdefault("statuses", {})
    rupture = max(0, int(statuses.get("파열", 0)))
    if rupture <= 0:
        return 0
    efringo = max(0, int(statuses.get("에프링고(effríngo)", 0)))
    base_damage = rupture
    damage = int(base_damage * (1 + efringo * 0.05))
    if defender.get("enemy_preset") == "소지 아비 마리":
        damage = int(damage * 0.5)
    actual = apply_status_damage(defender, damage)
    lines.append(
        f"{label} 파열: 기본 피해 {base_damage}, 에프링고 {efringo} "
        f"(피해 +{efringo * 5}%) → 실제 피해 {actual}"
    )
    return actual


def resolve_stipamen(defender: dict, lines: list[str], label: str) -> int:
    """파열·에프링고 조합의 처형 조건을 확인하고 두 상태를 소모합니다."""
    if is_dead(defender):
        return 0
    statuses = defender.setdefault("statuses", {})
    rupture = max(0, int(statuses.get("파열", 0)))
    efringo = max(0, int(statuses.get("에프링고(effríngo)", 0)))
    execute_damage = (rupture * efringo) // 4
    if execute_damage <= 0 or int(defender.get("hp", 0)) > execute_damage:
        return 0
    current_hp = int(defender.get("hp", 0))
    statuses.pop("파열", None)
    statuses.pop("에프링고(effríngo)", None)
    actual = apply_status_damage(defender, execute_damage)
    lines.append(
        f"{label} 스티파멘: 체력 {current_hp} ≤ "
        f"(파열 {rupture}/2 × 에프링고 {efringo}/2) {execute_damage} — "
        f"파열·에프링고 소모, 추가 피해 {actual}"
    )
    return actual


def apply_weapon_hit_passives(attacker: dict, defender: dict, skill: dict, coin_count: int, lines: list[str]) -> None:
    if attacker.get("artifact") == "마탄" and is_magic_fire_skill(skill):
        state = attacker.setdefault("weapon_state", {})
        token = state.get("current_attack_token")
        if token is not None and state.get("devil_bullet_counted_token") != token:
            state["devil_bullet_counted_token"] = token
            add_keyword(attacker, "악마의 탄환", 1)
            state["devil_bullet_attack_count"] = int(state.get("devil_bullet_attack_count", 0)) + 1
            if state["devil_bullet_attack_count"] >= 7:
                stacks = int(attacker.setdefault("statuses", {}).pop("악마의 탄환", 0))
                state["devil_bullet_attack_count"] = 0
                lines.append(f"마탄 [악마의 탄환]: 7번째 공격 종료 — 악마의 탄환 {stacks} 전부 소멸")
    if attacker.get("artifact") == "어둠의 초롱" and chance_hit(15):
        add_keyword(defender, "실명", lines=lines)
        add_keyword(attacker, "도발", lines=lines)
        lines.append("어둠의 초롱 [초롱]: 상대 실명 및 자신에게 도발 부여 (15%)")
    weapon_enabled = weapon_effects_enabled(attacker)
    weapon = attacker.get("weapon")
    if weapon_enabled and weapon == "인튀티오스(intuítĭos)" and not is_dead(defender):
        rupture_gain = max(0, int(coin_count) // 2)
        if rupture_gain:
            add_keyword(defender, "파열", rupture_gain, lines=lines)
            lines.append(f"고정된 가능성(破): 사용 코인 {coin_count}개 기준 파열 +{rupture_gain}")
    if weapon_enabled and weapon == "e.g.o::밀랍날개 - 이글거리는 검":
        grant_burn(attacker, defender, 2, lines, "밀랍날개 이글거리는 검")
        before = int(attacker.get("mentality", 0))
        attacker["mentality"] = clamp_mentality(before + 5)
        lines.append(f"이글거리는 검 [격정]: 대상 화상 2, 정신력 +{attacker['mentality'] - before}")
    passion = max(0, int(attacker.setdefault("statuses", {}).get("격정의 마음", 0)))
    if passion:
        trigger_burn_once(attacker, defender, lines, "격정의 마음")
    if not weapon_enabled:
        return
    statuses = defender.setdefault("statuses", {})
    if weapon == "레바테인":
        stage = 3 if int(attacker.setdefault("statuses", {}).get("레바테인 해방", 0)) else 2 if int(attacker.setdefault("statuses", {}).get("2단계 봉인 해제", 0)) else 1 if int(attacker.setdefault("statuses", {}).get("1단계 봉인 해제", 0)) else 0
        burn = 2 if stage == 3 else 1
        passive_name = "레바테인 해방" if stage == 3 else "2단계 봉인 해제" if stage == 2 else "1단계 봉인 해제"
        if stage == 1 and chance_hit(50):
            gained = grant_burn(attacker, defender, burn, lines, passive_name)
            lines.append(f"{passive_name}: {defender['name']}에게 화상 {gained} 부여 (50%)")
        elif stage >= 2:
            gained = grant_burn(attacker, defender, burn, lines, passive_name)
            lines.append(f"{passive_name}: {defender['name']}에게 화상 {gained} 부여")
        if stage == 3:
            self_burn = grant_burn(attacker, attacker, 1, lines, "레바테인 해방")
            lines.append(f"레바테인 해방: 자신에게 화상 {self_burn} 부여")
    if weapon == "한쌍의 쐐기":
        state = attacker.setdefault("weapon_state", {})
        if not state.get("쌍쐐기창_추가효과처리중"):
            if random.choice((True, False)):
                gained = add_keyword(attacker, "호흡", 1, lines=lines)
                lines.append(f"한쌍의 쐐기 [꽤뚫기]: 자신에게 호흡 {gained} 획득")
            else:
                applied = add_keyword(defender, "진동", 1, lines=lines)
                lines.append(f"한쌍의 쐐기 [꽤뚫어 흔들기]: 대상에게 진동 {applied} 부여")
            if chance_hit(33):
                gained = add_keyword(attacker, "승기", 1, lines=lines)
                lines.append(f"한쌍의 쐐기 [가속 랜스]: 적중 (33%) — 승기 +{gained}")
            if skill.get("_last_clash_won"):
                extra_gain = add_keyword(attacker, "승기", 1, lines=lines)
                wind = add_keyword(attacker, "질풍", 1, lines=lines)
                lines.append(f"한쌍의 쐐기 [가속 랜스]: 합 승리 — 승기 +{extra_gain}, 질풍 +{wind}")
            battle = next((b for b in ACTIVE_BATTLES.values()
                           if any(CHARACTERS.get(x) is attacker for x in b.get("players", []) + b.get("enemies", []))), None)
            turn = int(battle.get("round", 1)) if battle else 1
            extra_name = "쐐기 찌르기[파멜라]" if turn % 2 else "쐐기 찌르기[파멜리]"
            if chance_hit(50):
                extra_skill = load_skills().get(extra_name)
                if extra_skill and not is_dead(defender):
                    if extra_name == "쐐기 찌르기[파멜라]":
                        lines.append("파멜리: 아이... 씨.. 야! 너 안돕고 뭐해!")
                    elif extra_name == "쐐기 찌르기[파멜리]":
                        lines.append("파멜라: 돕고 있잖아. 눈은 장식이야? 너나 좀 도와.")
                    state["쌍쐐기창_추가효과처리중"] = True
                    try:
                        extra_skill = copy.deepcopy(extra_skill)
                        extra_rolls, _, omitted = roll_skill(
                            extra_skill, attacker.get("mentality", 0),
                            attacker.setdefault("statuses", {}), artifact=attacker.get("artifact")
                        )
                        extra_power = sum(extra_rolls) + weapon_attack_bonus(attacker, extra_skill, lines)
                        if omitted:
                            lines.append(f"{extra_name}: 누락 코인 {omitted}")
                        lines.append(f"한쌍의 쐐기: {extra_name} 발동 (50%) — 위력 {' + '.join(map(str, extra_rolls))} = {extra_power}")
                        apply_unopposed_hit(attacker, defender, extra_skill, extra_power, lines, extra_name)
                    finally:
                        state.pop("쌍쐐기창_추가효과처리중", None)
    if weapon == "벤티쿠네오스":
        if chance_hit(33):
            gained = add_keyword(attacker, "승기", 1, lines=lines)
            lines.append(f"벤티쿠네오스 [랜스 가속]: 적중 (33%) — 승기 +{gained}")
        if skill.get("_last_clash_won"):
            gained = add_keyword(attacker, "승기", 1, lines=lines)
            lines.append(f"벤티쿠네오스 [랜스 가속]: 합 승리 — 승기 +{gained}")
    if weapon == "창포검":
        gained = add_keyword(attacker, "호흡", 1)
        lines.append(f"창포검: 적중, 호흡 +{gained}")
    elif weapon == "월륜검":
        gained = add_keyword(attacker, "호흡", 1)
        lines.append(f"월륜검: 적중, 호흡 +{gained}")
    elif weapon == "청월검":
        gained = add_keyword(attacker, "호흡", 2)
        lines.append(f"청월검: 적중, 호흡 +{gained}")
    if weapon == "무리의 주먹(Replica)" and "타격" in skill.get("props", []) and chance_hit(40):
        add_keyword(defender, "마비", 1)
        lines.append("무리의 주먹 [강력]: 타격 스킬 적중, 마비 1 부여 (40%)")
    if weapon == "티비아":
        add_keyword(defender, "출혈", 4)
        lines.append("티비아 [신체가 울리는 선율]: 상대에게 출혈 4 부여")
        adjust_weapon_durability(attacker, -3, lines, "공격 시 소모")
    elif weapon == "파시아":
        add_keyword(defender, "출혈", 1)
        lines.append("파시아 [재료가 된 육체의 맥동]: 상대에게 출혈 1 부여")
        adjust_weapon_durability(attacker, -3, lines, "공격 시 소모")
    if weapon in ("살점 분쇄기", "설득"):
        max_hits = 4 if weapon == "살점 분쇄기" else 5
        passive_name = "갈갈갈갈" if weapon == "살점 분쇄기" else "갈갈갈갈갈"
        extra_hits = random.randint(0, max_hits)
        extra_damage = [random.randint(0, 3) for _ in range(extra_hits)]
        dealt = [apply_damage(defender, amount) for amount in extra_damage]
        total_extra = sum(dealt)
        lines.append(
            f"{weapon} [{passive_name}]: 추가 타격 {extra_hits}회 "
            f"({', '.join(str(x) for x in dealt) if dealt else '없음'}), 추가 피해 {total_extra}"
        )
        bleed_chance = 10 if weapon == "살점 분쇄기" else 15
        if chance_hit(bleed_chance):
            add_keyword(defender, "출혈", 1, lines=lines)
            lines.append(f"{weapon} [터져나가는 살점/대화와 합의]: 출혈 1 부여 ({bleed_chance}%)")
        if weapon == "설득":
            add_keyword(defender, "파열", 1, lines=lines)
            lines.append("설득 [대화와 합의]: 파열 1 부여")
    if weapon == "스티그마 공방제 무기":
        wax_stacks = max(0, int(attacker.setdefault("statuses", {}).get("밀랍 날개", 0)))
        extra_burn_triggers = wax_stacks // 3
        burn_amount = 1 + extra_burn_triggers
        grant_burn(attacker, defender, burn_amount, lines, "스티그마 공방제 무기")
        lines.append(
            f"스티그마 공방제 무기: 화상 {burn_amount} 부여 "
            f"(기본 1 + 밀랍 날개 {wax_stacks}스택에 따른 추가 발동 {extra_burn_triggers}회)"
        )
    if weapon == "진리의 마법 지팡이 (a.k.a 화력)" and "마법/불" in skill.get("props", []):
        grant_burn(attacker, defender, 2, lines, "진리의 마법 지팡이")
        lines.append("화력: 마법/불 성질 적중 — 화상 2 부여")
    if weapon == "흐드러진 동백꽃":
        add_keyword(defender, "침잠", 1)
        add_keyword(attacker, "개화", 1)
        lines.append("흐드러진 꽃: 대상에게 침잠 1, 자신에게 개화 1")
    if weapon in ("라미에르[여명]", "라미에르[황혼]"):
        grant_burn(attacker, defender, 2, lines, weapon)
        lines.append(f"{weapon}: 화상 2 부여 (턴당 피해 2)")
    if weapon in ("횃불", "레볼루시옹(Révolution)"):
        chance = 30 if weapon == "횃불" else 50
        if chance_hit(chance):
            grant_burn(attacker, defender, 1, lines, weapon)
            label = "불" if weapon == "횃불" else "불길"
            lines.append(f"{label}: 화상 1 부여 ({chance}%)")
    if weapon == "마르토 뒤 시엘":
        add_keyword(defender, "방사능", 1)
        radiation_stacks = int(defender.setdefault("statuses", {}).get("방사능", 0))
        radiation = 3 * max(1, coin_count) * radiation_stacks
        actual = apply_status_damage(defender, radiation)
        lines.append(f"방사선: 방사능 {radiation_stacks} 부여 및 코인 피해 {actual}")
    fracture_chance = 10 if weapon == "뼈오함마" else 15 if weapon == "오함마" else 0
    if weapon == "후회-오함마":
        fracture_chance = 25
    if fracture_chance and chance_hit(fracture_chance):
        keyword = "울림" if weapon == "후회-오함마" else "골절"
        add_keyword(defender, keyword, 1)
        lines.append(f"{weapon}: {keyword} 부여 ({fracture_chance}%)")
    if weapon == "혈겁마도-업(業)":
        bleed_gain = random.randint(1, 2)
        add_keyword(defender, "출혈", bleed_gain)
        lines.append(f"고정된 가능성: 출혈 {bleed_gain} 부여")
    if weapon == "갈고리" and chance_hit(10):
        add_keyword(defender, "둔화")
        lines.append("갈고리 걸기: 둔화 부여 (10%)")


def missing_special_gear(ch: dict, skill: dict) -> Optional[str]:
    raw, name = skill.get("raw", ""), skill.get("name", "")
    if "티비아 필요" in raw and ch.get("weapon") != "티비아":
        return "티비아"
    if name == "무기 예열" and not has_named_gear(ch, "라미에르[여명]", "라미에르[황혼]", "스티그마 공방제 무기", "모르겐포이어[섬광]"):
        return "라미에르[여명] / 라미에르[황혼] / 스티그마제 공방 무기 중 하나"
    logic_skills = {
        "삶의 마침표", "연계:타겟 지정", "헤드샷", "한 점만 노린다",
        "로직 아틀리에제 고속분쇄탄", "응사", "리로드",
    }
    if name in logic_skills and ch.get("weapon") not in ("로직 아틀리에제 소총", "로직 아틀리에제 저격총"):
        return "로직 아틀리에제 소총 또는 로직 아틀리에제 저격총"
    if "차원검 필요" in raw and not has_named_gear(ch, "차원검"):
        return "차원검"
    return None


def find_ally_with_gear(team: set[str], uid: str, *tokens: str) -> Optional[str]:
    for ally_uid in sorted(team):
        if ally_uid != uid and has_named_gear(CHARACTERS[ally_uid], *tokens):
            return ally_uid
    return None


def prepare_effective_skill(base: dict, ch: dict, uid: str, own_team: set[str]) -> tuple[dict, dict]:
    skill = copy.deepcopy(base)
    name = base["name"]
    is_mari = ch.get("enemy_preset") == "소지 아비 마리"
    is_yinglong = ch.get("enemy_preset") == "응룡"
    is_serpent = ch.get("enemy_preset") == "지혜의 뱀"
    is_grieving_face = ch.get("enemy_preset") == "그리운 얼굴의 죽음"
    is_aryan = ch.get("enemy_preset") == "찢긴 아르얀로드"
    if (is_mari or is_yinglong or is_serpent or is_grieving_face or is_aryan) and " - " in name:
        name = name.split(" - ", 1)[1]
    if name == "공간참":
        statuses = ch.setdefault("statuses", {})
        variant_name = (
            "극공간참-절연" if int(statuses.get("극", 0)) == 3
            else "공간참-잔" if int(statuses.get("잔", 0)) > 0
            else "공간참"
        )
        variant_key = f"소지 아비 마리 - {variant_name}" if is_mari else variant_name
        variant = load_skills().get(variant_key)
        if variant and variant_name != "공간참":
            skill = copy.deepcopy(variant)
            name = variant_name
    skill["base_name"] = name
    special = {"base_name": name, "flat_power": 0, "linked_uid": None,
               "heal_burn": False, "remove_sun": False, "mental_gain": 0}
    if name == "원한스탬핑" and ch.get("weapon") == "레바테인" and weapon_effects_enabled(ch):
        statuses = ch.setdefault("statuses", {})
        if int(statuses.get("레바테인 해방", 0)) > 0:
            execution = load_skills().get("즉결처형[레바테인]")
            if execution:
                skill = copy.deepcopy(execution)
                skill["base_name"] = "원한스탬핑"
                lost_hp = max(0, int(ch.get("max_hp", 100)) - int(ch.get("hp", 0)))
                bonus = lost_hp // 20
                skill["value"] = int(skill.get("value", 0)) + bonus
                special["lebatain_execution"] = bonus
                special["variant"] = "즉결처형[레바테인]"
        elif int(statuses.get("2단계 봉인 해제", 0)) > 0:
            skill["props"] = ["베기"]
            skill["effects"] = [{"chance": 100.0, "target": "상대", "keyword": "출혈", "amount": 1}]
            special["variant"] = "레바테인 2단계"
        elif int(statuses.get("1단계 봉인 해제", 0)) > 0:
            skill["effects"] = [{"chance": 100.0, "target": "상대", "keyword": "출혈", "amount": 4}]
            special["variant"] = "레바테인 1단계"
    if name == "티비아의 멜로디" and ch.get("weapon") == "티비아" and weapon_effects_enabled(ch):
        state = ch.setdefault("weapon_state", {})
        if (int(state.get("티비아 잃은 체력 누적", 0)) >= 21
                and not state.get("티비아 폐장 발동")):
            gallery_name = "폐장 - 설치 미술 제1호 ‘여러분들이 흩뿌린 살과 뼈가 객석이 되어’"
            gallery = load_skills().get(gallery_name)
            if gallery:
                skill = copy.deepcopy(gallery)
                skill["base_name"] = name
                special["tibia_gallery_trigger"] = True
                special["variant"] = "폐장"
    if name == "타오르는 일격" and ego_is_active(ch) and ch.get("ego_state", {}).get("name") == "밀랍날개":
        ego_line = next(line for line in EGO_SKILL_LINES["밀랍날개"] if parse_skill(line)["name"] == "타오르는 일격")
        skill = parse_skill(ego_line)
        skill["base_name"] = name
        special["wax_mental_to_passion"] = 5
    if name == "작열하는 열망":
        special["wax_mental_to_passion"] = 10
        special["wax_passion_spend"] = 20
    if name in ("타오르는 일격", "작열하는 열망"):
        mentality = int(ch.get("mentality", 0))
        skill["damage_bonus_percent"] = 100 if mentality >= 25 else 50 if mentality >= 15 else 0
        skill["unbreakable_coin"] = True
    if name == "서글픈 노을" and int(ch.get("mentality", 0)) >= 25:
        skill["clash_modifier_bonus"] = int(skill.get("clash_modifier_bonus", 0)) + 1
    if name == "이글거리는 검":
        mentality = int(ch.get("mentality", 0))
        skill["weight"] = int(skill.get("weight", 0)) + (2 if mentality >= 30 else 1 if mentality >= 25 else 0)
    if name == "삼연-잔":
        stacks = max(0, int(ch.setdefault("statuses", {}).get("천살성도", 0)))
        extra_coins = stacks // 10
        skill["coins"] = min(100, int(skill.get("coins", 0)) + extra_coins)
        special["sanzan_extra_coins"] = extra_coins
    if ch.get("enemy_preset") == "응룡":
        statuses = ch.setdefault("statuses", {})
        maehwa = max(0, int(statuses.get("매화침", 0)))
        maehwacheom = max(0, int(ch.setdefault("weapon_state", {}).get("응룡_maehwacheom", 0)))
        if name == "낙침":
            skill["clash_modifier_bonus"] = int(skill.get("clash_modifier_bonus", 0)) + maehwa // 2
            special["flat_power"] += (maehwa // 2) * 3
        elif name == "적우":
            skill["clash_modifier_bonus"] = int(skill.get("clash_modifier_bonus", 0)) + maehwa
            if maehwa >= 5:
                special["flat_power"] += 3
                skill["coins"] = min(100, int(skill.get("coins", 0)) + 1)
                skill["weight"] = int(skill.get("weight", 0)) + 1
        elif name == "역린지화":
            skill["clash_modifier_bonus"] = int(skill.get("clash_modifier_bonus", 0)) + 2
            special["flat_power"] += maehwa * 20
            special["consume_maehwa"] = True
        elif name == "용루성도":
            skill["clash_modifier_bonus"] = int(skill.get("clash_modifier_bonus", 0)) + maehwacheom
            special["flat_power"] += maehwacheom * 5
            skill["weight"] = int(skill.get("weight", 0)) + maehwacheom
            special["dragon_final_skill"] = True
    
    conditional_status = skill.get("conditional_no_clash_status")
    if conditional_status and int(ch.setdefault("statuses", {}).get(conditional_status, 0)) > 0:
        skill["no_clash"] = True
    if ch.get("weapon") in ("로직 아틀리에제 소총", "로직 아틀리에제 저격총") and ("베기" in skill.get("props", []) or "참격" in skill.get("props", [])):
        skill["props"] = [prop for prop in skill["props"] if prop not in ("베기", "참격")]
        skill["props"] = list(dict.fromkeys(skill["props"] + ["마법/불", "마법"]))
        special["rifle_conversion"] = True
    if ch.get("weapon") == "진리의 마법 지팡이 (a.k.a 화력)" and ("베기" in skill.get("props", []) or "참격" in skill.get("props", [])):
        skill["props"] = [prop for prop in skill["props"] if prop not in ("베기", "참격")]
        skill["props"] = list(dict.fromkeys(skill["props"] + ["마법/불", "마법"]))
        special["fire_conversion"] = True
    if name == "찰나의 꽃바람":
        blossom = int(ch.setdefault("statuses", {}).get("개화", 0))
        if blossom >= 5:
            ch["statuses"]["개화"] = blossom - 5
            if ch["statuses"]["개화"] <= 0:
                ch["statuses"].pop("개화", None)
            skill["weight"] = int(skill.get("weight", 0)) + 2
            special["blossom_spent"] = 5
        elif blossom >= 3:
            ch["statuses"]["개화"] = blossom - 3
            if ch["statuses"]["개화"] <= 0:
                ch["statuses"].pop("개화", None)
            skill["weight"] = int(skill.get("weight", 0)) + 1
            special["blossom_spent"] = 3
    if name == "코오쟌" and ch.get("armor") == "쿠로후쿠":
        skill["clash_modifier_bonus"] = int(skill.get("clash_modifier_bonus", 0)) + 3
    wax = int(ch.setdefault("statuses", {}).get("밀랍 날개", 0))
    variants = {
        "블리자드": ("SnowBall", 4, 2), "신속선": ("seotive", 3, 3),
        "유채": ("므양", 2, 4), "사자난탄": ("뉴갓", 4, 3),
        "어택 시퀸스": ("라율", 5, 3), "청린화": ("도깨비팔", 3, 6),
        "비검잔위": ("유운잔영검", 4, 5), "만검귀종": ("유운잔영검", 7, 4),
    }
    if name in variants:
        token, coins, value = variants[name]
        if has_named_gear(ch, token):
            skill["coins"], skill["value"] = coins, value
            special["variant"] = token
    if name == "비섬보" and has_named_gear(ch, "유운잔영검"):
        skill["coins"], skill["value"], special["variant"] = 4, 2, "유운잔영검"
    if name == "화룡점정" and int(ch.setdefault("statuses", {}).get("용의 기운", 0)) > 0:
        skill["value"], special["variant"] = 10, "용의 기운"
    if name == "날개" and has_named_gear(ch, "벽새"):
        skill["coins"], skill["value"], special["variant"] = 2, 5, "벽새"
    if name == "낙인" and int(ch.get("mentality", 0)) >= 20:
        skill["coins"], skill["value"], special["variant"] = 2, 8, "정신력 20 이상"
    if name == "낙인" and wax:
        blazing = load_skills().get("타오르는 일격")
        if blazing:
            skill = copy.deepcopy(blazing)
            skill["cost"] = base.get("cost", skill.get("cost", 0))
        if int(ch.get("mentality", 0)) >= 20:
            skill["value"] = 35
        if wax >= 8:
            skill["value"] += 6
        elif wax >= 4:
            skill["value"] += 4
        special["variant"] = "밀랍 날개"
        special["wax_strike"] = True
    if name == "기사회생" and int(ch.get("hp", 0)) * 10 <= max(1, int(ch.get("max_hp", 100))):
        skill["coins"], skill["value"], special["mental_gain"], special["variant"] = 5, 5, 30, "기사회생"
    if name == "극공간참-절연":
        skill["always_max"] = True
    if name == "세치오나투라 디 체르보" and int(ch.get("hp", 0)) * 2 <= max(1, int(ch.get("max_hp", 100))):
        special["flat_power"], special["variant"] = 5, "체력 50% 이하"
    if name == "노을빛 검" and wax:
        skill["value"] += wax * 2
        skill["weight"] = int(skill.get("weight", 0)) + 1
        special["variant"] = "밀랍 날개"
    if name == "돌진" and wax:
        skill["value"] += wax * 2
        special["variant"] = "밀랍 날개"
    if name == "타오르는 일격":
        if int(ch.get("mentality", 0)) >= 20:
            skill["value"] = 35
        if wax >= 8:
            skill["value"] += 6
        elif wax >= 4:
            skill["value"] += 4
        if wax:
            special["variant"] = "밀랍 날개"
    if name == "무형검" and not has_weapon(ch):
        skill["value"] += 1
        special["variant"] = "무기 없음"
    if name == "무진검결" and has_named_gear(ch, "유운잔영검"):
        skill["defense"]["incoming_power_reduction"] = 7
        skill["defense"]["counter_damage"] = 2
        special["variant"] = "유운잔영검"
    if name == "양력일참" and int(ch.setdefault("statuses", {}).get("양력", 0)) >= 30:
        if has_named_gear(ch, "라미에르[여명]", "여명"):
            skill["name"], skill["coins"], skill["value"] = "새벽녘", 5, 7
            special["variant"] = "새벽녘"
        elif has_named_gear(ch, "라미에르[황혼]", "황혼"):
            skill["name"], skill["coins"], skill["value"] = "해질녘", 4, 8
            special["variant"] = "해질녘"
        if special.get("variant") in ("새벽녘", "해질녘"):
            skill["unbreakable_coin"] = True
            special["heal_burn"], special["remove_sun"] = True, True
            special["mental_gain"] = 10 if special["variant"] == "새벽녘" else 20
            linked = find_ally_with_gear(own_team, uid, "벤티쿠네오스")
            if linked:
                skill["name"], skill["coins"], skill["value"] = skill["name"] + "[연계]", 5, 8
                special["linked_uid"], special["variant"], special["mental_gain"] = linked, "연계", 20
    if (name == "쐐기 대형 전개" and ch.get("armor") == "하얀 트리코튼"
            and int(ch.setdefault("statuses", {}).get("승기", 0)) >= 15):
        skill["coins"] = int(skill.get("coins", 0)) + 3
        skill["value"] = 5
        special["tricotton_wedge_formation"] = True
    if name == "꿰뚫기":
        if ch.get("artifact") == "쐐기 창날" and weapon_effects_enabled(ch):
            field_reading = max(0, int(ch.setdefault("statuses", {}).get("전장 파악", 0)))
            if field_reading >= 14:
                skill["weight"] = 3
            elif field_reading >= 7:
                skill["weight"] = 2
        linked = find_ally_with_gear(own_team, uid, "라미에르[여명]", "라미에르[황혼]", "여명", "황혼")
        if linked:
            skill["name"], skill["coins"], skill["value"] = "꿰뚫기[연계]", 4, 3
            special["extra_coin_groups"] = [{"coins": 1, "value": 30}]
            special["linked_uid"], special["variant"] = linked, "연계"
    if name in SWORDSMANSHIP_SKILLS and ch.get("armor") == "어검도복":
        skill["value"] += 1
        special["afterglow_bonus"] = 1
    if name == "일회참삼첨작사절괴괴사사살":
        max_hp = max(1, int(ch.get("max_hp", 100)))
        lost_hp = max(0, max_hp - int(ch.get("hp", 0)))
        bonus = (lost_hp * 4) // max_hp
        skill["value"] += bonus
        if bonus:
            special["lost_hp_power"] = bonus
    if ch.get("enemy_preset") == "과거(분노)":
        special["flat_power"] = int(special.get("flat_power", 0)) + 2
        special["enemy_wrath_bonus"] = 2
    if (str(ch.get("enemy_passive", "")).startswith("possibility") and skill.get("coins")
            and chance_hit(70 if ch.get("enemy_preset") in ("아렌", "벨레스") else 30)):
        skill["coins"] += 1
        special["enemy_possibility_coin"] = True
    if name == "연대":
        battle = next((b for b in ACTIVE_BATTLES.values()
                       if uid in b.get("players", []) + b.get("enemies", [])), None)
        if battle:
            living = sum(1 for member_uid in battle.get("players", []) + battle.get("enemies", [])
                         if not is_dead(CHARACTERS[member_uid]))
            skill["coins"] = 1 + living
            special["living_field_count"] = living
    if name == "진전살적세" and int(ch.setdefault("statuses", {}).get("제독검세(提督劍勢)", 0)) > 0:
        skill["attack_value_bonus"] = int(skill.get("attack_value_bonus", 0)) + 2
        special["control_coin_bonus"] = 2
    if name == "향우격적세" and int(ch.setdefault("statuses", {}).get("제독검세(提督劍勢)", 0)) > 0:
        skill["attack_value_bonus"] = int(skill.get("attack_value_bonus", 0)) + 1
        skill["clash_modifier_bonus"] = int(skill.get("clash_modifier_bonus", 0)) + 2
        special["independence_bonus"] = True
    if name == "초퇴방적세" and int(ch.setdefault("statuses", {}).get("제독검세(提督劍勢)", 0)) > 0:
        skill["clash_value_bonus"] = int(skill.get("clash_value_bonus", 0)) + 1
    if ch.get("artifact") == "제독검보(提督劒譜)":
        statuses = ch.setdefault("statuses", {})
        heart_sword = max(0, int(statuses.get("심검합일(心劍合一)", 0)))
        skill["critical_damage_bonus_percent"] = int(skill.get("critical_damage_bonus_percent", 0)) + 25
        skill["clash_modifier_bonus"] = int(skill.get("clash_modifier_bonus", 0)) + heart_sword
        skill["critical_damage_bonus_percent"] = int(skill.get("critical_damage_bonus_percent", 0)) + heart_sword * 5
        special["admiral_blade_skill"] = "베기" in skill.get("props", [])
        special["admiral_sword_stance"] = int(statuses.get("제독검세(提督劍勢)", 0)) > 0
        special["heart_sword_bonus"] = heart_sword
        skill["_admiral_crit_passives_applied"] = True
        if name == "식검사적세" and heart_sword >= 6:
            skill["weight"] = int(skill.get("weight", 0)) + 1
            special["admiral_heart_weight"] = 1
    if name == "식검사적세":
        controls = int(ch.setdefault("statuses", {}).get("制", 0))
        independence = int(ch.setdefault("statuses", {}).get("獨", 0))
        skill["coins"] += int(controls >= 7) + int(independence >= 7)
        special["control_stacks"] = controls
        special["independence_stacks"] = independence
        if ch.get("weapon") == "제독살검(提督殺劍)" and weapon_effects_enabled(ch):
            skill["coins"] += 1
            special["je_dok_weapon_coin_bonus"] = 1
            극_weight = int(controls >= 12) + int(independence >= 12)
            if 극_weight:
                skill["weight"] = int(skill.get("weight", 0)) + 극_weight
                special["je_dok_extreme_weight"] = 극_weight

    if weapon_effects_enabled(ch):
        weapon = ch.get("weapon")
        props = list(skill.get("props", []))
        blade_skill = "베기" in props or "참격" in props
        if weapon == "무리의 주먹(Replica)" and skill.get("coins", 0) > 0:
            if blade_skill:
                skill["props"] = [p for p in props if p not in ("베기", "참격")]
                skill["props"] = list(dict.fromkeys(skill["props"] + ["타격"]))
                special["replica_blade_conversion"] = True
            if "타격" in skill.get("props", []):
                skill["unbreakable_coin"] = True
            max_hp = max(1, int(ch.get("max_hp", 100)))
            lost_hp = max(0, max_hp - int(ch.get("hp", 0)))
            lost_percent = (lost_hp * 100) // max_hp
            power_gain = lost_percent // 20
            coin_gain = lost_percent // 30
            skill["value"] = int(skill.get("value", 0)) + power_gain
            skill["coins"] = min(100, int(skill.get("coins", 0)) + coin_gain)
            if int(skill.get("coins", 0)) == 1:
                skill["value"] += 25
                special["replica_single_reuse"] = True
            if power_gain or coin_gain:
                special["replica_lost_hp_power"] = power_gain
                special["replica_lost_hp_coins"] = coin_gain
        elif weapon == "모글레이" and int(skill.get("coins", 0)) > 0:
            skill["coins"] = max(1, int(skill["coins"]) - 2)
            skill["value"] = int(skill.get("value", 0)) + 1
            special["moglay_heavy_blade"] = True
        elif weapon == "심검(心劍)" and skill.get("coins", 0) > 0:
            if blade_skill:
                skill["unbreakable_coin"] = True
                if "광역 난사" not in skill.setdefault("notes", []):
                    skill["notes"].append("광역 난사")
            if blade_skill and int(skill.get("coins", 0)) < 3:
                skill["value"] = int(skill.get("value", 0)) + 2
            if int(ch.get("mentality", 0)) >= 25:
                skill["value"] = int(skill.get("value", 0)) + 1
            special["mind_sword"] = True
    if ch.get("artifact") == "제독검보(提督劒譜)":
        special["admiral_blade_skill"] = "베기" in skill.get("props", [])
    if ch.get("artifact") == "쐐기 창날" and weapon_effects_enabled(ch) and is_wedge_spear_skill(skill):
        field_reading = max(0, int(ch.setdefault("statuses", {}).get("전장 파악", 0)))
        skill["value"] = int(skill.get("value", 0)) + field_reading // 4
    return skill, special


def clash_modifier(ch: dict, is_attacker: bool, skill: dict) -> int:
    statuses = ch.setdefault("statuses", {})
    modifier = 0
    if ch.get("artifact") == "운명의 장난":
        modifier += 2
    if ch.get("enemy_preset") == "고치의 과거":
        modifier += 1 if int(statuses.get("과거 얽힘", 0)) >= 5 else 0
        modifier -= 2 * (max(0, int(statuses.get("다가오는 미래", 0))) // 10)
        if skill.get("base_name", skill.get("name")) == "소훼":
            _, active_battle = find_battle_for_character(ch)
            if active_battle:
                own_team = active_battle.get("enemies", []) if any(CHARACTERS.get(x) is ch for x in active_battle.get("enemies", [])) else active_battle.get("players", [])
                opposing = active_battle.get("players", []) if own_team is active_battle.get("enemies", []) else active_battle.get("enemies", [])
                if any(CHARACTERS.get(x) and int(CHARACTERS[x].setdefault("statuses", {}).get("화상", 0)) >= 8 for x in opposing):
                    modifier += 1
    if ch.get("weapon") == "미련 서린 칼끝" and weapon_effects_enabled(ch):
        modifier -= int(ch.setdefault("weapon_state", {}).get("mi_reon_clash_penalty", 0))
    if int(statuses.get("갈 곳 잃은 분노", 0)) > 0:
        modifier += 1
    if ch.get("artifact") == "쐐기 창날" and weapon_effects_enabled(ch) and is_wedge_spear_skill(skill):
        modifier += max(0, int(statuses.get("전장 파악", 0))) // 7
    if (ch.get("weapon") == "한쌍의 쐐기" and weapon_effects_enabled(ch)
            and "베기" in skill.get("props", []) and int(statuses.get("신속", 0)) > 0):
        modifier += 1
    if ch.get("weapon") == "천살성도-아라야시키" and weapon_effects_enabled(ch):
        modifier += 1
        if skill.get("base_name", skill.get("name")) in ("공간참-잔", "극공간참-절연"):
            modifier += 3
    modifier += int(equipped_ego_gift_passive(ch, "ego_gift_clash").get("clash_power", 0))
    previous_turn_skills = ch.setdefault("weapon_state", {}).get("헌종이_이전턴_사용스킬", [])
    skill_name = str(skill.get("base_name", skill.get("name", "")))
    if equipped_ego_gift_is(ch, "헌 종이") and skill_name in previous_turn_skills:
        modifier += 1
    if equipped_ego_gift_is(ch, "비자유노동"):
        modifier += int(ch.setdefault("weapon_state", {}).get("비자유노동_윤허되지_않은_사직_합보정", 0))
    modifier += int(statuses.get("강제 각성", 0))
    modifier += 3 * int(statuses.get("유혹", 0))
    modifier += int(ch.setdefault("weapon_state", {}).get("consumable_clash_bonus", 0))
    if int(ch.setdefault("statuses", {}).get("변덕스러운자비", 0)) > 0:
        modifier += 3
    modifier += 2 * int(statuses.get("용의 기운", 0))
    modifier += library_item_passive_total(ch, "clash_power")
    modifier -= 3 * int(statuses.get("찜", 0))
    modifier += int(statuses.get("월광", 0))
    if ch.get("artifact") == "시계태엽 오렌지":
        modifier -= 1
    if ch.get("artifact") == "혈서" and int(ch.get("hp", 0)) < int(ch.get("max_hp", 100)) * 0.5:
        modifier += 1
    team = battle_team_for(ch)
    if team and any(CHARACTERS[uid].get("weapon") == "레볼루시옹(Révolution)" and not is_dead(CHARACTERS[uid]) for uid in team):
        modifier += sum(
            1 for ally_uid in team
            if not is_dead(CHARACTERS[ally_uid]) and int(CHARACTERS[ally_uid].get("hp", 0)) < int(CHARACTERS[ally_uid].get("max_hp", 100)) * 0.5
        )
    base_name = skill.get("base_name", skill.get("name", ""))
    if ch.get("enemy_preset") == "지난 날의 침낭":
        breath = max(0, int(statuses.get("호흡", 0)))
        if base_name == "그건…내꺼야!":
            modifier += min(3, breath // 4)
        elif base_name == "고통 함께하기":
            modifier += min(5, breath // 8)
    if ch.get("enemy_preset") == "벽새" and base_name == "그려내라":
        modifier += min(3, max(0, int(skill.get("_target_sinking", 0))) // 3)
    if (ch.get("enemy_preset") == "벽새"
            and base_name in ("새의 발버둥", "모조된 날개")
            and int(skill.get("_target_torn_wing", 0)) > 0):
        modifier -= 5
    if (is_attacker and ch.get("artifact") == "사소취대(捨小取大)"
            and base_name == "이대도강(李代桃僵)"):
        modifier -= 2
    if statuses.get("기법") == "세법(勢法)" and "베기" in skill.get("props", []):
        modifier += 1
    if ch.get("enemy_preset") == "낙상(落想)" and skill.get("name", "").endswith("초퇴방적세-殺") and int(statuses.get("출혈", 0)) >= 10:
        modifier += 2
    if ch.get("enemy_preset") == "낙상(落想)" and skill.get("name", "").endswith("공간참 - 진(眞) 장검고용세"):
        modifier += int(statuses.get("空間示", 0))
    if base_name == "육참":
        if int(statuses.get("새어나가는 달빛", 0)) > 0:
            modifier -= 2
        if int(statuses.get("푸른 달빛", 0)) > 0:
            modifier -= 4
    skill_clash_bonus = int(skill.get("clash_modifier_bonus", 0))
    if ch.get("enemy_preset") == "낙상(落想)" and skill.get("name", "").endswith("초퇴방적세-殺"):
        skill_clash_bonus = 0
    modifier += skill_clash_bonus
    if weapon_effects_enabled(ch):
        if ch.get("weapon") == "무리의 주먹(Replica)":
            modifier += 4
        elif ch.get("weapon") == "모글레이" and "타격" in skill.get("props", []):
            modifier += 1
    if base_name in {parse_skill(line)["name"] for line in EGO_CORROSION_LINES.values()}:
        modifier += 50
    ego_state = ch.get("ego_state", {})
    if ego_is_active(ch):
        modifier += int(ego_state.get("clash_bonus", 0))
    if ch.get("weapon") == "진리의 마법 지팡이 (a.k.a 화력)" and "마법" in skill.get("props", []):
        modifier += 2
    if is_attacker and base_name in SWORDSMANSHIP_SKILLS and ch.get("artifact") == "검영참":
        modifier += 1
    if "베기" in skill.get("props", []) and int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
        modifier += 1
    if base_name == "식검사적세":
        modifier += max(0, int(statuses.get("호흡", 0))) // 3
    if base_name == "광란의 유열(流悅)":
        modifier -= 2
    if int(statuses.get("오버히트", 0)) > 0:
        modifier -= 2
    modifier -= 3 * int(statuses.get("과부하", 0))
    modifier += int(ch.setdefault("weapon_state", {}).get("test_overclock_clash_bonus", 0))
    if ch.get("artifact") == "일격시(一擊弑)" and int(skill.get("coins", 0)) == 1:
        modifier += 3
    modifier -= 2 * int(statuses.get("빙결", 0))
    modifier -= 2 * int(statuses.get("실명", 0))
    return modifier


def evasion_modifier(ch: dict) -> int:
    """회피 판정에만 적용되는 보정값."""
    statuses = ch.setdefault("statuses", {})
    modifier = 2 * int(statuses.get("잔영", 0))
    modifier += int(statuses.get("회피값", 0))
    modifier += int(ch.setdefault("weapon_state", {}).get("turn_evasion_bonus", 0))
    if ch.get("name") == "seotive" and ch.get("weapon") == "물병":
        modifier += 2
    elif ch.get("name") == "seotive" and ch.get("weapon") == "물?병":
        modifier += 3
    return modifier


def attempt_evasion(attacker: dict, defender: dict, incoming_skill: dict,
                    battle: dict, lines: list[str]) -> bool:
    """피격자가 공격자와 별도의 합을 치러 이기면 공격을 회피합니다."""
    raw = str(incoming_skill.get("raw", ""))
    if "상대의 회피 무시" in raw or "회피 불가능" in raw:
        return False

    statuses = defender.setdefault("statuses", {})
    charges = max(0, int(statuses.get("예지안", 0)))
    foresight_evasion = charges > 0
    bonus = evasion_modifier(defender)
    잔영실_evasion = equipped_ego_gift_is(defender, "잔영실") and int(defender.get("cost", 0)) >= 4
    잔영실_cost = int(defender.get("cost", 0))
    if charges <= 0 and bonus <= 0 and not 잔영실_evasion:
        return False
    if 잔영실_evasion:
        lines.append(f"잔영실 [연교]: 남은 코스트 {잔영실_cost} — 회피 합 발동")

    attack_modifier = clash_modifier(attacker, True, incoming_skill)
    defend_modifier = clash_modifier(defender, False, incoming_skill) + bonus
    rounds, attacker_won = roll_decisive_clash(
        int(attacker.get("mentality", 0)),
        int(defender.get("mentality", 0)),
        attack_modifier,
        defend_modifier,
    )
    for index, result in enumerate(rounds, 1):
        attack_dice = " + ".join(map(str, result["attack"]))
        defend_dice = " + ".join(map(str, result["defend"]))
        lines.append(
            f"회피 합 {index}회차: {attacker['name']} ({attack_dice}) "
            f"+ {attack_modifier} = {result['attack_sum']} / "
            f"{defender['name']} ({defend_dice}) + {defend_modifier} = {result['defend_sum']}"
        )
    final = rounds[-1]
    if attacker_won:
        lines.append(
            f"회피 실패: 공격자 합 {final['attack_sum']} > 회피 합 {final['defend_sum']} — 피격"
        )
        return False

    lines.append(
        f"회피 성공: 회피 합 {final['defend_sum']} > 공격자 합 {final['attack_sum']} — "
        "공격의 피해와 대상 효과 무효"
    )
    if charges > 0:
        charges -= 1
        if charges:
            statuses["예지안"] = charges
            lines.append(f"예지안 소모: 잔여 {charges}")
        else:
            statuses.pop("예지안", None)
            add_keyword(defender, "예지안 과열", 1)
            if add_temporary_skill(defender, "처분", battle):
                lines.append("예지안 소진: 예지안 키워드 제거, 예지안 과열 +1, 처분 습득 (장비 유지)")
            else:
                lines.append("예지안 소진: 예지안 키워드 제거, 예지안 과열 +1 (장비 유지)")
    if foresight_evasion:
        state = defender.setdefault("weapon_state", {})
        turn_key = f"{int(battle.get('thread_id', 0))}:{int(battle.get('round', 1))}"
        if state.get("예지안_코닐리오_발동턴") != turn_key:
            rabbit = load_skills().get("세치오나투라 디 코닐리오")
            if rabbit and not is_dead(attacker):
                state["예지안_코닐리오_발동턴"] = turn_key
                rabbit = copy.deepcopy(rabbit)
                rolls, _, omitted = roll_skill(rabbit, int(defender.get("mentality", 0)), defender.setdefault("statuses", {}), artifact=defender.get("artifact"))
                rabbit_power = sum(rolls)
                lines.append(f"예지안 [세치오나투라 디 코닐리오]: {' + '.join(map(str, rolls)) or '주사위 없음'} = 위력 {rabbit_power}" + (f" (누락 코인 {omitted})" if omitted else ""))
                apply_unopposed_hit(defender, attacker, rabbit, rabbit_power, lines, "세치오나투라 디 코닐리오")
                if not is_dead(attacker):
                    burn = grant_burn(defender, attacker, 2, lines, "세치오나투라 디 코닐리오")
                    if burn:
                        lines.append(f"세치오나투라 디 코닐리오: {attacker['name']}에게 화상 +{burn}")
        else:
            lines.append("예지안 [세치오나투라 디 코닐리오]: 이번 턴 이미 발동하여 추가 발동하지 않음")
    return True

def grant_skill_keywords(name: str, ch: dict, target_ch: Optional[dict], own_team: set[str],
                         uid: str, special: dict, lines: list[str], touched: set[str],
                         coin_count: int, clash_won: bool, had_clash: bool) -> None:
    statuses = ch.setdefault("statuses", {})
    if name == "카치아토레" and target_ch is not None:
        gained = add_keyword(target_ch, "결투 고조", 1, lines=lines)
        if gained:
            lines.append(f"카치아토레: {target_ch['name']}에게 결투 고조 +{gained} (팔레르모 검술 피격 피해 +3)")
    def self_kw(keyword: str, amount: int = 1, cap: Optional[int] = None):
        if keyword == "화상":
            gained = grant_burn(ch, ch, amount, lines, f"스킬 {name}")
        else:
            gained = add_keyword(ch, keyword, amount, cap, lines=lines)
        if gained:
            lines.append(f"자신에게 {keyword} {gained} 부여")
        touched.add(uid)
    def target_kw(keyword: str, amount: int = 1):
        if target_ch is not None:
            if keyword == "화상":
                grant_burn(ch, target_ch, amount, lines, f"스킬 {name}")
            else:
                add_keyword(target_ch, keyword, amount, lines=lines)
            for target_id, candidate in CHARACTERS.items():
                if candidate is target_ch:
                    touched.add(target_id)
                    break
            lines.append(f"{target_ch['name']}에게 {keyword} {amount} 부여")
    if ch.get("enemy_preset") == "낙상(落想)":
        if name.endswith("제독검류 패검(佩劍)"):
            self_kw("제독검세(提督劍勢)")
            ch.setdefault("weapon_state", {})["낙상_다음턴_제독일검"] = True
        elif name.endswith("칼춤"):
            self_kw("호흡", 2)
        elif name.endswith("진전살적세-殺"):
            target_kw("출혈", 1)
            self_kw("호흡", 3)
        elif name.endswith("기법일검"):
            if statuses.get("기법") == "자법(刺法)":
                self_kw("호흡", 1)
        elif name.endswith("개안시세(開眼示世)"):
            statuses["공간시_활성"] = 1
            statuses["공간시_획득량"] = 3
        if target_ch is not None and target_ch is not ch and statuses.get("기법") == "자법(刺法)" and coin_count > 0:
            target_kw("출혈", 1)
    if name in ("섬동참", "뇌격", "극광파쇄권", "위진참(位進斬)") or (name == "청린화" and special.get("variant") == "도깨비팔") or (name == "신속선" and special.get("variant") == "seotive"):
        self_kw("신속")
    if name == "열원차단":
        self_kw("자의식")
    if name == "월광참격" and ch.get("weapon") == "청월검" and weapon_effects_enabled(ch):
        self_kw("월광")
    if name == "보물탐색":
        self_kw("보물")
        self_kw("호흡", 3)
    if name == "휴식시간":
        for ally_uid in own_team:
            ally = CHARACTERS[ally_uid]
            if is_dead(ally):
                continue
            healed = apply_healing(ally, 10)
            before = int(ally.get("mentality", 0))
            ally["mentality"] = clamp_mentality(before + 10)
            touched.add(ally_uid)
            lines.append(f"{ally['name']} — 체력 +{healed}, 정신력 +{ally['mentality'] - before}")
    # 상대/본인 키워드 부여는 parse_skill의 effects가 처리합니다.
    if ch.get("enemy_preset") == "붉은 두건의 용병" and target_ch is not None:
        if target_ch.get("enemy_preset") == "커다랗고 나쁠 늑대":
            anger = max(0, int(statuses.get("분노", 0)))
            if anger:
                statuses["분노"] = anger - 1
                lines.append(f"분노: 늑대에게 공격 적중 — 분노 -1 ({anger - 1})")
        if name.endswith("숨고르기") and had_clash and clash_won:
            healed = apply_healing(ch, 6)
            lines.append(f"숨고르기: 합 승리 — 체력 +{healed}")
        elif name.endswith("야수 사냥") and had_clash and clash_won:
            target_ch.setdefault("weapon_state", {}).setdefault("turn_start_timers", []).append({"status": "허약", "amount": 2, "remaining": 1, "label": "야수 사냥"})
            lines.append("야수 사냥: 합 승리 — 다음 턴 허약 2 예약")
        elif name.endswith("파열탄") and had_clash and clash_won:
            target_ch.setdefault("weapon_state", {}).setdefault("turn_start_timers", []).append({"status": "대상", "amount": 3, "remaining": 1, "label": "파열탄"})
            lines.append("파열탄: 합 승리 — 다음 턴 대상 3 예약")
        if name.endswith("망설임 없는 일격"):
            hit_count = max(1, int(special.get("wolf_hunt_area_hit_count", 1)))
            ch.setdefault("weapon_state", {}).setdefault("turn_start_timers", []).append({"status": "호흡", "amount": 2 * hit_count, "remaining": 1, "label": "망설임 없는 일격"})
            ch.setdefault("weapon_state", {}).setdefault("turn_start_timers", []).append({"status": "힘", "amount": hit_count, "remaining": 1, "label": "망설임 없는 일격"})
            lines.append(f"망설임 없는 일격: 적중 대상 {hit_count}명 — 다음 턴 호흡 +{2 * hit_count}, 힘 +{hit_count}")
    if ch.get("enemy_preset") == "커다랗고 나쁠 늑대" and target_ch is not None:
        if target_ch.get("enemy_preset") == "붉은 두건의 용병":
            anger_gain = 2 if name.endswith("포효") else 1
            gained = add_keyword(target_ch, "분노", anger_gain, lines=lines)
            lines.append(f"분노: 늑대에게 피격 — 분노 +{gained}")
        if name.endswith("섬뜩한 발톱"):
            ch.setdefault("weapon_state", {}).setdefault("turn_start_timers", []).append({"status": "힘", "amount": 1, "remaining": 1, "label": "섬뜩한 발톱"})
        elif name.endswith("흉포한 송곳니"):
            healed = apply_healing(ch, 10)
            ch.setdefault("weapon_state", {}).setdefault("turn_start_timers", []).append({"status": "힘", "amount": 1, "remaining": 1, "label": "흉포한 송곳니"})
            lines.append(f"흉포한 송곳니: 체력 +{healed}, 다음 턴 힘 +1")
        elif name.endswith("피로 물든 사냥"):
            target_ch.setdefault("weapon_state", {}).setdefault("turn_start_timers", []).append({"status": "출혈", "amount": 6, "remaining": 1, "label": "피로 물든 사냥"})
            lines.append("피로 물든 사냥: 다음 턴 출혈 6 예약")
        elif name.endswith("포효"):
            stagger_damage = max(1, int(target_ch.get("max_hp", 100)) * 5 // 100)
            actual = apply_damage(target_ch, stagger_damage, can_stagger=True)
            lines.append(f"포효: 흐트러짐 압박 5% — 추가 피해 {actual}")
    if name == "쐐기 대형 전개":
        self_kw("질풍")
        linked = find_ally_with_gear(own_team, uid, "라미에르[여명]", "라미에르[황혼]", "여명", "황혼")
        if linked:
            add_keyword(CHARACTERS[linked], "원호방어")
            touched.add(linked)
            lines.append(f"{CHARACTERS[linked]['name']}에게 원호방어 부여")
    if name == "무기 예열":
        self_kw("양력", 1, 30)
        self_kw("호흡", 4)
        ch["mentality"] = clamp_mentality(ch["mentality"] + 5)
        lines.append(f"정신력 +5 → {ch['mentality']}")
    if name == "승룡":
        self_kw("용의 기운")
    if name == "날개" and special.get("variant") == "벽새":
        self_kw("오감")
    if name in ("환상격", "비섬보"):
        self_kw("잔영")
    if name == "선풍각":
        self_kw("회전")
    if name == "금강쇄도":
        self_kw("금강")
    if name == "취수낭랑":
        self_kw("낭랑검법")
    if name == "만검귀종" and special.get("variant") == "유운잔영검":
        self_kw("결심응진")
    if name == "서글픈 노을":
        before = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before + 10)
        lines.append(f"서글픈 노을: 정신력 +{ch['mentality'] - before}")
        target_kw("화상", 8)
    if name == "깃털 방패":
        protection = 2 + (2 if special.get("feather_target_had_burn") else 0)
        self_kw("보호", protection)
        target_kw("화상", 6)
    if name == "활공":
        spent = min(20, max(0, int(ch.get("mentality", 0))))
        if spent:
            actual = apply_mental_damage(ch, spent, lines, "활공")
            healed = apply_healing(ch, actual)
            lines.append(f"활공: 정신력 -{actual}, 체력 +{healed}")
    if ch.get("enemy_preset") == "그리운 얼굴의 죽음" and target_ch is not None:
        if name == "그 날의 손길" and had_clash and clash_won:
            add_keyword(target_ch, "침잠", 15, lines=lines)
            lines.append("그 날의 손길: 합 승리 — 대상 침잠 +15")
        elif name == "향수" and int(target_ch.setdefault("statuses", {}).get("그리움", 0)) >= 5:
            add_keyword(target_ch, "침잠", 5, lines=lines)
            lines.append("향수: 대상 그리움 5 이상 — 침잠 +5")
        elif name == "추억":
            target_statuses = target_ch.setdefault("statuses", {})
            original_sinking = max(0, int(target_statuses.get("침잠", 0)))
            consumed = original_sinking // 2
            if consumed:
                target_statuses["침잠"] -= consumed
                if target_statuses["침잠"] <= 0:
                    target_statuses.pop("침잠", None)
                extra = apply_status_damage(target_ch, original_sinking, can_stagger=False)
                healed = apply_healing(ch, consumed)
                lines.append(f"신경 쇠약: 침잠 {consumed} 소모 — 추가 피해 {extra}")
                lines.append(f"추억: 대상 침잠 {consumed} 소모, 체력 +{healed}")
        elif name == "회고" and int(target_ch.setdefault("statuses", {}).get("그리움", 0)) >= 3:
            add_keyword(target_ch, "그리움", 1, lines=lines)
            lines.append("회고: 대상 그리움 3 이상 — 그리움 +1")
        elif name == "재회" and is_dead(target_ch):
            _, active_battle = find_battle_for_character(ch)
            if active_battle:
                opposing = active_battle.get("players", []) if uid in active_battle.get("enemies", []) else active_battle.get("enemies", [])
                for target_id in opposing:
                    if target_id in CHARACTERS and not is_dead(CHARACTERS[target_id]):
                        add_keyword(CHARACTERS[target_id], "그리움", 1, lines=lines)
                lines.append("재회: 적 처치 — 모든 적에게 그리움 +1")
    if name == "광격":
        self_kw("마비")
    if name == "착영휘도":
        self_kw("원한", 1, 1)
        self_kw("호흡", 5)
    if name == "무영참":
        self_kw("회피값", 3)
    if name == "유혹불":
        self_kw("초롱")
    if name == "아지랑이":
        self_kw("원호방어")
    if name == "꿰뚫기":
        self_kw("승기")
        if special.get("linked_uid"):
            add_keyword(CHARACTERS[special["linked_uid"]], "질풍")
            touched.add(special["linked_uid"])
            lines.append(f"{CHARACTERS[special['linked_uid']]['name']}에게 질풍 부여")
    if name == "거수참":
        for ally_uid in own_team:
            add_keyword(CHARACTERS[ally_uid], "검왕")
            touched.add(ally_uid)
        lines.append("아군 전체에게 검왕 부여")
    if name == "치유파":
        for ally_uid in own_team:
            healed = apply_healing(CHARACTERS[ally_uid], 5)
            lines.append(f"{CHARACTERS[ally_uid]['name']} 체력 +{healed}")
            touched.add(ally_uid)
        ch["mentality"] = clamp_mentality(ch["mentality"] - 5)
        lines.append(f"아군 전체 체력 +5 / 정신력 -5 → {ch['mentality']}")
    if not special.get("heal_burn") and name in ("태양의 섬광", "태양빛검", "양력일참", "아지랑이"):
        self_kw("양력", coin_count * (3 if name == "양력일참" else 2), 30)
    if not special.get("heal_burn") and name in ("태양의 섬광", "태양빛검", "양력일참", "아지랑이", "노을빛 검", "돌진", "낙인", "타오르는 일격", "폭쇄격") and target_ch is not None:
        burn = 10 if (name == "타오르는 일격" or (name == "낙인" and special.get("wax_strike"))) else (2 if name == "낙인" else (3 if name == "노을빛 검" else 1))
        if name == "폭쇄격" and not chance_hit(30):
            burn = 0
        if burn:
            target_kw("화상", burn)
    if name == "타오르는 일격" or special.get("wax_strike"):
        own_burn = max(0, int(statuses.get("화상", 0)))
        healed = apply_healing(ch, own_burn * 3)
        lines.append(f"타오르는 일격: 자신의 화상 {own_burn} × 3, 체력 +{healed}")
    if name == "리로드":
        add_keyword(ch, "탄환", 3)
        add_keyword(ch, "호흡", 2)
        touched.add(uid)
        lines.append("리로드: 탄환 +3, 호흡 +2")
    if name == "대적출검세" and had_clash and clash_won:
        self_kw("제독검세(提督劍勢)", 1, 1)
    if ch.get("artifact") == "제독검보(提督劒譜)" and had_clash:
        if clash_won:
            self_kw("회(廻)", 1)
        if clash_won and special.get("admiral_sword_stance") and chance_hit(50):
            control_gain = self_kw("制", 1)
            independence_gain = self_kw("獨", 1)
            lines.append(f"제독십사세: 합 승리 50% 발동 — 制 +{control_gain}, 獨 +{independence_gain}")
    if ch.get("weapon") == "제독살검(提督殺劍)" and name.endswith("칼춤"):
        self_kw("호흡", 2)
    if name == "진전살적세":
        self_kw("호흡", 2)
        if int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
            self_kw("制", 2)
    if name == "향우격적세":
        state = ch.setdefault("weapon_state", {})
        state["next_turn_evasion_bonus"] = int(state.get("next_turn_evasion_bonus", 0)) + 2
        lines.append("다음 턴까지 회피 위력 +2")
        if int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
            self_kw("獨", 2)
    if name == "초퇴방적세" and clash_won:
        self_kw("호흡", 1)
    if name == "초퇴방적세":
        controls = int(statuses.get("制", 0))
        independence = int(statuses.get("獨", 0))
        if controls or independence:
            statuses["制"] = int(controls * 1.5)
            statuses["獨"] = int(independence * 1.5)
            if not statuses["制"]:
                statuses.pop("制", None)
            if not statuses["獨"]:
                statuses.pop("獨", None)
            lines.append(f"제/독 1.5배: 制 {controls} → {int(controls * 1.5)}, 獨 {independence} → {int(independence * 1.5)}")
    if name == "우회신향전" and clash_won and int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
        self_kw("制")
        self_kw("獨")
    if name == "용약일자세":
        if clash_won:
            self_kw("호흡", 4)
        if int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
            self_kw("호흡", 3)
    if name in ("비섬보", "무진검결", "비검잔위", "만검귀종"):
        breath_gain = {"비섬보": 3, "무진검결": 6, "비검잔위": 4, "만검귀종": 5}[name]
        self_kw("호흡", breath_gain)
    if name == "연대" and target_ch is not None:
        target_kw("화상", coin_count)
    if name == "테스트::오버브레이크":
        target_kw("붕괴")
    if name == "영겁빙쇄":
        target_kw("서리", 3)
    if name == "과의식증":
        target_kw("내면")
    if name == "서리쇄도":
        target_kw("서리", 2)
    if name == "수월풍가":
        self_kw("신속")
    if name == "절대영도":
        target_kw("동상")
    if name == "열원차단":
        self_kw("자의식")
    if name == "연쇄선신":
        target_kw("둔화")
    if name == "심판선고":
        target_kw("재판")
    if name == "무죄부정":
        target_kw("유죄")
    if name == "낙인" and target_ch is not None:
        healed = int(statuses.get("화상", 0)) * 3
        healed = apply_healing(ch, healed)
        if healed:
            lines.append(f"자신의 화상 비례 체력 +{healed}")
    if name in ("츠루기리", "억새흘리기", "사쿠라센"):
        picks = random.sample(["송학", "억새", "청벚꽃"], 2)
        for pick in picks:
            add_keyword(ch, pick, lines=lines)
        lines.append(f"패 획득: {picks[0]} 1 / {picks[1]} 1")
        if name == "츠루기리":
            target_kw("침잠", 1)
            target_kw("진동-붕괴", 2)
        elif name == "억새흘리기":
            target_kw("침잠", 1)
            target_kw("진동-붕괴", 3)
        else:
            target_kw("침잠", 2)
            target_kw("진동-붕괴", 3)
    if name == "코오쟌" and target_ch is not None:
        vibration = max(0, int(target_ch.setdefault("statuses", {}).get("진동", 0)))
        if vibration:
            # 코오쟌은 10 미만의 진동도 수동으로 폭발시킵니다.
            target_ch["statuses"].pop("진동", None)
            pull = (vibration // 4) * 5
            if pull:
                target_ch["statuses"]["흐트선 당김"] = max(
                    0, int(target_ch["statuses"].get("흐트선 당김", 0))
                ) + pull
            staggered = target_ch.get("hp", 0) <= flow_line_threshold(target_ch)
            if staggered:
                mark_flow_line_stagger(target_ch)
            lines.append(
                f"진동 폭발: 진동 {vibration} 소모, 흐트선 {pull}% 당김"
                + (" / 흐트러짐선 도달" if staggered else "")
            )
    if name == "코오쟌" and ch.get("weapon") == "요자쿠라":
        picks = random.sample(["송학", "억새", "청벚꽃"], 2)
        for pick in picks:
            add_keyword(ch, pick, lines=lines)
        lines.append(f"요자쿠라 [낱장]: {picks[0]} 1 / {picks[1]} 1 획득")
    if name == "네뷸라이징" and target_ch is not None:
        enemy_breath = max(0, int(target_ch.setdefault("statuses", {}).get("호흡", 0)))
        stolen = int(enemy_breath * 0.30)
        target_ch["statuses"]["호흡"] = enemy_breath - stolen
        if target_ch["statuses"]["호흡"] <= 0:
            target_ch["statuses"].pop("호흡", None)
        add_keyword(ch, "호흡", stolen)
        lines.append(f"호흡 30% 강탈: {stolen}")
    if name == "블리자드" and special.get("variant") == "SnowBall":
        target_kw("빙결")
    if name == "유채" and special.get("variant") == "므양":
        target_kw("먹")
    if name in ("발경", "진폭가사파"):
        target_kw("둔화")
    if name == "암야봉송천" and clash_won:
        target_kw("실명")
    if name in ("십자난무", "비검천중파", "천혈"):
        target_kw("출혈")
    if name == "일회참삼첨작사절괴괴사사살":
        target_kw("괴괴(怪壞)")


async def resolve_reserved_skill(uid: str, action: dict, battle: dict, clash_context: Optional[dict] = None, progress_callback=None) -> tuple[discord.Embed, set[str]]:
    lines = []
    ch = CHARACTERS[uid]
    # 모든 행동은 명시적으로 합 또는 일방 판정을 가집니다.
    # 과거의 won=True 기본값이 일방 행동을 합 승리로 오인하게 만들던 문제를 차단합니다.
    if clash_context is None:
        clash_context = {
            "kind": "unopposed", "rounds": [], "won": False,
            "no_clash": True, "opponent_uid": action.get("target_uid"),
        }
    elif clash_context.get("kind") is None:
        clash_context["kind"] = "unopposed" if clash_context.get("no_clash") else "clash"
    if clash_context.get("kind") != "clash":
        clash_context["won"] = False
        clash_context["no_clash"] = True
    if (int(ch.setdefault("statuses", {}).get("흐트러짐", 0)) > 0
            or ch.setdefault("weapon_state", {}).get("staggered_this_turn")
            or ch.setdefault("weapon_state", {}).get("staggered_next_turn")):
        return discord.Embed(title=f"{ch['name']} — 행동 불가", description="흐트러짐선 도달 또는 흐트러짐 상태로 행동을 건너뜁니다.", color=discord.Color.dark_grey()), {uid}
    team = battle["players"] if uid in battle["players"] else battle["enemies"]
    if ch.get("weapon") == "레볼루시옹(Révolution)":
        dead_allies = sum(1 for ally_uid in team if ally_uid != uid and is_dead(CHARACTERS[ally_uid]))
        previous_dead = int(ch.setdefault("weapon_state", {}).get("revenge_deaths", 0))
        if dead_allies > previous_dead:
            gained = dead_allies - previous_dead
            ch.setdefault("statuses", {})["복수"] = int(ch["statuses"].get("복수", 0)) + gained
            ch["weapon_state"]["revenge_deaths"] = dead_allies
    base = load_skills().get(action["skill"])
    if base is None and ch.get("enemy_preset") == "현상소":
        copied = ch.setdefault("weapon_state", {}).get("현상소_촬영스킬")
        if copied and ch.setdefault("weapon_state", {}).get("현상소_촬영스킬명") == action.get("skill"):
            base = copy.deepcopy(copied)
    if base is None:
        raise KeyError(f"스킬 데이터를 찾을 수 없습니다: {action.get('skill')}")
    player_team, enemy_team = set(battle["players"]), set(battle["enemies"])
    own_team = player_team if uid in player_team else enemy_team
    other_team = enemy_team if uid in player_team else player_team
    living_enemy_uids_before = [enemy_uid for enemy_uid in other_team if not is_dead(CHARACTERS[enemy_uid])]
    found, special = prepare_effective_skill(base, ch, uid, own_team)
    if ch.get("artifact") == "운명의 장난":
        gamble = random.choice((-10, 10))
        special["flat_power"] = int(special.get("flat_power", 0)) + gamble
        lines.append(f"운명의 장난 [도박사의 오류]: 이번 스킬 위력 {gamble:+d}")
    # 몸 비틀기는 공격 스킬이 아니라 합 승리로 상대의 해당 공격을 회피하는 방어 행동입니다.
    is_body_twist = special.get("base_name") == "몸 비틀기"
    is_body_twist_clash = clash_context.get("kind") == "clash" and not clash_context.get("no_clash")
    if is_body_twist and is_body_twist_clash:
        if clash_context.get("won", False):
            description = (
                f"{ch['name']}의 몸 비틀기 성공! 합에서 승리하여 "
                f"{clash_context.get('opponent_skill_name', '상대의 공격')}을(를) 회피했습니다. "
                "상대 공격의 피해와 효과를 모두 무시합니다."
            )
        else:
            description = f"{ch['name']}의 몸 비틀기 실패! 합에서 패배하여 상대의 공격을 피하지 못했습니다."
        embed = discord.Embed(
            title=f"{ch['name']} — 몸 비틀기",
            description=description,
            color=discord.Color.green() if clash_context.get("won", False) else discord.Color.red(),
        )
        return embed, {uid}
    if (not is_body_twist and is_body_twist_clash
            and clash_context.get("opponent_skill_name") == "몸 비틀기"
            and not clash_context.get("won", False)):
        opponent_uid = clash_context.get("opponent_uid")
        opponent_name = CHARACTERS.get(opponent_uid, {}).get("name", "상대")
        embed = discord.Embed(
            title=f"{ch['name']} — 공격 회피됨",
            description=f"{opponent_name}의 몸 비틀기 합 승리로 이 공격은 피해와 효과가 모두 무효화되었습니다.",
            color=discord.Color.dark_grey(),
        )
        return embed, {uid, opponent_uid} if opponent_uid else {uid}
    if equipped_ego_gift_is(ch, "비디오테이프"):
        state = ch.setdefault("weapon_state", {})
        if not state.get("비디오테이프_할인스킬"):
            counts = state.setdefault("비디오테이프_사용횟수", {})
            tape_skill_name = str(action.get("skill", found.get("name", "")))
            counts[tape_skill_name] = int(counts.get(tape_skill_name, 0)) + 1
            if counts[tape_skill_name] >= 3:
                state["비디오테이프_할인스킬"] = tape_skill_name
                lines.append(f"비디오테이프 [경험, 기억]: {tape_skill_name} 3회 사용 — 해당 스킬 코스트 -1 (이번 전투 1회 한정)")
    if equipped_ego_gift_is(ch, "그리움"):
        found["value"] = int(found.get("value", 0)) + 10
    if int(ch.setdefault("statuses", {}).get("유혹", 0)) > 0:
        special["flat_power"] = int(special.get("flat_power", 0)) + 3
        if action.get("_temptation_convert"):
            fruit_line = "선과 악을 알게하는 열매: 1코인/코인값+1 [성질:타격/베기] [자신에게 첫 죄의 과실 1 부여] [합 불가능] [0]"
            found = parse_skill(fruit_line)
            found["base_name"] = "선과 악을 알게하는 열매"
            found["no_clash"] = True
            special["base_name"] = "선과 악을 알게하는 열매"
            lines.append("유혹: 66% 발동 — 사용 스킬이 선과 악을 알게하는 열매로 변경")
    if ch.get("enemy_preset") == "그리운 얼굴의 죽음":
        if special["base_name"] == "그 날의 손길" and (clash_context.get("opponent_uid") or action.get("target_uid")) in CHARACTERS:
            power_target_uid = clash_context.get("opponent_uid") or action.get("target_uid")
            target_longing = max(0, int(CHARACTERS[power_target_uid].setdefault("statuses", {}).get("그리움", 0)))
            found["value"] = int(found.get("value", 0)) + target_longing
            lines.append(f"그 날의 손길: 대상 그리움 {target_longing} — 코인값 +{target_longing}")
        if special["base_name"] == "한 그리움이 다른 그리움에게" and clash_context.get("kind") == "clash" and not clash_context.get("won", False):
            found["value"] = int(found.get("value", 0)) - 3
            lines.append("한 그리움이 다른 그리움에게: 합 패배 — 코인값 -3")
        if special["base_name"] == "한 그리움이 다른 그리움에게" and clash_context.get("kind") != "clash":
            found["value"] = int(found.get("value", 0)) + 4
    if ch.get("enemy_preset") == "지난 날의 침낭":
        breath = max(0, int(ch.setdefault("statuses", {}).get("호흡", 0)))
        if special["base_name"] in ("깨물기", "아작내기"):
            bonus = min(5, breath // 4)
            special["flat_power"] = int(special.get("flat_power", 0)) + bonus
            if bonus:
                lines.append(f"{special['base_name']}: 호흡 {breath} — 최종 위력 +{bonus}")
        elif special["base_name"] == "고통스런 숨소리":
            bonus = min(5, breath // 8)
            found["value"] = int(found.get("value", 0)) + bonus
            special["flat_power"] = int(special.get("flat_power", 0)) + bonus
            found["critical_damage_bonus_percent"] = int(found.get("critical_damage_bonus_percent", 0)) + breath
            lines.append(f"고통스런 숨소리: 호흡 {breath} — 최종 위력 +{bonus}, 코인값 +{bonus}, 치명타 피해량 +{breath}%")
        elif special["base_name"] == "고통 함께하기":
            bonus = min(5, breath // 8)
            special["flat_power"] = int(special.get("flat_power", 0)) + bonus
            found["critical_damage_bonus_percent"] = int(found.get("critical_damage_bonus_percent", 0)) + breath
            lines.append(f"고통 함께하기: 호흡 {breath} — 최종 위력 +{bonus}, 합 위력 +{bonus}, 치명타 피해량 +{breath}%")
            if clash_context.get("kind") == "clash" and not clash_context.get("won", False):
                found["damage_multiplier"] = float(found.get("damage_multiplier", 1.0)) * 0.25
                lines.append("고통 함께하기: 합 패배 — 피해량 75% 감소")
    if ch.get("enemy_preset") == "찢긴 아르얀로드":
        if special["base_name"] == "물레 돌리기":
            special["fate_gain_from_roll"] = True
        if special["base_name"] == "운명의 수레바퀴":
            found["ignore_incoming_reductions"] = True
            found["unbreakable_coin"] = True
            special["fate_wheel"] = True
    if ch.get("enemy_preset") == "고치의 과거":
        past = max(0, int(ch.setdefault("statuses", {}).get("과거 얽힘", 0)))
        future = max(0, int(ch.setdefault("statuses", {}).get("다가오는 미래", 0)))
        if future == 0 and past >= 1 and special["base_name"] in ("난격", "소훼", "겁화"):
            bonus = 1 + (1 if past >= 5 else 0)
            special["past_burn_bonus"] = bonus
        if past >= 12 and special["base_name"] in ("난격", "소훼", "겁화"):
            found["unbreakable_coin"] = True
        if past >= 9:
            special["flat_power"] = int(special.get("flat_power", 0)) + 3
    if ch.get("enemy_preset") == "고치의 과거" and special["base_name"] == "나생-회귀":
        nasaeng = max(0, int(ch.setdefault("statuses", {}).get("나생", 0)))
        bonus = 3 * (nasaeng // 111)
        if bonus:
            special["flat_power"] = int(special.get("flat_power", 0)) + bonus
            lines.append(f"나생-회귀: 나생 {nasaeng} — 최종 위력 +{bonus}")
        if clash_context.get("kind") == "clash" and not clash_context.get("won", False):
            found["damage_multiplier"] = float(found.get("damage_multiplier", 1.0)) * 0.25
            current_nasaeng = max(0, int(ch.setdefault("statuses", {}).get("나생", 0)))
            ch["statuses"]["나생"] = current_nasaeng // 2
            if ch["statuses"]["나생"] <= 0:
                ch["statuses"].pop("나생", None)
            lines.append(f"나생-회귀: 합 패배 — 피해량 75% 감소, 나생 {current_nasaeng} → {current_nasaeng // 2}")
    if ch.get("enemy_preset") == "지혜의 뱀":
        if special["base_name"] == "죽음이 다가오겠지":
            found["power_reduction_resistance"] = 0.5
        snake_props = {str(prop).replace(" ", "") for prop in found.get("props", [])}
        if "마법" in snake_props or "마법/불" in snake_props:
            special["flat_power"] = int(special.get("flat_power", 0)) + 6
        if special["base_name"] == "이 꼴 좀 보라지":
            found["value"] = max(0, int(found.get("value", 0)) - 1)
            found["clash_modifier_bonus"] = int(found.get("clash_modifier_bonus", 0)) + 1
    if ch.get("enemy_preset") == "놀아줄래":
        dead_children = sum(1 for member_uid in battle.get("enemies", [])
            if member_uid in CHARACTERS
            and str(CHARACTERS[member_uid].get("enemy_preset", "")).startswith("놀아줄래 - ")
            and is_dead(CHARACTERS[member_uid]))
        if special["base_name"] in ("이얍!", "놀아줘!", "인형 좋아해?"):
            special["flat_power"] += 2 * dead_children
            if special["base_name"] in ("이얍!", "놀아줘!"):
                found.setdefault("effects", []).append({"keyword":"찜","chance":100.0,"target":"상대","amount":1})
    if ch.get("enemy_preset") == "낙상(落想)":
        special["flat_power"] += int(ch.setdefault("statuses", {}).get("이번턴_위력", 0))
        if special["base_name"].endswith("기법일검"):
            technique = ch["statuses"].get("기법")
            if technique == "격법(擊法)":
                found["props"] = ["타격"]
                found["effects"].append({"chance": 100.0, "target": "상대", "keyword": "침잠", "amount": 2})
            elif technique == "자법(刺法)":
                found["effects"].append({"chance": 100.0, "target": "상대", "keyword": "출혈", "amount": 2})
            elif technique == "세법(勢法)":
                found["attack_value_bonus"] = int(found.get("attack_value_bonus", 0)) + 3
    if special.get("tibia_gallery_trigger"):
        ch.setdefault("weapon_state", {})["티비아 폐장 발동"] = True
        lines.append("티비아의 멜로디 대신 폐장 발동 (전투당 1회)")
    if found.get("name") == "앙트르 시앙 에 루(entre chien et loup)":
        special["dog_wolf_field"] = True
    if ch.get("weapon") == "혈겁마도-업(業)" and weapon_effects_enabled(ch) and found.get("coins", 0) > 0:
        if chance_hit(44):
            found["weight"] = int(found.get("weight", 0)) + 1
            special["madness_weight"] = True
        if chance_hit(10):
            special["indiscriminate"] = True
            special["madness_indiscriminate"] = True
        if (special.get("indiscriminate") or "피아식별불가" in found.get("raw", "")
                or int(found.get("weight", 0)) >= 2):
            special["flat_power"] = int(special.get("flat_power", 0)) + 5
            special["madness_dance"] = True
    pending_damage_multiplier = ch.setdefault("weapon_state", {}).pop("pandolligi_next_damage_multiplier", None)
    if pending_damage_multiplier is not None:
        found["damage_multiplier"] = float(pending_damage_multiplier)
        lines_for_pending = ch.setdefault("weapon_state", {}).setdefault("pending_turn_result_lines", [])
        lines_for_pending.append(
            f"판돌리기: 이번 턴 첫 스킬 피해량 {int(float(pending_damage_multiplier) * 100)}% 적용"
        )
    if found.get("curse") and ch.get("artifact") == "부적인형":
        for effect in found.get("stat_effects", []):
            effect["amount"] = -int(effect.get("amount", 0))
        for kind in found.get("defense", {}):
            found["defense"][kind] = -int(found["defense"][kind])
        special["curse_reversed"] = True
    if int(ch.setdefault("statuses", {}).get("카두세우스 절연", 0)) > 0 and found.get("coins"):
        found["unbreakable_coin"] = True
    if has_equipped_gear(ch, "카두세우스") and found.get("coins"):
        state = ch.setdefault("weapon_state", {})
        if state.get("directive_marked_skill") == special["base_name"]:
            found["value"] += 2
            state["directive_count"] = int(state.get("directive_count", 0)) + 1
            special["directive_success"] = True
            special["directive_progress"] = state["directive_count"]
            if state["directive_count"] >= 9:
                state["pending_furioso"] = True
                state["directive_progress"] = 9
                state["directive_count"] = 0
        elif not state.get("directive_skill_reserved_this_turn", False):
            add_keyword(ch, "카르마", 5)
            special["directive_failed"] = True
    target_uid = action.get("target_uid")
    if clash_context and clash_context.get("opponent_uid"):
        target_uid = clash_context["opponent_uid"]
    if ch.get("enemy_preset") == "고치의 과거":
        if target_uid in CHARACTERS and special["base_name"] == "소훼":
            if int(CHARACTERS[target_uid].setdefault("statuses", {}).get("화상", 0)) >= 8:
                found["clash_modifier_bonus"] = int(found.get("clash_modifier_bonus", 0)) + 1
        if special["base_name"] == "요란":
            max_hp = max(1, int(ch.get("max_hp", 180)))
            lost_percent = max(0, max_hp - int(ch.get("hp", 0))) * 100 // max_hp
            extra = min(2, lost_percent // 33)
            if extra:
                found["coins"] = int(found.get("coins", 1)) + extra
                found["weight"] = int(found.get("weight", 0)) + extra
                lines.append(f"요란: 잃은 체력 {lost_percent}% — 코인 수/가중치 +{extra}")
    if ch.get("enemy_preset") == "지난 날의 침낭" and special.get("base_name") == "그건…내꺼야!":
        candidates = [x for x in other_team if x in CHARACTERS and not is_dead(CHARACTERS[x])]
        if candidates:
            target_uid = max(candidates, key=lambda x: int(CHARACTERS[x].setdefault("statuses", {}).get("호흡", 0)))
    if ch.get("enemy_preset") == "지난 날의 침낭":
        breath = max(0, int(ch.setdefault("statuses", {}).get("호흡", 0)))
        base = special.get("base_name", "")
        if base in ("깨물기", "아작내기"):
            found["flat_power"] = int(found.get("flat_power", 0)) + min(5, breath // 4)
        elif base == "고통스런 숨소리":
            found["flat_power"] = int(found.get("flat_power", 0)) + min(5, breath // 8)
            found["value"] = int(found.get("value", 0)) + min(5, breath // 8)
            found["critical_damage_bonus_percent"] = breath
        elif base == "그건…내꺼야!":
            found["clash_modifier_bonus"] = int(found.get("clash_modifier_bonus", 0)) + min(3, breath // 4)
        elif base == "고통 함께하기":
            found["flat_power"] = int(found.get("flat_power", 0)) + min(5, breath // 8)
            found["clash_modifier_bonus"] = int(found.get("clash_modifier_bonus", 0)) + min(5, breath // 8)
            found["critical_damage_bonus_percent"] = breath
    if ch.get("enemy_preset") == "지혜의 뱀" and special["base_name"] == "어리석구나" and target_uid in CHARACTERS:
        found["coins"] = max(0, int(CHARACTERS[target_uid].setdefault("statuses", {}).get("죄", 0)) // 2)
        lines.append(f"어리석구나: 대상 죄 {int(CHARACTERS[target_uid].setdefault('statuses', {}).get('죄', 0))} — 코인 {found['coins']}개")

    # 난사는 탄환 소모가 실제 공격 처리에서 확정되므로, 광역 대상 선택에 필요한 조건만 먼저 계산합니다.
    if special["base_name"] == "난사":
        special["spray_area"] = min(10, max(0, int(ch.setdefault("statuses", {}).get("탄환", 0)))) >= 5
    # 광역 난사는 지정 대상과 관계없이 적 팀에서 정해진 가중치 이내의 수만큼 무작위로 선택합니다.
    area_attack_weight = 0
    if found.get("name") == "Furioso-Replica":
        area_attack_weight = 9
    elif special["base_name"] == "광란의 유열(流悅)":
        area_attack_weight = 3
    elif ch.get("enemy_preset") == "그리운 얼굴의 죽음" and special["base_name"] == "한 그리움이 다른 그리움에게":
        area_attack_weight = sum(1 for x in other_team if not is_dead(CHARACTERS[x]) and int(CHARACTERS[x].setdefault("statuses", {}).get("그리움", 0)) >= 4)
    elif ch.get("enemy_preset") == "붉은 두건의 용병" and special["base_name"] in ("광분", "망설임 없는 일격"):
        area_attack_weight = 5
    elif ch.get("enemy_preset") == "커다랗고 나쁠 늑대" and special["base_name"] == "포효":
        area_attack_weight = 5
    elif special.get("spray_area"):
        # 난사는 탄환 소모 조건으로 발생하는 고정 2가중치 광역 난사입니다.
        area_attack_weight = 2
    elif "광역 난사" in found.get("notes", []):
        # 일반 광역 난사는 스킬에 설정된 가중치만큼 1~N명을 무작위 지정합니다.
        # 대상 수가 가중치보다 적으면 실제 지정 가능한 대상 수까지만 선택합니다.
        area_attack_weight = max(1, int(found.get("weight", 0))) if int(found.get("weight", 0)) > 0 else 2
    area_attack_target_uids = []
    if area_attack_weight > 0 and int(found.get("coins", 0)) > 0:
        area_candidates = [x for x in other_team if not is_dead(CHARACTERS[x])]
        if (ch.get("enemy_preset") == "붉은 두건의 용병"
                and int(ch.setdefault("statuses", {}).get("갈 곳 잃은 분노", 0)) > 0):
            area_candidates = [x for x in (player_team | enemy_team) if x != uid and not is_dead(CHARACTERS[x])]
        if ch.get("enemy_preset") == "그리운 얼굴의 죽음" and special["base_name"] == "한 그리움이 다른 그리움에게":
            area_candidates = [x for x in area_candidates if int(CHARACTERS[x].setdefault("statuses", {}).get("그리움", 0)) >= 4]
        if area_candidates:
            rolled_weight = random.randint(1, area_attack_weight)
            target_count = min(rolled_weight, len(area_candidates))
            area_attack_target_uids = random.sample(area_candidates, target_count)
            target_uid = area_attack_target_uids[0]
    if ch.get("enemy_preset") == "붉은 두건의 용병" and special["base_name"] == "광분":
        remaining_weight = max(0, 5 - len(area_attack_target_uids))
        if remaining_weight:
            found["damage_flat_bonus"] = int(found.get("damage_flat_bonus", 0)) + remaining_weight * 2
            lines.append(f"광분: 남은 가중치 {remaining_weight} — 추가 피해 +{remaining_weight * 2}")
    if ch.get("enemy_preset") == "붉은 두건의 용병" and special["base_name"] == "망설임 없는 일격":
        special["wolf_hunt_area_hit_count"] = len(area_attack_target_uids)
    target_ch = CHARACTERS.get(target_uid) if target_uid else None
    if (ch.get("enemy_preset") == "네임리스"
            and special.get("base_name") == "그날의 기억" and target_ch is not None):
        sinking = max(0, int(target_ch.setdefault("statuses", {}).get("침잠", 0)))
        if sinking:
            bonus = sinking * 2
            found["damage_flat_bonus"] = int(found.get("damage_flat_bonus", 0)) + bonus
            lines.append(f"그날의 기억: 대상 침잠 {sinking} 비례 추가 피해 +{bonus}")
    if special["base_name"] == "깃털 방패" and target_ch is not None:
        special["feather_target_had_burn"] = int(target_ch.setdefault("statuses", {}).get("화상", 0)) > 0
    if (special["base_name"] == "미래를 막지 못했군-잔흔참" and target_ch is not None):
        marks = max(0, int(target_ch.setdefault("statuses", {}).get("검흔", 0)))
        if marks:
            special["flat_power"] = int(special.get("flat_power", 0)) + marks * 5
            lines.append(f"잔흔참: 대상 검흔 {marks} — 최종 위력 +{marks * 5}")
    if (special["base_name"] == "삼연" and target_ch is not None
            and int(target_ch.setdefault("statuses", {}).get("검흔", 0)) > 0):
        special["flat_power"] = int(special.get("flat_power", 0)) + 2
        special["sanyeon_mark_bonus"] = True
    if special["base_name"] == "만년설" and target_ch is not None:
        frost = max(0, int(target_ch.setdefault("statuses", {}).get("서리", 0)))
        frost_bonus = (frost // 2) * 2
        special["flat_power"] = int(special.get("flat_power", 0)) + frost_bonus
        special["frost_bonus"] = frost_bonus
        special["target_frost"] = frost
    if ch.get("weapon") == "금강초롱" and weapon_effects_enabled(ch) and int(ch.setdefault("statuses", {}).get("도발", 0)) > 0 and found.get("coins", 0) > 0:
        special["flat_power"] = int(special.get("flat_power", 0)) + 1
        special["bait_hunt_bonus"] = True
    if target_ch is not None and found.get("coins", 0) > 0:
        charm_sources = target_ch.setdefault("weapon_state", {}).get("금강초롱 매혹 출처", [])
        if uid in charm_sources:
            charm_penalty = 3 if int(ch.setdefault("statuses", {}).get("도발", 0)) > 0 else 2
            special["flat_power"] = int(special.get("flat_power", 0)) - charm_penalty
            special["charm_penalty"] = charm_penalty
    if special["base_name"] == "강호낭만":
        special["flat_power"] = int(special.get("flat_power", 0)) + max(0, int(ch.setdefault("statuses", {}).get("침잠", 0)))
    if found.get("coins", 0) > 0:
        if int(ch.setdefault("statuses", {}).get("열정", 0)) > 0:
            special["flat_power"] = int(special.get("flat_power", 0)) + int(ch["statuses"]["열정"])
        if ego_is_active(ch) and special["base_name"] == "역경돌파":
            lost_hp = max(0, int(ch.get("max_hp", 100)) - int(ch.get("hp", 0)))
            special["flat_power"] = int(special.get("flat_power", 0)) + (lost_hp // 10) * 3
    if special["base_name"] in ("영겁빙쇄", "과의식증", "무죄부정", "절체절명"):
        special["indiscriminate"] = True
        special["ego_all_targets"] = True
    test_weapon_active = equipped_weapon_has_keyword(ch, "테스트") and weapon_effects_enabled(ch)
    if found.get("test_keyword") and test_weapon_active:
        state = ch.setdefault("weapon_state", {})
        current_round = int(battle.get("round", 1))
        if int(state.get("test_abstract_last_round", -1)) != current_round:
            state["test_abstract_last_round"] = current_round
            state["test_abstract_turn_count"] = int(state.get("test_abstract_turn_count", 0)) + 1
            if state["test_abstract_turn_count"] >= 3:
                state["test_discharge_next_turn"] = True
                state["test_abstract_turn_count"] = 0
    if found.get("test_keyword") and special["base_name"] == "테스트::최종 버전" and test_weapon_active:
        if int(ch.get("hp", 0)) < int(ch.get("max_hp", 100)) * 0.60:
            special["flat_power"] += 2
            ch["mentality"] = clamp_mentality(int(ch.get("mentality", 0)) - 5)
    if found.get("support") and target_ch is None:
        target_uid, target_ch = uid, ch
    if found["coins"] == 0 and target_ch is None and found.get("support"):
        target_uid, target_ch = uid, ch
    if (ch.get("artifact") == "마탄" and "마법/불" in found.get("props", [])
            and int(ch.setdefault("statuses", {}).get("악마의 탄환", 0)) > 0):
        bullet_stacks = int(ch["statuses"]["악마의 탄환"])
        misfire_chance = bullet_stacks * 5 + (15 if bullet_stacks >= 7 else 0)
        if chance_hit(misfire_chance):
            special["indiscriminate"] = True
            lines.append(f"마탄 [악마의 탄환]: 피아식별불가 발동 ({misfire_chance}%)")
    if special.get("indiscriminate") and found.get("coins"):
        possible_targets = [x for x in player_team | enemy_team if x != uid and not is_dead(CHARACTERS[x])]
        if possible_targets:
            target_uid = random.choice(possible_targets)
            target_ch = CHARACTERS[target_uid]
    taunt_redirected_from = None
    if target_uid in other_team and not area_attack_weight:
        taunt_targets = [
            candidate_uid for candidate_uid in other_team
            if not is_dead(CHARACTERS[candidate_uid])
            and int(CHARACTERS[candidate_uid].setdefault("statuses", {}).get("도발", 0)) > 0
        ]
        if taunt_targets and target_uid not in taunt_targets:
            taunt_redirected_from = target_uid
            target_uid = random.choice(taunt_targets)
            target_ch = CHARACTERS[target_uid]
    weight = max(0, int(found.get("weight", 0))) + max(0, int(ch.setdefault("statuses", {}).get("월광", 0)))
    if area_attack_weight:
        extra_target_uids = [x for x in area_attack_target_uids if x != target_uid]
    else:
        extra_target_pool = player_team | enemy_team if special.get("indiscriminate") else other_team
        extra_target_candidates = [
            x for x in extra_target_pool
            if x not in (uid, target_uid) and not is_dead(CHARACTERS[x])
        ]
        extra_target_uids = random.sample(extra_target_candidates, min(weight, len(extra_target_candidates)))
    if (ch.get("artifact") == "쐐기 창날" and weapon_effects_enabled(ch)
            and found.get("base_name", found.get("name", "")) in ("꿰뚫기", "꿰뚫기[연계]")):
        wedge_weight = max(0, int(found.get("weight", 0)))
        actual_target_count = (1 if target_uid and target_ch is not None else 0) + len(extra_target_uids)
        excess_weight = max(0, wedge_weight - actual_target_count)
        if excess_weight:
            bonus_percent = excess_weight * 33
            found["damage_bonus_percent"] = int(found.get("damage_bonus_percent", 0)) + bonus_percent
            lines.append(f"바람 휘감기: 공격 대상 부족 — 초과 가중치 {excess_weight}, 피해량 +{bonus_percent}%")
    if special.get("je_dok_extreme_weight", 0) > 0 and ch.get("weapon") == "제독살검(提督殺劍)":
        unused_weight = max(0, weight - len(extra_target_uids))
        if unused_weight:
            found["damage_bonus_percent"] = int(found.get("damage_bonus_percent", 0)) + unused_weight * 50
            lines.append(f"식검사적세-극: 남은 가중치 {unused_weight} — 피해량 +{unused_weight * 50}%")
    is_opponent = bool(target_uid and target_ch is not None and (target_uid in other_team or ch.get("weapon") == "혈겁마도-업(業)" or special.get("wolf_hunt_all_targets")))
    is_ally = bool(target_uid and target_uid in own_team and target_ch is not None)
    evaded = False
    touched = {uid}
    if special.get("dog_wolf_field"):
        field_lines = []
        activate_dog_wolf_field(battle, uid, field_lines)
        lines.extend(field_lines)
        touched.update(battle.get("players", []) + battle.get("enemies", []))
    if area_attack_weight:
        selected_names = ", ".join(CHARACTERS[x]["name"] for x in area_attack_target_uids) or "없음"
        lines.append(f"광역 난사: 가중치 {area_attack_weight} — {len(area_attack_target_uids)}명 선택 ({selected_names})")
    if taunt_redirected_from:
        lines.append(f"도발 발동: 공격 대상이 {CHARACTERS[taunt_redirected_from]['name']}에서 {target_ch['name']}으로 변경")
    if found.get("test_keyword") and ch.get("weapon") == "테스트::추상" and test_weapon_active:
        lines.append("테스트::추상: 테스트 기술 효과 적용")
    if found.get("test_keyword") and special["base_name"] == "테스트::최종 버전" and test_weapon_active and int(ch.get("hp", 0)) < int(ch.get("max_hp", 100)) * 0.60:
        lines.append("체력 60% 미만: 최종 위력 +2, 정신력 -5")
    if special.get("curse_reversed"):
        lines.append("부적인형 [저주 역설]: 저주 스킬의 모든 효과 수치 부호 반전")
    if special.get("afterglow_bonus"):
        lines.append("잔향: 어검술 위력 +1")
    if special.get("lost_hp_power"):
        lines.append(f"잃은 체력 25%당 코인 위력 +1: 코인 위력 +{special['lost_hp_power']}")
    if special.get("variant") == "즉결처형[레바테인]":
        lines.append(f"레바테인 해방 [즉결처형]: 잃은 체력 20당 위력 +1 — 위력 +{int(special.get('lebatain_execution', 0))}")
    if special.get("sanyeon_mark_bonus"):
        lines.append("삼연: 대상의 검흔 보유 — 최종 위력 +2")
    if special.get("madness_dance"):
        lines.append("광란의 춤: 조건 충족 — 최종 위력 +5")
    if special.get("sanzan_extra_coins"):
        lines.append(f"삼연-잔: 천살성도 {int(ch.setdefault('statuses', {}).get('천살성도', 0))} — 추가 코인 {special['sanzan_extra_coins']}개")
    if special.get("directive_success"):
        lines.append(f"지령 성공: 코인값 +2 ({special.get('directive_progress', 0)}/9)")
    elif special.get("directive_failed"):
        lines.append("지령 실패: 카르마 5 획득")
    if special.get("linked_uid"):
        touched.add(special["linked_uid"])

    is_opponent = is_opponent or bool(special.get("ego_all_targets"))
    # 합 여부와 합 승리 여부를 분리합니다. 합 정보가 없는 행동은 일방 공격이며,
    # 스킬 자체가 무합 판정인 경우도 합 승리로 취급하지 않습니다.
    no_clash_action = (
        clash_context.get("kind") != "clash"
        or bool(clash_context.get("no_clash"))
        or bool(found.get("no_clash", False))
    )
    if ch.get("artifact") == "제독검보(提督劒譜)":
        if clash_context is not None and not no_clash_action and not found.get("no_clash", False):
            gained = add_keyword(ch, "회(廻)", 1, lines=lines)
            lines.append(f"제독검보 [회법]: 합 시작 — 회(廻) +{gained}")
        revolving = max(0, int(ch.setdefault("statuses", {}).get("회(廻)", 0)))
        if revolving // 3:
            special["flat_power"] += revolving // 3
            found["_admiral_revolving_power_applied"] = True
            lines.append(f"제독검보 [회법]: 회(廻) {revolving} — 최종 위력 +{revolving // 3}")
    # 합 승패는 실제 합 판정 결과에서만 읽습니다. 일방 행동은 승패가 없습니다.
    clash_rounds, clash_won, actual_clash_won = [], False, False
    if clash_context.get("kind") == "clash" and not no_clash_action:
        clash_rounds = clash_context.get("rounds", [])
        clash_won = bool(clash_context.get("won", False))
        actual_clash_won = clash_won
        removed_by_attacker = sum(int(r.get("removed_defend", 0)) for r in clash_rounds)
        removed_by_defender = sum(int(r.get("removed_attack", 0)) for r in clash_rounds)
        removed_total = removed_by_attacker + removed_by_defender
        if removed_by_attacker and ch.get("weapon") in ("망치", "레볼루시옹(Révolution)"):
            chance = 30 if ch.get("weapon") == "망치" else 40
            if chance_hit(chance):
                exploded, pull, staggered = add_vibration(
                    target_ch, 1, explode_on_threshold=ch.get("weapon") == "레볼루시옹(Révolution)"
                )
                state = (f"진동 폭발: {exploded} 소모, 흐트선 {pull}% 당김"
                         if exploded else vibration_application_label(target_ch, staggered))
                lines.append(f"{'진동' if chance == 30 else '낫과 망치'}: {target_ch['name']}에게 {state} 부여 ({chance}%)")
        if removed_by_defender and target_ch.get("weapon") in ("망치", "레볼루시옹(Révolution)"):
            chance = 30 if target_ch.get("weapon") == "망치" else 40
            if chance_hit(chance):
                exploded, pull, staggered = add_vibration(
                    ch, 1, explode_on_threshold=target_ch.get("weapon") == "레볼루시옹(Révolution)"
                )
                state = (f"진동 폭발: {exploded} 소모, 흐트선 {pull}% 당김"
                         if exploded else vibration_application_label(ch, staggered))
                lines.append(f"{'진동' if chance == 30 else '낫과 망치'}: {ch['name']}에게 {state} 부여 ({chance}%)")
        if removed_total and ch.get("weapon") == "르 베제 드 모르":
            actual = apply_damage(target_ch, 2 * removed_total)
            lines.append(f"악독: 합 중 코인 {removed_total}개 제거로 피해 {actual}")
        if removed_total and target_ch.get("weapon") == "르 베제 드 모르":
            actual = apply_damage(ch, 2 * removed_total)
            lines.append(f"악독: 합 중 코인 {removed_total}개 제거로 피해 {actual}")
    # 합 판정은 턴 진행 단계에서만 생성합니다. 여기서는 두 번째 합을 굴리지 않습니다.
    if (clash_context is not None and not no_clash_action and not found.get("no_clash", False)
            and ch.get("weapon") == "원죄" and weapon_effects_enabled(ch)):
        gained_sin = add_keyword(ch, "죄", 1)
        lines.append(f"원죄 [내 탓이오]: 합 시작 — 죄 +{gained_sin}")
        if clash_won:
            gained_sin = add_keyword(ch, "죄", 1)
            healed = apply_healing(ch, 5)
            lines.append(f"원죄 [내 탓이오]: 합 승리 — 죄 +{gained_sin}")
            lines.append(f"원죄 [참회]: 합 승리 — 체력 +{healed}")
        else:
            before_mentality = int(ch.get("mentality", 0))
            ch["mentality"] = clamp_mentality(before_mentality + 7)
            lines.append(f"원죄 [참회]: 합 패배 — 정신력 +{ch['mentality'] - before_mentality}")

    wallbird_penalty = max(0, int(ch.setdefault("weapon_state", {}).pop("벽새_오감획득_위력감소", 0)))
    if wallbird_penalty:
        special["flat_power"] -= wallbird_penalty
        lines.append(f"그려진 날개: 오감 획득 페널티 적용 — 최종 위력 -{wallbird_penalty}")
    if ch.get("weapon") == "원죄" and weapon_effects_enabled(ch) and int(found.get("coins", 0)) > 0:
        mentality = int(ch.get("mentality", 0))
        coin_bonus = max(0, mentality) // 15
        power_bonus = max(0, -mentality) // 10
        found["value"] = int(found.get("value", 0)) + coin_bonus
        special["flat_power"] += power_bonus
        if coin_bonus or power_bonus:
            lines.append(f"원죄 [믿음]: 정신력 {mentality} — 코인 위력 +{coin_bonus}, 최종 위력 +{power_bonus}")

    if (not clash_won and not no_clash_action
            and ch.get("enemy_preset") == "소지 아비 마리"):
        before_mental = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before_mental - 10)
        lines.append(f"천살성상: 합 패배 — 정신력 {before_mental} → {ch['mentality']}")
        if found.get("unbreakable_coin"):
            original_value = int(found.get("value", 0))
            found["value"] = int(original_value * 0.2)
            lines.append(f"애증: 파괴불가코인 합 패배 — 해당 스킬 코인값 {original_value} → {found['value']} (-80%)")
    골단 = False
    if not clash_won and not no_clash_action and special["base_name"] == "육참":
        ch["mentality"] = clamp_mentality(ch["mentality"] + 10)
        found["name"], found["coins"], found["value"] = "골단", 4, 5
        clash_won, 골단 = True, True
        lines.append(f"육참 합 패배: 정신력 +10 → {ch['mentality']} / 골단 발동")
    if (not clash_won and not no_clash_action and special["base_name"] == "테스트::최종 버전" and test_weapon_active):
        ch.setdefault("weapon_state", {})["test_overload_next_turn"] = True
        lines.append("테스트::최종 버전 합 패배: 다음 턴 과부하 예약")
    if special["base_name"] == "테스트:오버클럭":
        ch.setdefault("weapon_state", {})["test_overload_next_turn"] = True
    if ch.get("enemy_preset") == "지혜의 뱀" and special["base_name"] == "어리석구나":
        if int(ch.setdefault("statuses", {}).get("조롱", 0)) <= 0:
            add_keyword(ch, "조롱", 1, cap=1)
            lines.append("어리석구나: 자신에게 조롱 부여")
    actor_state = ch.setdefault("weapon_state", {})
    actor_staggered = (
        int(ch.setdefault("statuses", {}).get("흐트러짐", 0)) > 0
        or bool(actor_state.get("staggered_this_turn"))
        or bool(actor_state.get("staggered_next_turn"))
    )
    if (special.get("base_name") == "격돌"
            and int(ch.setdefault("statuses", {}).get("원호방어", 0)) > 0):
        ch.setdefault("turn_defenses", []).append({
            "kind": "incoming_damage_reduction", "amount": 3, "turns": 1
        })
        lines.append("격돌: 원호방어 보유 — 이번 턴 자신이 받는 피해 -3")
    skill_activates = (
        (clash_won or no_clash_action or bool(found.get("unbreakable_coin", False)))
        and not special.get("oracle_evaded")
        and not actor_staggered
    )
    if (skill_activates and target_ch is not None and ch.get("artifact") == "쐐기 창날"
            and weapon_effects_enabled(ch) and is_wedge_spear_skill(found)):
        add_vibration(target_ch, 2)
        gained_breath = add_keyword(ch, "호흡", 1, lines=lines)
        lines.append(f"울리는 쐐기: 스킬 사용 — {target_ch['name']}에게 진동 2 부여, 호흡 +{gained_breath}")
    if (clash_won and target_ch is not None and ch.get("artifact") == "쐐기 창날"
            and weapon_effects_enabled(ch) and is_wedge_spear_skill(found)):
        add_vibration(target_ch, 2)
        gained_breath = add_keyword(ch, "호흡", 1, lines=lines)
        lines.append(f"울리는 쐐기: 합 승리 — {target_ch['name']}에게 진동 2 부여, 호흡 +{gained_breath}")
    if (ch.get("enemy_preset") == "노동과 헌신"
            and special["base_name"] == "사직서 던지기"
            and clash_context.get("kind") == "clash" and not actual_clash_won):
        skill_activates = False
        add_keyword(ch, "피로", 15)
        lines.append("사직서 던지기 합 패배: 허나 윤허하지 않았다 발동 — 피로 +15")
    if actor_staggered:
        lines.append(f"{ch['name']}: 흐트러짐 상태 — 예약한 스킬의 발동 및 부가 효과 취소")
    if (ch.get("enemy_preset") == "지혜의 뱀" and special["base_name"] == "너희의 권리다"
            and clash_context is not None and clash_context.get("kind") == "clash" and not clash_won):
        before_mental = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before_mental + 6)
        lines.append(f"너희의 권리다: 합 패배 — 정신력 +{ch['mentality'] - before_mental}")
    if skill_activates and int(ch.setdefault("statuses", {}).get("예지안", 0)) > 0:
        # 예지안은 턴당 최대 10코인분까지만 스킬 사용으로 소모됩니다.
        foresight_state = ch.setdefault("weapon_state", {})
        current_round = int(battle.get("round", 1))
        if int(foresight_state.get("예지안_소모_턴", 0)) != current_round:
            foresight_state["예지안_소모_턴"] = current_round
            foresight_state["예지안_턴당_소모"] = 0
        used_this_turn = max(0, int(foresight_state.get("예지안_턴당_소모", 0)))
        remaining_turn_limit = max(0, 10 - used_this_turn)
        skill_coin_count = max(0, int(found.get("coins", 0)))
        foresight_spend = min(
            max(0, int(ch.setdefault("statuses", {}).get("예지안", 0))),
            skill_coin_count,
            remaining_turn_limit,
        )
        if foresight_spend:
            remaining_charges = max(0, int(ch["statuses"].get("예지안", 0)) - foresight_spend)
            foresight_state["예지안_턴당_소모"] = used_this_turn + foresight_spend
            if remaining_charges:
                ch["statuses"]["예지안"] = remaining_charges
                lines.append(
                    f"예지안: {special['base_name']} 사용 — 코인 {foresight_spend}개 소모 "
                    f"(잔여 {remaining_charges}, 이번 턴 {used_this_turn + foresight_spend}/10)"
                )
            else:
                ch["statuses"].pop("예지안", None)
                add_keyword(ch, "예지안 과열", 1)
                if add_temporary_skill(ch, "처분", battle):
                    lines.append("예지안: 스킬 사용으로 완전히 소진 — 예지안 키워드 제거, 예지안 과열 +1, 처분 습득 (장비 유지)")
                else:
                    lines.append("예지안: 스킬 사용으로 완전히 소진 — 예지안 키워드 제거, 예지안 과열 +1 (장비 유지)")
        elif skill_coin_count and remaining_turn_limit <= 0:
            lines.append("예지안: 이번 턴 스킬 사용 소모 한도 10코인 도달")
    if skill_activates and special["base_name"] == "선과 악을 알게하는 열매":
        gained = add_keyword(ch, "첫 죄의 과실", 1)
        lines.append(f"선과 악을 알게하는 열매: 첫 죄의 과실 +{gained}")
    if skill_activates and clash_won and ch.get("enemy_preset") == "지혜의 뱀" and special["base_name"] == "샛별에 눈이 멀어버렸나?":
        converted = 0
        for enemy_uid in other_team:
            enemy = CHARACTERS.get(enemy_uid)
            if enemy and not is_dead(enemy) and int(enemy.setdefault("statuses", {}).get("화상", 0)) >= 6:
                burn = int(enemy["statuses"].pop("화상", 0))
                add_keyword(enemy, "유황불", burn)
                converted += 1
                lines.append(f"샛별: {enemy['name']} 화상 {burn} → 유황불 {burn}")
        if not converted:
            lines.append("샛별: 화상 6 이상인 적이 없어 유황불 전환 없음")
    if skill_activates and clash_won and ch.get("enemy_preset") == "지혜의 뱀" and special["base_name"] == "모두 지옥으로 오라":
        for member_uid in other_team:
            member = CHARACTERS.get(member_uid)
            if member and not is_dead(member):
                add_keyword(member, "첫 죄의 과실", 1)
        all_members = [CHARACTERS[x] for x in (player_team | enemy_team) if x in CHARACTERS]
        all_targets = [member for member in all_members if not is_dead(member)]
        total_fruit = sum(max(0, int(member.setdefault("statuses", {}).get("첫 죄의 과실", 0))) for member in all_members)
        for member in all_targets:
            grant_burn(ch, member, total_fruit, lines, "모두 지옥으로 오라")
        lines.append(f"모두 지옥으로 오라: 전투 내 첫 죄의 과실 합계 {total_fruit}, 모든 전투원에게 화상 부여")
    if ch.get("enemy_preset") == "벽새":
        bird_name = special["base_name"]
        if target_ch is not None and int(target_ch.setdefault("statuses", {}).get("찢어진 날개", 0)) > 0:
            found["_target_torn_wing"] = int(target_ch["statuses"]["찢어진 날개"])
        actual_clash = clash_context is not None and clash_context.get("kind") == "clash" and not no_clash_action
        found["_wallbird_bonus_allowed"] = not actual_clash or clash_won or bird_name == "모조된 날개"
        if actual_clash and not clash_won and bird_name == "모조된 날개":
            found["damage_bonus_percent"] = int(found.get("damage_bonus_percent", 0)) - 80
            found["_wallbird_loss_extra_damage"] = True
            consumed = max(0, int(ch.setdefault("statuses", {}).pop("오감", 0)))
            lines.append(f"모조된 날개: 합 패배 — 피해량 -80%, 오감 {consumed} 소모, 침잠 비례 추가 피해 ×2")
        if actual_clash and not clash_won and bird_name == "경고 울음" and target_ch is not None:
            for affected_uid in (player_team | enemy_team):
                affected = CHARACTERS.get(affected_uid)
                if affected is not None and not is_dead(affected):
                    add_keyword(affected, "침잠", 10)
            lines.append("경고 울음: 합 패배 — 모든 전투원에게 침잠 10")
    if ch.get("enemy_preset") == "응룡":
        actual_clash = clash_context is not None and clash_context.get("kind") == "clash" and not no_clash_action
        if special["base_name"] == "낙침" and actual_clash:
            # 매화침 소환수는 낙침의 합 승리 후 정상 발동에서만 생성합니다.
            if actor_staggered:
                lines.append("낙침: 흐트러짐 상태 — 효과 발동 취소")
            elif actual_clash_won:
                if skill_activates:
                    minion_uid = f"enemy:{battle.get('thread_id', 'battle')}:maehwa:{time.time_ns()}"
                    minion = new_character("매화침")
                    minion.update({"hp":50,"max_hp":50,"min_cost":0,"max_cost":0,"cost":0,"enemy_preset":"응룡 - 매화침","enemy_type":"환상체 소환수","enemy_grade":"WAW"})
                    CHARACTERS[minion_uid] = minion
                    battle.setdefault("enemies", []).append(minion_uid)
                    battle.setdefault("temporary_participants", []).append(minion_uid)
                    battle.setdefault("queues", {})[minion_uid] = []
                    lines.append("낙침: 합 승리 — 매화침 소환수 출현")
                else:
                    lines.append("낙침: 합 승리 — 스킬 발동 취소, 소환 없음")
            else:
                actual = apply_damage(ch, 100)
                if target_ch is not None:
                    before = int(target_ch.get("mentality", 0))
                    target_ch["mentality"] = clamp_mentality(before + 5)
                    lines.append(f"낙침: 합 패배 — {target_ch['name']} 정신력 +{target_ch['mentality'] - before}")
                scale = max(0, int(ch.setdefault("statuses", {}).get("뒤덮은비늘", 0)) - 1)
                if scale:
                    ch["statuses"]["뒤덮은비늘"] = scale
                else:
                    ch["statuses"].pop("뒤덮은비늘", None)
                lines.append(f"낙침: 합 패배 — 체력 -{actual}, 뒤덮은비늘 {scale}")
        if special["base_name"] == "용권" and actual_clash and not clash_won and target_ch is not None:
            add_keyword(target_ch, "변덕스러운자비", 1)
            lines.append(f"용권: 합 패배 — {target_ch['name']}에게 변덕스러운자비 부여")
        if special["base_name"] == "용지첨" and skill_activates and (
                clash_context is None or clash_context.get("kind") != "clash" or actual_clash_won):
            ch.setdefault("weapon_state", {})["응룡_pending_maehwacheom"] = 1
            lines.append("용지첨: 다음 턴 매화첨 +1 예약")
        elif special["base_name"] == "용지첨" and actual_clash and not actual_clash_won:
            lines.append("용지첨: 합 패배 — 다음 턴 매화첨 획득 취소")
        if special.get("consume_maehwa") and skill_activates:
            spent = int(ch.setdefault("statuses", {}).pop("매화침", 0))
            lines.append(f"역린지화: 매화침 {spent} 전부 소모")
        if special.get("dragon_final_skill"):
            ch.setdefault("weapon_state", {})["응룡_maehwacheom"] = 1
            if actual_clash and not clash_won:
                ch.setdefault("weapon_state", {})["응룡_vulnerable_next"] = 3
                lines.append("용루성도: 합 패배 — 다음 턴 취약 3 예약")
        if special["base_name"] in ("적우", "역린지화", "용루성도") and actual_clash and not clash_won:
            special["dragon_lose_power"] = True
    if (skill_activates and ch.get("enemy_preset") == "응룡" and special["base_name"] == "낙뢰"
            and target_ch is not None and str(target_ch.get("enemy_preset", "")).endswith("매화침")):
        target_ch["hp"] = 0
        lines.append("낙뢰: 매화침의 천벌 발동 — 즉시 처치")
    if (skill_activates and ch.get("artifact") == "사소취대(捨小取大)"
            and special["base_name"] == "이대도강(李代桃僵)"):
        gained_breath = add_keyword(ch, "호흡", 7)
        special["flat_power"] += 5
        lines.append(f"사소취대 [기회 포착]: 이대도강 사용 — 호흡 +{gained_breath}, 최종 위력 +5")
    if (skill_activates and ch.get("enemy_preset") == "소지 아비 마리"
            and special["base_name"] == "미래를 막지 못했군-잔흔참"):
        ch.setdefault("weapon_state", {})["future_mental15_pending"] = True
    if skill_activates and special["base_name"] == "단악(斷惡)":
        statuses = ch.setdefault("statuses", {})
        spent_sin = max(0, int(statuses.pop("죄", 0)))
        spent_guilt = max(0, int(statuses.pop("죄악감", 0)))
        healed = apply_healing(ch, spent_sin * 2)
        found["damage_bonus_percent"] = int(found.get("damage_bonus_percent", 0)) + spent_guilt * 5
        lines.append(f"단악: 죄 {spent_sin} 소모 — 체력 +{healed} (회복량 {spent_sin * 2})")
        lines.append(f"단악: 죄악감 {spent_guilt} 소모 — 이 스킬 피해량 +{spent_guilt * 5}%")
    if skill_activates and 골단 and weapon_effects_enabled(ch):
        if ch.get("weapon") == "월륜검":
            gained = add_keyword(ch, "새어나가는 달빛", 1, cap=1)
            lines.append("월륜검: 골단 사용 — 새어나가는 달빛 획득")
        elif ch.get("weapon") == "청월검":
            gained = add_keyword(ch, "푸른 달빛", 1, cap=1)
            lines.append("청월검: 골단 사용 — 푸른 달빛 획득")
    if skill_activates and special.get("wax_mental_to_passion"):
        mental_cost = min(int(special["wax_mental_to_passion"]), max(0, int(ch.get("mentality", 0))))
        if mental_cost:
            actual_cost = apply_mental_damage(ch, mental_cost, lines, special["base_name"])
            gained_passion = add_keyword(ch, "격정의 마음", actual_cost)
            lines.append(f"{special['base_name']}: 정신력 -{actual_cost}, 격정의 마음 +{gained_passion}")
        if special.get("wax_passion_spend"):
            current_passion = max(0, int(ch.setdefault("statuses", {}).get("격정의 마음", 0)))
            spent_passion = min(int(special["wax_passion_spend"]), current_passion)
            if spent_passion:
                remaining_passion = current_passion - spent_passion
                if remaining_passion:
                    ch["statuses"]["격정의 마음"] = remaining_passion
                else:
                    ch["statuses"].pop("격정의 마음", None)
                special["flat_power"] += spent_passion // 4
                lines.append(f"작열하는 열망: 격정의 마음 {spent_passion} 소모, 최종 위력 +{spent_passion // 4}")
    if (clash_context is not None and not clash_won and not no_clash_action
            and ch.get("artifact") == "e.g.o::밀랍날개 - 추락" and ego_is_active(ch)):
        mental_loss = apply_mental_damage(ch, 5, lines, "추락")
        lines.append(f"추락: 합 패배, 정신력 -{mental_loss}")
    if (clash_context is not None and clash_won and not no_clash_action
            and target_ch is not None and is_opponent
            and ch.get("weapon") == "인튀티오스(intuítĭos)" and weapon_effects_enabled(ch)):
        efringo_gain = add_keyword(target_ch, "에프링고(effríngo)", 1, lines=lines)
        lines.append(f"깨어진 운명: {target_ch['name']}에게 에프링고 +{efringo_gain}")
    if skill_activates and clash_won and not 골단 and not no_clash_action and special["base_name"] == "육참":
        gained_breath = add_keyword(ch, "호흡", 10)
        lines.append(f"육참 합 승리: 호흡 +{gained_breath}")
    if (skill_activates and not clash_won and not no_clash_action
            and found.get("unbreakable_coin", False)):
        found["_unbreakable_coin_destroyed"] = True
        lines.append("파괴불가코인 파괴: 스킬 효과는 발동하지만 피해량 절반 감소")
        if ch.get("artifact") == "사소취대(捨小取大)":
            special["flat_power"] += 5
            lines.append("사소취대 [불가위야]: 파괴불가코인 파괴 — 최종 위력 +5")
    if (skill_activates and ch.get("enemy_preset") == "고치의 과거"
            and special["base_name"] == "나생-회귀"
            and clash_context.get("kind") == "clash" and clash_won):
        for enemy_uid in other_team:
            target = CHARACTERS.get(enemy_uid)
            if target and not is_dead(target):
                trigger_burn_once(ch, target, lines, "나생-회귀")
                trigger_burn_once(ch, target, lines, "나생-회귀")
        future = max(0, int(ch.setdefault("statuses", {}).get("다가오는 미래", 0)))
        spent_future = min(3, future)
        if spent_future:
            ch["statuses"]["다가오는 미래"] = future - spent_future
            if ch["statuses"]["다가오는 미래"] <= 0:
                ch["statuses"].pop("다가오는 미래", None)
        lines.append(f"나생-회귀: 합 승리 — 모든 적 화상 2회 발동, 다가오는 미래 {spent_future} 감소")
    elif (skill_activates and ch.get("enemy_preset") == "고치의 과거"
          and special["base_name"] == "나생-회귀"
          and clash_context.get("kind") == "clash" and not clash_won):
        for enemy_uid in other_team:
            target = CHARACTERS.get(enemy_uid)
            if target:
                burn = max(0, int(target.setdefault("statuses", {}).get("화상", 0)))
                if burn:
                    target["statuses"]["화상"] = burn // 2
                    if target["statuses"]["화상"] <= 0:
                        target["statuses"].pop("화상", None)
        lines.append("나생-회귀: 합 패배 — 모든 적의 화상 절반 감소")
    if (skill_activates and special["base_name"] == "광란의 유열(流悅)"
            and clash_context is not None and not clash_won and not no_clash_action
            and not found.get("no_clash", False)):
        found["value"] += 2
        special["flat_power"] += 2
        lines.append("합 패배: 공격 위력 +2, 공격 코인 위력 +2, 3회 재사용")
    if skill_activates and special["base_name"] == "초퇴방적세" and clash_won:
        found["attack_value_bonus"] = int(found.get("attack_value_bonus", 0)) + 1
        lines.append("합 승리: 공격 코인 위력 +1")
    if (skill_activates and special["base_name"] == "장검고용세"
            and ch.get("weapon") == "제독살검(提督殺劍)"
            and weapon_effects_enabled(ch)
            and int(ch.setdefault("statuses", {}).get("제독일검(提督一劍)", 0)) > 0):
        ch["statuses"].pop("제독일검(提督一劍)", None)
        found["critical_damage_bonus_percent"] = int(found.get("critical_damage_bonus_percent", 0)) + 70
        lines.append("제독살검 [진(眞) 장검고용세]: 제독일검 소모 — 치명타 피해량 +70% (기본 20% + 추가 50%)")
    if skill_activates and special["base_name"] == "식검사적세":
        if ch.get("artifact") == "제독검보(提督劒譜)":
            statuses = ch.setdefault("statuses", {})
            heart_spent = max(0, int(statuses.pop("심검합일(心劍合一)", 0)))
            revolving = max(0, int(statuses.get("회(廻)", 0)))
            revolving_spent = revolving // 2
            if revolving_spent:
                remaining_revolving = revolving - revolving_spent
                if remaining_revolving:
                    statuses["회(廻)"] = remaining_revolving
                else:
                    statuses.pop("회(廻)", None)
                found["damage_flat_bonus"] = int(found.get("damage_flat_bonus", 0)) + revolving_spent // 2
            if heart_spent or revolving_spent:
                lines.append(
                    f"불장검신일세: 심검합일 {heart_spent} 전부 소모, "
                    f"회(廻) {revolving_spent} 소모 — 치명타 피해 +{heart_spent * 5}%, "
                    f"추가 피해 +{revolving_spent // 2}"
                )
        if int(ch.setdefault("statuses", {}).get("제독검세(提督劍勢)", 0)) > 0:
            ch["statuses"].pop("제독검세(提督劍勢)", None)
            found["force_critical"] = True
            lines.append("제독검세 소모: 크리티컬 확률 100%")
        controls = int(ch.setdefault("statuses", {}).pop("制", 0))
        independence = int(ch.setdefault("statuses", {}).pop("獨", 0))
        extreme_weight = int(special.get("je_dok_extreme_weight", 0))
        if extreme_weight:
            lines.append(f"식검사적세-극: 制/獨 소모 조건 충족 — 가중치 +{extreme_weight}")
        gained_breath = (controls + independence) // 2
        if gained_breath:
            add_keyword(ch, "호흡", gained_breath)
            lines.append(f"制/獨 소모: {controls + independence} → 호흡 +{gained_breath}")
        spent_breath = int(ch.setdefault("statuses", {}).pop("호흡", 0))
        found["critical_damage_bonus_percent"] = int(found.get("critical_damage_bonus_percent", 0)) + spent_breath * 3
        lines.append(f"호흡 전부 소모: {spent_breath} → 치명타 피해량 +{spent_breath * 3}%")
    attack_missed = False
    weapon_bonus = 0
    weapon = ch.get("weapon")
    if skill_activates and is_opponent and found.get("coins"):
        if weapon == "주먹도끼" and ch.get("artifact") != "주먹도끼 목걸이" and int(ch.get("equipment_inventory", {}).get("주먹도끼 목걸이", 0)) <= 0 and chance_hit(30):
            attack_missed = True
            skill_activates = False
            lines.append("주먹도끼: 30% 확률 빗나감")
        if weapon == "매화첨" and ch["hp"] >= int(ch.get("max_hp", 100)) * 0.70:
            add_keyword(ch, "오혈")
            add_keyword(ch, "출혈")
            weapon_bonus += 3
            lines.append("오혈: 오혈/출혈 1, 최종 위력 +3")
        if weapon == "혈겁마도-업(業)":
            if ch["hp"] <= int(ch.get("max_hp", 100)) * 0.40:
                hp_cost = int(found.get("coins", 0))
                actual_cost = apply_damage(ch, hp_cost)
                lines.append(f"갈망: 공격 코인 {hp_cost}개만큼 체력 -{actual_cost}")
        if special.get("madness_weight"):
            lines.append("광기: 가중치 +1")
        if special.get("madness_indiscriminate"):
            lines.append("광기: 피아식별불가 발동")
        if skill_activates:
            weapon_bonus += weapon_attack_bonus(ch, found, lines)
            if is_palermo_skill(found):
                if ch.get("weapon") == "팔레르모식 절삭도" and weapon_effects_enabled(ch):
                    weapon_bonus += 3
                    lines.append("팔레르모식 절삭도 [사냥]: 팔레르모 검술 사용 — 위력 +3")
                if ch.get("artifact") == "예지안":
                    weapon_bonus += 4
                    lines.append("예지안: 팔레르모 검술 위력 +4")
                target_marks = target_ch.setdefault("weapon_state", {}).get("팔레르모_사냥표적_소유자", []) if target_ch else []
                attacker_uid = next((member_uid for member_uid, member in CHARACTERS.items() if member is ch), None)
                if (attacker_uid and attacker_uid in target_marks
                        and ch.get("weapon") == "팔레르모식 절삭도" and weapon_effects_enabled(ch)):
                    weapon_bonus += 3
                    lines.append("팔레르모식 절삭도 [사냥]: 사냥 표적 공격 — 위력 +3")
    if skill_activates and ch.get("enemy_preset") == "낙상(落想)" and special["base_name"].endswith("초퇴방적세-殺"):
        st = ch.setdefault("statuses", {})
        spent = max(0, int(st.pop("호흡", 0)))
        gained = spent // 3
        if gained:
            add_keyword(ch, "制", gained)
            add_keyword(ch, "獨", gained)
        lines.append(f"초퇴방적세-殺: 호흡 {spent} 소모, 制/獨 각각 +{gained}")
    if skill_activates:
        attack_state = ch.setdefault("weapon_state", {})
        attack_state["current_attack_token"] = int(attack_state.get("current_attack_token", 0)) + 1
        attack_state["devil_bullet_attack_stacks"] = int(ch.setdefault("statuses", {}).get("악마의 탄환", 0))
        prepare_new_skill_costs(ch, found, special, lines)
        if ch.get("enemy_preset") == "노동과 헌신":
            labor_statuses = ch.setdefault("statuses", {})
            if special["base_name"] == "거부된 휴가":
                spent = min(5, max(0, int(labor_statuses.get("피로", 0))))
                if spent:
                    labor_statuses["피로"] -= spent
                    if labor_statuses["피로"] <= 0:
                        labor_statuses.pop("피로", None)
                    special["flat_power"] = int(special.get("flat_power", 0)) + spent * 2
                lines.append(f"거부된 휴가: 피로 {spent} 소모, 최종 위력 +{spent * 2}")
            elif special["base_name"] == "끝나지 않는 야근":
                fatigue = max(0, int(labor_statuses.get("피로", 0)))
                if fatigue:
                    labor_statuses.pop("피로", None)
                    self_damage = apply_damage(ch, fatigue * 10, can_stagger=False)
                    special["flat_power"] = int(special.get("flat_power", 0)) + fatigue
                    lines.append(f"야근: 피로 {fatigue} 전부 소모, 자신에게 피해 {self_damage}, 최종 위력 +{fatigue}")
                if target_ch is not None:
                    special["labor_bonus_stacks"] = max(0, int(target_ch.setdefault("statuses", {}).get("근로", 0)))
            elif special["base_name"] == "사직서 던지기":
                spent = min(7, max(0, int(labor_statuses.get("피로", 0))))
                if spent:
                    labor_statuses["피로"] -= spent
                    if labor_statuses["피로"] <= 0:
                        labor_statuses.pop("피로", None)
                    healed = apply_healing(ch, spent * 3)
                    mental = clamp_mentality(int(ch.get("mentality", 0)) + spent * 2) - int(ch.get("mentality", 0))
                    ch["mentality"] = clamp_mentality(int(ch.get("mentality", 0)) + spent * 2)
                    lines.append(f"사직서 던지기: 피로 {spent} 소모, 체력 +{healed}, 정신력 {mental:+d}")
        if int(ch.setdefault("weapon_state", {}).get("비자유노동_윤허되지_않은_사직_합보정", 0)) > 0:
            special["clash_modifier_bonus"] = int(special.get("clash_modifier_bonus", 0)) + int(ch["weapon_state"]["비자유노동_윤허되지_않은_사직_합보정"])
        if int(ch.setdefault("statuses", {}).get("유죄", 0)) > 0 and found.get("coins", 0) > 0:
            guilt_damage = apply_status_damage(ch, 7)
            guilt_mental = apply_mental_damage(ch, 2, lines, "유죄")
            lines.append(f"유죄: 공격 대가로 체력 -{guilt_damage}, 정신력 -{guilt_mental}")
        if special["base_name"] == "재판진행" and target_ch is not None and int(target_ch.setdefault("statuses", {}).get("재판", 0)) > 0:
            verdict = random.choice(("징역", "벌금", "사형"))
            target_ch["statuses"].pop("재판", None)
            target_ch["statuses"][verdict] = 1
            special["verdict_changed"] = verdict
            lines.append(f"재판진행: 재판을 {verdict}(으)로 변경")
        if special["base_name"] == "죄형집행" and target_ch is not None:
            verdict_statuses = target_ch.setdefault("statuses", {})
            if int(verdict_statuses.get("징역", 0)) > 0 or int(verdict_statuses.get("벌금", 0)) > 0:
                found["value"] += 5
                verdict_statuses.pop("징역", None)
                verdict_statuses.pop("벌금", None)
                special["verdict_executed"] = "징역/벌금"
                lines.append("죄형집행: 징역/벌금 제거, 코인값 +5")
        if special["base_name"] == "사형집행" and target_ch is not None and int(target_ch.setdefault("statuses", {}).get("사형", 0)) > 0:
            special["flat_power"] = int(special.get("flat_power", 0)) + 50
            target_ch["statuses"].pop("사형", None)
            special["verdict_executed"] = "사형"
            lines.append("사형집행: 사형 제거, 최종 위력 +50")
        if special.get("frost_bonus"):
            lines.append(f"만년설: 대상 서리 {special.get('target_frost', 0)}스택으로 위력 +{special['frost_bonus']}")
        if special["base_name"] == "사의 경계" and chance_hit(25):
            special["flat_power"] = int(special.get("flat_power", 0)) + 40
            lines.append("사의 경계: 25% 발동, 최종 위력 +40")
        if special["base_name"] == "피를 머금은 향기":
            blossom = int(ch.setdefault("statuses", {}).get("개화", 0))
            if blossom >= 4:
                found["damage_bonus_percent"] = int(found.get("damage_bonus_percent", 0)) + 20
                lines.append("개화 4 이상: 피해량 +20%")
            elif blossom >= 2:
                found["damage_bonus_percent"] = int(found.get("damage_bonus_percent", 0)) + 10
                lines.append("개화 2 이상: 피해량 +10%")
        if ch.get("weapon") == "레볼루시옹(Révolution)" and int(ch.setdefault("statuses", {}).get("복수", 0)) > 0:
            found["value"] += int(ch["statuses"]["복수"])
            lines.append(f"복수: 코인값 +{ch['statuses']['복수']}")
        if special["base_name"] == "코오쟌":
            hand_keys = ("송학", "억새", "청벚꽃")
            hand_bonus = 0
            katou_active = ch.get("artifact") == "카토우"
            consumed = {}
            total_pairs = 0
            for key in hand_keys:
                count = max(0, int(ch.setdefault("statuses", {}).get(key, 0)))
                pairs = count // 2
                total_pairs += pairs
                remaining = count % 2 if katou_active else 0
                consumed[key] = count - remaining
                if remaining:
                    ch["statuses"][key] = remaining
                else:
                    ch["statuses"].pop(key, None)
            hand_bonus = total_pairs * 5
            special["flat_power"] += hand_bonus
            if katou_active:
                lines.append(
                    f"카토우 [스테키]: 짝패만 소모, 홀수 패 1장 보존 "
                    f"(송학 {consumed['송학']} / 억새 {consumed['억새']} / 청벚꽃 {consumed['청벚꽃']} 소모)"
                )
            else:
                lines.append(f"패 모두 소모, 추가 위력 +{hand_bonus}")
            lines.append(f"코오쟌: 패 추가 위력 +{hand_bonus}")
        if found["name"] == "꿰뚫기[연계]":
            first, rate, omitted = roll_skill({"coins": 1, "value": 30, "base_name": "꿰뚫기", "artifact_coin_count_override": 4}, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
            second, _, omitted2 = roll_skill({"coins": 3, "value": 3, "base_name": "꿰뚫기", "artifact_coin_count_override": 4}, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
            results, omitted = first + second, omitted + omitted2
            lines.append("연계 위력 구성: 1코인 +30 / 3코인 +3")
        else:
            results, rate, omitted = roll_skill(found, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
    else:
        rate, results, omitted = max(0, min(100, 50 + ch["mentality"])), [], 0
    if skill_activates and special["base_name"] == "맹렬한 돌진" and results and len(results) < 2:
        maximum_rolls, _, _ = roll_skill(
            {**found, "always_max": True}, ch["mentality"], ch["statuses"], artifact=ch.get("artifact")
        )
        if results[0] == (maximum_rolls[0] if maximum_rolls else -1):
            extra_coin_skill = copy.deepcopy(found)
            extra_coin_skill["coins"] = 1
            extra_rolls, _, extra_omitted = roll_skill(
                extra_coin_skill, ch["mentality"], ch["statuses"], artifact=ch.get("artifact")
            )
            results.extend(extra_rolls[:1])
            omitted += extra_omitted
            found["coins"] = 2
            lines.append(f"맹렬한 돌진: 앞면 적중 — 코인 수 +1 ({' + '.join(map(str, extra_rolls[:1]))})")
    if omitted:
        lines.append(f"상태 효과로 위력 코인 {omitted}개 누락")
    if skill_activates and ch.get("enemy_preset") == "벽새" and results:
        bird_name = special["base_name"]
        reuse_count = 0
        if bird_name == "쪼아대기" and int(ch.setdefault("statuses", {}).get("오감", 0)) > 0:
            reuse_count = 1
        elif bird_name == "그려내라" and target_ch is not None and int(target_ch.setdefault("statuses", {}).get("찢어진 날개", 0)) > 0 and clash_won:
            reuse_count = 2
        for _ in range(reuse_count):
            reused = random.choice(results[:int(found.get("coins", len(results)))])
            results.append(reused)
            lines.append(f"벽새 [{bird_name}]: 코인 재사용 ({reused})")
    if skill_activates and ch.get("weapon") == "어느 가능성" and results and chance_hit(30):
        reused = random.choice(results)
        results.append(reused)
        lines.append(f"가능성: 코인 재사용 ({reused})")
    if skill_activates and special.get("replica_single_reuse") and results:
        reused = results[0]
        results.append(reused)
        lines.append(f"무리의 주먹 [일섬]: 단일 코인 재사용 ({reused})")
    total = sum(results)
    if skill_activates and ch.get("enemy_preset") == "찢긴 아르얀로드":
        if special.get("fate_gain_from_roll"):
            gained = max(1, total // 2)
            before_fate = int(ch.setdefault("statuses", {}).get("운명", 0))
            ch["statuses"]["운명"] = min(12, before_fate + gained)
            lines.append(f"물레 돌리기: 운명 +{ch['statuses']['운명'] - before_fate} ({ch['statuses']['운명']}/12)")
        if special.get("fate_wheel"):
            coin_max = int(found.get("_rolled_coin_max", found.get("value", 5)))
            reroll_count = 0
            # 각 코인은 최댓값이 나올 때까지 운명을 1씩 소모해 재판정합니다.
            # 운명이 바닥나면 해당 코인의 현재 결과를 유지합니다.
            for index in range(len(results)):
                while int(results[index]) < coin_max and int(ch.setdefault("statuses", {}).get("운명", 0)) > 0:
                    ch["statuses"]["운명"] -= 1
                    reroll_count += 1
                    results[index] = coin_max if random.random() < 0.5 else 0
            if reroll_count:
                total = sum(results)
                lines.append(
                    f"운명의 수레바퀴: 최댓값이 나올 때까지 코인 재판정 "
                    f"({reroll_count}회, 운명 {int(ch['statuses'].get('운명', 0))}/12)"
                )
            maximum_coins = sum(1 for value in results if int(value) >= coin_max)
            if maximum_coins and not action.get("_fate_wheel_reuse"):
                ch.setdefault("weapon_state", {})["아르얀로드_수레바퀴_재사용"] = {
                    "count": maximum_coins, "target_uid": target_uid,
                }
                lines.append(f"운명의 수레바퀴: 최댓값 코인 {maximum_coins}개 — 스킬 재사용 예약")
    if skill_activates and ch.get("enemy_preset") == "낙상(落想)":
        special["flat_power"] += int(found.get("flat_power", 0))
        if special["base_name"].endswith("우회신향전-殺"):
            breath_gain, power_gain = random.randint(1, 7), random.randint(1, 3)
            add_keyword(ch, "호흡", breath_gain)
            ch.setdefault("statuses", {})["이번턴_위력"] = int(ch["statuses"].get("이번턴_위력", 0)) + power_gain
            lines.append(f"우회신향전-殺: 호흡 +{breath_gain}, 이번 턴 위력 +{power_gain}")
    pandolligi_outcome = None
    pandolligi_power_fixed_zero = False
    if ch.get("enemy_preset") == "낙상(落想)" and found.get("coins"):
        if special["base_name"].endswith("향우격적세-殺"):
            found["critical_damage_bonus_percent"] = int(found.get("critical_damage_bonus_percent", 0)) + 3
        if special["base_name"].endswith("공간참 - 진(眞) 장검고용세"):
            st = ch.setdefault("statuses", {})
            special["flat_power"] += 10 * int(st.get("空間示", 0))
            if not found.get("_unbreakable_coin_destroyed") and target_ch is not None:
                found["damage_bonus_percent"] = int(found.get("damage_bonus_percent", 0)) + (
                    max(0, int(target_ch.get("max_hp", 1)) - int(target_ch.get("hp", 0))) * 100
                    // max(1, int(target_ch.get("max_hp", 1)))
                )
            found["damage_flat_bonus"] = int(st.get("制", 0)) + int(st.get("獨", 0)) // 2
    if ch.get("enemy_preset") == "붉은 두건의 용병":
        if int(ch.setdefault("statuses", {}).get("갈 곳 잃은 분노", 0)) > 0:
            special["wolf_hunt_all_targets"] = True
        anger = max(0, int(ch.setdefault("statuses", {}).get("분노", 0)))
        special["flat_power"] = int(special.get("flat_power", 0)) + anger // 3
        if int(ch.setdefault("statuses", {}).get("갈 곳 잃은 분노", 0)) > 0:
            special["flat_power"] += 5
    special["flat_power"] = int(special.get("flat_power", 0)) + int(ch.setdefault("statuses", {}).get("힘", 0)) - int(ch.setdefault("statuses", {}).get("허약", 0))
    if special["base_name"] == "판돌리기" and skill_activates and clash_won and not no_clash_action:
        pandolligi_outcome = total
        if 13 <= pandolligi_outcome <= 13:
            lines.append("판돌리기 13: [한판 더!] 발동 — 위력 0으로 고정하고 즉시 재사용")
            pandolligi_power_fixed_zero = True
            # 재사용은 별도 합 없이 즉시 같은 스킬을 다시 굴립니다.
            for reuse_index in range(20):
                results, rate, omitted = roll_skill(found, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
                total = sum(results)
                lines.append(f"한판 더! 재사용 {reuse_index + 1}: {' + '.join(map(str, results))} = {total}")
                if total != 13:
                    pandolligi_outcome = total
                    pandolligi_power_fixed_zero = False
                    break
                pandolligi_power_fixed_zero = True
            else:
                lines.append("한판 더! 재사용 한도 도달")
        if pandolligi_outcome is not None:
            if 1 <= pandolligi_outcome <= 4:
                ch.setdefault("weapon_state", {})["pandolligi_next_damage_multiplier"] = 0.5
                lines.append("판돌리기 1~4: 다음 턴 첫 스킬 피해량 50% 감소 예약")
            elif pandolligi_outcome == 5:
                weapon_bonus += 1
                lines.append("판돌리기 5: 최종 위력 +1")
            elif 6 <= pandolligi_outcome <= 7:
                ch.setdefault("weapon_state", {})["pandolligi_disable_next_turn"] = True
                lines.append("판돌리기 6~7: 다음 턴 행동불가 예약")
            elif 8 <= pandolligi_outcome <= 10:
                weapon_bonus -= 2
                lines.append("판돌리기 8~10: 최종 위력 -2")
            elif 11 <= pandolligi_outcome <= 12:
                ch.setdefault("weapon_state", {})["pandolligi_swap_uid"] = target_uid
                lines.append("판돌리기 11~12: 다음 턴 상대와 정신력 교체 예약")
            elif 14 <= pandolligi_outcome <= 15:
                if int(ch.get("cost", 0)) >= 2:
                    ch["cost"] = int(ch.get("cost", 0)) - 2
                    ch.setdefault("weapon_state", {})["pandolligi_next_damage_multiplier"] = 1.5
                    lines.append("판돌리기 14~15: 코스트 2 추가 소비, 다음 턴 첫 스킬 피해량 50% 증가 예약")
                else:
                    lines.append("판돌리기 14~15: 코스트가 부족하여 추가 효과 발동 실패")
    total = sum(results)
    final_total = 0 if pandolligi_power_fixed_zero else total + int(special.get("flat_power", 0)) + weapon_bonus
    if special.get("dragon_lose_power"):
        before_power = final_total
        final_total = int(final_total * 0.1)
        lines.append(f"{special['base_name']}: 합 패배 — 위력 -90% ({before_power} → {final_total})")
    if ch.get("enemy_preset") == "응룡" and special["base_name"] == "낙뢰" and target_ch is not None and str(target_ch.get("enemy_preset", "")).endswith("매화침"):
        final_total = max(final_total, int(target_ch.get("hp", 0)))
    if ch.get("enemy_preset") == "놀아줄래":
        base_name = special["base_name"]
        actual_clash = clash_context.get("kind") == "clash"
        won_clash = actual_clash and bool(clash_won)
        if base_name in ("이얍!", "놀아줘!", "인형 좋아해?") and actual_clash and not won_clash:
            final_total = max(0, final_total - 8)
            lines.append(f"{base_name}: 합 패배 — 위력 -8")
        if base_name == "난 가위를 낼게, 넌?" and (not actual_clash or not won_clash):
            final_total *= 51
            lines.append("난 가위를 낼게, 넌?: 합 패배/일방공격 — 위력 +5000%")
        if base_name == "난 가위를 낼게, 넌?" and won_clash:
            special["toy_skip_attack"] = True
        if base_name == "영원히 같이 놀자~!":
            if won_clash:
                final_total *= 6
                ch.setdefault("weapon_state", {})["toy_repeat_next_turn"] = True
                lines.append("영원히 같이 놀자~!: 합 승리 — 위력 +500%, 다음 턴에도 계속")
            else:
                final_total = 0
                special["toy_skip_attack"] = True
                ch.setdefault("weapon_state", {})["toy_repeat_next_turn"] = False
                ch.setdefault("turn_defenses", []).append({"kind":"incoming_power_reduction","amount":-5000,"turns":2})
                lines.append("영원히 같이 놀자~!: 합 패배 — 공격 종료, 다음 턴 받는 위력 +5000%")
    if (skill_activates and clash_context is not None and not clash_won
            and not no_clash_action and special["base_name"] == "이대도강(李代桃僵)"):
        final_total *= 3
        lines.append(f"이대도강: 합 패배 — 최종 위력 3배 ({final_total})")
    if progress_callback:
        dice_text = " + ".join(map(str, results)) if results else "주사위 없음"
        await progress_callback(
            f"🎲 **{ch['name']} — {found['name']}**\n"
            f"{dice_text} → 기본 위력 **{final_total}**"
        )
    status = ch.setdefault("statuses", {})
    if special["base_name"] == "츠루기리":
        final_total += (int(status.get("송학", 0)) // 2) * 2
    elif special["base_name"] == "억새흘리기":
        final_total += (int(status.get("억새", 0)) // 2) * 3
    elif special["base_name"] == "사쿠라센":
        final_total += (int(status.get("청벚꽃", 0)) // 2) * 2

    if skill_activates:
        mult = found["multiplier"]
        if mult:
            if chance_hit(mult["chance"]):
                final_total = int(final_total * mult["mult"])
                lines.append(f"딜 {mult['mult']:g}배 발동 ({mult['chance']:g}%)")
            else:
                lines.append(f"딜 {mult['mult']:g}배 실패 ({mult['chance']:g}%)")
        if "합값으로 계산" in found["raw"]:
            final_total = clash_rounds[-1]["attack_sum"] if clash_rounds else total
            lines.append(f"마지막 합산값을 위력으로 적용: {final_total}")

        if special.get("heal_burn"):
            healed = int(status.get("화상", 0)) * 5
            healed = apply_healing(ch, healed)
            status.pop("화상", None)
            if special.get("remove_sun"):
                status.pop("양력", None)
            ch["mentality"] = clamp_mentality(ch["mentality"] + int(special.get("mental_gain", 0)))
            lines.append(f"화상 제거 및 체력 +{healed}, 정신력 +{special.get('mental_gain', 0)}")
            if special.get("linked_uid"):
                partner = CHARACTERS[special["linked_uid"]]
                pstatus = partner.setdefault("statuses", {})
                partner_heal = int(pstatus.get("화상", 0)) * 5
                partner_heal = apply_healing(partner, partner_heal)
                pstatus.pop("화상", None)
                pstatus.pop("양력", None)
                lines.append(f"연계 아군 체력 +{partner_heal}, 화상 제거")
                touched.add(special["linked_uid"])
        elif special.get("mental_gain"):
            ch["mentality"] = clamp_mentality(ch["mentality"] + int(special["mental_gain"]))
            lines.append(f"정신력 +{special['mental_gain']} → {ch['mentality']}")

        if is_opponent and (found["coins"] or "합값으로 계산" in found["raw"] or no_clash_action) and not special.get("toy_skip_attack"):
            taunter_uid = None if int(target_ch.setdefault("statuses", {}).get("도발", 0)) > 0 else next((x for x in other_team if x != target_uid and int(CHARACTERS[x].get("statuses", {}).get("초롱", 0)) > 0), None)
            if taunter_uid:
                target_uid, target_ch = taunter_uid, CHARACTERS[taunter_uid]
                touched.add(taunter_uid)
                lines.append(f"초롱 발동: 공격 대상이 {target_ch['name']}으로 변경")
            guard_uid = next((x for x in other_team if x != target_uid and int(CHARACTERS[x].get("statuses", {}).get("원호방어", 0)) > 0), None)
            guarded = False
            evaded = False
            if guard_uid and clash_won:
                guard = CHARACTERS[guard_uid]
                guard_rounds, guard_won = roll_decisive_clash(
                    ch["mentality"], guard["mentality"],
                    clash_modifier(ch, True, found), clash_modifier(guard, False, found)
                )
                touched.add(guard_uid)
                lines.append(f"원호방어 — {guard['name']} 피격 전 합 판정: " + ("방어 성공" if guard_won else "방어 실패"))
                guarded = guard_won
            if not guarded and skill_activates:
                # 공격이 실제로 대상에게 적중하려는 경우, 대상이 공격자와 별도 합을 치릅니다.
                if int(ch.setdefault("items", {}).get("과거의 손길", 0)) > 0 and int(target_ch.get("mentality", 0)) < 0:
                    found["raw"] = str(found.get("raw", "")) + " [상대의 회피 무시]"
                evaded = attempt_evasion(ch, target_ch, found, battle, lines)
            if guarded or evaded or not skill_activates:
                reason = "원호방어" if guarded else ("회피" if evaded else "합 판정")
                lines.append(f"{target_ch['name']} 피격 없음 ({reason})")
            else:
                if special["base_name"] == "이대도강(李代桃僵)":
                    max_hp = max(1, int(ch.get("max_hp", 100)))
                    lost_hp = max(0, max_hp - int(ch.get("hp", 0)))
                    lost_hp_bonus = (lost_hp * 100 // max_hp) // 2
                    found["damage_bonus_percent"] = int(found.get("damage_bonus_percent", 0)) + lost_hp_bonus
                    found["critical_damage_bonus_percent"] = int(found.get("critical_damage_bonus_percent", 0)) + 25
                    if lost_hp_bonus:
                        lines.append(f"이대도강: 잃은 체력 비례 피해량 +{lost_hp_bonus}%")
                fate_mark_stacks = max(0, int(target_ch.setdefault("statuses", {}).get("검흔", 0)))
                if (ch.get("weapon") == "천살성도-아라야시키" and weapon_effects_enabled(ch)
                        and fate_mark_stacks >= 2):
                    fate_mark_bonus = fate_mark_stacks // 2
                    final_total += fate_mark_bonus
                    lines.append(
                        f"천살성도-아라야시키 [삼생연분]: 상대 검흔 {fate_mark_stacks} — 위력 +{fate_mark_bonus}"
                    )
                labor_bonus_stacks = 0
                if ch.get("enemy_preset") == "노동과 헌신" and special["base_name"] == "끝나지 않는 야근":
                    labor_bonus_stacks = max(0, int(target_ch.setdefault("statuses", {}).pop("근로", 0)))
                if (clash_won and not no_clash_action
                        and ch.get("armor") == "사파이어 갑주"):
                    before_mentality = int(target_ch.get("mentality", 0))
                    target_ch["mentality"] = clamp_mentality(before_mentality - 3)
                    lines.append(
                        f"사파이어 갑주 [Blues]: 합 승리 — {target_ch['name']} 정신력 -{before_mentality - target_ch['mentality']}"
                    )
                sapphire_necklace_evaded = (
                    target_ch.get("artifact") == "사파이어 목걸이" and chance_hit(5)
                )
                if sapphire_necklace_evaded:
                    lines.append("사파이어 목걸이 [투과]: 5% 확률 발동 — 피해 무시")
                found["_aryan_attack_max"] = bool(results) and all(
                    int(value) >= int(found.get("_rolled_coin_max", found.get("value", 0)))
                    for value in results
                )
                damage = calculate_attack_damage(
                    final_total, ch, target_ch, found, lines, "공격",
                    unopposed=(no_clash_action or bool(found.get("no_clash", False))),
                )
                if sapphire_necklace_evaded:
                    damage = 0
                if (ch.get("enemy_preset") == "지난 날의 침낭"
                        and special["base_name"] == "고통 함께하기"
                        and clash_context.get("kind") == "clash" and not clash_won):
                    before_shared_pain = damage
                    damage = int(damage * 0.25)
                    lines.append(f"고통 함께하기: 합 패배 — 피해량 75% 감소 ({before_shared_pain} → {damage})")
                if (clash_context is not None
                        and clash_context.get("opponent_skill_name") == "이대도강(李代桃僵)"
                        and not no_clash_action):
                    breath = max(0, int(target_ch.setdefault("statuses", {}).get("호흡", 0)))
                    reduction_percent = min(60, 30 + breath)
                    before_reduction = damage
                    damage = max(0, int(damage * (100 - reduction_percent) / 100))
                    lines.append(
                        f"이대도강: 합을 친 스킬의 피해량 -{reduction_percent}% "
                        f"(호흡 {breath}, {before_reduction} → {damage})"
                    )
                if (clash_context is not None and clash_won and not no_clash_action
                        and clash_context.get("opponent_skill_name") == "육참"):
                    lunar_reduction = 0
                    if int(target_ch.setdefault("statuses", {}).get("새어나가는 달빛", 0)) > 0:
                        lunar_reduction += 2
                    if int(target_ch.setdefault("statuses", {}).get("푸른 달빛", 0)) > 0:
                        lunar_reduction += 3
                    if lunar_reduction:
                        before_reduction = damage
                        damage = max(0, damage - lunar_reduction)
                        lines.append(
                            f"달빛 효과: 육참 합 패배로 받는 피해 -{lunar_reduction} "
                            f"({before_reduction} → {damage})"
                        )
                labor_extra_damage = max(0, int(found.pop("labor_bonus_damage", 0)))
                if labor_extra_damage:
                    damage += labor_extra_damage
                    lines.append(f"끝나지 않는 야근: 추가 피해 +{labor_extra_damage}")
                target_hp_before = int(target_ch.get("hp", 0))
                if target_ch.get("enemy_preset") == "커다랗고 나쁠 늑대":
                    target_ch.setdefault("weapon_state", {})["last_damage_source_uid"] = uid
                if labor_bonus_stacks:
                    labor_extra_damage = labor_bonus_stacks * 3
                    damage += labor_extra_damage
                    lines.append(f"끝나지 않는 야근: 대상 근로 {labor_bonus_stacks} 제거, 추가 피해 {labor_extra_damage}")
                actual = apply_damage(target_ch, damage)
                if actual > 0 and ch.get("enemy_preset") == "찢긴 아르얀로드":
                    if special["base_name"] == "찢겨짐":
                        add_keyword(target_ch, "출혈", 3, lines=lines)
                        add_keyword(ch, "출혈", 2, lines=lines)
                        target_bleed_after = max(0, int(target_ch.setdefault("statuses", {}).get("출혈", 0)))
                        if target_bleed_after >= 10:
                            consumed_target = max(0, int(target_ch.setdefault("statuses", {}).pop("출혈", 0)))
                            consumed_self = max(0, int(ch.setdefault("statuses", {}).pop("출혈", 0)))
                            extra_bleed_damage = apply_status_damage(target_ch, consumed_target + consumed_self)
                            mental_loss = apply_mental_damage(target_ch, 10, lines, "찢겨짐")
                            lines.append(f"찢겨짐: 출혈 소모 ({consumed_target}+{consumed_self}), 추가 피해 {extra_bleed_damage}, 정신력 -{mental_loss}")
                    if special.get("fate_wheel"):
                        mental_loss = random.randint(0, 2)
                        if mental_loss:
                            actual_mental = apply_mental_damage(target_ch, mental_loss, lines, "운명의 수레바퀴")
                            lines.append(f"운명의 수레바퀴: 정신력 -{actual_mental}")
                if ch.get("enemy_preset") == "고치의 과거" and actual > 0:
                    current_hp_ratio = max(0, int(ch.get("hp", 0))) * 100 // max(1, int(ch.get("max_hp", 180)))
                    causality_burn = current_hp_ratio // 20
                    if causality_burn:
                        gained_causality = grant_burn(ch, target_ch, causality_burn, lines, "인과[因果]")
                        lines.append(f"인과[因果]: 현재 체력 비율 {current_hp_ratio}% — 화상 +{gained_causality}")
                    if clash_context.get("kind") == "clash" and clash_won:
                        target_burn = max(0, int(target_ch.setdefault("statuses", {}).get("화상", 0)))
                        if target_burn >= 30:
                            target_ch["statuses"]["화상"] = target_burn - 5
                            if target_ch["statuses"]["화상"] <= 0:
                                target_ch["statuses"].pop("화상", None)
                            lines.append(f"인과[因果]: 합 승리 및 화상 30 이상 — 화상 5 소모")
                            trigger_burn_once(ch, target_ch, lines, "인과[因果]")
                    nasaeng_gain = actual * (3 if special["base_name"] == "요란" else 1)
                    if special["base_name"] == "나생-회귀" and not found.get("_unbreakable_coin_destroyed"):
                        nasaeng_gain *= 2
                    before_nasaeng = max(0, int(ch.setdefault("statuses", {}).get("나생", 0)))
                    add_keyword(ch, "나생", nasaeng_gain, cap=999)
                    gained_nasaeng = max(0, int(ch["statuses"].get("나생", 0)) - before_nasaeng)
                    lines.append(f"삼도[三途]: 피해 {actual} — 나생 +{gained_nasaeng}")
                if (actual > 0 and target_ch.get("artifact") == "사파이어 목걸이"
                        and not is_dead(ch) and chance_hit(10)):
                    reflected = min(30, int(actual * 0.20))
                    if reflected > 0:
                        reflected_actual = apply_damage(ch, reflected)
                        lines.append(
                            f"사파이어 목걸이 [반사]: 받은 피해 {actual}의 20% — "
                            f"{ch['name']}에게 {reflected_actual} 반사 피해"
                        )
                if actual > 0 and ch.get("enemy_preset") == "노동과 헌신":
                    fatigue_gained = add_keyword(ch, "피로", 1)
                    labor_gained = add_keyword(target_ch, "근로", 1)
                    lines.append(f"노동이 그대를 자유롭게 하리라: 피로 +{fatigue_gained}, {target_ch.get('name', '대상')} 근로 +{labor_gained}")
                if (ch.get("enemy_preset") == "커다랗고 나쁠 늑대"
                        and target_ch.get("hp", 0) > 0
                        and int(target_ch.get("hp", 0)) * 20 < max(1, int(target_ch.get("max_hp", 100)))):
                    eaten = ch.setdefault("weapon_state", {}).setdefault("wolf_eaten_targets", [])
                    if target_uid not in eaten:
                        eaten.append(target_uid)
                        target_ch.setdefault("weapon_state", {}).setdefault("turn_start_timers", []).append({"status": "식사", "amount": 1, "remaining": 1, "label": "잡아먹어버린다!"})
                        target_ch.setdefault("weapon_state", {})["식사_대기"] = 3
                        execution_damage = apply_damage(target_ch, 1, can_stagger=False)
                        lines.append(f"커다랗고 나쁠 늑대: {target_ch['name']}에게 잡아먹어버린다! — 추가 피해 {execution_damage}, 다음 턴 식사 부여")
                if (ch.get("enemy_preset") == "응룡" and special["base_name"] == "낙뢰"
                        and str(target_ch.get("enemy_preset", "")).endswith("매화침")):
                    target_ch["hp"] = 0
                    lines.append("낙뢰: 매화침의 천벌 발동 — 즉시 처치")
                if target_hp_before > 0 and is_dead(target_ch):
                    adjust_combat_event_mentality(ch, 10, f"적 {target_ch.get('name', '캐릭터')} 처치")
                if (target_ch is not ch and final_total > target_hp_before
                        and damage < target_hp_before and not is_dead(target_ch)):
                    try_first_ego_awakening(target_ch, "survived_overkill", lines)
                if not is_dead(target_ch):
                    trigger_rupture_on_hit(target_ch, lines, "공격")
                if (is_dead(target_ch) and int(ch.setdefault("statuses", {}).get("늑대", 0)) > 0
                        and int(target_ch.setdefault("statuses", {}).get("개", 0)) > 0):
                    target_ch["statuses"].pop("개", None)
                    target_ch["statuses"]["늑대"] = 1
                    lines.append(f"개와 늑대의 시간: {target_ch['name']} — 늑대에게 처치되어 늑대로 변경")
                apply_received_hit_passive(target_ch, lines, "공격", ch)
                if skill_activates and not evaded and ch.get("enemy_preset") == "벽새":
                    bird_skill_name = str(special.get("base_name", ""))
                    if bird_skill_name == "쪼아대기":
                        gained_breath = add_keyword(ch, "호흡", 1, lines=lines)
                        lines.append(f"쪼아대기: 호흡 +{gained_breath}")
                        if int(target_ch.get("mentality", 0)) < 15:
                            gained_sinking = add_keyword(target_ch, "침잠", 2, lines=lines)
                            lines.append(f"쪼아대기: 대상 정신력 15 미만 — 침잠 +{gained_sinking}")
                    elif bird_skill_name == "그려내라":
                        gained_breath = add_keyword(ch, "호흡", 2, lines=lines)
                        lines.append(f"그려내라: 호흡 +{gained_breath}")
                if skill_activates and not evaded and ch.get("enemy_preset") == "지난 날의 침낭":
                    base_skill_name = special["base_name"]
                    if base_skill_name in ("깨물기", "아작내기"):
                        gained = add_keyword(ch, "호흡", 2, lines=lines)
                        critical_extra = (1 if base_skill_name == "깨물기" else 2) if found.get("_last_hit_critical") else 0
                        critical_gained = add_keyword(ch, "호흡", critical_extra, lines=lines) if critical_extra else 0
                        lines.append(f"{base_skill_name}: 적중 — 호흡 +{gained + critical_gained}" + (f" (크리티컬 추가 +{critical_gained})" if critical_gained else ""))
                    elif base_skill_name == "그건…내꺼야!":
                        target_breath = max(0, int(target_ch.setdefault("statuses", {}).get("호흡", 0)))
                        if clash_context.get("kind") == "clash" and clash_won:
                            stolen = min(5, target_breath)
                        elif clash_context.get("kind") == "clash":
                            stolen = min(2, target_breath // 2)
                        else:
                            stolen = 0
                        if stolen:
                            target_ch["statuses"]["호흡"] = target_breath - stolen
                            if target_ch["statuses"]["호흡"] <= 0:
                                target_ch["statuses"].pop("호흡", None)
                            gained = add_keyword(ch, "호흡", stolen, lines=lines)
                            lines.append(f"그건…내꺼야!: {target_ch['name']} 호흡 {stolen} 강탈, 자신 호흡 +{gained}")
                if (target_ch.get("enemy_preset") == "벽새"
                        and not (clash_context is not None and clash_context.get("kind") == "clash" and not clash_won)):
                    bird_state = target_ch.setdefault("weapon_state", {})
                    current_round = int(battle.get("round", 1))
                    if int(bird_state.get("벽새_거울_발동턴", 0)) != current_round:
                        gained = add_keyword(ch, "찢어진 날개", 1, cap=1)
                        bird_state["벽새_거울_발동턴"] = current_round
                        if gained:
                            lines.append(f"꾸며진 거울: {ch['name']}에게 찢어진 날개 부여")
                if int(target_ch.setdefault("statuses", {}).pop("변덕스러운자비", 0)) > 0:
                    lines.append("변덕스러운자비: 공격을 받아 효과 제거")
                apply_fate_sword_target_effects(ch, target_ch, found, lines, "공격")
                apply_wax_skill_hit_effects(ch, target_ch, found, int(found.get("coins", 1)), lines, "공격")
                if ch.get("enemy_preset") == "고치의 과거" and actual > 0:
                    past_status = ch.setdefault("statuses", {})
                    past_stacks = max(0, int(past_status.get("과거 얽힘", 0)))
                    burn_bonus = int(special.get("past_burn_bonus", 0))
                    if special["base_name"] == "난격":
                        gained = grant_burn(ch, target_ch, 2 + burn_bonus, lines, "난격")
                        add_keyword(ch, "호흡", 2)
                        lines.append(f"난격: 화상 +{gained}, 호흡 +2")
                    elif special["base_name"] == "분쇄":
                        add_keyword(target_ch, "출혈", 2)
                        add_keyword(ch, "호흡", 2)
                        lines.append("분쇄: 출혈 2 부여, 호흡 2 획득")
                    elif special["base_name"] == "단야":
                        trigger_burn_once(ch, target_ch, lines, "단야")
                    elif special["base_name"] == "소훼":
                        gained = grant_burn(ch, target_ch, 4 + burn_bonus, lines, "소훼")
                        lines.append(f"소훼: 화상 +{gained}")
                    elif special["base_name"] == "겁화":
                        per_coin = max(0, int(found.get("coins", 0)))
                        qualifying = sum(1 for coin_result in results if int(coin_result) >= 3)
                        gained = grant_burn(ch, target_ch, qualifying * 2, lines, "겁화")
                        max_coin = max(results) if results else 0
                        max_coin_count = sum(1 for coin_result in results if coin_result == max_coin)
                        if max_coin_count >= 3:
                            trigger_burn_once(ch, target_ch, lines, "겁화")
                            trigger_burn_once(ch, target_ch, lines, "겁화")
                        lines.append(f"겁화: 코인값 3 이상 코인 기준 화상 +{gained}")
                if skill_activates and not evaded and is_wedge_spear_skill(found):
                    if ch.get("artifact") == "쐐기 창날" and weapon_effects_enabled(ch):
                        add_vibration(target_ch, 2)
                        gained_breath = add_keyword(ch, "호흡", 1, lines=lines)
                        lines.append(f"울리는 쐐기: 적중 — {target_ch['name']}에게 진동 2 부여, 호흡 +{gained_breath}")
                        if found.get("base_name", found.get("name", "")) in ("꿰뚫기", "꿰뚫기[연계]"):
                            exploded, pull, staggered = explode_vibration(target_ch)
                            if exploded:
                                lines.append(f"바람 휘감기: 진동 {exploded} 폭발, 흐트선 {pull}% 당김" + (" — 흐트러짐" if staggered else ""))
                            remaining_vibration = max(0, int(target_ch.setdefault("statuses", {}).pop("진동", 0)))
                            if remaining_vibration:
                                add_keyword(target_ch, "진동-붕괴", remaining_vibration, lines=lines)
                                lines.append(f"바람 휘감기: 남은 진동 {remaining_vibration}을 진동-붕괴로 변환")
                            collapse = max(0, int(target_ch.setdefault("statuses", {}).get("진동-붕괴", 0)))
                            if exploded and collapse:
                                extra_damage = apply_damage(target_ch, collapse // 2)
                                lines.append(f"쐐기 박기: 진동 폭발 — 진동-붕괴 {collapse} ÷ 2, 추가 피해 {extra_damage}")
                    if ch.get("armor") == "하얀 트리코튼":
                        mark = random.choice(("금색 표식", "은색 표식"))
                        gained_mark = add_keyword(target_ch, mark, 1, lines=lines)
                        lines.append(f"쐐기 표식: {target_ch['name']}에게 {mark} {gained_mark} 부여")
                    if found.get("base_name", found.get("name", "")) == "쐐기 찌르기[파멜라]":
                        gained_mark = add_keyword(target_ch, "은색 표식", 1, lines=lines)
                        lines.append(f"쐐기 찌르기[파멜라]: 은색 표식 +{gained_mark}")
                    elif found.get("base_name", found.get("name", "")) == "쐐기 찌르기[파멜리]":
                        gained_mark = add_keyword(target_ch, "금색 표식", 1, lines=lines)
                        lines.append(f"쐐기 찌르기[파멜리]: 금색 표식 +{gained_mark}")
                if not is_dead(target_ch):
                    counter_damage = sum(int(e.get("amount", 0)) for e in target_ch.setdefault("turn_defenses", [])
                                          if e.get("kind") == "counter_damage")
                    counter_mental = sum(int(e.get("amount", 0)) for e in target_ch.setdefault("turn_defenses", [])
                                          if e.get("kind") == "counter_mental_damage")
                    if counter_damage:
                        counter_actual = apply_damage(ch, counter_damage)
                        lines.append(f"{target_ch['name']} 반격: {ch['name']} 체력 -{counter_actual}")
                    if str(target_ch.get("enemy_preset", "")).startswith("놀아줄래 - "):
                        state = target_ch.setdefault("weapon_state", {})
                        charges = max(0, int(state.get("toy_counter_charges", 0)))
                        if charges:
                            state["toy_counter_charges"] = charges - 1
                            counter_actual = apply_damage(ch, int(target_ch.get("toy_counter_damage", 0)))
                            lines.append(f"{target_ch['name']} 반격: {ch['name']} 체력 -{counter_actual} (잔여 {charges-1}/2)")
                    if counter_mental:
                        counter_actual = apply_mental_damage(ch, counter_mental, lines, f"{target_ch['name']} 반격")
                        lines.append(f"{target_ch['name']} 반격: {ch['name']} 정신력 -{counter_actual}")
                if found.get("test_keyword") and ch.get("weapon") == "테스트::추상" and test_weapon_active and not is_dead(target_ch):
                    add_keyword(target_ch, "마비")
                    lines.append("테스트::추상: 대상에게 마비 1 부여")
                if found.get("test_keyword") and special["base_name"] == "테스트::마이크로":
                    target_ch.setdefault("weapon_state", {})["microchip_next_turn"] = True
                    lines.append("테스트::마이크로: 다음 턴 마이크로칩 부여 예약")
                lines.append(f"{target_ch['name']} 피해: {actual} (체력 {target_ch['hp']})")
                if skill_activates and ch.get("enemy_preset") == "지혜의 뱀":
                    snake_skill = special["base_name"]
                    if snake_skill == "지혜를 누려라" and int(target_ch.setdefault("statuses", {}).get("유혹", 0)) > 0:
                        lost = apply_mental_damage(target_ch, 10, lines, "지혜를 누려라")
                        lines.append(f"지혜를 누려라: 유혹 대상 정신력 -{lost}")
                    elif snake_skill == "우둔하구나":
                        add_keyword(target_ch, "죄", 2)
                        grant_burn(ch, target_ch, 5, lines, "우둔하구나")
                    elif snake_skill == "어리석구나":
                        if clash_won:
                            add_keyword(target_ch, "출혈", 3)
                            grant_burn(ch, target_ch, 6, lines, "어리석구나")
                            lines.append("어리석구나: 합 승리 — 출혈 3, 화상 6")
                    elif snake_skill == "죽음이 다가오겠지":
                        add_keyword(target_ch, "죽음의 먹잇감", 1, cap=1)
                        target_ch.setdefault("weapon_state", {})["죽음의 먹잇감_대기"] = 1
                        pull = max(0, int(actual) * 100 // max(1, int(target_ch.get("max_hp", 100))))
                        if int(target_ch.setdefault("statuses", {}).get("흐트선 당김", 0)) <= 0:
                            pull = max(1, pull)
                        if pull:
                            add_keyword(target_ch, "흐트선 당김", pull)
                        lines.append(f"죽음이 다가오겠지: 다음 턴 죽음의 먹잇감, 흐트선 {pull}% 당김")
                    elif snake_skill == "이 꼴 좀 보라지":
                        before_mental = int(ch.get("mentality", 0))
                        ch["mentality"] = clamp_mentality(before_mental + 10)
                        lost = 0
                        if clash_won:
                            sin = max(0, int(target_ch.setdefault("statuses", {}).get("죄", 0)))
                            lost = apply_mental_damage(target_ch, sin // 2, lines, "이 꼴 좀 보라지")
                        lines.append(f"이 꼴 좀 보라지: 대상 정신력 -{lost}, 자신 정신력 +{ch['mentality'] - before_mental}")
                    elif snake_skill == "죄는 나눌수록 편해지지" and clash_won:
                        add_keyword(target_ch, "이기심", 1, cap=1)
                        target_state = target_ch.setdefault("weapon_state", {})
                        target_state["이기심_남은턴"] = 2
                        target_state["이기심_적용턴"] = int(battle.get("round", 1))
                        sin = max(0, int(target_ch.setdefault("statuses", {}).get("죄", 0)))
                        transfer = int(sin * 0.2)
                        allies = [x for x in other_team if x != target_uid and x in CHARACTERS and not is_dead(CHARACTERS[x])]
                        if transfer and allies:
                            recipient = CHARACTERS[random.choice(allies)]
                            add_keyword(recipient, "죄", int(transfer * 1.5))
                            target_ch["statuses"]["죄"] = max(0, sin - transfer)
                            lines.append(f"죄는 나눌수록 편해지지: 죄 {transfer}를 아군 {recipient['name']}에게 1.5배 전가")
                trigger_sinking_on_hit(target_ch, lines, "피격", ch)
                if int(ch.setdefault("items", {}).get("과거의 손길", 0)) > 0 and not is_dead(target_ch):
                    mental = apply_mental_damage(target_ch, 4 * int(ch["items"]["과거의 손길"]), lines, "과거의 손길")
                    lines.append(f"과거의 손길: {target_ch['name']} 정신력 -{mental}")
                apply_flower_skill_effects(ch, target_ch, found, lines, "공격")
                if special["base_name"] == "장검고용세" and is_dead(target_ch):
                    if int(ch.get("mentality", 0)) < 30:
                        ch["mentality"] = clamp_mentality(int(ch.get("mentality", 0)) + 5)
                        lines.append("장검고용세: 적 처치, 정신력 +5")
                    else:
                        healed = apply_healing(ch, 3)
                        lines.append(f"장검고용세: 정신력 회복 불가, 체력 +{healed}")
                if clash_won and ch.get("weapon") == "물?병":
                    extra_damage = max(1, int(int(ch.get("hp", 0)) * 0.10))
                    extra_actual = apply_damage(target_ch, extra_damage)
                    lines.append(f"물로 추정?되는 액체: 현재 체력의 10% 추가 피해 {extra_actual}")
                if skill_activates:
                    if ch.get("weapon") == "천살성도-아라야시키" and weapon_effects_enabled(ch):
                        apply_fate_sword_self_effects(ch, found, lines)
                    if ch.get("weapon") == "천살성도-아라야시키" and weapon_effects_enabled(ch):
                        grant_burn(ch, target_ch, 2, lines, "삼생연분")
                        add_keyword(target_ch, "출혈", 2)
                        add_keyword(ch, "호흡", 3)
                        lines.append("삼생연분: 합 위력 +1, 대상 화상 2·출혈 2, 자신 호흡 3")
                    found["_last_clash_won"] = bool(clash_context is not None and clash_context.get("kind") == "clash" and clash_won)
                    apply_weapon_hit_passives(ch, target_ch, found, found["coins"], lines)
                    if (ch.get("weapon") == "벤티쿠네오스" and weapon_effects_enabled(ch)
                            and clash_context.get("kind") == "clash" and clash_won):
                        own_clash_power = sum(int(rd.get("attack_sum", 0)) for rd in clash_rounds)
                        target_clash_power = sum(int(rd.get("defend_sum", 0)) for rd in clash_rounds)
                        sweep_damage = max(0, own_clash_power - target_clash_power)
                        if int(ch.setdefault("statuses", {}).get("승기", 0)) >= 10:
                            sweep_damage *= 2
                            lines.append("벤티쿠네오스 [창 휩쓸기]: 승기 10 이상 — 추가 피해 2배")
                        if sweep_damage:
                            sweep_actual = apply_damage(target_ch, sweep_damage)
                            lines.append(f"벤티쿠네오스 [창 휩쓸기]: 합 위력 차이 {own_clash_power}-{target_clash_power}, 추가 피해 {sweep_actual}")
                    apply_blood_calamity(ch, target_ch, lines, "공격")
                    if special["base_name"] == "연계:타겟 지정" and ch.get("weapon") == "로직 아틀리에제 소총" and not is_dead(target_ch):
                        headshot = copy.deepcopy(load_skills()["헤드샷"])
                        headshot_rolls, _, _ = roll_skill(headshot, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
                        headshot_power = sum(headshot_rolls) + weapon_attack_bonus(ch, headshot, lines)
                        lines.append(f"헤드샷 원호 공격: {' + '.join(map(str, headshot_rolls))} / 위력 {headshot_power}")
                        apply_unopposed_hit(ch, target_ch, headshot, headshot_power, lines, "헤드샷")
                        touched.add(target_uid)
                    wax = int(ch.setdefault("statuses", {}).get("밀랍 날개", 0))
                    if wax:
                        grant_burn(ch, target_ch, wax * 2, lines, "밀랍 날개")
                        ch["mentality"] = clamp_mentality(ch["mentality"] + 5)
                        lines.append(f"밀랍 날개: 화상 {wax * 2} 부여, 정신력 +5")
                    if area_attack_weight:
                        for extra_uid in extra_target_uids:
                            if is_dead(CHARACTERS[extra_uid]):
                                continue
                            extra_target = CHARACTERS[extra_uid]
                            apply_unopposed_hit(ch, extra_target, found, final_total, lines, "광역 난사")
                            touched.add(extra_uid)
                    if special["base_name"] == "광란의 유열(流悅)":
                        add_keyword(ch, "출혈", 1)
                        lines.append("자신에게 출혈 1 부여")
                        for bleed_uid in (area_attack_target_uids or other_team):
                            bleed_target = CHARACTERS[bleed_uid]
                            if not is_dead(bleed_target):
                                add_keyword(bleed_target, "출혈", 2)
                                touched.add(bleed_uid)
                                lines.append(f"{bleed_target['name']}에게 출혈 2 부여")
                        if (clash_context is not None and not clash_won
                                and not no_clash_action and not found.get("no_clash", False)):
                            for reuse_index in range(3):
                                add_keyword(ch, "출혈", 1)
                                lines.append("재사용 효과: 자신에게 출혈 1 부여")
                                for bleed_uid in (area_attack_target_uids or other_team):
                                    bleed_target = CHARACTERS[bleed_uid]
                                    if not is_dead(bleed_target):
                                        add_keyword(bleed_target, "출혈", 2)
                                        touched.add(bleed_uid)
                                        lines.append(f"재사용 효과: {bleed_target['name']}에게 출혈 2 부여")
                                reuse_results, _, _ = roll_skill(found, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
                                reuse_power = sum(reuse_results) + weapon_attack_bonus(ch, found, lines) + 2
                                lines.append(f"광란의 유열 재사용 {reuse_index + 1}/3: {' + '.join(map(str, reuse_results))} / 위력 {reuse_power}")
                                for reuse_uid in (area_attack_target_uids or other_team):
                                    reuse_target = CHARACTERS[reuse_uid]
                                    if is_dead(reuse_target):
                                        continue
                                    apply_unopposed_hit(ch, reuse_target, found, reuse_power, lines, "광란의 유열 재사용")
                                    touched.add(reuse_uid)
                    if special.get("spray_reuses", 0):
                        for reuse_index in range(int(special["spray_reuses"])):
                            reuse_candidates = [x for x in other_team if not is_dead(CHARACTERS[x])]
                            if not reuse_candidates:
                                lines.append(f"난사 재사용 {reuse_index + 1}: 공격 가능한 대상 없음")
                                break
                            reuse_target_count = (
                                random.randint(1, min(2, len(reuse_candidates)))
                                if special.get("spray_area") else 1
                            )
                            reuse_target_uids = random.sample(reuse_candidates, reuse_target_count)
                            reuse_results, _, _ = roll_skill(
                                found, ch["mentality"], ch["statuses"], artifact=ch.get("artifact")
                            )
                            reuse_power = sum(reuse_results) + (final_total - total)
                            lines.append(
                                f"난사 재사용 {reuse_index + 1}/{special['spray_reuses']}: "
                                f"{' + '.join(map(str, reuse_results))} / 위력 {reuse_power}"
                            )
                            for reuse_uid in reuse_target_uids:
                                reuse_target = CHARACTERS[reuse_uid]
                                apply_unopposed_hit(
                                    ch, reuse_target, found, reuse_power, lines,
                                    "난사 광역 재사용" if special.get("spray_area") else "난사 재사용"
                                )
                                touched.add(reuse_uid)
                    apply_mirror_passive(ch, target_ch, lines, "공격자")
                    apply_mirror_passive(target_ch, ch, lines, "피격자")
            bleed_multiplier = 2 if target_ch.get("weapon") == "매화첨" else 1
            bleed = 0 if guarded or evaded or not skill_activates else int(target_ch.setdefault("statuses", {}).get("출혈", 0)) * int(found["coins"]) * bleed_multiplier
            if bleed and target_ch.get("enemy_preset") == "소지 아비 마리":
                bleed = int(bleed * 0.5)
            if bleed:
                actual = apply_status_damage(target_ch, bleed)
                lines.append(f"출혈 발동: {actual}")
            ruin = 0 if guarded or evaded or not skill_activates else int(target_ch.setdefault("statuses", {}).get("괴괴(怪壞)", 0))
            if ruin:
                extra = (int(found["coins"]) // 2) * ruin
                actual = apply_status_damage(target_ch, extra)
                lines.append(f"괴괴(怪壞) 피해: {actual}")
            if target_ch["hp"] <= 0 and target_uid in other_team and ch.get("weapon") == "혈겁마도-업(業)":
                healed = apply_healing(ch, max(1, int(ch.get("max_hp", 100) * 0.20)))
                lines.append(f"피를 마시는 검: 적 처치, 체력 +{healed}")
            if (not evaded and clash_context is not None and clash_won and not no_clash_action
                    and ch.get("weapon") == "인튀티오스(intuítĭos)" and weapon_effects_enabled(ch)):
                resolve_stipamen(target_ch, lines, "스티파멘")
            touched.add(target_uid)
        if (skill_activates and not evaded and is_opponent and found.get("coins")
                and ch.get("armor") == "생체 적응형 자가 호흡 산소 포집 반 자율 동적형 갈고리 의수 - 트루디스(trŭdis)"
                and found.get("name") != "갈고리 사출 - 적대 개체내 에너지 흡수/전환(자율)"
                and target_ch is not None and not is_dead(target_ch) and chance_hit(30)):
            hook_coins = 1 + max(0, int(ch.setdefault("statuses", {}).get("호흡", 0))) // 7
            hook_skill = {
                "name": "갈고리 사출 - 적대 개체내 에너지 흡수/전환(자율)",
                "base_name": "갈고리 사출 - 적대 개체내 에너지 흡수/전환(자율)",
                "coins": hook_coins, "value": 6, "props": ["베기"],
                "raw": "갈고리 사출 - 적대 개체내 에너지 흡수/전환(자율): "
                       f"{hook_coins}코인 / 코인값 +6 [성질:베기] [합 불가능]",
                "no_clash": True,
            }
            hook_results, _, hook_omitted = roll_skill(hook_skill, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
            hook_power = sum(hook_results)
            lines.append(
                f"자율 동적: 갈고리 사출 발동 (30%) — "
                f"{hook_coins}코인 / {' + '.join(map(str, hook_results))} = {hook_power}"
            )
            apply_unopposed_hit(ch, target_ch, hook_skill, hook_power, lines, "갈고리 사출")
            if not is_dead(target_ch) and chance_hit(10 * hook_coins):
                add_keyword(target_ch, "둔화")
                lines.append(f"갈고리 사출: 둔화 부여 ({10 * hook_coins}%)")
            else:
                lines.append(f"갈고리 사출: 둔화 미부여 ({10 * hook_coins}%)")

        if (skill_activates and not evaded and ch.get("enemy_preset") == "놀아줄래"
                and special["base_name"] == "난 가위를 낼게, 넌?"
                and clash_won and not no_clash_action and target_ch is not None):
            add_keyword(target_ch, "신속", 1, lines=lines)
            healed = apply_healing(target_ch, max(1, int(target_ch.get("max_hp", 100)) // 10))
            lines.append(f"네가 이겼어: {target_ch['name']} 신속 +1, 체력 +{healed}")
            for member_uid in battle.get("players", []) + battle.get("enemies", []):
                if member_uid in CHARACTERS:
                    CHARACTERS[member_uid].setdefault("statuses", {}).pop("찜", None)
                    touched.add(member_uid)
            lines.append("네가 이겼어: 필드의 모든 찜 제거")
        if (skill_activates and not evaded and ch.get("enemy_preset") == "놀아줄래"
                and special["base_name"] == "영원히 같이 놀자~!"
                and clash_won and not no_clash_action and target_ch is not None):
            # 첫 합 승리로 공격한 뒤, 다음 합도 이기는 동안 같은 스킬을 연속 사용합니다.
            for repeat_index in range(100):
                if is_dead(ch) or is_dead(target_ch):
                    break
                repeat_attack_modifier = clash_modifier(ch, True, found)
                if int(target_ch.setdefault("statuses", {}).get("찜", 0)) > 0:
                    repeat_attack_modifier += 3
                repeat_rounds, repeat_won = roll_decisive_clash(
                    ch["mentality"], target_ch["mentality"],
                    repeat_attack_modifier,
                    clash_modifier(target_ch, False, found),
                )
                repeat_total = repeat_rounds[-1]["attack_sum"] if repeat_rounds else 0
                repeat_enemy_total = repeat_rounds[-1]["defend_sum"] if repeat_rounds else 0
                lines.append(
                    f"영원히 같이 놀자~! 재합 {repeat_index + 1}: "
                    f"{repeat_total} 대 {repeat_enemy_total} — "
                    f"{'승리' if repeat_won else '패배'}"
                )
                if not repeat_won:
                    ch.setdefault("turn_defenses", []).append({
                        "kind": "incoming_power_reduction", "amount": -5000, "turns": 2
                    })
                    lines.append("연속 합 패배: 공격 종료, 다음 턴 받는 위력 +5000%")
                    break
                repeat_rolls, _, _ = roll_skill(
                    found, ch["mentality"], ch.setdefault("statuses", {}),
                    artifact=ch.get("artifact"),
                )
                repeat_power = (sum(repeat_rolls) + int(special.get("flat_power", 0))
                                + weapon_attack_bonus(ch, found, lines)) * 6
                repeat_damage = calculate_attack_damage(
                    repeat_power, ch, target_ch, found, lines, "영원히 같이 놀자~! 재사용"
                )
                repeat_actual = apply_damage(target_ch, repeat_damage)
                lines.append(
                    f"영원히 같이 놀자~! 재사용 {repeat_index + 1}: "
                    f"{' + '.join(map(str, repeat_rolls))} → 피해 {repeat_actual}"
                )
                apply_received_hit_passive(target_ch, lines, "영원히 같이 놀자~! 재사용", ch)
                touched.add(target_uid)
            else:
                ch.setdefault("turn_defenses", []).append({
                    "kind": "incoming_power_reduction", "amount": -5000, "turns": 2
                })
                lines.append("영원히 같이 놀자~!: 연속 사용 한도 도달")
        if skill_activates and special.get("ego_all_targets"):
            all_targets = [x for x in player_team | enemy_team if x != uid and x != target_uid and not is_dead(CHARACTERS[x])]
            lines.append(f"E.G.O 침식: 피아식별 없이 추가 대상 {len(all_targets)}명 공격")
            for extra_uid in all_targets:
                extra_target = CHARACTERS[extra_uid]
                apply_unopposed_hit(ch, extra_target, found, final_total, lines, "E.G.O 침식 광역 공격")
                if special["base_name"] == "영겁빙쇄":
                    add_keyword(extra_target, "서리", 3, lines=lines)
                elif special["base_name"] == "과의식증":
                    add_keyword(extra_target, "내면", lines=lines)
                elif special["base_name"] == "무죄부정":
                    add_keyword(extra_target, "유죄", lines=lines)
                elif special["base_name"] == "절체절명":
                    add_keyword(extra_target, "위기", lines=lines)
                touched.add(extra_uid)
        if (skill_activates and is_opponent and weapon in ("한쌍의 쐐기", "벤티쿠네오스")
                and weapon_effects_enabled(ch) and is_wedge_spear_skill(found)
                and target_ch is not None and not is_dead(target_ch)
                and final_total >= int(target_ch.get("hp", 0))):
            pierce_candidates = [
                candidate_uid for candidate_uid in other_team
                if candidate_uid not in (uid, target_uid) and not is_dead(CHARACTERS[candidate_uid])
            ]
            if pierce_candidates:
                pierce_uid = random.choice(pierce_candidates)
                if pierce_uid not in extra_target_uids:
                    extra_target_uids.append(pierce_uid)
                    special["wedge_pierce_target_uid"] = pierce_uid
                    lines.append(f"한쌍의 쐐기 [쐐기 관통]: 처치 가능한 위력 — 가중치 +1 ({CHARACTERS[pierce_uid]['name']}, 피해 50%)")
        if skill_activates and is_opponent and extra_target_uids:
            weight_results = []
            for extra_uid in extra_target_uids:
                extra_target = CHARACTERS[extra_uid]
                extra_power = max(0, final_total // 2) if extra_uid == special.get("wedge_pierce_target_uid") else final_total
                dealt = apply_unopposed_hit(ch, extra_target, found, extra_power, lines, "가중치 추가 공격")
                weight_results.append(f"{extra_target['name']} 피해 {dealt}")
                touched.add(extra_uid)
            lines.append("가중치: " + ", ".join(weight_results))

        if (weapon == "유운잔영검" and skill_activates and not evaded and is_opponent and found.get("coins")
                and target_ch is not None and not is_dead(target_ch)):
            support_skill = {
                "name": "어검 지원 공격", "base_name": "어검 지원 공격",
                "coins": 2, "value": 3, "props": ["베기"],
                "raw": "어검 지원 공격: 2코인 / 코인값 +3 [성질:베기]",
            }
            support_results, support_rate, support_omitted = roll_skill(support_skill, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
            support_power = sum(support_results) + weapon_attack_bonus(ch, support_skill, lines)
            lines.append(f"유운잔영검 지원 공격 (합 없음): {' + '.join(map(str, support_results))} / 위력 {support_power}")
            apply_unopposed_hit(ch, target_ch, support_skill, support_power, lines, "유운잔영검")

        for kind, amount in found.get("defense", {}).items():
            if amount:
                if evaded and kind == "outgoing_power_reduction" and is_opponent:
                    continue
                if kind == "outgoing_power_reduction" and is_opponent:
                    applied_to, applied_uid = target_ch, target_uid
                elif is_ally:
                    applied_to, applied_uid = target_ch, target_uid
                else:
                    applied_to, applied_uid = ch, uid
                applied_to.setdefault("turn_defenses", []).append({"kind": kind, "amount": amount, "turns": 1})
                lines.append(f"{kind}: {amount} (이번 턴)")
                touched.add(applied_uid)
        for conditional in found.get("conditional_defenses", []):
            if int(ch.setdefault("statuses", {}).get(conditional["status"], 0)) > 0:
                ch.setdefault("turn_defenses", []).append({
                    "kind": conditional["kind"], "amount": int(conditional["amount"]), "turns": 1
                })
                lines.append(f"{conditional['status']} 보유 조건: 이번 턴 받는 피해 -{conditional['amount']}")
                touched.add(uid)

        for eff in found["effects"]:
            if evaded and eff.get("target") != "본인":
                continue
            kw, pct = eff["keyword"], eff["chance"]
            if not chance_hit(pct):
                lines.append(f"{kw} 부여 실패 ({pct:g}%)")
                continue
            if eff["target"] == "본인":
                who_ch, who_uid = ch, uid
            elif target_ch is not None:
                who_ch, who_uid = target_ch, target_uid
            else:
                who_ch, who_uid = (ch, uid) if found.get("support") else (None, None)
            if who_ch is not None:
                add_keyword(who_ch, kw, int(eff.get("amount", 1)), lines=lines)
                touched.add(who_uid)
                amount_text = f" {int(eff['amount'])}" if int(eff.get("amount", 1)) != 1 else ""
                lines.append(f"{kw}{amount_text} 부여 성공 — {who_ch['name']}")

        for effect in found["stat_effects"]:
            if special["base_name"] == "휴식시간":
                continue
            if effect["stat"] == "hp" and "아군 전체 체력 +5" in found["raw"]:
                continue
            if effect["stat"] == "mentality" and "자신의 정신력 -5" in found["raw"]:
                continue
            if effect["stat"] == "hp" and int(effect["amount"]) < 0:
                actual = apply_damage(ch, -int(effect["amount"]))
                lines.append(f"{effect['label']} -{actual} → {ch['hp']}")
            elif effect["stat"] == "hp":
                healed = apply_healing(ch, effect["amount"])
                lines.append(f"{effect['label']} +{healed} → {ch['hp']}")
            else:
                ch[effect["stat"]] = clamp_mentality(ch[effect["stat"]] + effect["amount"]) if effect["stat"] == "mentality" else ch[effect["stat"]] + effect["amount"]
                lines.append(f"{effect['label']} {effect['amount']:+d} → {ch[effect['stat']]}")

        if skill_activates and not evaded and special["base_name"] == "식검사적세":
            killed_any = any(is_dead(CHARACTERS[enemy_uid]) for enemy_uid in living_enemy_uids_before)
            if not killed_any:
                living_targets = [enemy_uid for enemy_uid in other_team if not is_dead(CHARACTERS[enemy_uid])]
                if living_targets:
                    follow_uid = min(
                        living_targets,
                        key=lambda enemy_uid: int(CHARACTERS[enemy_uid].get("hp", 0)) /
                        max(1, int(CHARACTERS[enemy_uid].get("max_hp", 100)))
                    )
                    follow_target = CHARACTERS[follow_uid]
                    follow_base = load_skills().get("장검고용세")
                    if follow_base:
                        follow_skill, follow_special = prepare_effective_skill(follow_base, ch, uid, own_team)
                        if ch.get("artifact") == "제독검보(提督劒譜)":
                            revolving = max(0, int(ch.setdefault("statuses", {}).get("회(廻)", 0)))
                            follow_special["flat_power"] += revolving // 3
                            if revolving // 3:
                                follow_skill["_admiral_revolving_power_applied"] = True
                        if (ch.get("weapon") == "제독살검(提督殺劍)" and weapon_effects_enabled(ch)
                                and int(ch.setdefault("statuses", {}).get("제독일검(提督一劍)", 0)) > 0):
                            ch["statuses"].pop("제독일검(提督一劍)", None)
                            follow_skill["critical_damage_bonus_percent"] = int(follow_skill.get("critical_damage_bonus_percent", 0)) + 70
                            lines.append("제독살검 [진(眞) 장검고용세]: 제독일검 소모 — 치명타 피해량 +70% (기본 20% + 추가 50%)")
                        follow_rolls, _, _ = roll_skill(follow_skill, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
                        follow_power = sum(follow_rolls) + int(follow_special.get("flat_power", 0)) + weapon_attack_bonus(ch, follow_skill, lines)
                        lines.append(f"식검사적세 후속 장검고용세: {follow_target['name']} (주사위 {' + '.join(map(str, follow_rolls))}, 위력 {follow_power})")
                        apply_unopposed_hit(ch, follow_target, follow_skill, follow_power, lines, "장검고용세")
                        touched.add(follow_uid)
        if (skill_activates and not evaded
                and (ch.get("enemy_preset") == "낙상(落想)"
                     or (ch.get("weapon") == "제독살검(提督殺劍)" and weapon_effects_enabled(ch)))
                and target_ch is not None and is_opponent
                and clash_context is not None and clash_won and not no_clash_action
                and special["base_name"].endswith("칼춤")):
            for reuse_index in range(3):
                rolls, _, _ = roll_skill(found, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
                power = sum(rolls) + int(special.get("flat_power", 0)) + weapon_attack_bonus(ch, found, lines)
                lines.append(f"칼춤 재사용 {reuse_index + 1}/3: {' + '.join(map(str, rolls))} / 위력 {power}")
                apply_unopposed_hit(ch, target_ch, found, power, lines, "칼춤 재사용")
            touched.add(target_uid)
        if (skill_activates and not evaded and ch.get("enemy_preset") == "낙상(落想)" and target_ch is not None
                and is_opponent and (no_clash_action or clash_won)
                and special["base_name"].endswith("진전살적세-殺")
                and ch.setdefault("statuses", {}).get("기법") == "세법(勢法)"):
            rolls, _, _ = roll_skill(found, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
            power = sum(rolls) + int(special.get("flat_power", 0)) + weapon_attack_bonus(ch, found, lines)
            lines.append(f"진전살적세-殺 재사용: {' + '.join(map(str, rolls))} / 위력 {power}")
            apply_unopposed_hit(ch, target_ch, found, power, lines, "진전살적세-殺 재사용")
            touched.add(target_uid)
        grant_skill_keywords(special["base_name"], ch, None if evaded else target_ch, own_team, uid, special,
                             lines, touched, found["coins"], clash_won,
                             clash_context is not None and not no_clash_action and not found.get("no_clash", False))
        if (skill_activates and not evaded and ch.get("enemy_preset") == "그리운 얼굴의 죽음"
                and special["base_name"] == "한 그리움이 다른 그리움에게"
                and clash_context.get("kind") == "clash" and clash_won):
            for target_id in other_team:
                if target_id in CHARACTERS and not is_dead(CHARACTERS[target_id]):
                    add_keyword(CHARACTERS[target_id], "그리움", 1, lines=lines)
                    touched.add(target_id)
            clash_target_uid = clash_context.get("opponent_uid")
            clash_target = CHARACTERS.get(clash_target_uid) if clash_target_uid else None
            if clash_target is not None:
                add_keyword(clash_target, "그리움", 1, lines=lines)
                touched.add(clash_target_uid)
            lines.append("한 그리움이 다른 그리움에게: 합 승리 — 모든 적 그리움 +1, 합 상대 추가 +1")
        if (skill_activates and not evaded and ch.get("ego_state", {}).get("name") == "집행권고"
                and special["base_name"] in ("심판선고", "재판진행", "죄형집행", "사형집행")
                and target_uid):
            verdict_targets = ch["ego_state"].setdefault("verdict_targets", [])
            if target_uid not in verdict_targets:
                verdict_targets.append(target_uid)
        if skill_activates and target_ch is not None:
            for enemy_effect in found.get("enemy_effects", []):
                if evaded and enemy_effect.get("target") == "opponent":
                    continue
                if enemy_effect.get("trigger"):
                    continue
                if enemy_effect.get("target") == "self":
                    if enemy_effect.get("status"):
                        status_name = str(enemy_effect["status"])
                        status_amount = int(enemy_effect.get("amount", 1))
                        add_keyword(ch, status_name, status_amount, lines=lines)
                        lines.append(f"{found['name']}: {ch['name']} {status_name} +{status_amount}")
                    if enemy_effect.get("next_turn_status"):
                        next_name = str(enemy_effect["next_turn_status"])
                        next_amount = int(enemy_effect.get("amount", 1))
                        ch.setdefault("weapon_state", {}).setdefault("next_turn_statuses", []).append(
                            {"name": next_name, "amount": next_amount}
                        )
                        lines.append(f"{found['name']}: 다음 턴 {next_name} +{next_amount} 예약")
                    if enemy_effect.get("shield") is not None:
                        shield_gain = max(0, int(enemy_effect.get("shield", 0)))
                        ch["shield"] = max(0, int(ch.get("shield", 0))) + shield_gain
                        lines.append(f"{found['name']}: 보호막 +{shield_gain} (현재 {ch['shield']})")
                    touched.add(uid)
                elif enemy_effect.get("target") == "opponent":
                    if enemy_effect.get("status"):
                        status_name = str(enemy_effect["status"])
                        status_amount = int(enemy_effect.get("amount", 1))
                        add_keyword(target_ch, status_name, status_amount, lines=lines)
                        lines.append(f"{found['name']}: {target_ch['name']} {status_name} +{status_amount}")
                    elif enemy_effect.get("stat") == "mentality":
                        amount = int(enemy_effect.get("amount", 0))
                        if amount < 0:
                            actual = apply_mental_damage(target_ch, -amount, lines, found["name"])
                            lines.append(f"{found['name']}: {target_ch['name']} 정신력 -{actual}")
                        else:
                            before = int(target_ch.get("mentality", 0))
                            target_ch["mentality"] = clamp_mentality(before + amount)
                            lines.append(f"{found['name']}: {target_ch['name']} 정신력 +{target_ch['mentality'] - before}")
                    touched.add(target_uid)
        if skill_activates and target_ch is not None:
            chemistry_name = special.get("base_name", "")
            target_statuses = target_ch.setdefault("statuses", {})
            if ch.get("enemy_preset") == "케미컬":
                if chemistry_name == "O" and int(target_statuses.get("화상", 0)) > 0:
                    gained = add_keyword(target_ch, "화상", 1)
                    lines.append(f"케미컬 O: 화상 보유 대상 — 화상 +{gained}")
                if chemistry_name in ("Na", "CH4"):
                    burn_amount = 4 if chemistry_name == "Na" else 6
                    gained = add_keyword(target_ch, "화상", burn_amount)
                    lines.append(f"케미컬 {chemistry_name}: 화상 +{gained}")
                    burn_damage = trigger_burn_once(ch, target_ch, lines, f"케미컬 {chemistry_name}")
                    if burn_damage:
                        lines.append(f"화상 발동 피해 {burn_damage}")
                if chemistry_name == "CO2":
                    breath = min(3, max(0, int(target_statuses.get("호흡", 0))))
                    burn = min(1, max(0, int(target_statuses.get("화상", 0))))
                    for key, amount in (("호흡", breath), ("화상", burn)):
                        if amount:
                            target_statuses[key] -= amount
                            if target_statuses[key] <= 0:
                                target_statuses.pop(key, None)
                    lines.append(f"CO2: 호흡 -{breath}, 화상 -{burn}")
                if chemistry_name == "H2O":
                    healed_target = apply_healing(target_ch, 10)
                    before_burn = max(0, int(target_statuses.get("화상", 0)))
                    removed_burn = min(5, before_burn)
                    if removed_burn:
                        target_statuses["화상"] -= removed_burn
                        if target_statuses["화상"] <= 0:
                            target_statuses.pop("화상", None)
                    lines.append(f"H2O: 대상 체력 +{healed_target}, 화상 -{removed_burn}")
                    if int(ch.setdefault("weapon_state", {}).get("케미컬_이번턴_Na", 0)) == int(battle.get("round", 1)):
                        extra = apply_damage(target_ch, 100)
                        burn_gain = add_keyword(target_ch, "화상", 7)
                        lines.append(f"H2O [Na 반응]: 추가 피해 {extra}, 화상 +{burn_gain}")
            if equipped_ego_gift_is(ch, "NaCl"):
                gained = add_keyword(target_ch, "소금", 3)
                lines.append(f"NaCl [염류]: 대상 소금 +{gained}")
        grudge = int(ch.setdefault("statuses", {}).get("원한", 0))
        if grudge and found["coins"]:
            heal = found["coins"] * (2 if 골단 else 1) * grudge
            healed = apply_healing(ch, heal)
            lines.append(f"원한: 체력 +{healed}")
        if has_equipped_gear(ch, "카두세우스") and found["name"] == "Furioso-Replica":
            ch.setdefault("weapon_state", {})["directive_count"] = 0
    elif not skill_activates:
        final_total = 0

    if (ch.get("artifact") == "제독검보(提督劒譜)"
            and clash_context is not None and not no_clash_action
            and not found.get("no_clash", False)
            and special.get("admiral_blade_skill")):
        clash_rounds_for_admiral = clash_context.get("rounds", [])
        draw_occurred = any(
            int(round_result.get("attack_sum", 0)) == int(round_result.get("defend_sum", 0))
            for round_result in clash_rounds_for_admiral
        )
        if clash_won or draw_occurred:
            gained = self_kw("심검합일(心劍合一)", 1)
            lines.append(f"제독검술: 합 무승부/승리 — 심검합일 +{gained}")

    # 검 든 소녀/소년 처치 시 한 아이의 기억 파편을 10% 확률로 획득합니다.
    if skill_activates and uid in player_team:
        for defeated_uid in living_enemy_uids_before:
            defeated = CHARACTERS[defeated_uid]
            if is_dead(defeated) and defeated.get("name") in ("검 든 소녀", "검 든 소년") and chance_hit(10):
                currency_inventory = ch.setdefault("currencies", {})
                currency_inventory["한 아이의 기억 파편"] = int(currency_inventory.get("한 아이의 기억 파편", 0)) + 1
                lines.append("드롭 (10%): 한 아이의 기억 파편 ×1 — {} 처치".format(defeated["name"]))
            if is_dead(defeated) and chance_hit(3):
                inventory = ch.setdefault("equipment_inventory", {})
                inventory["저주의 부적"] = int(inventory.get("저주의 부적", 0)) + 1
                discovered = ch.setdefault("crafted_recipes", [])
                if "부적인형" not in discovered:
                    discovered.append("부적인형")
                previous_artifact = ch.get("artifact")
                # 저주의 부적은 아티팩트 슬롯만 교체하며, 무기와 방어구는 건드리지 않습니다.
                equip_character_item(ch, "artifact", "저주의 부적")
                replaced = f"기존 아티팩트 {previous_artifact} 반환 후 " if previous_artifact and previous_artifact != "저주의 부적" else ""
                lines.append(f"저주의 부적 드롭 (3%): {replaced}저주의 부적 자동 장착")

    if skill_activates and ch.get("enemy_preset") == "지난 날의 침낭" and special["base_name"] in ("고통스런 숨소리", "고통 함께하기"):
        if clash_context.get("kind") == "clash" and not clash_context.get("won", False):
            before_breath = max(0, int(ch.setdefault("statuses", {}).get("호흡", 0)))
            after_breath = before_breath // 2
            if after_breath:
                ch["statuses"]["호흡"] = after_breath
            else:
                ch["statuses"].pop("호흡", None)
            lines.append(f"{special['base_name']}: 합 패배 — 호흡 {before_breath} → {after_breath}")
        before_breath = max(0, int(ch.setdefault("statuses", {}).get("호흡", 0)))
        after_breath = before_breath // 2
        if after_breath:
            ch["statuses"]["호흡"] = after_breath
        else:
            ch["statuses"].pop("호흡", None)
        lines.append(f"{special['base_name']}: 공격 종료 — 호흡 {before_breath} → {after_breath}")

    chemistry_mental = int(action.get("_chemistry_mentality", 0))
    if skill_activates and chemistry_mental:
        before_mental = int(ch.get("mentality", 0))
        ch["mentality"] = clamp_mentality(before_mental + chemistry_mental)
        lines.append(f"화학실험: 정신력 +{ch['mentality'] - before_mental}")
    embed = discord.Embed(title=f"{ch['name']} — {found['name']}",
        description=f"# 최종 위력 {final_total}" if found["coins"] or "합값으로 계산" in found["raw"] else "### 효과 발동",
        color=discord.Color.orange() if clash_won else discord.Color.dark_grey())
    if found["coins"]:
        embed.add_field(name="위력 코인", value=f"{found['coins']}코인 / 코인값 {found['value'] + int(found.get('artifact_coin_bonus', 0)) + int(found.get('attack_value_bonus', 0)) + skill_group_power_bonus(found, ch['statuses']):+d}", inline=True)
        embed.add_field(name="정신력", value=f"{ch['mentality']:+d}", inline=True)
        embed.add_field(name="최댓값 출현 확률", value=f"{rate}%", inline=True)
        embed.add_field(name="개별 주사위", value=" · ".join(map(str, results)) if results else "합 패배로 발동하지 않음", inline=False)
        embed.add_field(name="최종 위력", value=str(final_total), inline=True)
    if found["props"]:
        embed.add_field(name="성질", value=" / ".join(found["props"]), inline=True)
    embed.add_field(name="코스트", value=f"-{found['cost']} → 남은 코스트 {ch['cost']}", inline=True)
    if target_ch:
        embed.add_field(name="지정 대상", value=target_ch["name"], inline=True)
    if skill_activates and found.get("coins", 0) > 0 and target_uid in other_team and ch.get("weapon") == "천살성도-아라야시키" and weapon_effects_enabled(ch) and not has_named_gear(ch, "렌케츠엔"):
        _, wielder_uid, own_team, _ = fate_team(ch)
        allies = [
            (ally_uid, CHARACTERS[ally_uid])
            for ally_uid in own_team
            if ally_uid != wielder_uid and ally_uid in CHARACTERS and not is_dead(CHARACTERS[ally_uid])
        ]
        if allies:
            for ally_uid, ally in allies:
                if is_dead(ally):
                    continue
                before_hp = int(ally.get("hp", 0))
                actual_cost = apply_damage(ally, before_hp)
                touched.add(ally_uid)
                lines.append(f"천살: 아군 {ally['name']} 체력 -{actual_cost} (현재 {ally['hp']})")
        else:
            lines.append("천살: 피해를 받을 아군이 없어 발동 대상 없음")
    if lines:
        embed.add_field(name="처리 결과", value=clip("\n".join(lines)), inline=False)
    if found["keyword_defs"]:
        embed.add_field(name="키워드 설명", value=clip("\n".join(f"**{k}**: {v}" for k, v in found["keyword_defs"].items())), inline=False)
    if found["notes"]:
        embed.add_field(name="추가 조건", value=clip("\n".join(f"• {n}" for n in found["notes"])), inline=False)
    return embed, touched


def battle_team_health_text(team: list[str]) -> str:
    entries = []
    for uid in team:
        ch = CHARACTERS.get(uid)
        if not ch:
            continue
        hp = max(0, int(ch.get("hp", 0)))
        max_hp = max(1, int(ch.get("max_hp", 100)))
        mentality = int(ch.get("mentality", 0))
        cost = int(ch.get("cost", 0))
        stagger_line = flow_line_threshold(ch)
        stagger_percent = min(100, 50 + max(0, int(ch.setdefault("statuses", {}).get("흐트선 당김", 0))))
        stagger_state = " · 흐트러짐선 도달" if hp <= stagger_line and not is_dead(ch) else ""
        state = " (전투불능)" if is_dead(ch) else ""
        entries.append(
            f"**{ch.get('name', uid)}**  **체력 {hp}/{max_hp}**"
            f"\n흐트선 {stagger_line:g}/{max_hp} ({stagger_percent}%)"
            f"{stagger_state} · 정신력 {mentality:+d} · 코스트 {cost}{state}"
        )
    return "\n".join(entries) if entries else "참가자 없음"


@bot.tree.command(name="턴진행", description="양 팀의 예약 스킬을 순서대로 합쳐 처리합니다.")
@app_commands.default_permissions(administrator=True)
async def progress_turn(interaction: discord.Interaction):
    if not is_server_admin(interaction):
        await reply_error(interaction, "이 명령어는 서버 관리자만 사용할 수 있습니다.")
        return

    key, battle = find_battle_for_interaction(interaction)
    if not battle:
        # 업데이트 전 버전에서 서버 ID를 키로 저장한 진행 중 전투는 첫 턴 진행 때 스레드로 옮깁니다.
        legacy_key = str(interaction.guild_id or interaction.channel_id)
        legacy_battle = ACTIVE_BATTLES.get(legacy_key)
        if legacy_battle and not legacy_battle.get("thread_id"):
            parent_channel = interaction.channel.parent if isinstance(interaction.channel, discord.Thread) else interaction.channel
            if parent_channel is not None and hasattr(parent_channel, "create_thread"):
                legacy_players = legacy_battle.get("players", [])
                label = " · ".join(CHARACTERS[uid].get("name", uid) for uid in legacy_players[:3] if uid in CHARACTERS) or "기존 전투"
                starter = None
                try:
                    starter = await parent_channel.send(f"⚔️ **전투 로그 — {label}**\n기존 전투 로그를 이 스레드에서 이어갑니다.")
                    thread = await parent_channel.create_thread(
                        name=f"전투 - {label}"[:100], message=starter, auto_archive_duration=1440
                    )
                    await thread.send("기존 전투를 이어서 진행합니다. 이후 전투 로그는 이 스레드에만 기록됩니다.")
                    ACTIVE_BATTLES.pop(legacy_key, None)
                    legacy_battle["thread_id"] = int(thread.id)
                    legacy_battle["parent_channel_id"] = int(parent_channel.id)
                    legacy_battle["guild_id"] = int(interaction.guild_id) if interaction.guild_id else None
                    key = str(thread.id)
                    battle = legacy_battle
                    ACTIVE_BATTLES[key] = battle
                    save_characters()
                except (discord.HTTPException, discord.Forbidden):
                    if starter is not None:
                        try:
                            await starter.delete()
                        except discord.HTTPException:
                            pass
                    battle = None
        if not battle:
            await reply_error(interaction, "이 스레드에서 진행 중인 전투가 없습니다. 각 전투의 스레드에서 `/턴진행`을 실행하세요.")
            return

    queues = battle["queues"]
    players, enemies = battle["players"], battle["enemies"]
    # 적 프리셋의 자동 행동을 플레이어 예약 행동과 함께 이번 턴 큐에 넣습니다.
    enemy_ai = battle.get("enemy_ai") or {}
    if not isinstance(enemy_ai, dict):
        enemy_ai = {}
    enemy_presets = load_enemy_presets()
    # 응룡의 매화침 패시브: 2턴마다 매화침 키워드를 1 획득합니다.
    # 소환수(매화침 적)는 이 패시브에서 생성하지 않으며, 낙침의 합 승리 발동에서만 생성합니다.
    if int(battle.get("round", 1)) % 2 == 0:
        for dragon_uid in enemies:
            dragon = CHARACTERS.get(dragon_uid)
            if not dragon or is_dead(dragon) or dragon.get("enemy_preset") != "응룡":
                continue
            gained = add_keyword(dragon, "매화침", 1, cap=10)
            if gained:
                battle.setdefault("ai_setup_lines", []).append(
                    f"{dragon.get('name', '응룡')}: 매화침 키워드 +{gained}"
                )
    for enemy_uid, ai in enemy_ai.items():
        enemy = CHARACTERS.get(enemy_uid)
        if not enemy or is_dead(enemy) or queues.get(enemy_uid):
            continue
        opposing_team = enemies if enemy_uid in players else players
        # 저장된 전투 데이터의 AI 항목이 null/비정상이어도 턴 진행은 계속한다.
        if not isinstance(ai, dict):
            ai = {}
        preset = enemy_presets.get(ai.get("preset")) or {}
        if not isinstance(preset, dict):
            preset = {}
        skills = load_skills()
        pattern = preset.get("pattern", [])
        boss_lines = prepare_naksang_turn(enemy_uid, battle)
        if boss_lines:
            battle.setdefault("ai_setup_lines", []).extend(f"{enemy['name']}: {x}" for x in boss_lines)
        planned = []
        if enemy.get("enemy_preset") == "현상소":
            source_candidates = []
            for player_uid in players:
                source_ch = CHARACTERS.get(player_uid)
                if not source_ch or is_dead(source_ch):
                    continue
                for source_skill_name in available_character_skills(source_ch) + list(source_ch.get("temporary_skills", [])):
                    source_skill = skills.get(source_skill_name)
                    if source_skill:
                        source_candidates.append((source_ch, source_skill_name, source_skill))
            if source_candidates:
                source_ch, source_skill_name, source_skill = random.choice(source_candidates)
                copied_name = f"현상소 - 촬영: {source_skill_name}"
                copied_skill = copy.deepcopy(source_skill)
                # 파싱된 스킬 내부 이름은 원본 그대로 둬야 스킬 고유 기믹도 함께 작동합니다.
                copied_skill["name"] = source_skill_name
                copied_skill["base_name"] = source_skill.get("base_name", source_skill_name)
                # 촬영은 스킬을 복제해 발동하는 효과이므로 원본 스킬 코스트를 지불하지 않습니다.
                copied_skill["cost"] = 0
                copied_skill["raw"] = str(source_skill.get("raw", ""))
                enemy.setdefault("weapon_state", {})["현상소_촬영스킬"] = copied_skill
                enemy["weapon_state"]["현상소_촬영스킬명"] = copied_name
                skills[copied_name] = copied_skill
                enemy["skills"] = [copied_name]
                planned = [copied_name]
                battle.setdefault("ai_setup_lines", []).append(
                    f"현상소: {source_ch.get('name', '플레이어')}의 {source_skill_name} 촬영"
                )
        aryan_forced = enemy.setdefault("weapon_state", {}).pop("아르얀로드_강제행동", None)
        forced = enemy.setdefault("weapon_state", {}).pop("낙상_강제행동", None)
        extra_forced = enemy.setdefault("weapon_state", {}).pop("낙상_추가행동", None)
        if aryan_forced:
            planned = [aryan_forced]
        elif enemy.get("enemy_preset") == "고치의 과거" and enemy.setdefault("weapon_state", {}).pop("고치의 과거_나생회귀_대기", False):
            planned = ["고치의 과거 - 나생-회귀"]
            enemy["cost"] = max(10, int(enemy.get("cost", 0)))
        elif forced:
            planned = [forced] + ([extra_forced] if extra_forced else [])
            if forced.endswith("공간참 - 진(眞) 장검고용세"):
                enemy["cost"] = 20
            elif forced.endswith("개안시세(開眼示世)"):
                enemy["cost"] = max(10, int(enemy.get("cost", 0)))
            elif forced.endswith("제독검류 패검(佩劍)") and extra_forced:
                enemy["cost"] = max(16, int(enemy.get("cost", 0)))
            elif forced.endswith("제독검류 패검(佩劍)"):
                enemy["cost"] = max(6, int(enemy.get("cost", 0)))
            elif forced.endswith("칼춤"):
                enemy["cost"] = max(10, int(enemy.get("cost", 0)))
        elif pattern:
            # 패턴은 턴별 행동 목록이며, 4턴 이후에는 처음부터 반복합니다.
            turn_actions = pattern[(int(battle.get("round", 1)) - 1) % len(pattern)]
            for skill_name, count in turn_actions:
                planned.extend([skill_name] * int(count))
            if enemy.get("enemy_preset") == "지혜의 뱀":
                total_fruit = sum(max(0, int(CHARACTERS[x].setdefault("statuses", {}).get("첫 죄의 과실", 0))) for x in players + enemies if x in CHARACTERS)
                selected = preset.get("alternate_pattern", []) if total_fruit >= 6 else pattern
                if selected:
                    actions = selected[(int(battle.get("round", 1)) - 1) % len(selected)]
                    planned = [name for name, count in actions for _ in range(int(count))]
            if (enemy.get("enemy_preset") == "소지 아비 마리"
                    and (int(enemy.setdefault("statuses", {}).get("잔", 0)) > 0
                         or int(enemy.setdefault("statuses", {}).get("극", 0)) > 0)):
                planned.append("소지 아비 마리 - 공간참")
            if enemy.get("enemy_preset") == "응룡":
                phase = int(enemy.setdefault("weapon_state", {}).get("응룡_phase", 1))
                phase_pattern = preset.get("phase2_pattern", []) if phase >= 2 else pattern
                if phase_pattern:
                    phase_round = max(1, int(battle.get("round", 1)) - int(enemy.setdefault("weapon_state", {}).get("응룡_phase_start_round", 0))) if phase >= 2 else int(battle.get("round", 1))
                    turn_actions = phase_pattern[(phase_round - 1) % len(phase_pattern)]
                    planned = [skill_name for skill_name, count in turn_actions for _ in range(int(count))]
                maehwa_uid = next((member_uid for member_uid in opposing_team if member_uid in CHARACTERS and str(CHARACTERS[member_uid].get("enemy_preset", "")).endswith("매화침") and not is_dead(CHARACTERS[member_uid])), None)
                if maehwa_uid:
                    planned.append("응룡 - 낙뢰")
        elif not planned:
            budget = max(0, int(enemy.get("cost", 0)))
            candidates = [
                name for name in enemy.get("skills", [])
                if name in skills and effective_skill_cost(enemy, skills[name]) <= budget
            ]
            random.shuffle(candidates)
            # 한 턴에 최대 3개 행동. 지정된 반복 가능 기술만 중복 선택합니다.
            while candidates and len(planned) < 3:
                affordable = [name for name in candidates
                              if effective_skill_cost(enemy, skills[name]) <= budget]
                if not affordable:
                    break
                chosen = random.choice(affordable)
                planned.append(chosen)
                budget -= effective_skill_cost(enemy, skills[chosen])
                if not skills[chosen].get("repeatable"):
                    candidates.remove(chosen)
        if enemy.get("enemy_preset") == "놀아줄래":
            kids_alive = any(CHARACTERS.get(member_uid)
                and str(CHARACTERS[member_uid].get("enemy_preset", "")).startswith("놀아줄래 - ")
                and not is_dead(CHARACTERS[member_uid]) for member_uid in enemies)
            if not kids_alive or enemy.setdefault("weapon_state", {}).pop("toy_repeat_next_turn", False):
                planned = ["영원히 같이 놀자~!"]
        if enemy.get("enemy_preset") == "붉은 두건의 용병":
            if int(enemy.setdefault("statuses", {}).get("분노", 0)) >= 5:
                planned.extend(["붉은 두건의 용병 - 광분"] * (int(enemy["statuses"]["분노"]) // 5))
            if int(enemy.setdefault("statuses", {}).get("갈 곳 잃은 분노", 0)) > 0:
                planned.extend(["붉은 두건의 용병 - 망설임 없는 일격"] * 2)
        if enemy.get("enemy_preset") == "커다랗고 나쁠 늑대" and int(enemy.get("hp", 0)) * 2 < int(enemy.get("max_hp", 1100)):
            planned.append("커다랗고 나쁠 늑대 - 포효")
        if enemy.get("enemy_preset") == "그리운 얼굴의 죽음":
            opposing_for_reunion = players if enemy_uid in enemies else enemies
            if any(x in CHARACTERS and not is_dead(CHARACTERS[x]) and int(CHARACTERS[x].setdefault("statuses", {}).get("그리움", 0)) >= 10 for x in opposing_for_reunion):
                planned = ["그리운 얼굴의 죽음 - 재회"]
        chemistry_actions = None
        if enemy.get("enemy_preset") == "케미컬":
            source = [str(name).split(" - ", 1)[-1] for name in planned]
            chemistry_actions = []
            reactions = {
                ("C", "O"): ("CO2", 2, 3), ("C", "H"): ("CH4", 3, 3),
                ("H", "O"): ("OH", 2, 0), ("H", "Cl"): ("HCl", 4, 3),
                ("O", "O"): ("O3", 3, 3), ("N", "H"): ("NH4", 2, 3),
                ("N", "O"): ("NO3", 1, 0), ("Na", "Cl"): ("NaCl", 2, 0),
            }
            i = 0
            while i < len(source):
                current = source[i]
                nxt = source[i + 1] if i + 1 < len(source) else None
                if current == "H" and nxt == "N" and i + 2 < len(source) and source[i + 2] == "O":
                    chemistry_actions.append({"skill":"케미컬 - HNO3","bonus":1,"mental":0}); i += 3; continue
                if current == "N" and nxt == "O" and i + 2 < len(source) and source[i + 2] == "H":
                    chemistry_actions.append({"skill":"케미컬 - HNO3","bonus":1,"mental":0}); i += 3; continue
                if current == "OH" and nxt == "Na":
                    chemistry_actions.append({"skill":"케미컬 - NaOH","bonus":4,"mental":3}); i += 2; continue
                if current == "Na" and nxt == "OH":
                    chemistry_actions.append({"skill":"케미컬 - NaOH","bonus":4,"mental":3}); i += 2; continue
                if current == "OH" and nxt == "H":
                    chemistry_actions.append({"skill":"케미컬 - H2O","bonus":1,"mental":0}); i += 2; continue
                if current == "NO3" and (i > 0 and source[i-1] == "H" or nxt == "H"):
                    chemistry_actions.append({"skill":"케미컬 - HNO3","bonus":0,"mental":0})
                    i += 2 if nxt == "H" else 1
                    continue
                reaction = reactions.get((current, nxt))
                if reaction:
                    product, bonus, mental = reaction
                    chemistry_actions.append({"skill":f"케미컬 - {product}","bonus":bonus,"mental":mental})
                    i += 2
                    continue
                chemistry_actions.append({"skill":f"케미컬 - {current}","bonus":0,"mental":0})
                i += 1
            planned = [entry["skill"] for entry in chemistry_actions]
            if any(name.endswith(("Na","NaOH","NaCl")) for name in planned):
                enemy.setdefault("weapon_state", {})["케미컬_이번턴_Na"] = int(battle.get("round", 1))
        exclusive_planned = next(
            (name for name in planned if name in EXCLUSIVE_CURRENT_COST_SKILLS),
            None,
        )
        if exclusive_planned:
            planned = [exclusive_planned]
        for planned_index, skill_name in enumerate(planned):
            skill = skills.get(skill_name)
            if not skill:
                continue
            cost = effective_skill_cost(enemy, skill)
            if int(enemy.get("cost", 0)) < cost:
                continue
            opposing_team = enemies if enemy_uid in players else players
            living_targets = [uid for uid in opposing_team if not is_dead(CHARACTERS[uid])]
            if enemy.get("enemy_preset") == "지혜의 뱀":
                charmed_targets = [target_uid for target_uid in living_targets if int(CHARACTERS[target_uid].setdefault("statuses", {}).get("유혹", 0)) > 0]
                if charmed_targets:
                    living_targets = charmed_targets
            if enemy.get("enemy_preset") == "그리운 얼굴의 죽음" and skill_name.endswith("한 그리움이 다른 그리움에게"):
                living_targets = [target_uid for target_uid in living_targets if int(CHARACTERS[target_uid].setdefault("statuses", {}).get("그리움", 0)) >= 4]
            if not living_targets:
                break
            if enemy.get("enemy_preset") == "응룡" and skill_name == "응룡 - 낙뢰":
                target_uid = next((member_uid for member_uid in enemies if member_uid in CHARACTERS and str(CHARACTERS[member_uid].get("enemy_preset", "")).endswith("매화침") and not is_dead(CHARACTERS[member_uid])), None)
                if target_uid is None:
                    continue
            else:
                dynamic_target_skill = (
                    enemy.get("enemy_preset") == "지혜의 뱀"
                    and skill_name.endswith("어리석구나")
                )
                if enemy.get("enemy_preset") == "지난 날의 침낭" and skill_name.endswith("그건…내꺼야!"):
                    target_uid = max(living_targets, key=lambda x: int(CHARACTERS[x].setdefault("statuses", {}).get("호흡", 0)))
                else:
                    target_uid = random.choice(living_targets) if int(skill.get("coins", 0)) > 0 or dynamic_target_skill else None
            enemy["cost"] -= cost
            if int(skill.get("coins", 0)) == 0 and any(
                int(amount) > 0 for amount in skill.get("defense", {}).values()
            ):
                for kind, amount in skill.get("defense", {}).items():
                    if int(amount) > 0:
                        enemy.setdefault("turn_defenses", []).append({
                            "kind": kind, "amount": int(amount), "turns": 1,
                        })
                battle.setdefault("ai_setup_lines", []).append(
                    f"{enemy['name']} — {skill_name}: 방어/반격 효과 준비"
                )
                continue
            chemistry_meta = chemistry_actions[planned_index] if enemy.get("enemy_preset") == "케미컬" and chemistry_actions else {}
            queues.setdefault(enemy_uid, []).append({
                "skill": skill_name, "target_uid": target_uid, "enemy_ai": True,
                "_chemistry_clash_bonus": int(chemistry_meta.get("bonus", 0)),
                "_chemistry_mentality": int(chemistry_meta.get("mental", 0)),
            })
    for participant_uid in players + enemies:
        participant = CHARACTERS[participant_uid]
        if int(participant.setdefault("statuses", {}).get("식사", 0)) > 0:
            if queues.get(participant_uid):
                queues[participant_uid].clear()
                battle.setdefault("ai_setup_lines", []).append(f"{participant['name']}: 식사 상태 — 이번 턴 행동 불가")
        state = participant.setdefault("weapon_state", {})
        if state.pop("staggered_next_turn", False):
            state["staggered_this_turn"] = True
    forced_corrosion = []
    ego_corrosion_turn_uids = set()
    for participant_uid in players + enemies:
        participant = CHARACTERS[participant_uid]
        if participant.get("ego_corrosion_pending"):
            ego_name = participant.get("ego_awakened_name")
            corrosion_skill = EGO_CORROSION_LINES.get(ego_name)
            if corrosion_skill:
                corrosion_name = parse_skill(corrosion_skill)["name"]
                # 침식 턴에는 기존 예약 행동을 모두 버리고 침식 스킬 하나만 실행합니다.
                queues[participant_uid] = [{
                    "skill": corrosion_name,
                    "target_uid": None,
                    "forced_ego_corrosion": True,
                }]
                participant["ego_corrosion_pending"] = False
                ego_corrosion_turn_uids.add(participant_uid)
                forced_corrosion.append(participant["name"])
    # 쐐기 창날의 창의 격돌: 원호방어 보유자는 격돌을 자동 예약합니다.
    for participant_uid in players + enemies:
        participant = CHARACTERS.get(participant_uid)
        if not participant:
            continue
        queue = queues.setdefault(participant_uid, [])
        if (participant.get("artifact") == "쐐기 창날"
                and weapon_effects_enabled(participant)
                and int(participant.setdefault("statuses", {}).get("원호방어", 0)) > 0
                and not any(action.get("forced_ego_corrosion") for action in queue)):
            if not any(action.get("skill") == "격돌" for action in queue):
                queue.insert(0, {"skill": "격돌", "target_uid": None, "wedge_auto_clash": True})
        queue.sort(key=lambda action: 0 if action.get("skill") == "격돌" else 1)
    if not any(queues.values()):
        await reply_error(interaction, "예약된 스킬이 없습니다. `/스킬사용`으로 먼저 예약하세요.")
        return

    # 지령 스킬이 예약 큐 어디에 있든, 이번 턴의 다른 스킬 사용으로 카르마를 얻지 않습니다.
    for participant_uid in players + enemies:
        state = CHARACTERS[participant_uid].setdefault("weapon_state", {})
        marked_skill = state.get("directive_marked_skill")
        state["directive_skill_reserved_this_turn"] = bool(
            marked_skill
            and any(action.get("skill") == marked_skill for action in queues.get(participant_uid, []))
        )

    for player_uid in players:
        player = CHARACTERS.get(player_uid)
        if not player:
            continue
        if int(player.setdefault("statuses", {}).get("유혹", 0)) > 0:
            for queued_action in queues.get(player_uid, []):
                queued_action["_temptation_convert"] = chance_hit(66)
    await interaction.response.defer()
    actions = []
    p_cursor = battle.get("player_cursor", 0)
    e_cursor = battle.get("enemy_cursor", 0)
    paired_actions = []
    # 행동 순서와 합 상대만 먼저 확정하고, 실제 주사위/합 판정은 결과창을 띄운 뒤 수행합니다.
    while True:
        # 플레이어 행동을 먼저 꺼낸 뒤, 지정 대상이 있으면 그 적을 우선 선택합니다.
        p_uid, p_cursor = next_actor(players, queues, p_cursor)
        if p_uid is None:
            break
        p_action = queues[p_uid].pop(0)

        requested_enemy_uid = p_action.get("target_uid")
        requested_skill = p_action.get("target_skill_name")
        e_action = None
        e_uid = None

        if requested_enemy_uid in enemies:
            # 적 캐릭터를 지정했다면 다른 적의 행동 큐를 절대 가져오지 않습니다.
            enemy_queue = queues.get(requested_enemy_uid, [])
            match_index = next(
                (i for i, queued in enumerate(enemy_queue) if queued.get("skill") == "격돌"),
                None,
            )
            if match_index is None:
                match_index = next(
                    (
                        i for i, queued in enumerate(enemy_queue)
                        if queued.get("skill")
                        and (not requested_skill or queued.get("skill") == requested_skill)
                    ),
                    None,
                )
            if match_index is not None:
                e_uid = requested_enemy_uid
                e_action = enemy_queue.pop(match_index)
            else:
                # 지정한 스킬이 이번 턴 실제 행동 큐에 없으면 보유 적을 대상으로 일방 공격합니다.
                # 다른 적의 행동이나 같은 적의 다른 스킬을 대신 합에 끌어오지 않습니다.
                paired_actions.append((p_uid, p_action, {
                    "kind": "unopposed",
                    "opponent_uid": requested_enemy_uid,
                    "opponent_skill_name": requested_skill,
                    "rounds": [],
                    "won": False,
                    "no_clash": True,
                }))
                continue
        else:
            # 대상을 지정하지 않은 행동만 기존 적 행동 순서에 따라 상대를 배정합니다.
            e_uid, e_cursor = next_actor(enemies, queues, e_cursor)
            if e_uid is not None:
                e_action = queues[e_uid].pop(0)

        if e_uid is None or e_action is None:
            # 상대 행동이 남아 있지 않아도 플레이어가 지정한 대상은 유지합니다.
            paired_actions.append((p_uid, p_action, {
                "kind": "unopposed",
                "opponent_uid": requested_enemy_uid,
                "rounds": [],
                "won": False,
                "no_clash": True,
            }))
            continue

        # 지혜의 뱀은 예약한 목표를 실제 합 상대와 공격 대상으로 유지합니다.
        if (requested_enemy_uid not in enemies
                and CHARACTERS.get(e_uid, {}).get("enemy_preset") == "지혜의 뱀"):
            preferred_uid = e_action.get("target_uid")
            if preferred_uid in players and preferred_uid != p_uid:
                if preferred_uid not in CHARACTERS or is_dead(CHARACTERS[preferred_uid]):
                    preferred_candidates = [x for x in players if x in CHARACTERS and not is_dead(CHARACTERS[x])]
                    charmed_candidates = [x for x in preferred_candidates if int(CHARACTERS[x].setdefault("statuses", {}).get("유혹", 0)) > 0]
                    if charmed_candidates:
                        preferred_candidates = charmed_candidates
                    preferred_uid = random.choice(preferred_candidates) if preferred_candidates else None
                preferred_queue = queues.get(preferred_uid, []) if preferred_uid else []
                preferred_action = preferred_queue[0] if preferred_queue else None
                can_use_preferred_action = (
                    preferred_action is not None
                    and preferred_action.get("target_uid") in (None, e_uid)
                )
                if can_use_preferred_action:
                    queues[p_uid].insert(0, p_action)
                    p_uid = preferred_uid
                    p_action = queues[p_uid].pop(0)
                else:
                    queues[p_uid].insert(0, p_action)
                    paired_actions.append((e_uid, e_action, {
                        "kind": "unopposed",
                        "opponent_uid": preferred_uid,
                        "rounds": [],
                        "won": False,
                        "no_clash": True,
                    }))
                    continue

        if (CHARACTERS.get(e_uid, {}).get("enemy_preset") == "지난 날의 침낭"
                and str(e_action.get("skill", "")).endswith("그건…내꺼야!")):
            preferred_uid = e_action.get("target_uid")
            if preferred_uid in players and preferred_uid != p_uid:
                preferred_queue = queues.get(preferred_uid, [])
                preferred_action = preferred_queue[0] if preferred_queue else None
                can_use_preferred_action = (
                    preferred_action is not None
                    and preferred_action.get("target_uid") in (None, e_uid)
                )
                if can_use_preferred_action:
                    queues[p_uid].insert(0, p_action)
                    p_uid = preferred_uid
                    p_action = queues[p_uid].pop(0)
                else:
                    queues[p_uid].insert(0, p_action)
                    paired_actions.append((e_uid, e_action, {
                        "kind": "unopposed",
                        "opponent_uid": preferred_uid,
                        "rounds": [],
                        "won": False,
                        "no_clash": True,
                    }))
                    continue

        p_skill = battle_skill_for_action(p_uid, p_action)
        e_skill = battle_skill_for_action(e_uid, e_action)
        if p_action.get("_temptation_convert") and p_skill:
            p_skill["no_clash"] = True
        if e_action.get("_temptation_convert") and e_skill:
            e_skill["no_clash"] = True
        p_character = CHARACTERS[p_uid]
        e_character = CHARACTERS[e_uid]
        if p_character.get("enemy_preset") == "지혜의 뱀" and p_skill and p_skill.get("name", "").endswith("어리석구나"):
            target_id = p_action.get("target_uid") or e_uid
            p_skill["coins"] = max(0, int(CHARACTERS.get(target_id, {}).setdefault("statuses", {}).get("죄", 0)) // 2) if target_id in CHARACTERS else 0
        if e_character.get("enemy_preset") == "지혜의 뱀" and e_skill and e_skill.get("name", "").endswith("어리석구나"):
            target_id = e_action.get("target_uid") or p_uid
            e_skill["coins"] = max(0, int(CHARACTERS.get(target_id, {}).setdefault("statuses", {}).get("죄", 0)) // 2) if target_id in CHARACTERS else 0
        can_clash = bool(
            p_skill and e_skill
            and p_skill.get("coins", 0) > 0 and e_skill.get("coins", 0) > 0
            and not p_skill.get("no_clash") and not e_skill.get("no_clash")
        )
        pair_state = {
            "_pair_state": True,
            "player_uid": p_uid,
            "enemy_uid": e_uid,
            "player_action": p_action,
            "enemy_action": e_action,
            "can_clash": can_clash,
            "resolved": False,
            "contexts": {},
        }
        # 적의 방어/반격 행동은 같은 순번의 플레이어 공격보다 먼저 적용합니다.
        if e_skill and int(e_skill.get("coins", 0)) == 0 and any(
            int(amount) > 0 for amount in e_skill.get("defense", {}).values()
        ):
            paired_actions.append((e_uid, e_action, pair_state))
            paired_actions.append((p_uid, p_action, pair_state))
        else:
            paired_actions.append((p_uid, p_action, pair_state))
            paired_actions.append((e_uid, e_action, pair_state))

    # 플레이어 행동이 끝난 뒤 남은 적 행동은 각각 지정된 상대가 있다면 그 대상으로 처리합니다.
    for enemy_uid in enemies:
        while queues.get(enemy_uid):
            enemy_action = queues[enemy_uid].pop(0)
            paired_actions.append((enemy_uid, enemy_action, {
                "kind": "unopposed",
                "opponent_uid": enemy_action.get("target_uid"),
                "rounds": [],
                "won": False,
                "no_clash": True,
            }))
    actions = paired_actions + actions;
    battle["player_cursor"] = p_cursor
    battle["enemy_cursor"] = e_cursor

    output = []
    touched = set()
    battle_ended = False
    progress_lines = battle.pop("ai_setup_lines", [])
    last_progress_edit = 0.0

    async def update_progress():
        nonlocal last_progress_edit
        # 동일 메시지 편집 요청이 Discord rate limit에 걸리지 않도록 간격을 둡니다.
        elapsed = time.monotonic() - last_progress_edit
        if last_progress_edit and elapsed < 1.05:
            await asyncio.sleep(1.05 - elapsed)
        description = "\n".join(progress_lines)[-3900:] or "턴 처리 준비 중..."
        progress_embed = discord.Embed(
            title=f"{battle['round']}턴 진행 중",
            description=description,
            color=discord.Color.blurple(),
        )
        await interaction.edit_original_response(embed=progress_embed)
        last_progress_edit = time.monotonic()

    async def add_progress(line: str):
        progress_lines.append(line)
        await update_progress()

    # 결과창을 먼저 띄운 뒤, 아래에서 합과 스킬을 실제 순서대로 판정합니다.
    progress_lines.append("전투 판정 시작")
    await update_progress()

    for action_index, (uid, action, clash_holder) in enumerate(actions):
        actor = CHARACTERS.get(uid)
        if (actor and actor.get("enemy_preset") == "고치의 과거"
                and int(actor.setdefault("weapon_state", {}).get("고치의 과거_나생회귀_발동턴", -1)) == int(battle.get("round", 1))
                and action.get("skill") != "고치의 과거 - 나생-회귀"):
            await add_progress(f"{actor['name']}: 과거의 나생 발동으로 예약 행동 취소")
            continue
        if is_dead(CHARACTERS[uid]):
            continue
        action_state = CHARACTERS[uid].setdefault("weapon_state", {})
        action_disabled = bool(CHARACTERS[uid].setdefault("statuses", {}).pop("행동불가", 0))
        if action_state.get("staggered_this_turn") or action_state.get("staggered_next_turn") or action_disabled:
            skipped = discord.Embed(
                title=f"{CHARACTERS[uid]['name']} — 행동 불가",
                description="흐트러짐 또는 판돌리기 효과로 예약된 스킬이 취소되었습니다.",
                color=discord.Color.dark_grey(),
            )
            output.append(skipped)
            await add_progress(f"**{skipped.title}**\n{skipped.description}")
            continue

        if clash_holder and clash_holder.get("_pair_state"):
            if not clash_holder["resolved"]:
                p_uid = clash_holder["player_uid"]
                e_uid = clash_holder["enemy_uid"]
                contexts = {}
                if not is_dead(CHARACTERS[p_uid]) and not is_dead(CHARACTERS[e_uid]):
                    # 필연쇄는 합 여부와 관계없이 각 행동의 본 처리 전에 선제 발동합니다.
                    trigger_fate_chain(p_uid, e_uid, progress_lines)
                    if not is_dead(CHARACTERS[e_uid]):
                        trigger_fate_chain(e_uid, p_uid, progress_lines)
                p_clash_state = CHARACTERS[p_uid].setdefault("weapon_state", {})
                e_clash_state = CHARACTERS[e_uid].setdefault("weapon_state", {})
                p_is_staggered = (
                    int(CHARACTERS[p_uid].setdefault("statuses", {}).get("흐트러짐", 0)) > 0
                    or p_clash_state.get("staggered_this_turn")
                    or p_clash_state.get("staggered_next_turn")
                )
                e_is_staggered = (
                    int(CHARACTERS[e_uid].setdefault("statuses", {}).get("흐트러짐", 0)) > 0
                    or e_clash_state.get("staggered_this_turn")
                    or e_clash_state.get("staggered_next_turn")
                )
                if (clash_holder["can_clash"] and not p_is_staggered and not e_is_staggered
                        and not is_dead(CHARACTERS[p_uid]) and not is_dead(CHARACTERS[e_uid])):
                    p_skill = battle_skill_for_action(p_uid, clash_holder["player_action"])
                    e_skill = battle_skill_for_action(e_uid, clash_holder["enemy_action"])
                    p_char, e_char = CHARACTERS[p_uid], CHARACTERS[e_uid]
                    p_found, _ = prepare_effective_skill(p_skill, p_char, p_uid, set(players))
                    e_found, _ = prepare_effective_skill(e_skill, e_char, e_uid, set(enemies))
                    if p_char.get("enemy_preset") == "지혜의 뱀" and p_found.get("base_name") == "어리석구나":
                        p_found["coins"] = max(0, int(e_char.setdefault("statuses", {}).get("죄", 0)) // 2)
                    if e_char.get("enemy_preset") == "지혜의 뱀" and e_found.get("base_name") == "어리석구나":
                        e_found["coins"] = max(0, int(p_char.setdefault("statuses", {}).get("죄", 0)) // 2)
                    for actor_uid, actor_skill in (
                        (p_uid, clash_holder["player_action"]["skill"]),
                        (e_uid, clash_holder["enemy_action"]["skill"]),
                    ):
                        if actor_skill == "테스트:오버클럭":
                            actor = CHARACTERS[actor_uid]
                            stronger = equipped_weapon_has_keyword(actor, "테스트") and weapon_effects_enabled(actor)
                            actor.setdefault("turn_defenses", []).append({
                                "kind": "incoming_power_reduction", "amount": -(5 if stronger else 2), "turns": 1
                            })
                            actor.setdefault("weapon_state", {})["test_overclock_clash_bonus"] = 3 if stronger else 2
                    p_char, e_char = CHARACTERS[p_uid], CHARACTERS[e_uid]
                    p_status, e_status = p_char.setdefault("statuses", {}), e_char.setdefault("statuses", {})
                    prepare_naksang_clash(p_char, p_found, progress_lines)
                    prepare_naksang_clash(e_char, e_found, progress_lines)
                    if e_char.get("enemy_preset") == "지혜의 뱀" and e_found.get("base_name") == "모두 지옥으로 오라":
                        target_was_alive = not is_dead(p_char)
                        trigger_burn_once(e_char, p_char, progress_lines, "모두 지옥으로 오라 — 합 시작")
                        trigger_special_burn_once(e_char, p_char, progress_lines, "모두 지옥으로 오라 — 합 시작")
                        if target_was_alive and is_dead(p_char):
                            clash_holder["_snake_hell_kill_uid"] = p_uid
                    if p_char.get("enemy_preset") == "지혜의 뱀" and p_found.get("base_name") == "모두 지옥으로 오라":
                        target_was_alive = not is_dead(e_char)
                        trigger_burn_once(p_char, e_char, progress_lines, "모두 지옥으로 오라 — 합 시작")
                        trigger_special_burn_once(p_char, e_char, progress_lines, "모두 지옥으로 오라 — 합 시작")
                        if target_was_alive and is_dead(e_char):
                            clash_holder["_snake_hell_kill_uid"] = e_uid
                    if e_char.get("enemy_preset") == "벽새":
                        e_found["_target_sinking"] = max(0, int(p_status.get("침잠", 0)))
                        if int(p_status.get("찢어진 날개", 0)) > 0 and e_found.get("base_name") in ("새의 발버둥", "모조된 날개"):
                            e_found["_target_torn_wing"] = int(p_status.get("찢어진 날개", 0))
                    if p_char.get("enemy_preset") == "벽새":
                        p_found["_target_sinking"] = max(0, int(e_status.get("침잠", 0)))
                        if int(e_status.get("찢어진 날개", 0)) > 0 and p_found.get("base_name") in ("새의 발버둥", "모조된 날개"):
                            p_found["_target_torn_wing"] = int(e_status.get("찢어진 날개", 0))
                    if int(p_status.get("개", 0)) > 0 and int(e_status.get("늑대", 0)) > 0:
                        mental_loss = apply_mental_damage(p_char, 2, progress_lines, "개와 늑대의 시간")
                        progress_lines.append(f"개와 늑대의 시간 [개]: 늑대와 합 시작 — 정신력 -{mental_loss}")
                    if int(e_status.get("개", 0)) > 0 and int(p_status.get("늑대", 0)) > 0:
                        mental_loss = apply_mental_damage(e_char, 2, progress_lines, "개와 늑대의 시간")
                        progress_lines.append(f"개와 늑대의 시간 [개]: 늑대와 합 시작 — 정신력 -{mental_loss}")
                    p_wolf_bonus = 1 if int(p_status.get("늑대", 0)) > 0 and int(e_status.get("개", 0)) > 0 else 0
                    e_wolf_bonus = 1 if int(e_status.get("늑대", 0)) > 0 and int(p_status.get("개", 0)) > 0 else 0
                    if p_char.get("artifact") == "쐐기 창날" and weapon_effects_enabled(p_char):
                        gained = add_keyword(p_char, "전장 파악", 1, lines=progress_lines)
                        progress_lines.append(f"도시의 사냥꾼: 합 시작 — {p_char['name']} 전장 파악 +{gained}")
                    if e_char.get("artifact") == "쐐기 창날" and weapon_effects_enabled(e_char):
                        gained = add_keyword(e_char, "전장 파악", 1, lines=progress_lines)
                        progress_lines.append(f"도시의 사냥꾼: 합 시작 — {e_char['name']} 전장 파악 +{gained}")
                    p_unpredictable = random.choice((-1, 1)) if library_item_passive_total(p_char, "random_clash_modifier") else 0
                    e_unpredictable = random.choice((-1, 1)) if library_item_passive_total(e_char, "random_clash_modifier") else 0
                    p_mod = (clash_modifier(p_char, True, p_found)
                             + int(p_char.get("clash_settings", {}).get("power_bonus", 0)) + p_wolf_bonus
                             - 2 * int(e_status.get("신체관극", 0) > 0) + p_unpredictable
                             + int(clash_holder["player_action"].get("_chemistry_clash_bonus", 0)))
                    e_mod = (clash_modifier(e_char, True, e_found)
                             + int(e_char.get("clash_settings", {}).get("power_bonus", 0)) + e_wolf_bonus
                             - 2 * int(p_status.get("신체관극", 0) > 0) + e_unpredictable
                             + int(clash_holder["enemy_action"].get("_chemistry_clash_bonus", 0)))
                    if p_unpredictable:
                        progress_lines.append(f"{p_char['name']} — 예측 불가능하게 행동할 것: 합 위력 {p_unpredictable:+d}")
                    if e_unpredictable:
                        progress_lines.append(f"{e_char['name']} — 예측 불가능하게 행동할 것: 합 위력 {e_unpredictable:+d}")
                    if e_char.get("enemy_preset") == "지혜의 뱀" and e_found.get("base_name") == "너희의 권리다" and int(p_status.get("유혹", 0)) > 0:
                        e_mod -= 6
                    if p_char.get("enemy_preset") == "지혜의 뱀" and p_found.get("base_name") == "너희의 권리다" and int(e_status.get("유혹", 0)) > 0:
                        p_mod -= 6
                    if e_char.get("enemy_preset") == "지혜의 뱀" and e_found.get("base_name") == "먹어보고 싶지 않나?":
                        p_fruit_holders = sum(1 for member_uid in players if member_uid in CHARACTERS and not is_dead(CHARACTERS[member_uid]) and int(CHARACTERS[member_uid].setdefault("statuses", {}).get("첫 죄의 과실", 0)) > 0)
                        e_mod -= 2 * p_fruit_holders
                    if p_char.get("enemy_preset") == "지혜의 뱀" and p_found.get("base_name") == "먹어보고 싶지 않나?":
                        e_fruit_holders = sum(1 for member_uid in enemies if member_uid in CHARACTERS and not is_dead(CHARACTERS[member_uid]) and int(CHARACTERS[member_uid].setdefault("statuses", {}).get("첫 죄의 과실", 0)) > 0)
                        p_mod -= 2 * e_fruit_holders
                    if (e_char.get("enemy_preset") == "놀아줄래"
                            and e_found.get("base_name") == "난 가위를 낼게, 넌?"
                            and int(p_status.get("찜", 0)) > 0):
                        e_mod += 3
                    if (p_char.get("enemy_preset") == "놀아줄래"
                            and p_found.get("base_name") == "난 가위를 낼게, 넌?"
                            and int(e_status.get("찜", 0)) > 0):
                        p_mod += 3
                    p_char.setdefault("weapon_state", {}).pop("mi_reon_clash_penalty", None)
                    e_char.setdefault("weapon_state", {}).pop("mi_reon_clash_penalty", None)
                    if p_wolf_bonus:
                        progress_lines.append(f"개와 늑대의 시간 [늑대]: 개와 합 시작 — 합 위력 +1")
                    if e_wolf_bonus:
                        progress_lines.append(f"개와 늑대의 시간 [늑대]: 개와 합 시작 — 합 위력 +1")
                    p_force_zero = (
                        p_found.get("base_name") == "육참"
                        and int(CHARACTERS[p_uid].get("statuses", {}).get("원한", 0)) > 0
                    )
                    e_force_zero = (
                        e_found.get("base_name") == "육참"
                        and int(CHARACTERS[e_uid].get("statuses", {}).get("원한", 0)) > 0
                    )
                    p_reduces_enemy = CHARACTERS[p_uid].get("weapon") in ("발레느 아시드", "베제 드 비파르장")
                    e_reduces_player = CHARACTERS[e_uid].get("weapon") in ("발레느 아시드", "베제 드 비파르장")
                    clash_rounds = []
                    p_rate = max(0, min(100, 50 + int(CHARACTERS[p_uid].get("mentality", 0))))
                    e_rate = max(0, min(100, 50 + int(CHARACTERS[e_uid].get("mentality", 0))))
                    while True:
                        # 합은 스킬 코인과 무관하게 양측이 각각 6d1을 굴립니다.
                        # 주사위는 한 쌍씩 실제로 굴리고, 굴린 직후 진행창에 공개합니다.
                        p_rolls, e_rolls = [], []
                        round_number = len(clash_rounds) + 1
                        p_clash_settings = CHARACTERS[p_uid].get("clash_settings", {})
                        e_clash_settings = CHARACTERS[e_uid].get("clash_settings", {})
                        p_coin_count = max(1, min(100, int(p_clash_settings.get("coins", 6))))
                        e_coin_count = max(1, min(100, int(e_clash_settings.get("coins", 6))))
                        p_coin_value = max(0, min(1000, int(p_clash_settings.get("coin_value", 1))))
                        e_coin_value = max(-1000, min(1000, int(e_clash_settings.get("coin_value", 1))))
                        for die_index in range(max(p_coin_count, e_coin_count)):
                            if die_index < p_coin_count:
                                p_rolls.append(p_coin_value if random.random() < p_rate / 100 else 0)
                            if die_index < e_coin_count:
                                e_rolls.append(e_coin_value if random.random() < e_rate / 100 else 0)

                        removed_p = removed_e = 0
                        if p_reduces_enemy:
                            candidates = [i for i, value in enumerate(e_rolls) if value > 0]
                            if candidates:
                                e_rolls[random.choice(candidates)] = 0
                                removed_e = 1
                        if e_reduces_player:
                            candidates = [i for i, value in enumerate(p_rolls) if value > 0]
                            if candidates:
                                p_rolls[random.choice(candidates)] = 0
                                removed_p = 1
                        p_impact_bonus = (
                            sum(1 for value in p_rolls if p_coin_value > 0 and value == p_coin_value)
                            if p_found.get("base_name") == "격돌" else 0
                        )
                        e_impact_bonus = (
                            sum(1 for value in e_rolls if e_coin_value > 0 and value == e_coin_value)
                            if e_found.get("base_name") == "격돌" else 0
                        )
                        p_round_mod = p_mod
                        e_round_mod = e_mod
                        if (p_char.get("enemy_preset") == "찢긴 아르얀로드"
                                and p_rolls and all(int(value) == 0 for value in p_rolls)):
                            p_round_mod += 3
                            progress_lines.append("관성: 합 최솟값 — 합 위력 +3")
                        if (e_char.get("enemy_preset") == "찢긴 아르얀로드"
                                and e_rolls and all(int(value) == 0 for value in e_rolls)):
                            e_round_mod += 3
                            progress_lines.append("관성: 합 최솟값 — 합 위력 +3")
                        p_total = 0 if p_force_zero else sum(p_rolls) + p_round_mod + p_impact_bonus
                        e_total = 0 if e_force_zero else sum(e_rolls) + e_round_mod + e_impact_bonus
                        if p_impact_bonus:
                            progress_lines.append(f"격돌: 최댓값 코인 {p_impact_bonus}개 — 합 위력 +{p_impact_bonus}")
                        if e_impact_bonus:
                            progress_lines.append(f"격돌: 최댓값 코인 {e_impact_bonus}개 — 합 위력 +{e_impact_bonus}")
                        round_data = {
                            "attack": p_rolls, "defend": e_rolls,
                            "attack_rate": p_rate, "defend_rate": e_rate,
                            "attack_sum": p_total, "defend_sum": e_total,
                            "removed_attack": removed_p, "removed_defend": removed_e,
                        }
                        clash_rounds.append(round_data)
                        if removed_p or removed_e:
                            progress_lines.append(
                                f"합 {round_number} 코인 제거 — "
                                f"{CHARACTERS[p_uid]['name']}: {removed_p}개 / "
                                f"{CHARACTERS[e_uid]['name']}: {removed_e}개"
                            )
                        progress_lines.append(
                            f"합 {round_number} 결과 — "
                            f"{CHARACTERS[p_uid]['name']}: "
                            f"{'+'.join(f'({value})' for value in p_rolls)} = **{p_total}**\n"
                            f"{CHARACTERS[e_uid]['name']}: "
                            f"{'+'.join(f'({value})' for value in e_rolls)} = **{e_total}**"
                        )
                        if p_total != e_total:
                            await update_progress()
                            break
                        if len(clash_rounds) >= 20:
                            if random.choice((True, False)):
                                p_total += 1
                                round_data["attack_sum"] = p_total
                                round_data["tiebreak"] = "attack"
                                winner_name = CHARACTERS[p_uid]["name"]
                            else:
                                e_total += 1
                                round_data["defend_sum"] = e_total
                                round_data["tiebreak"] = "defend"
                                winner_name = CHARACTERS[e_uid]["name"]
                            progress_lines.append(f"20합 동률 보정: {winner_name} 합 위력 +1")
                            await update_progress()
                            break
                        await update_progress()

                    p_won = p_total > e_total
                    loser_char = e_char if p_won else p_char
                    loser_skill = e_found if p_won else p_found
                    if loser_char.get("artifact") == "쐐기 창날" and weapon_effects_enabled(loser_char):
                        gained = add_keyword(loser_char, "전장 파악", 1, lines=progress_lines)
                        progress_lines.append(f"도시의 사냥꾼: 합 패배 — {loser_char['name']} 전장 파악 +{gained}")
                    winner_uid = p_uid if p_won else e_uid
                    resolve_naksang_clash(CHARACTERS[winner_uid], CHARACTERS[e_uid if p_won else p_uid], progress_lines)
                    winner = CHARACTERS[winner_uid]
                    if int(winner.setdefault("statuses", {}).get("그리움", 0)) > 0:
                        winner["statuses"]["그리움"] -= 1
                        if winner["statuses"]["그리움"] <= 0:
                            winner["statuses"].pop("그리움", None)
                        progress_lines.append(f"그리움: 합 승리로 {winner['name']}의 그리움 1 감소")
                    before_mentality = int(winner.get("mentality", 0))
                    winner["mentality"] = clamp_mentality(before_mentality + 7 + library_item_passive_total(winner, "clash_win_mentality_bonus"))
                    recovered_mentality = int(winner["mentality"]) - before_mentality
                    progress_lines.append(
                        f"합 승리: {winner['name']} 정신력 +{recovered_mentality} → {winner['mentality']}"
                    )
                    touched.add(winner_uid)
                    result_line_index = next(
                        (i for i in range(len(progress_lines) - 1, -1, -1)
                         if progress_lines[i].startswith(f"합 {len(clash_rounds)} 결과 — ")),
                        None,
                    )
                    if result_line_index is not None:
                        progress_lines[result_line_index] = progress_lines[result_line_index].replace(
                            f"{CHARACTERS[p_uid]['name']}:",
                            f"{CHARACTERS[p_uid]['name']} ({'승리' if p_won else '패배'}):",
                        ).replace(
                            f"{CHARACTERS[e_uid]['name']}:",
                            f"{CHARACTERS[e_uid]['name']} ({'패배' if p_won else '승리'}):",
                        )
                        await update_progress()
                    # 이 합 쌍의 행동은 clash_holder에 고정되어 있다.
                    # progress_turn의 바깥 페어링 루프 변수는 다른 행동 처리 중
                    # None 또는 다른 참가자의 행동으로 바뀔 수 있다.
                    paired_player_action = clash_holder["player_action"]
                    paired_enemy_action = clash_holder["enemy_action"]
                    contexts[p_uid] = {
                        "kind": "clash", "rounds": clash_rounds, "won": p_won, "opponent_uid": e_uid,
                        "opponent_skill_name": paired_enemy_action.get("skill"),
                    }
                    contexts[e_uid] = {
                        "kind": "clash", "rounds": [{
                            "attack": rd["defend"], "defend": rd["attack"],
                            "attack_rate": rd["defend_rate"], "defend_rate": rd["attack_rate"],
                            "attack_sum": rd["defend_sum"], "defend_sum": rd["attack_sum"],
                            "removed_attack": rd["removed_defend"], "removed_defend": rd["removed_attack"],
                            "tiebreak": {"attack": "defend", "defend": "attack"}.get(rd.get("tiebreak")),
                        } for rd in clash_rounds],
                        "won": not p_won, "opponent_uid": p_uid,
                        "opponent_skill_name": paired_player_action.get("skill"),
                    }
                else:
                    # 이 시점의 지역변수 e_action/p_action은 페어링 준비 루프의
                    # 마지막 반복값일 수 있으므로, 해당 합 쌍에 저장된 행동을 참조한다.
                    paired_player_action = clash_holder["player_action"]
                    paired_enemy_action = clash_holder["enemy_action"]
                    contexts[p_uid] = {
                        "kind": "unopposed", "rounds": [], "won": False, "no_clash": True, "opponent_uid": e_uid,
                        "opponent_skill_name": paired_enemy_action.get("skill"),
                    }
                    contexts[e_uid] = {
                        "kind": "unopposed", "rounds": [], "won": False, "no_clash": True, "opponent_uid": p_uid,
                        "opponent_skill_name": paired_player_action.get("skill"),
                    }
                clash_holder["contexts"] = contexts
                clash_holder["resolved"] = True
            clash_context = clash_holder["contexts"].get(uid, {
                "kind": "unopposed", "rounds": [], "won": False, "no_clash": True,
            })
        else:
            clash_context = clash_holder

        target_uid = (clash_context.get("opponent_uid") or action.get("target_uid")) if clash_context else action.get("target_uid")
        # 짝이 없는 일방 행동도 본 스킬 처리 전에 필연쇄를 발동합니다.
        if not (clash_holder and clash_holder.get("_pair_state")) and target_uid and not is_dead(CHARACTERS[uid]) and not is_dead(CHARACTERS[target_uid]):
            trigger_fate_chain(uid, target_uid, progress_lines)
        if target_uid and is_dead(CHARACTERS[target_uid]):
            canceled = discord.Embed(
                title=f"{CHARACTERS[uid]['name']} — 행동 취소",
                description=f"대상 {CHARACTERS[target_uid]['name']}이(가) 이미 사망했습니다.",
                color=discord.Color.dark_grey(),
            )
            output.append(canceled)
            await add_progress(f"**{canceled.title}**\n{canceled.description}")
            followup, followup_changed = resolve_maehwa_followup(uid, target_uid, battle)
            if followup:
                output.append(followup)
                touched.update(followup_changed)
                await add_progress(f"**{followup.title}**\n{followup.description}")
            if (CHARACTERS[uid].get("enemy_preset") == "지혜의 뱀"
                    and str(action.get("skill", "")).endswith("모두 지옥으로 오라")
                    and clash_holder and clash_holder.get("_snake_hell_kill_uid") == target_uid):
                if clash_context.get("kind") == "clash" and clash_context.get("won"):
                    hell_opponents = enemies if uid in players else players
                    for member_uid in hell_opponents:
                        member = CHARACTERS.get(member_uid)
                        if member and not is_dead(member):
                            add_keyword(member, "첫 죄의 과실", 1)
                    hell_members = [CHARACTERS[x] for x in players + enemies if x in CHARACTERS]
                    hell_targets = [member for member in hell_members if not is_dead(member)]
                    hell_fruit_total = sum(
                        max(0, int(member.setdefault("statuses", {}).get("첫 죄의 과실", 0)))
                        for member in hell_members
                    )
                    for member in hell_targets:
                        grant_burn(CHARACTERS[uid], member, hell_fruit_total, progress_lines, "모두 지옥으로 오라")
                    await add_progress(
                        f"모두 지옥으로 오라: 합 시작 화상 처치 후 합 승리 — "
                        f"첫 죄의 과실 총합 {hell_fruit_total}, 모든 전투원에게 화상 부여"
                    )
                reuse_candidates = [
                    member_uid for member_uid in (enemies if uid in players else players)
                    if member_uid in CHARACTERS and not is_dead(CHARACTERS[member_uid])
                ]
                charmed_reuse = [member_uid for member_uid in reuse_candidates
                                 if int(CHARACTERS[member_uid].setdefault("statuses", {}).get("유혹", 0)) > 0]
                if charmed_reuse:
                    reuse_candidates = charmed_reuse
                if reuse_candidates:
                    reuse_target = random.choice(reuse_candidates)
                    reuse_action = {"skill": action["skill"], "target_uid": reuse_target, "_snake_reuse": True}
                    actions.insert(action_index + 1, (uid, reuse_action, {
                        "kind": "unopposed", "rounds": [], "won": False,
                        "no_clash": True, "opponent_uid": reuse_target,
                    }))
                    await add_progress(f"모두 지옥으로 오라: 합 시작 화상으로 적 처치 — 스킬 재사용, 대상 {CHARACTERS[reuse_target]['name']}")
            if battle_outcome(battle) is not None:
                battle_ended = True
                break
            continue

        if clash_context.get("kind") == "clash" and not clash_context["won"]:
            losing_skill = load_skills().get(action["skill"], {})
            for effect in losing_skill.get("enemy_effects", []):
                if effect.get("trigger") == "clash_loss" and effect.get("target") == "opponent":
                    opponent_uid = clash_context.get("opponent_uid")
                    opponent = CHARACTERS.get(opponent_uid) if opponent_uid else None
                    if opponent and effect.get("stat") == "mentality":
                        amount = int(effect.get("amount", 0))
                        before = int(opponent.get("mentality", 0))
                        opponent["mentality"] = clamp_mentality(before + amount)
                        progress_lines.append(f"{CHARACTERS[uid]['name']} — 합 패배 효과: {opponent['name']} 정신력 {opponent['mentality'] - before:+d}")
                        touched.add(opponent_uid)
            # 육참이 첫 번째(플레이어 측) 행동으로 합에서 패배했다면,
            # 상대의 스킬이 먼저 해결된 뒤 골단을 발동하도록 보류합니다.
            if (action["skill"] == "육참" and clash_holder
                    and clash_holder.get("_pair_state")
                    and uid == clash_holder.get("player_uid")):
                clash_holder["deferred_godan"] = (uid, action, clash_context)
                continue
            # 육참은 합 패배 시 골단으로 이어지고, 파괴불가코인은 패배해도 효과가 발동합니다.
            if action["skill"] != "육참" and not losing_skill.get("unbreakable_coin", False):
                followup, followup_changed = resolve_maehwa_followup(uid, target_uid, battle)
                if followup:
                    output.append(followup)
                    touched.update(followup_changed)
                    await add_progress(f"**{followup.title}**\n{followup.description}")
                if battle_outcome(battle) is not None:
                    battle_ended = True
                    break
                continue

        async def skill_progress(message: str):
            await add_progress(message)

        snake_reuse_side = enemies if uid in players else players
        snake_alive_before = {
            member_uid for member_uid in snake_reuse_side
            if member_uid in CHARACTERS and not is_dead(CHARACTERS[member_uid])
        }
        embed, changed = await resolve_reserved_skill(
            uid, action, battle, clash_context, progress_callback=skill_progress,
        )
        touched.update(changed)
        output.append(embed)
        if not action.get("_헌종이_기록제외"):
            used_skill = battle_skill_for_action(uid, action) or {}
            used_name = str(used_skill.get("base_name", used_skill.get("name", action.get("skill", ""))))
            if used_name:
                used_this_turn = CHARACTERS[uid].setdefault("weapon_state", {}).setdefault("헌종이_이번턴_사용스킬", [])
                if used_name not in used_this_turn:
                    used_this_turn.append(used_name)
        wheel_reuse = CHARACTERS[uid].setdefault("weapon_state", {}).pop("아르얀로드_수레바퀴_재사용", None)
        if wheel_reuse and int(wheel_reuse.get("count", 0)) > 0:
            for reuse_index in range(min(10, int(wheel_reuse["count"]))):
                reuse_action = {
                    "skill": action["skill"],
                    "target_uid": wheel_reuse.get("target_uid"),
                    "_fate_wheel_reuse": True,
                }
                reuse_context = {
                    "kind": "unopposed", "rounds": [], "won": False,
                    "no_clash": True, "opponent_uid": wheel_reuse.get("target_uid"),
                }
                actions.insert(action_index + 1 + reuse_index, (uid, reuse_action, reuse_context))
            await add_progress(f"운명의 수레바퀴: 최댓값 발동으로 스킬 {min(10, int(wheel_reuse['count']))}회 재사용")
        if action.get("skill") == "낙상 - 공간참 - 진(眞) 장검고용세" and CHARACTERS[uid].get("enemy_preset") == "낙상(落想)" and any(not is_dead(CHARACTERS[x]) for x in players):
            CHARACTERS[uid]["hp"] = 0
            progress_lines.append("…: 플레이어가 최후의 일섬을 버텨냈다. 낙상 격파!")
            touched.add(uid)
        result_lines = [f"**{embed.title}**"]
        if embed.description:
            result_lines.append(embed.description)
        for field in embed.fields:
            if field.name == "처리 결과":
                result_lines.append(field.value)
        await add_progress("\n".join(result_lines))

        killed_by_hell = [
            member_uid for member_uid in snake_alive_before
            if member_uid in CHARACTERS and is_dead(CHARACTERS[member_uid])
        ]
        if (CHARACTERS[uid].get("enemy_preset") == "지혜의 뱀"
                and str(action.get("skill", "")).endswith("모두 지옥으로 오라")
                and killed_by_hell):
            reuse_candidates = [
                member_uid for member_uid in (enemies if uid in players else players)
                if member_uid in CHARACTERS and not is_dead(CHARACTERS[member_uid])
            ]
            charmed_reuse = [member_uid for member_uid in reuse_candidates
                             if int(CHARACTERS[member_uid].setdefault("statuses", {}).get("유혹", 0)) > 0]
            if charmed_reuse:
                reuse_candidates = charmed_reuse
            if reuse_candidates:
                reuse_target = random.choice(reuse_candidates)
                reuse_action = {"skill": action["skill"], "target_uid": reuse_target, "_snake_reuse": True}
                reuse_context = {
                    "kind": "unopposed", "rounds": [], "won": False, "no_clash": True,
                    "opponent_uid": reuse_target,
                }
                actions.insert(action_index + 1, (uid, reuse_action, reuse_context))
                await add_progress(f"모두 지옥으로 오라: 적 처치 — {CHARACTERS[uid]['name']} 스킬 재사용, 대상 {CHARACTERS[reuse_target]['name']}")

        # 상대 스킬의 처리가 끝난 직후, 보류했던 육참의 골단을 발동합니다.
        deferred_godan = (
            clash_holder.get("deferred_godan")
            if clash_holder and clash_holder.get("_pair_state")
            and uid == clash_holder.get("enemy_uid")
            else None
        )
        if deferred_godan:
            godan_uid, godan_action, godan_context = deferred_godan
            clash_holder.pop("deferred_godan", None)
            if not is_dead(CHARACTERS[godan_uid]):
                godan_embed, godan_changed = await resolve_reserved_skill(
                    godan_uid, godan_action, battle, godan_context,
                    progress_callback=skill_progress,
                )
                used_skill = battle_skill_for_action(godan_uid, godan_action) or {}
                used_name = str(used_skill.get("base_name", used_skill.get("name", godan_action.get("skill", ""))))
                if used_name:
                    used_this_turn = CHARACTERS[godan_uid].setdefault("weapon_state", {}).setdefault("헌종이_이번턴_사용스킬", [])
                    if used_name not in used_this_turn:
                        used_this_turn.append(used_name)
                touched.update(godan_changed)
                output.append(godan_embed)
                godan_lines = [f"**{godan_embed.title}**"]
                if godan_embed.description:
                    godan_lines.append(godan_embed.description)
                for field in godan_embed.fields:
                    if field.name == "처리 결과":
                        godan_lines.append(field.value)
                await add_progress("\n".join(godan_lines))

        followup, followup_changed = resolve_maehwa_followup(uid, target_uid, battle)
        if followup:
            output.append(followup)
            touched.update(followup_changed)
            await add_progress(f"**{followup.title}**\n{followup.description}")
        # 고치의 과거가 체력 10% 이하에 도달했다면 현재 턴의 나머지 예약 행동을 끊고 즉시 나생-회귀를 실행합니다.
        if not battle_ended:
            return_uid = next((member_uid for member_uid in enemies + players
                if CHARACTERS.get(member_uid)
                and CHARACTERS[member_uid].get("enemy_preset") == "고치의 과거"
                and CHARACTERS[member_uid].setdefault("weapon_state", {}).get("고치의 과거_나생회귀_대기")), None)
            if return_uid:
                returner = CHARACTERS[return_uid]
                returner.setdefault("weapon_state", {}).pop("고치의 과거_나생회귀_대기", None)
                return_targets = players if return_uid in enemies else enemies
                target_uid = next((member_uid for member_uid in return_targets
                    if member_uid in CHARACTERS and not is_dead(CHARACTERS[member_uid])), None)
                actions.insert(action_index + 1, (return_uid, {
                    "skill": "고치의 과거 - 나생-회귀", "target_uid": target_uid,
                }, {
                    "kind": "unopposed", "rounds": [], "won": False,
                    "no_clash": True, "opponent_uid": target_uid,
                }))
                await add_progress("과거의 나생: 모든 예약 행동 취소 — 나생-회귀 즉시 발동")
        if battle_outcome(battle) is not None:
            battle_ended = True
            break

    for participant_uid in players + enemies:
        CHARACTERS[participant_uid].setdefault("weapon_state", {}).pop(
            "directive_skill_reserved_this_turn", None
        )

    # 한쪽이 전멸했다면 남은 예약과 턴 효과를 처리하지 않고 전투를 종료합니다.
    boundary_lines = []
    if not battle_ended:
        for participant_uid in players + enemies:
            effects = apply_turn_boundary_effects(participant_uid)
            if effects:
                touched.add(participant_uid)
                boundary_lines.append(f"**{CHARACTERS[participant_uid]['name']}**: " + " / ".join(effects))
            boundary_ch = CHARACTERS[participant_uid]
            if (boundary_ch.get("enemy_preset") == "소지 아비 마리"
                    and boundary_ch.setdefault("weapon_state", {}).pop("future_mental15_pending", False)
                    and int(boundary_ch.get("mentality", 0)) < 15):
                before_mental = int(boundary_ch.get("mentality", 0))
                boundary_ch["mentality"] = 15
                touched.add(participant_uid)
                boundary_lines.append(f"미래를 막지 못했군-잔흔참: 턴 종료 정신력 {before_mental} → 15")
        field_lines, field_touched = process_field_effects(battle)
        touched.update(field_touched)
        boundary_lines.extend(field_lines)
        # 매화침 소환은 낙침의 실제 합 승리 발동에서만 처리합니다.
        # 턴 경계에서 라운드마다 자동 소환하던 기존 로직은 제거했습니다.
        if battle_outcome(battle) is not None:
            battle_ended = True

    # E.G.O 침식 행동을 수행한 캐릭터만 턴 종료 시 정신력을 0으로 초기화합니다.
    for participant_uid in ego_corrosion_turn_uids:
        if participant_uid in CHARACTERS:
            CHARACTERS[participant_uid]["mentality"] = 0
            touched.add(participant_uid)
            boundary_lines.append(
                f"**{CHARACTERS[participant_uid]['name']}**: E.G.O 침식 종료 — 정신력 0으로 초기화"
            )

    for participant_uid in players + enemies:
        ch = CHARACTERS.get(participant_uid)
        if not ch:
            continue
        if ch.get("enemy_preset") == "케미컬":
            ch.setdefault("weapon_state", {}).pop("케미컬_이번턴_Na", None)
        if ch.get("enemy_preset") == "현상소":
            state = ch.setdefault("weapon_state", {})
            copied = state.pop("현상소_촬영스킬", None)
            copied_name = state.pop("현상소_촬영스킬명", None)
            if copied:
                ch["skills"] = []
                boundary_lines.append(f"**{ch['name']}**: 촬영한 스킬 {copied_name or copied.get('name', '')} 제거")
        expiry = ch.setdefault("temporary_skill_expiry", {})
        expired = [
            name for name, expire_round in expiry.items()
            if int(expire_round) <= int(battle["round"])
        ]
        for name in expired:
            if name in ch.setdefault("temporary_skills", []):
                ch["temporary_skills"].remove(name)
                boundary_lines.append(f"**{ch['name']}**: 임시 스킬 {name} 제거")
            expiry.pop(name, None)

    reward_skill_overflow = []
    if battle_ended:
        outcome = battle_outcome(battle)
        naksang_defeated = (
            outcome == "players"
            and any(CHARACTERS[enemy_uid].get("enemy_preset") == "낙상(落想)" for enemy_uid in enemies)
        )
        if naksang_defeated and len(players) == 1:
            winner_uid = players[0]
            winner = CHARACTERS[winner_uid]
            winner_state = winner.setdefault("weapon_state", {})
            winner_state["naksang_battle_completed"] = True
            winner_state.pop("naksang_unlocked", None)
            gear_inventory = winner.setdefault("equipment_inventory", {})
            gear_inventory["제독검보(提督劒譜)"] = int(gear_inventory.get("제독검보(提督劒譜)", 0)) + 1
            gear_inventory["미련 서린 칼끝"] = int(gear_inventory.get("미련 서린 칼끝", 0)) + 1
            item_inventory = winner.setdefault("items", {})
            item_inventory["제독비책"] = int(item_inventory.get("제독비책", 0)) + 1
            if "식검사적세" in winner.setdefault("skills", []):
                skill_reward_text = "이미 보유"
            elif len(winner["skills"]) >= 4:
                reward_skill_overflow.append(("식검사적세", "특급"))
                skill_reward_text = "기술 대체 선택 필요"
            else:
                winner["skills"].append("식검사적세")
                winner.setdefault("skill_tiers", {})["식검사적세"] = "특급"
                skill_reward_text = "습득"
            progress_lines.append(
                "낙상 격파 보상: 제독검보(提督劒譜) ×1, 미련 서린 칼끝 ×1, "
                f"제독비책 ×1 / 식검사적세 {skill_reward_text}"
            )
        if outcome == "players" and any(CHARACTERS.get(uid, {}).get("enemy_preset") == "케미컬" for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                inventory["NaCl"] = int(inventory.get("NaCl", 0)) + 1
                inventory["C6H12O6"] = int(inventory.get("C6H12O6", 0)) + 1
                touched.add(winner_uid)
            progress_lines.append("케미컬 격파 보상: 모든 승리자에게 비소모 아이템 **NaCl ×1** (합 위력 +5, 공격 적중 시 소금 3 부여), **C6H12O6 ×1** (최대 체력 +220, 매 턴 시작 시 체력 10 회복)")
            save_characters()
        if outcome == "players" and any(
            CHARACTERS.get(uid, {}).get("enemy_preset") == "찢긴 아르얀로드"
            for uid in enemies
        ):
            temporary_reward_ids = set(battle.get("temporary_participants", []))
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if winner and winner_uid not in temporary_reward_ids:
                    gear_inventory = winner.setdefault("equipment_inventory", {})
                    gear_inventory["운명의 장난"] = int(gear_inventory.get("운명의 장난", 0)) + 1
                    touched.add(winner_uid)
            progress_lines.append("찢긴 아르얀로드 격파 보상: 모든 승리자에게 아티팩트 **운명의 장난 ×1**")
        # 플레이어 팀 승리 보상: 일반 전투는 흰 실과 주홍 실. 고치/헥사파츠/환상체 전투는 실 보상 없음.
        temporary_ids = set(battle.get("temporary_participants", []))
        enemy_characters = [CHARACTERS[uid] for uid in enemies if uid in CHARACTERS]
        is_player_battle = any(
            uid not in temporary_ids and not CHARACTERS.get(uid, {}).get("enemy_preset")
            for uid in enemies
        )
        is_abnormality_battle = any(
            character.get("enemy_type") == "환상체"
            for character in enemy_characters
        )
        is_hidden_boss_battle = any(
            character.get("enemy_type") == "히든 보스"
            or character.get("enemy_preset") == "낙상(落想)"
            for character in enemy_characters
        )
        is_cocoon_battle = any(
            character.get("enemy_type") == "고치"
            or character.get("enemy_preset") in ("씨앗", "알", "새싹", "광물")
            for character in enemy_characters
        )
        is_hexaparts_battle = any(
            str(character.get("enemy_weapon") or character.get("weapon") or "").startswith("헥사파츠")
            or str(character.get("enemy_preset", "")).startswith("과거(")
            for character in enemy_characters
        )
        if outcome == "players" and not is_player_battle and not is_hidden_boss_battle:
            rewarded_players = [
                uid for uid in players
                if uid not in temporary_ids and uid in CHARACTERS
            ]
            if not (is_cocoon_battle or is_hexaparts_battle or is_abnormality_battle):
                for winner_uid in rewarded_players:
                    inventory = CHARACTERS[winner_uid].setdefault("currencies", {})
                    inventory["흰 실"] = int(inventory.get("흰 실", 0)) + 4
                    inventory["주홍 실"] = int(inventory.get("주홍 실", 0)) + 4
                    touched.add(winner_uid)
                if rewarded_players:
                    progress_lines.append(
                        f"일반 전투 승리 보상: 승리한 플레이어 {len(rewarded_players)}명에게 **흰 실 ×4, 주홍 실 ×4** 지급"
                    )

        for participant_uid in players + enemies:
            participant = CHARACTERS[participant_uid]
            # 전투 종료 시 생존자는 회복하지만, 사망자는 0 HP로 남깁니다.
            if int(participant.get("hp", 0)) > 0:
                participant["hp"] = max(1, int(participant.get("max_hp", 100)))
            else:
                participant["hp"] = 0
            participant["mentality"] = 0
            participant["statuses"] = {}
            participant["turn_defenses"] = []
            participant["shield"] = 0
            weapon_state = CHARACTERS[participant_uid].setdefault("weapon_state", {})
            weapon_state.pop("팔레르모_사냥표적_uid", None)
            weapon_state.pop("팔레르모_사냥표적_소유자", None)
            weapon_state.pop("next_turn_evasion_bonus", None)
            weapon_state.pop("turn_evasion_bonus", None)
            # 티비아의 누적 체력 소모와 폐장 발동 기록은 전투 종료 시 초기화합니다.
            weapon_state.pop("티비아 잃은 체력 누적", None)
            weapon_state.pop("티비아 폐장 발동", None)
            touched.add(participant_uid)
        ACTIVE_BATTLES.pop(key, None)
        temporary_ids = battle.get("temporary_participants", [])
        for participant_uid in temporary_ids:
            CHARACTERS.pop(participant_uid, None)
        save_characters()
        for participant_uid in players + enemies:
            if participant_uid not in temporary_ids:
                await refresh_sheet(participant_uid)
        if outcome == "players" and any(
                battle.get("enemy_ai", {}).get(uid, {}).get("preset") == "현상소"
                for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if winner:
                    inventory = winner.setdefault("items", {})
                    inventory["비디오테이프"] = int(inventory.get("비디오테이프", 0)) + 1
                    touched.add(winner_uid)
            progress_lines.append("현상소 격파 보상: 모든 승리자에게 비소모 아이템 **비디오테이프 ×1** (합 위력 +3, 동일 스킬 3회 사용 시 해당 스킬 코스트 -1, 전투당 1회)")
            save_characters()
        if outcome == "players" and any(
                CHARACTERS.get(uid, {}).get("enemy_preset") == "지난 날의 침낭"
                for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                inventory["네뷸라이저"] = int(inventory.get("네뷸라이저", 0)) + 1
                touched.add(winner_uid)
            progress_lines.append("지난 날의 침낭 격파 보상: 모든 승리자에게 비소모 아이템 **네뷸라이저 ×1**")
            save_characters()
        if outcome == "players" and any(
                CHARACTERS.get(uid, {}).get("enemy_preset") == "네임리스"
                for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                gear_inventory = winner.setdefault("equipment_inventory", {})
                gear_inventory["당신의 이름은?"] = int(gear_inventory.get("당신의 이름은?", 0)) + 1
                item_inventory = winner.setdefault("items", {})
                item_inventory["헌 종이"] = int(item_inventory.get("헌 종이", 0)) + 1
                touched.add(winner_uid)
            progress_lines.append("네임리스 격파 보상: 모든 승리자에게 **당신의 이름은? ×1**, **헌 종이 ×1** (최대 체력 +1)")
            save_characters()
        if outcome == "players" and any(CHARACTERS.get(uid, {}).get("enemy_preset") == "지혜의 뱀" for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                inventory["순수성"] = int(inventory.get("순수성", 0)) + 1
                currencies = winner.setdefault("currencies", {})
                currencies["지혜 나무의 열매"] = int(currencies.get("지혜 나무의 열매", 0)) + 1
                touched.add(winner_uid)
            progress_lines.append("지혜의 뱀 격파 보상: 비소모 아이템 **순수성 ×1** (최대 체력 +275), 특급 재화 **지혜 나무의 열매 ×1**")
            save_characters()
        if outcome == "players" and any(CHARACTERS.get(uid, {}).get("enemy_preset") == "벽새" for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                inventory["오감도"] = int(inventory.get("오감도", 0)) + 1
                touched.add(winner_uid)
            progress_lines.append("벽새 격파 보상: 모든 승리자에게 비소모 아이템 **오감도 ×1**")
            save_characters()
        if outcome == "players" and any(CHARACTERS.get(uid, {}).get("enemy_preset") == "노동과 헌신" for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                if int(inventory.get("비자유노동", 0)) <= 0:
                    inventory["비자유노동"] = 1
                touched.add(winner_uid)
            progress_lines.append("노동과 헌신 격파 보상: 비소모 아이템 **비자유노동 ×1** (합 위력 +4, 최대 체력 -80)")
            save_characters()
        if outcome == "players" and any(CHARACTERS.get(uid, {}).get("enemy_preset") == "응룡" for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                inventory["용옥"] = int(inventory.get("용옥", 0)) + 1
                gear_inventory = winner.setdefault("equipment_inventory", {})
                gear_inventory["매화첨"] = int(gear_inventory.get("매화첨", 0)) + 1
                touched.add(winner_uid)
            progress_lines.append("응룡 격파 보상: 모든 승리자에게 비소모 아이템 **용옥 ×1** (최대 체력 +260), 무기 **매화첨 ×1**")
            save_characters()
        if outcome == "players" and any(
                CHARACTERS.get(uid, {}).get("enemy_preset") == "소지 아비 마리" for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                inventory["천살성-희"] = int(inventory.get("천살성-희", 0)) + 1
                inventory["잔영실"] = int(inventory.get("잔영실", 0)) + 1
                touched.add(winner_uid)
            progress_lines.append("소지 아비 마리 격파 보상: 모든 승리자에게 비소모 아이템 **천살성-희 ×1**, **잔영실 ×1** (최대 체력 +250, +350)")
            save_characters()
        if outcome == "players" and any(
                CHARACTERS.get(uid, {}).get("enemy_preset") == "놀아줄래" for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                if int(inventory.get("저주 인형", 0)) <= 0:
                    inventory["저주 인형"] = 1
                touched.add(winner_uid)
            progress_lines.append("놀아줄래 격파 보상: 승리자에게 비소모 아이템 **저주 인형 ×1** (합 위력 +2)")
            save_characters()
        if outcome == "players" and any(CHARACTERS.get(uid, {}).get("enemy_preset") in ("붉은 두건의 용병", "커다랗고 나쁠 늑대") for uid in battle.get("temporary_participants", [])):
            for winner_uid in players:
                if winner_uid in battle.get("temporary_participants", []):
                    continue
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                if int(inventory.get("푸른 흉터", 0)) <= 0:
                    inventory["푸른 흉터"] = 1
                if int(inventory.get("붉은 흉터", 0)) <= 0:
                    inventory["붉은 흉터"] = 1
                touched.add(winner_uid)
            progress_lines.append("늑대 사냥 격파 보상: 비소모 아이템 **푸른 흉터 ×1** (최대 체력 +300), **붉은 흉터 ×1** (합 위력 +7)")
            save_characters()
        if outcome == "players" and any(CHARACTERS.get(uid, {}).get("enemy_preset") == "그리운 얼굴의 죽음" for uid in enemies):
            for winner_uid in players:
                winner = CHARACTERS.get(winner_uid)
                if not winner:
                    continue
                inventory = winner.setdefault("items", {})
                inventory["그리움"] = int(inventory.get("그리움", 0)) + 1
                inventory["과거의 손길"] = int(inventory.get("과거의 손길", 0)) + 1
                touched.add(winner_uid)
            progress_lines.append("그리운 얼굴의 죽음 격파 보상: 비소모 아이템 **그리움 ×1** (합 위력 +5, 최대 체력 +444, 매 턴 정신력 -10 및 위력 +10), **과거의 손길 ×1** (최대 체력 -44, 적중 시 정신력 -4 및 정신력 0 미만 대상 회피 불가)")
            save_characters()
        if outcome == "players":
            result_text = "플레이어 팀 승리!"
        elif outcome == "enemies":
            result_text = "적 팀 승리!"
        else:
            result_text = "양 팀 전멸 — 무승부!"
        progress_lines.append(f"**전투 종료** · {result_text}")
        progress_lines.append("모든 참가자의 상태이상을 초기화했습니다.")
        final_embed = discord.Embed(
            title="전투 종료",
            description="\n".join(progress_lines)[-3000:],
            color=discord.Color.gold(),
        )
        final_embed.add_field(name="아군 체력", value=clip(battle_team_health_text(players), 1000), inline=True)
        final_embed.add_field(name="적 체력", value=clip(battle_team_health_text(enemies), 1000), inline=True)
        await interaction.edit_original_response(embed=final_embed)
        if reward_skill_overflow and outcome == "players":
            winner_uid = players[0]
            view = SkillReplacementView(winner_uid, int(winner_uid), reward_skill_overflow)
            await interaction.channel.send(
                f"<@{winner_uid}> 낙상 격파 보상 기술 **식검사적세**를 습득할 수 있습니다. "
                "보유 기술이 최대 4개이므로 대체할 기술을 선택하거나 습득하지 않을 수 있습니다.",
                view=view,
            )
        await close_battle_thread(battle, "🏁 전투가 종료되어 이 스레드는 잠금 및 보관됩니다.")
        return

    for participant_uid in players + enemies:
        state = CHARACTERS[participant_uid].setdefault("weapon_state", {})
        if state.get("pending_furioso", False):
            added = add_temporary_skill(CHARACTERS[participant_uid], "Furioso-Replica", battle)
            if added:
                state["pending_furioso"] = False
                boundary_lines.append(f"**{CHARACTERS[participant_uid]['name']}**: 지령 9회 달성 — 임시 스킬 Furioso-Replica 획득")
            else:
                boundary_lines.append(f"**{CHARACTERS[participant_uid]['name']}**: Furioso-Replica 지급 실패")

    for participant_uid in players + enemies:
        start_effects = apply_turn_start_effects(participant_uid)
        if start_effects:
            touched.add(participant_uid)
            boundary_lines.append(f"**{CHARACTERS[participant_uid]['name']} 턴 시작**: " + " / ".join(start_effects))

    save_characters()
    for uid in touched:
        await refresh_sheet(uid)

    # 턴이 끝났으므로 참가자 모두에게 새 코스트를 배정한다.
    next_costs = {}
    for uid in players + enemies:
        next_costs[uid] = randomize_combat_cost(uid)
        collapse = int(CHARACTERS[uid].setdefault("statuses", {}).get("붕괴", 0))
        if collapse:
            penalty = 2 * collapse
            CHARACTERS[uid]["cost"] = max(0, CHARACTERS[uid]["cost"] - penalty)
            next_costs[uid] = CHARACTERS[uid]["cost"]
            boundary_lines.append(f"**{CHARACTERS[uid]['name']}**: 붕괴로 다음 코스트 -{penalty}")
    for team in (players, enemies):
        dead_count = sum(1 for ally_uid in team if is_dead(CHARACTERS[ally_uid]))
        for participant_uid in team:
            ch = CHARACTERS[participant_uid]
            ch.setdefault("statuses", {}).pop("복수", None)
            if ch.get("weapon") == "레볼루시옹(Révolution)":
                ch.setdefault("weapon_state", {})["revenge_deaths"] = dead_count
    for participant_uid in players + enemies:
        participant = CHARACTERS.get(participant_uid)
        if participant:
            state = participant.setdefault("weapon_state", {})
            state["헌종이_이전턴_사용스킬"] = list(state.pop("헌종이_이번턴_사용스킬", []))
    battle["round"] += 1
    advance_projection_modes(battle, boundary_lines)
    battle["queues"] = {uid: [] for uid in battle.get("players", []) + battle.get("enemies", [])}
    for uid, messages in schedule_je_dok_sword_dance(battle).items():
        boundary_lines.extend(f"**{CHARACTERS[uid]['name']}**: {message}" for message in messages)
        next_costs[uid] = int(CHARACTERS[uid].get("cost", 0))
    save_characters()
    for uid in players + enemies:
        await refresh_sheet(uid)

    summary = discord.Embed(
        title=f"{battle['round'] - 1}턴 처리 완료",
        description="\n".join(f"• {CHARACTERS[uid]['name']}: 다음 코스트 {cost}" for uid, cost in next_costs.items()),
        color=discord.Color.dark_green(),
    )
    if boundary_lines:
        summary.add_field(name="턴 경계 키워드 효과", value=clip("\n".join(boundary_lines)), inline=False)
    progress_lines.append(f"**{summary.title}**")
    progress_lines.append(summary.description or "")
    if boundary_lines:
        progress_lines.append("턴 경계 키워드 효과: " + " / ".join(boundary_lines))
    final_embed = discord.Embed(
        title=summary.title,
        description="\n".join(progress_lines)[-3000:],
        color=discord.Color.dark_green(),
    )
    final_embed.add_field(name="아군 체력", value=clip(battle_team_health_text(players), 1000), inline=True)
    final_embed.add_field(name="적 체력", value=clip(battle_team_health_text(enemies), 1000), inline=True)
    await interaction.edit_original_response(embed=final_embed)


# ==================================
# 스킬 사용
# ==================================


EXCLUSIVE_CURRENT_COST_SKILLS = {"Furioso-Replica", "처분"}


def effective_skill_cost(ch: dict, skill: dict) -> int:
    name = skill.get("name", "")
    if name in EXCLUSIVE_CURRENT_COST_SKILLS:
        return max(1, int(ch.get("cost", 0)))
    cost = int(skill.get("cost", 0))
    if ch.get("artifact") == "마탄":
        cost -= 3
    weapon = ch.get("weapon")
    name = skill.get("name", "")
    if name == "육참":
        if int(ch.setdefault("statuses", {}).get("새어나가는 달빛", 0)) > 0:
            cost += 1
        if int(ch.setdefault("statuses", {}).get("푸른 달빛", 0)) > 0:
            cost += 3
    # 태양식 공통 기술은 새벽식·노을식 양쪽 계열에서 사용할 수 있습니다.
    solar_common_skills = {"태양의섬광", "태양의 섬광", "태양빛검", "태양빛 검", "아지랑이", "양력일참", "돌진", "노을빛 검", "낙인"}
    dawn_swordsmanship_skills = solar_common_skills | {"새벽녘"}
    sunset_swordsmanship_skills = solar_common_skills | {"해질녘"}
    is_dawn_style = weapon in ("라미에르[여명]", "모르겐포이어[섬광]")
    is_sunset_style = weapon == "라미에르[황혼]"
    if (is_dawn_style and name in dawn_swordsmanship_skills) or (is_sunset_style and name in sunset_swordsmanship_skills):
        cost -= 2
    if weapon == "벤티쿠네오스" and name in WEDGE_SPEAR_SKILLS:
        cost -= 2
    if weapon == "한쌍의 쐐기" and name == "쐐기 창술":
        cost -= 2
    if (weapon == "제독살검(提督殺劍)" and weapon_effects_enabled(ch) and name in {
        "대적출검세", "진전살적세", "향우격적세", "우회신향전",
        "용약일자세", "초퇴방적세", "식검사적세",
    }):
        cost -= 2
    if name in SWORDSMANSHIP_SKILLS and int(ch.setdefault("statuses", {}).get("결심응진", 0)) > 0:
        cost -= 2
    if name == "식검사적세":
        resource_total = int(ch.setdefault("statuses", {}).get("制", 0)) + int(ch.setdefault("statuses", {}).get("獨", 0))
        cost -= min(5, resource_total // 2)
    if ch.get("artifact") == "블루투스 무전기" and name in {
        "삶의 마침표", "연계:타겟 지정", "헤드샷", "한 점만 노린다",
        "로직 아틀리에제 고속분쇄탄", "응사", "리로드",
    }:
        cost -= 2
    if ego_is_active(ch) and ch.get("ego_state", {}).get("name") == "밀랍날개":
        ego_line = next((line for line in EGO_SKILL_LINES["밀랍날개"]
                         if parse_skill(line)["name"] == name), None)
        if ego_line:
            cost = parse_skill(ego_line)["cost"]
    if weapon_effects_enabled(ch) and weapon == "심검(心劍)":
        cost = max(1, cost)
    if skill.get("test_keyword") and equipped_weapon_has_keyword(ch, "테스트"):
        cost += 2
    if equipped_ego_gift_is(ch, "비디오테이프"):
        if ch.setdefault("weapon_state", {}).get("비디오테이프_할인스킬") == skill.get("name"):
            cost -= 1
    return max(0, cost)


def build_skill_info_embed(ch: dict, skill: dict, cost_before: int, cost_paid: int) -> discord.Embed:
    statuses = ch.setdefault("statuses", {})
    name = skill.get("base_name", skill.get("name", ""))
    raw = skill.get("raw", "")
    embed = discord.Embed(title=f"사용 정보 — {skill.get('name', name)}", color=discord.Color.blurple())
    mentality = clamp_mentality(ch.get("mentality", 0))
    embed.add_field(
        name="정신력",
        value=f"`{mentality:+d} / 30` · 최댓값 출현 확률 `{max(0, min(100, 50 + mentality))}%`",
        inline=True,
    )
    embed.add_field(
        name="코스트",
        value=f"`{cost_before}` − `{cost_paid}` = `{ch.get('cost', 0)}` / 최대 `{ch.get('max_cost', 10)}`",
        inline=True,
    )

    power_lines = []
    coin_modifiers = (
        ("신속", 1), ("질풍", 2), ("낭랑검법", 6), ("둔화", -1),
    )
    for keyword, per_stack in coin_modifiers:
        stacks = int(statuses.get(keyword, 0))
        if stacks:
            power_lines.append(f"{keyword} {stacks}: 코인 위력 {per_stack * stacks:+d}")
    if "베기" in skill.get("props", []):
        if int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
            power_lines.append("제독검세: 베기 코인 위력 +4, 합 위력 +1")
        control = int(statuses.get("制", 0))
        if control:
            power_lines.append(f"制 {control}: 베기 코인 위력 +{control // 2}")
    group_bonus = skill_group_power_bonus(skill, statuses)
    if group_bonus:
        power_lines.append(f"승기: 코인 위력 +{group_bonus}")
    if name == "진전살적세" and int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
        power_lines.append("제독검세 연계: 공격 코인 위력 +2")
    elif name == "향우격적세" and int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
        power_lines.append("제독검세 연계: 공격 코인 위력 +1")
    if int(statuses.get("호흡", 0)) > 0:
        critical_rate = min(100, int(statuses["호흡"]) * 5)
        power_lines.append(f"호흡 {int(statuses['호흡'])}: 크리티컬 확률 +{critical_rate}% (최대 100%)")
    if int(statuses.get("금단증상", 0)) > 0:
        power_lines.append(f"금단증상 {int(statuses['금단증상'])}: 주는 피해 +{int(statuses['금단증상'])}%")

    weapon = ch.get("weapon")
    weapon_entry = equipped_weapon_entry(ch)
    if weapon_entry:
        base_weapon_bonus = weapon_property_power_bonus(weapon_entry, skill.get("props", []))
        if base_weapon_bonus:
            power_lines.append(f"{weapon}: 성질별 무기 위력 보정 {base_weapon_bonus:+d}")
        if int(statuses.get("검왕", 0)) > 0:
            power_lines.append("검왕: 무기 위력 보정 +2")
    if weapon in ("티비아", "파시아"):
        durability = get_weapon_durability(ch, weapon)
        if durability:
            lost = int(durability["max_hp"]) - int(durability["hp"])
            ten_percent_steps = (lost * 10) // int(durability["max_hp"])
            per_step = 5 if weapon == "티비아" else 3
            bonus = ten_percent_steps * per_step
            if bonus:
                power_lines.append(
                    f"{weapon}: 잃은 {'체력' if weapon in ('티비아', '파시아') else '내구도'} 10%당 최종 위력 +{per_step} (현재 +{bonus})"
                )
    if ch.get("armor") == "도깨비팔":
        bonus = int(ch.setdefault("weapon_state", {}).get("turn_power_bonus", 0))
        if bonus:
            power_lines.append(f"도깨비팔 추력: 이번 턴 최종 위력 +{bonus}")
    if weapon == "라미에르[황혼]":
        power_lines.append("노을등: 최종 위력 +4")
    elif weapon == "코프레 드 샹드르":
        power_lines.append(f"기폭: 코인 수에 따른 최종 위력 +{2 * int(skill.get('coins', 0))}")
    elif weapon == "벤티쿠네오스":
        power_lines.append("박힌 쐐기: 20% 확률로 최종 위력 +4")
    elif weapon == "무딘 날 단검":
        power_lines.append("제발 한 번만: 20% 확률로 최종 위력 +3")
    elif weapon == "천퇴성도":
        uses = int(ch.setdefault("weapon_state", {}).get("천퇴성도_uses", 0))
        if uses < 4:
            power_lines.append(f"효표탄 ({uses}/4): 최종 위력 +1")
        elif uses < 8:
            power_lines.append(f"맹호표탄 ({uses - 4}/4): 최종 위력 +2")
        else:
            power_lines.append("오버히트: 최종 위력 -4 / 합 위력 -2")
    if int(statuses.get("오버히트", 0)) > 0 and weapon != "천퇴성도":
        power_lines.append("오버히트: 합 위력 -2")
    if int(statuses.get("용의 기운", 0)) > 0:
        power_lines.append(f"용의 기운: 합 위력 +{2 * int(statuses['용의 기운'])}")
    for fate_buff in ("잔", "극"):
        if int(statuses.get(fate_buff, 0)) > 0:
            power_lines.append(f"{fate_buff} 보유: 합 위력 +3")
    if int(statuses.get("빙결", 0)) > 0:
        power_lines.append(f"빙결: 합 위력 -{2 * int(statuses['빙결'])}")
    if int(statuses.get("실명", 0)) > 0:
        power_lines.append(f"실명: 합 위력 -{2 * int(statuses['실명'])}")
    if ch.get("artifact") == "검영참" and name in SWORDSMANSHIP_SKILLS:
        power_lines.append("검영: 합 위력 +1")
    if ch.get("artifact") == "혈서" and int(ch.get("hp", 0)) < int(ch.get("max_hp", 100)) * 0.5:
        power_lines.append("결심: 합 위력 +1")
    evasion_bonus = evasion_modifier(ch)
    if evasion_bonus:
        power_lines.append(f"회피 합산값 보정: +{evasion_bonus}")

    if int(skill.get("coins", 0)):
        artifact_bonus = 10 if int(skill["coins"]) == 1 else -5
        if ch.get("artifact") == "일격시(一擊弑)":
            power_lines.append(f"일격시: 코인 위력 {artifact_bonus:+d}" + (" / 합 위력 +3" if int(skill["coins"]) == 1 else ""))

    gimmick_lines = []
    keyword_names = [str(entry.get("name", "")) for entry in load_status_keywords()]
    relevant = [
        keyword for keyword in keyword_names
        if keyword and keyword in raw and status_is_active(statuses.get(keyword, 0))
    ]
    for keyword in relevant:
        gimmick_lines.append(f"{keyword}: {statuses.get(keyword, 0)}")
    if name == "츠루기리":
        bonus = int(statuses.get("송학", 0)) // 2 * 2
        gimmick_lines.append(f"송학: 최종 위력 +{bonus}")
    elif name == "억새흘리기":
        bonus = int(statuses.get("억새", 0)) // 2 * 3
        gimmick_lines.append(f"억새: 최종 위력 +{bonus}")
    elif name == "사쿠라센":
        bonus = int(statuses.get("청벚꽃", 0)) // 2 * 2
        gimmick_lines.append(f"청벚꽃: 최종 위력 +{bonus}")
    elif name == "코오쟌":
        bonus = sum(int(statuses.get(k, 0)) // 2 for k in ("송학", "억새", "청벚꽃")) * 5
        gimmick_lines.append(f"송학·억새·청벚꽃 소모 시 추가 위력 +{bonus}")
        if ch.get("armor") == "쿠로후쿠":
            gimmick_lines.append("쿠로후쿠 [격일]: 합 위력 +3")
        if ch.get("artifact") == "카토우":
            gimmick_lines.append("카토우 [스테키]: 각 패의 짝수분만 소모, 홀수면 1장 보존")
    elif name == "식검사적세":
        breath_bonus = int(statuses.get("호흡", 0)) // 3
        gimmick_lines.append(f"호흡: 합 위력 +{breath_bonus}")
        gimmick_lines.append(f"制 {int(statuses.get('制', 0))} / 獨 {int(statuses.get('獨', 0))}: 코스트 감소 최대 5")
    elif name == "진전살적세" and int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
        gimmick_lines.append("제독검세 보유: 制 +2 / 이 스킬 공격 코인 위력 +2")
    elif name == "향우격적세" and int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
        gimmick_lines.append("제독검세 보유: 獨 +2 / 합 위력 +2 / 공격 코인 위력 +1")
    elif name == "초퇴방적세":
        control = int(statuses.get("制", 0))
        independence = int(statuses.get("獨", 0))
        gimmick_lines.append(f"制 {control} → {int(control * 1.5)}, 獨 {independence} → {int(independence * 1.5)}")
        if int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
            gimmick_lines.append("제독검세 보유: 합 코인 위력 +1")
    elif name == "우회신향전" and int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
        gimmick_lines.append("제독검세 보유: 합 승리 시 制 +1, 獨 +1")
    elif name == "용약일자세" and int(statuses.get("제독검세(提督劍勢)", 0)) > 0:
        gimmick_lines.append("제독검세 보유: 호흡 +3")
    elif name == "광란의 유열(流悅)":
        gimmick_lines.append("합 위력 -2 / 합 패배 시 공격·코인 위력 +2 및 3회 재사용")
    if power_lines:
        embed.add_field(name="위력 보정", value=clip("\n".join(power_lines)), inline=False)
    if gimmick_lines:
        embed.add_field(name="기믹 키워드", value=clip("\n".join(gimmick_lines)), inline=False)
    if not power_lines and not gimmick_lines:
        embed.add_field(name="기믹 키워드 / 위력 보정", value="현재 적용 중인 추가 보정 없음", inline=False)
    return embed


def catalog_gimmick_lines(entry: dict) -> list[str]:
    """장비·아이템 카탈로그에서 설명과 고유 효과를 추립니다."""
    lines = []
    description = entry.get("desc") or entry.get("description") or entry.get("effect")
    if description:
        lines.append(str(description))
    for passive in entry.get("passives", []):
        if isinstance(passive, dict):
            name = str(passive.get("name", "고유 효과"))
            detail = str(passive.get("description", "")).strip()
            lines.append(f"**{name}**: {detail}" if detail else f"**{name}**")
        elif passive:
            lines.append(str(passive))
    activation = entry.get("activation", {})
    if activation:
        condition = activation.get("condition", {})
        cost = activation.get("cost", {})
        grant = activation.get("grant", {})
        if condition:
            stat = {"hp": "체력", "mentality": "정신력", "cost": "코스트"}.get(condition.get("stat"), condition.get("stat", "조건"))
            lines.append(f"사용 조건: {stat} {condition.get('operator', '>=')} {condition.get('value', 0)}")
        if cost.get("stat"):
            stat = {"hp": "체력", "mentality": "정신력", "cost": "코스트"}.get(cost["stat"], cost["stat"])
            lines.append(f"사용 비용: {stat} {int(cost.get('amount', 0))}")
        if grant.get("status"):
            lines.append(f"사용 효과: {grant['status']} {int(grant.get('amount', 1))} 부여")
    for variant in entry.get("skill_variants", []):
        if isinstance(variant, dict):
            lines.append(f"스킬 변형: {variant.get('skill', '?')} → {variant.get('variant', '?')}" + (f" ({variant['condition']})" if variant.get("condition") else ""))
    return lines


def skill_keyword_gimmick_lines(skill_names) -> list[str]:
    """스킬 원문에 등장하는 상태 키워드의 설명을 모읍니다."""
    catalog = load_status_keywords()
    skills = load_skills()
    raw_text = "\n".join(str(skills.get(name, {}).get("raw", "")) for name in skill_names)
    matched = []
    for entry in catalog:
        name = str(entry.get("name", "")).strip()
        desc = str(entry.get("desc", "")).strip()
        if not name or not desc:
            continue
        found = f"[{name}]" in raw_text if len(name) == 1 else name in raw_text
        if found:
            matched.append((name, desc))
    matched.sort(key=lambda item: (-len(item[0]), item[0]))
    return [f"**{name}**: {desc}" for name, desc in matched]


def skill_acquisition_description(skill_name: str) -> str:
    skill = load_skills().get(skill_name)
    if not skill:
        return "스킬 설명을 찾을 수 없습니다."
    lines = [str(skill.get("raw", skill.get("line", "설명 없음")))]
    keywords = skill_keyword_gimmick_lines([skill_name])
    if keywords:
        lines.append("관련 키워드 기믹:\n" + "\n".join(keywords))
    return "\n".join(lines)


def build_gimmick_embed(uid: str) -> discord.Embed:
    ch = CHARACTERS[uid]
    embed = discord.Embed(title=f"기믹 도감 — {ch['name']}", description="현재 보유한 스킬·아이템과 장착 장비의 설명 및 고유 효과입니다.", color=discord.Color.blurple())
    skills = load_skills()
    skill_names = list(dict.fromkeys(available_character_skills(ch) + list(ch.get("temporary_skills", []))))
    skill_lines = []
    tier_catalog = load_skill_tiers()
    for name in skill_names:
        skill = skills.get(name)
        if skill:
            tier = ch.get("skill_tiers", {}).get(name, tier_catalog.get(name))
            prefix = f"**{name}**" + (f" ({tier})" if tier else "")
            skill_lines.append(prefix + "\n" + str(skill.get("raw", skill.get("line", "설명 없음"))))
        else:
            skill_lines.append(f"**{name}** — skills.json에 등록되지 않음")
    embed.add_field(name="보유 스킬 및 임시 스킬", value=clip("\n\n".join(skill_lines) or "없음"), inline=False)

    keyword_lines = skill_keyword_gimmick_lines(skill_names)
    embed.add_field(
        name="스킬에 사용되는 키워드 기믹",
        value=clip("\n".join(keyword_lines) or "보유 스킬에서 참조하는 키워드 기믹 없음"),
        inline=False,
    )

    equipment = load_equipment()
    gear_lines = []
    for slot, group, label in (("weapon", "weapons", "무기"), ("armor", "armors", "방어구"), ("artifact", "artifacts", "아티팩트")):
        name = ch.get(slot)
        if not name:
            gear_lines.append(f"**{label}**: 없음")
            continue
        entry = next((item for item in equipment.get(group, []) if item.get("name") == name), {})
        details = catalog_gimmick_lines(entry)
        if slot == "weapon":
            bonus = weapon_property_power_bonus(entry, ["베기", "타격", "마법"])
            if bonus:
                details.append(f"무기 위력 보정(성질 기준): {bonus:+d}")
            if name in WEAPON_DURABILITY_MAX:
                durability = get_weapon_durability(ch, name)
                details.append(f"{'체력' if name in ('티비아', '파시아') else '내구도'}: {durability['hp']} / {durability['max_hp']}")
        gear_lines.append(f"**{label}: {name}**" + ("\n" + "\n".join(details) if details else "\n고유 효과 설명 없음"))
    for gift_slot, gift_label in (("ego_gift_hp", "체력 에고기프트"), ("ego_gift_clash", "합 위력 에고기프트")):
        gift_name = ch.get(gift_slot)
        if gift_name:
            gift_entry = ego_gift_entry(gift_name)
            gift_details = catalog_gimmick_lines(gift_entry)
            gear_lines.append(
                f"**{gift_label}: {gift_name}**"
                + ("\n" + "\n".join(gift_details) if gift_details else "\n등록된 고유 효과 설명 없음")
            )
        else:
            gear_lines.append(f"**{gift_label}**: 없음")
    embed.add_field(name="장착 장비 기믹", value=clip("\n\n".join(gear_lines)), inline=False)

    item_catalog = {str(item.get("name", "")): item for item in load_items()}
    item_lines = []
    for name, count in ch.setdefault("items", {}).items():
        if int(count) <= 0:
            continue
        details = catalog_gimmick_lines(item_catalog.get(name, {}))
        item_lines.append(f"**{name}**" + ("" if item_is_non_stackable(name) else f" ×{int(count)}") + ("\n" + "\n".join(details) if details else "\n설명 없음"))
    embed.add_field(name="보유 아이템 기믹", value=clip("\n\n".join(item_lines) or "없음"), inline=False)

    status_lines = [f"• {name}: {value}" for name, value in ch.setdefault("statuses", {}).items() if status_is_active(value)]
    embed.add_field(name="현재 보유 기믹 키워드", value=clip("\n".join(status_lines) or "없음"), inline=False)
    embed.set_footer(text="재화와 제작 재료는 전투 기믹 설명이 없어 이 목록에서 제외됩니다.")
    return embed


async def enemy_status_autocomplete(interaction: discord.Interaction, current: str):
    uid = str(interaction.user.id)
    _, battle = find_battle_for_interaction(interaction, uid)
    if not battle or uid not in battle.get("players", []) + battle.get("enemies", []):
        return []
    opposing = battle["enemies"] if uid in battle["players"] else battle["players"]
    return [
        app_commands.Choice(name=f"{CHARACTERS[target_uid]['name']} ({'적' if target_uid in battle['enemies'] else '플레이어'})"[:100], value=str(target_uid))
        for target_uid in opposing
        if target_uid in CHARACTERS and (
            current.casefold() in str(CHARACTERS[target_uid].get("name", "")).casefold()
            or current.casefold() in str(target_uid).casefold()
        )
    ][:25]


@bot.tree.command(name="기믹보기", description="내 스킬·아이템·장착 장비의 기믹과 설명을 확인합니다.")
async def view_gimmicks(interaction: discord.Interaction):
    uid = str(interaction.user.id)
    if uid not in CHARACTERS:
        await reply_error(interaction, "등록된 캐릭터가 없습니다. 먼저 /등록을 해주세요.")
        return
    await interaction.response.send_message(embed=build_gimmick_embed(uid), ephemeral=True)


@bot.tree.command(name="적정보", description="상대의 체력·상태와 이번 턴 사용 예정 스킬을 확인합니다.")
@app_commands.describe(target="상태를 확인할 상대 팀 캐릭터")
@app_commands.autocomplete(target=enemy_status_autocomplete)
async def view_enemy_status(interaction: discord.Interaction, target: str):
    uid = str(interaction.user.id)
    battle_key, battle = find_battle_for_interaction(interaction, uid)
    if not battle or uid not in battle.get("players", []) + battle.get("enemies", []):
        await reply_error(interaction, "현재 전투에 참여 중인 캐릭터만 사용할 수 있습니다.")
        return
    opposing = battle["enemies"] if uid in battle["players"] else battle["players"]
    target_uid = str(target)
    if target_uid not in opposing or target_uid not in CHARACTERS:
        await reply_error(interaction, "대상은 현재 전투의 상대 팀 캐릭터여야 합니다.")
        return

    enemy = CHARACTERS[target_uid]
    embed = discord.Embed(title=f"상대 정보 — {enemy['name']}", color=discord.Color.dark_red() if is_dead(enemy) else discord.Color.orange())
    embed.add_field(name="체력", value=f"{max(0, int(enemy.get('hp', 0)))} / {max(1, int(enemy.get('max_hp', 100)))}" + (" · 사망" if is_dead(enemy) else ""), inline=True)
    embed.add_field(name="정신력", value=f"{clamp_mentality(enemy.get('mentality', 0)):+d} / 30", inline=True)
    embed.add_field(name="코스트", value=f"{int(enemy.get('cost', 0))} / {int(enemy.get('max_cost', 10))}", inline=True)

    statuses = enemy.setdefault("statuses", {})
    status_lines = [f"• **{name}**: {value}" for name, value in statuses.items() if status_is_active(value)]
    embed.add_field(name="상태이상 및 키워드", value=clip("\n".join(status_lines) or "현재 적용 중인 상태이상 없음"), inline=False)

    defense_lines = [f"• {entry.get('kind', '방어')}: {int(entry.get('amount', 0)):+d}" for entry in enemy.get("turn_defenses", [])]
    embed.add_field(name="이번 턴 방어 효과", value=clip("\n".join(defense_lines) or "없음"), inline=False)

    skill_catalog = load_skills()
    skill_names = list(dict.fromkeys(available_character_skills(enemy) + list(enemy.get("temporary_skills", []))))
    skill_lines = []
    for skill_name in skill_names:
        skill = skill_catalog.get(skill_name)
        if skill:
            skill_lines.append(f"**{skill_name}**\n{skill_acquisition_description(skill_name)}")
        else:
            skill_lines.append(f"**{skill_name}**")
    embed.add_field(name="보유 스킬과 스킬 기믹", value=clip("\n\n".join(skill_lines) or "확인 가능한 스킬 없음"), inline=False)
    # 이번 턴 적 AI가 예약한 행동을 우선 표시하고, 아직 큐 생성 전이면 패턴으로 미리보기합니다.
    current_turn_skills = []
    queued = battle.get("queues", {}).get(target_uid, [])
    current_turn_skills = [
        str(action.get("skill", ""))
        for action in queued
        if action.get("enemy_ai") and action.get("skill")
    ]
    if not current_turn_skills and target_uid in battle.get("enemies", []):
        ai = battle.get("enemy_ai", {}).get(target_uid)
        if ai:
            preset = load_enemy_presets().get(ai.get("preset"), {})
            pattern = preset.get("pattern", [])
            forced = enemy.setdefault("weapon_state", {}).get("낙상_강제행동")
            extra_forced = enemy.setdefault("weapon_state", {}).get("낙상_추가행동")
            if forced:
                current_turn_skills = [str(forced)] + ([str(extra_forced)] if extra_forced else [])
            elif enemy.get("enemy_preset") == "응룡":
                phase = int(enemy.setdefault("weapon_state", {}).get("응룡_phase", 1))
                phase_pattern = preset.get("phase2_pattern", []) if phase >= 2 else pattern
                if phase_pattern:
                    phase_round = max(1, int(battle.get("round", 1)) - int(enemy.setdefault("weapon_state", {}).get("응룡_phase_start_round", 0))) if phase >= 2 else int(battle.get("round", 1))
                    actions = phase_pattern[(phase_round - 1) % len(phase_pattern)]
                    current_turn_skills = [str(name) for name, count in actions for _ in range(int(count))]
            elif enemy.get("enemy_preset") == "지혜의 뱀":
                total_fruit = sum(max(0, int(CHARACTERS[x].setdefault("statuses", {}).get("첫 죄의 과실", 0))) for x in battle.get("players", []) + battle.get("enemies", []) if x in CHARACTERS)
                selected = preset.get("alternate_pattern", []) if total_fruit >= 6 else pattern
                if selected:
                    actions = selected[(int(battle.get("round", 1)) - 1) % len(selected)]
                    current_turn_skills = [str(name) for name, count in actions for _ in range(int(count))]
            elif pattern:
                actions = pattern[(int(battle.get("round", 1)) - 1) % len(pattern)]
                current_turn_skills = [str(name) for name, count in actions for _ in range(int(count))]
            else:
                current_turn_skills = [
                    str(entry.get("name", ""))
                    for entry in enemy.get("skills", [])
                    if isinstance(entry, dict) and entry.get("name")
                ]
            if enemy.get("enemy_preset") == "소지 아비 마리" and (
                int(enemy.setdefault("statuses", {}).get("잔", 0)) > 0
                or int(enemy.setdefault("statuses", {}).get("극", 0)) > 0
            ):
                current_turn_skills.append("소지 아비 마리 - 공간참")
            if enemy.get("enemy_preset") == "응룡":
                has_maehwachim = any(
                    CHARACTERS.get(member_uid)
                    and str(CHARACTERS[member_uid].get("enemy_preset", "")).endswith("매화침")
                    and not is_dead(CHARACTERS[member_uid])
                    for member_uid in battle.get("enemies", [])
                )
                if has_maehwachim:
                    current_turn_skills.append("응룡 - 낙뢰")
            if enemy.get("enemy_preset") == "놀아줄래":
                kids_alive = any(
                    CHARACTERS.get(member_uid)
                    and str(CHARACTERS[member_uid].get("enemy_preset", "")).startswith("놀아줄래 - ")
                    and not is_dead(CHARACTERS[member_uid])
                    for member_uid in battle.get("enemies", [])
                )
                if not kids_alive:
                    current_turn_skills = ["영원히 같이 놀자~!"]
    turn_skill_lines = [f"• {name}" for name in current_turn_skills if name]
    embed.add_field(
        name=f"이번 턴 사용 예정 스킬 ({len(turn_skill_lines)}개)",
        value=clip("\n".join(turn_skill_lines) or "확인 가능한 예정 스킬 없음"),
        inline=False,
    )

    equipment = load_equipment()
    gear_lines = []
    for slot, group, label in (("weapon", "weapons", "무기"), ("armor", "armors", "방어구"), ("artifact", "artifacts", "아티팩트")):
        gear_name = enemy.get(slot) or (enemy.get("enemy_weapon") if slot == "weapon" else None)
        if not gear_name:
            gear_lines.append(f"**{label}**: 없음")
            continue
        entry = next((item for item in equipment.get(group, []) if item.get("name") == gear_name), {})
        details = catalog_gimmick_lines(entry)
        if slot == "weapon" and enemy.get("enemy_weapon_bonus"):
            bonus = enemy["enemy_weapon_bonus"]
            for key, display in (("slashing_power", "베기 위력"), ("other_power", "타격 위력"), ("magic_power", "마법 위력")):
                if int(bonus.get(key, 0)):
                    details.append(f"{display} {int(bonus[key]):+d}")
        gear_lines.append(f"**{label}: {gear_name}**" + ("\n" + "\n".join(details) if details else "\n등록된 고유 효과 설명 없음"))
    if enemy.get("enemy_passive"):
        gear_lines.append(f"**적 고유 패시브**\n{enemy['enemy_passive']}")
    embed.add_field(name="장비 및 고유 기믹", value=clip("\n\n".join(gear_lines)), inline=False)

    item_catalog = {str(item.get("name", "")): item for item in load_items()}
    item_lines = []
    for item_name, count in enemy.setdefault("items", {}).items():
        if int(count) <= 0:
            continue
        details = catalog_gimmick_lines(item_catalog.get(item_name, {}))
        item_lines.append(f"**{item_name} ×{int(count)}**" + ("\n" + "\n".join(details) if details else "\n설명 없음"))
    if item_lines:
        embed.add_field(name="보유 아이템 기믹", value=clip("\n\n".join(item_lines)), inline=False)
    embed.set_footer(text=f"전투 {int(battle.get('round', 1))}턴")
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def skill_autocomplete(interaction: discord.Interaction, current: str):
    selected_user = getattr(interaction.namespace, "user", None)
    uid = str(getattr(selected_user, "id", selected_user) or interaction.user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        return []
    _, battle = find_battle_for_interaction(interaction, uid)
    if not battle or uid not in battle["players"] + battle["enemies"]:
        return []
    if ego_is_active(ch):
        available = ego_skill_names(ch)
    else:
        available = available_character_skills(ch)
        available.extend(n for n in ch.get("temporary_skills", []) if n not in available)
    catalog = load_skills()
    queued_skills = {
        str(entry.get("skill", ""))
        for entry in battle.get("queues", {}).get(uid, [])
    }
    choices = []
    for name in available:
        if current.lower() not in name.lower():
            continue
        skill_data = catalog.get(name)
        if not skill_data:
            continue
        cost = effective_skill_cost(ch, skill_data)
        display_name = "".join(char + ("\u0336" if name in queued_skills else "") for char in name)
        suffix = " (예약됨)" if name in queued_skills else ""
        choices.append(
            app_commands.Choice(
                name=f"{display_name}{suffix} (코스트 {cost})"[:100],
                value=name[:100],
            )
        )
    return choices[:25]


async def skill_target_autocomplete(interaction: discord.Interaction, current: str):
    selected_user = getattr(interaction.namespace, "user", None)
    uid = str(getattr(selected_user, "id", selected_user) or interaction.user.id)
    battle_key, battle = find_battle_for_interaction(interaction, uid)
    if battle and uid in battle["players"] + battle["enemies"]:
        opposing = battle["enemies"] if uid in battle["players"] else battle["players"]
        choices = []
        for target_uid in opposing:
            target_ch = CHARACTERS.get(target_uid)
            if not target_ch or is_dead(target_ch):
                continue
            target_name = str(target_ch.get("name", target_uid))
            if current.lower() in target_name.lower() or current.lower() in str(target_uid).lower():
                choices.append(app_commands.Choice(
                    name=(f"{target_name} (플레이어)" if target_uid in battle["players"] else f"{target_name} ({target_ch.get('enemy_type', '적 프리셋')}" + (f" · {target_ch.get('enemy_grade')}" if target_ch.get("enemy_grade") else "") + ")")[:100],
                    value=str(target_uid)[:100],
                ))

            # 보스/환상체의 자동 패턴 스킬은 적 이름과 별개로 검색할 수 있습니다.
            ai = battle.get("enemy_ai", {}).get(target_uid)
            if target_uid in battle["enemies"] and ai:
                preset = load_enemy_presets().get(ai.get("preset"), {})
                pattern = preset.get("pattern", [])
                pattern_names = []
                if pattern:
                    turn_actions = pattern[(int(battle.get("round", 1)) - 1) % len(pattern)]
                    pattern_names = [str(entry[0]) for entry in turn_actions if entry]
                else:
                    pattern_names = [
                        str(entry.get("name", ""))
                        for entry in target_ch.get("skills", [])
                        if isinstance(entry, dict) and entry.get("name")
                    ]
                forced = target_ch.setdefault("weapon_state", {}).get("낙상_강제행동")
                extra_forced = target_ch.setdefault("weapon_state", {}).get("낙상_추가행동")
                if forced:
                    pattern_names = [str(forced)] + ([str(extra_forced)] if extra_forced else [])
                for enemy_skill_name in dict.fromkeys(pattern_names):
                    label = f"{target_name} — {enemy_skill_name}"
                    # 실제 적 UID가 길어도 Discord의 autocomplete value 100자 제한에 걸리지 않도록 짧은 토큰을 사용합니다.
                    global ENEMY_SKILL_TARGET_COUNTER
                    ENEMY_SKILL_TARGET_COUNTER += 1
                    token = str(ENEMY_SKILL_TARGET_COUNTER)
                    ENEMY_SKILL_TARGETS[token] = (battle_key, str(target_uid), enemy_skill_name)
                    value = f"__enemy_skill__:{token}"
                    if current.lower() in label.lower():
                        choices.append(app_commands.Choice(name=label[:100], value=value))

        return choices[:25]

    return [
        app_commands.Choice(name=str(ch.get("name", target_uid))[:100], value=str(target_uid)[:100])
        for target_uid, ch in CHARACTERS.items()
        if current.lower() in str(ch.get("name", target_uid)).lower()
        or current.lower() in str(target_uid).lower()
    ][:25]


@bot.tree.command(name="스킬사용", description="보유한 스킬을 사용합니다. (코스트 차감)")
@app_commands.describe(
    skill="사용할 스킬",
    user="사용자 (생략 시 본인)",
    target="대상 캐릭터 또는 적 프리셋의 스킬",
)
@app_commands.autocomplete(skill=skill_autocomplete, target=skill_target_autocomplete)
async def use_skill(
    interaction: discord.Interaction,
    skill: Optional[str] = None,
    user: Optional[discord.User] = None,
    target: Optional[str] = None,
):
    uid = str((user or interaction.user).id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록되지 않은 사용자입니다. `/등록` 을 먼저 해주세요.")
        return
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터이거나 서버 관리 권한이 있어야 합니다.")
        return

    battle_key, battle = find_battle_for_interaction(interaction, uid)
    if not battle:
        await reply_error(interaction, "현재 진행 중인 전투가 없습니다. /전투시작으로 전투를 시작한 뒤 사용할 수 있습니다.")
        return
    participants = battle["players"] + battle["enemies"]
    if uid not in participants:
        await reply_error(interaction, "현재 전투에 참여 중인 캐릭터만 /스킬사용을 사용할 수 있습니다.")
        return
    if skill is None:
        if not ch.get("ego_ever_awakened") or not ego_config_for(ch):
            await reply_error(interaction, "아직 E.G.O를 최초 개화하지 않았습니다. 캐릭터별 최초 개화 조건을 충족해야 합니다.")
            return
        if ego_is_active(ch):
            await reply_error(interaction, f"현재 **{ch.get('ego_state', {}).get('name')}** E.G.O가 개화 중입니다.")
            return
        if uid in battle.setdefault("ego_used", []):
            await reply_error(interaction, "이번 전투에서는 이미 E.G.O를 개화했습니다.")
            return
        await interaction.response.send_message(
            content=f"**{ch['name']} — {ch['ego_awakened_name']}**\n전투당 1회 E.G.O를 개화할 수 있습니다.",
            view=EgoAwakenView(uid, battle_key), ephemeral=True,
        )
        return
    temporary_available = bool(battle and uid in battle["players"] + battle["enemies"] and skill in ch.get("temporary_skills", []))
    ego_available = ego_is_active(ch) and skill in ego_skill_names(ch)
    disabled_skill = ch.setdefault("weapon_state", {}).get("disabled_skill_next_turn")
    if disabled_skill and skill == disabled_skill:
        await reply_error(interaction, f"번개모양 과자 효과로 이번 턴 **{skill}**을(를) 사용할 수 없습니다.")
        return
    if skill not in available_character_skills(ch) and not temporary_available and not ego_available:
        await reply_error(interaction, f"`{skill}` 스킬을 보유하고 있지 않거나 현재 사용할 수 있는 임시 스킬이 아닙니다.")
        return
    found = load_skills().get(skill)
    if not found:
        await reply_error(interaction, f"`{skill}` 스킬이 skills.json 에 없습니다.")
        return
    if skill == "코오쟌":
        hand_statuses = ch.setdefault("statuses", {})
        insufficient_hands = [
            name for name in ("송학", "억새", "청벚꽃")
            if int(hand_statuses.get(name, 0)) < 2
        ]
        if insufficient_hands:
            details = " / ".join(
                f"{name} {int(hand_statuses.get(name, 0))}" for name in insufficient_hands
            )
            await reply_error(
                interaction,
                f"코오쟌은 송학·억새·청벚꽃 패가 각각 2개 이상 있어야 사용할 수 있습니다. 부족: {details}"
            )
            return
    random_source = None
    random_source_cost = None
    if skill == "도박수":
        random_source = "도박수"
        random_source_cost = effective_skill_cost(ch, found)
        skill_catalog = load_skills()
        skill_pool = []
        for candidate_name in available_character_skills(ch):
            candidate = skill_catalog.get(candidate_name)
            if not candidate or candidate_name == "도박수":
                continue
            if missing_special_gear(ch, candidate):
                continue
            if "베기" in candidate.get("props", []) and not has_weapon(ch) and not skill_can_be_used_without_weapon(candidate):
                continue
            if any(req == "무기" and not has_weapon(ch) for req in candidate.get("requires", [])) and not skill_can_be_used_without_weapon(candidate):
                continue
            keyword_names = {str(entry["name"]) for entry in load_status_keywords()}
            if any(req in keyword_names and int(ch.setdefault("statuses", {}).get(req, 0)) <= 0
                   for req in candidate.get("requires", [])):
                continue
            skill_pool.append(candidate_name)
        if not skill_pool:
            await reply_error(interaction, "도박수로 무작위 발동할 보유 스킬이 없습니다.")
            return
        skill = random.choice(skill_pool)
        found = load_skills()[skill]
    requires_enemy_target = (
        found["coins"] > 0
        or "합값으로 계산" in found["raw"]
        or "상대 위력" in found["raw"]
    )
    if not battle and requires_enemy_target and target is None:
        await reply_error(interaction, "대상 지정이 필요한 기술입니다. 상대를 지정하세요.")
        return

    # 대상이 필요하지 않은 지원/수비 기술은 대상 미지정 시 자신에게 적용합니다.
    if not requires_enemy_target and found["coins"] == 0 and target is None:
        target = str((user or interaction.user).id)

    # 전투 중에는 스킬을 즉시 발동하지 않고 예약한다.
    if battle:
        participants = battle["players"] + battle["enemies"]
        if uid not in participants:
            await reply_error(interaction, "현재 전투의 참가자가 아닙니다.")
            return
        target_uid = str(target) if target else None
        target_skill_name = None
        if target_uid and target_uid.startswith("__enemy_skill__:"):
            try:
                token = target_uid.split(":", 1)[1]
                target_battle_key, resolved_uid, target_skill_name = ENEMY_SKILL_TARGETS[token]
                if target_battle_key != battle_key:
                    raise KeyError(token)
                target_uid = resolved_uid
            except (ValueError, KeyError):
                await reply_error(interaction, "적 스킬 대상 정보가 만료되었거나 올바르지 않습니다. 자동완성 목록에서 다시 선택하세요.")
                return
        opposing_team_ids = battle["enemies"] if uid in battle["players"] else battle["players"]
        if target_uid and target_uid not in participants:
            await reply_error(interaction, "대상은 현재 전투 참가자만 지정할 수 있습니다.")
            return
        # 적 스킬을 지정한 경우 대상은 생존 캐릭터가 아니라 해당 스킬의 소유 적이다.
        # 예약 시점에는 캐릭터 생존 여부 검사로 잘못 거부하지 않는다.
        if target_uid and not target_skill_name and is_dead(CHARACTERS[target_uid]):
            await reply_error(interaction, "대상은 현재 전투에 참가 중인 생존 캐릭터만 지정할 수 있습니다.")
            return
        if requires_enemy_target:
            if target_uid and target_uid not in opposing_team_ids:
                await reply_error(interaction, "대상은 현재 전투 중인 상대 팀 캐릭터여야 합니다.")
                return
            if target_skill_name and target_uid not in battle["enemies"]:
                await reply_error(interaction, "적 스킬 지정은 보스/환상체 등 적 프리셋에게만 사용할 수 있습니다.")
                return
            if target_uid is None:
                living_targets = [x for x in opposing_team_ids if not is_dead(CHARACTERS[x])]
                if not living_targets:
                    await reply_error(interaction, "대상으로 지정할 수 있는 생존 적이 없습니다.")
                    return
                target_uid = random.choice(living_targets)
        queued_actions = battle.setdefault("queues", {}).setdefault(uid, [])
        if random_source != "도박수" and any(entry.get("skill") == skill for entry in queued_actions):
            await reply_error(interaction, f"`{skill}`은(는) 이미 이번 턴에 예약되어 있습니다. 같은 스킬은 한 번만 예약할 수 있습니다.")
            return
        has_exclusive_queued = any(
            entry.get("skill") in EXCLUSIVE_CURRENT_COST_SKILLS for entry in queued_actions
        )
        if skill in EXCLUSIVE_CURRENT_COST_SKILLS and queued_actions:
            await reply_error(interaction, f"`{skill}`은(는) 해당 턴에 단독으로만 사용할 수 있습니다. 이미 예약한 스킬을 취소한 뒤 예약하세요.")
            return
        if has_exclusive_queued:
            await reply_error(interaction, "Furioso-Replica 또는 처분이 예약되어 있어 다른 스킬을 추가로 예약할 수 없습니다.")
            return

        # 예약 시점에도 장비/키워드 사용 조건을 확인한다.
        special_gear = missing_special_gear(ch, found)
        if special_gear:
            await reply_error(interaction, f"이 기술은 {special_gear}이(가) 필요합니다.")
            return
        if "베기" in found["props"] and not has_weapon(ch) and not skill_can_be_used_without_weapon(found):
            await reply_error(interaction, "베기 성질 스킬은 무기가 필요합니다. 캐릭터 관리에서 무기를 장착하세요.")
            return
        keyword_names = {str(e["name"]) for e in load_status_keywords()}
        for req in found["requires"]:
            if req == "무기" and not has_weapon(ch) and not skill_can_be_used_without_weapon(found):
                await reply_error(interaction, "무기가 필요한 스킬입니다. /캐릭터관리에서 무기를 장착하세요.")
                return
            if req in keyword_names and ch["statuses"].get(req, 0) <= 0:
                await reply_error(interaction, f"`{req}` 키워드가 필요합니다.")
                return
        cost_before = int(ch["cost"])
        skill_cost = (
            cost_before if skill in EXCLUSIVE_CURRENT_COST_SKILLS
            else random_source_cost if random_source else effective_skill_cost(ch, found)
        )
        if skill in EXCLUSIVE_CURRENT_COST_SKILLS and cost_before <= 0:
            await reply_error(interaction, f"`{skill}`을(를) 사용할 현재 코스트가 없습니다.")
            return
        if ch["cost"] < skill_cost:
            await reply_error(interaction, f"코스트가 부족합니다. (필요 {skill_cost} / 보유 {ch['cost']})")
            return
        ch["cost"] -= skill_cost
        battle["queues"][uid].append({
            "skill": skill, "target_uid": target_uid,
            "target_skill_name": target_skill_name,
            "random_source": random_source,
        })
        save_characters()
        await refresh_sheet(uid)
        target_name = CHARACTERS[target_uid]["name"] if target_uid else "미지정"
        if target_skill_name:
            target_name += f" — {target_skill_name}"
        info_embed = build_skill_info_embed(ch, found, cost_before, skill_cost)
        # E.G.O 개화 안내/버튼은 해당 캐릭터가 E.G.O를 보유하고 최초 개화한 경우에만 표시합니다.
        awaken_view = (
            EgoAwakenView(uid, battle_key)
            if ch.get("ego_ever_awakened") and ego_config_for(ch)
            and not ego_is_active(ch)
            and uid not in battle.setdefault("ego_used", [])
            else None
        )
        response_kwargs = {
            "content": f"**{ch['name']}** — **{random_source + ' → ' if random_source else ''}{skill}** 예약 완료. (대상: {target_name})",
            "embed": info_embed,
            "ephemeral": True,
        }
        # discord.py는 view=None을 전달하면 내부 ViewStore에서 is_finished() 호출 중 예외가 발생할 수 있다.
        if awaken_view is not None:
            response_kwargs["view"] = awaken_view
        await interaction.response.send_message(**response_kwargs)
        return

    # 전투 밖에서는 공격 기술의 대상을 직접 지정해야 합니다.
    if found["coins"] > 0 and target is None:
        await reply_error(interaction, "공격 기술은 대상을 지정해야 합니다.")
        return

    # --- 사용 조건 ---
    special_gear = missing_special_gear(ch, found)
    if special_gear:
        await reply_error(interaction, f"이 기술은 {special_gear}이(가) 필요합니다.")
        return
    if "베기" in found["props"] and not has_weapon(ch):
        await reply_error(interaction, "베기 성질 스킬은 무기가 필요합니다. 캐릭터 관리에서 무기를 장착하세요.")
        return
    keyword_names = {str(e["name"]) for e in load_status_keywords()}
    for req in found["requires"]:
        if req == "무기":
            if not has_weapon(ch) and not skill_can_be_used_without_weapon(found):
                await reply_error(interaction, "무기가 필요한 스킬입니다. `/캐릭터관리` 에서 무기를 장착하세요.")
                return
        elif req in keyword_names and ch["statuses"].get(req, 0) <= 0:
            await reply_error(interaction, f"`{req}` 키워드가 필요한 스킬입니다. (상태이상 `{req}` 보유 시 사용 가능)")
            return
    skill_cost = effective_skill_cost(ch, found)
    cost_before = int(ch["cost"])
    if ch["cost"] < skill_cost:
        await reply_error(
            interaction,
            f"코스트가 부족합니다. (필요 {skill_cost} / 보유 {ch['cost']})"
        )
        return

    ch["cost"] -= skill_cost

    # --- 주사위 (0+NdV) ---
    results, rate, _omitted = roll_skill(found, ch["mentality"], ch["statuses"], artifact=ch.get("artifact"))
    total = sum(results)
    final_total = total
    lines = []   # 판정 결과 줄

    mult = found["multiplier"]
    if mult:
        if chance_hit(mult["chance"]):
            final_total = int(total * mult["mult"])    # 소수점 버림
            lines.append(f"✅ 딜 {mult['mult']:g}배 ({mult['chance']:g}%) : {total} → {final_total}")
        else:
            lines.append(f"❌ 딜 {mult['mult']:g}배 ({mult['chance']:g}%) 실패")

    # --- 상태이상 부여 ---
    tuid = str(target) if target else None
    touched = set()
    for eff in found["effects"]:
        kw, pct = eff["keyword"], eff["chance"]
        if not chance_hit(pct):
            lines.append(f"❌ {kw} 부여 ({pct:g}%) 실패")
            continue
        if eff["target"] == "본인":
            who_ch, where = ch, "본인에게 적용"
            touched.add(uid)
        elif tuid and tuid in CHARACTERS:
            who_ch, where = CHARACTERS[tuid], f"{CHARACTERS[tuid]['name']}에게 적용"
            touched.add(tuid)
        else:
            who_ch, where = None, "상대에게 직접 적용 필요"
        if who_ch is not None:
            who_ch["statuses"][kw] = who_ch["statuses"].get(kw, 0) + 1
        lines.append(f"✅ {kw} 부여 ({pct:g}%) — {where}")

    # --- 즉시 스탯 변화 (예: 정신력 +10) ---
    for e in found["stat_effects"]:
        if e["stat"] == "hp" and int(e["amount"]) < 0:
            actual = apply_damage(ch, -int(e["amount"]))
            lines.append(f"{e['label']} -{actual} → `{ch['hp']}`")
        else:
            ch[e["stat"]] = clamp_mentality(ch[e["stat"]] + e["amount"]) if e["stat"] == "mentality" else ch[e["stat"]] + e["amount"]
            lines.append(f"{e['label']} {e['amount']:+d} → `{ch[e['stat']]}`")
    if found["name"] == "리로드":
        add_keyword(ch, "탄환", 3, lines=lines)
        add_keyword(ch, "호흡", 2, lines=lines)

    save_characters()

    embed = discord.Embed(
        title=f"{ch['name']} 님의 스킬 — {found['name']}",
        description=f"# {final_total}" if found["coins"] else "### 효과 발동",
        color=discord.Color.orange(),
    )
    if found["coins"]:
        embed.add_field(
            name="주사위 공식",
            value=f"`0+{found['coins']}d{found['value'] + skill_group_power_bonus(found, ch['statuses'])}` ({found['coins']}코인 / 코인값 +{found['value'] + skill_group_power_bonus(found, ch['statuses'])})",
            inline=True,
        )
        embed.add_field(name="최댓값 출현 확률", value=f"`{rate}%`", inline=True)
        embed.add_field(
            name="개별 주사위",
            value=" · ".join(f"**{r}**" if r == found["value"] else str(r) for r in results),
            inline=False,
        )
        embed.add_field(
            name="계산식",
            value=f"`0 + {' + '.join(map(str, results))} = {total}`",
            inline=False,
        )
    if found["props"]:
        embed.add_field(name="성질", value=" / ".join(found["props"]), inline=True)
    if lines:
        embed.add_field(name="판정", value=clip("\n".join(lines)), inline=False)

    # 수동 확인이 필요한 조건 (무기는 자동 확인함)
    manual = [f"{r} 필요" for r in found["requires"] if r != "무기" and r not in keyword_names]
    if manual:
        embed.add_field(name="확인 필요", value=" · ".join(manual), inline=False)
    if found["keyword_defs"]:
        embed.add_field(
            name="키워드",
            value=clip("\n".join(f"**{k}**: {v}" for k, v in found["keyword_defs"].items())),
            inline=False,
        )
    if found["notes"]:
        embed.add_field(
            name="메모",
            value=clip("\n".join(f"• {n}" for n in found["notes"])),
            inline=False,
        )

    info_embed = build_skill_info_embed(ch, found, cost_before, skill_cost)
    await interaction.response.send_message(embeds=[embed, info_embed])
    for t in touched | {uid}:
        await refresh_sheet(t)


# ==================================
# 봇 실행
# ==================================

@tasks.loop(minutes=1)
async def library_loan_expiry_loop():
    try:
        await refresh_expired_library_loans()
    except Exception as exc:
        # 일시적인 저장소/시트 갱신 오류로 자동 반납 루프 자체가 종료되지 않게 합니다.
        print(f"[도서관] 자동 반납 처리 중 오류: {type(exc).__name__}: {exc}")


@library_loan_expiry_loop.before_loop
async def before_library_loan_expiry_loop():
    await bot.wait_until_ready()


@bot.event
async def on_ready():
    if not library_loan_expiry_loop.is_running():
        library_loan_expiry_loop.start()
    # 재접속 직후에도 만료된 대여 기록을 즉시 정리합니다.
    try:
        await refresh_expired_library_loans()
    except Exception as exc:
        print(f"[도서관] 접속 직후 반납 처리 중 오류: {type(exc).__name__}: {exc}")
    await bot.tree.sync()
    print(f"로그인 완료: {bot.user}")


TOKEN = os.getenv("DISCORD_BOT_TOKEN")

if not TOKEN:
    raise RuntimeError("DISCORD_BOT_TOKEN 환경변수가 설정되지 않았습니다.")

bot.run(TOKEN)
