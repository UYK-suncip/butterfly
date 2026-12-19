import discord
from discord import app_commands
from discord.ext import commands
import random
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
EQUIP_FILE = DATA_DIR / "equipment.json"     # 무기/방어구/아티팩트 목록 (직접 수정 가능)
SKILL_FILE = DATA_DIR / "skills.json"        # 스킬 목록 (직접 수정 가능)

# 스킬 한 줄 = "이름: N코인 / 코인값 +V 합산값 [효과...] [코스트]"
DEFAULT_SKILLS = {
    "skills": [
        "주먹질: 3코인 / 코인값 +1 합산값 [3]",
    ]
}

DEFAULT_EQUIPMENT = {
    "weapons": [
        {"name": "맨주먹", "desc": "기본 무기"},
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


def load_characters() -> dict:
    if CHAR_FILE.exists():
        try:
            data = json.loads(CHAR_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print("characters.json 이 손상되어 빈 데이터로 시작합니다.")
            return {}
        # 이전 버전(스킬 전체를 저장) -> 스킬 이름 목록으로 변환
        for ch in data.values():
            ch["skills"] = [s["name"] if isinstance(s, dict) else s for s in ch.get("skills", [])]
        return data
    return {}


CHARACTERS: dict = load_characters()


def save_characters() -> None:
    _atomic_write(CHAR_FILE, CHARACTERS)


def load_equipment() -> dict:
    """호출할 때마다 파일을 읽으므로 봇을 끄지 않고도 목록을 수정할 수 있습니다."""
    if not EQUIP_FILE.exists():
        _atomic_write(EQUIP_FILE, DEFAULT_EQUIPMENT)
        return DEFAULT_EQUIPMENT
    try:
        data = json.loads(EQUIP_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        print("equipment.json 형식 오류 - 기본 목록을 사용합니다.")
        return DEFAULT_EQUIPMENT
    return data


def new_character(name: str) -> dict:
    # 초기 세팅: 체력 100, 정신력 0
    return {
        "name": name,
        "hp": 100,
        "mentality": 0,
        "cost": 0,
        "weapon": None,
        "armor": None,
        "artifact": None,
        "items": [],
        "statuses": [],
        "skills": [],
        "sheet": None,   # 시공록 메시지 위치 {"channel_id", "message_id"}
    }


# ==================================
# 스킬 파싱 / 굴림
# ==================================

SKILL_HEAD_RE = re.compile(r"^\s*([^:：]+?)\s*[:：]\s*(.+?)\s*$")
SKILL_COINS_RE = re.compile(r"(\d+)\s*코인")
SKILL_VALUE_RE = re.compile(r"코인값\s*([+-]?\s*\d+)")
BRACKET_RE = re.compile(r"\[([^\]]*)\]")


def parse_skill(text: str) -> dict:
    """예) 주먹질: 3코인 / 코인값 +1 합산값 [3]"""
    m = SKILL_HEAD_RE.match(text)
    if not m:
        raise ValueError("형식: `이름: N코인 / 코인값 +V 합산값 [코스트]`")
    name, body = m.group(1), m.group(2)

    coin_m = SKILL_COINS_RE.search(body)
    if not coin_m:
        raise ValueError("`N코인` 부분을 찾을 수 없습니다.")
    coins = int(coin_m.group(1))

    value_m = SKILL_VALUE_RE.search(body)
    value = int(value_m.group(1).replace(" ", "")) if value_m else 1

    # [ ] 안의 내용: 마지막 [숫자]는 코스트, 나머지는 효과/강화 조건 메모
    brackets = [b.strip() for b in BRACKET_RE.findall(body)]
    cost = 0
    if brackets and re.fullmatch(r"\d+", brackets[-1]):
        cost = int(brackets.pop())
    notes = [b for b in brackets if b]

    # N코인 / 코인값 +V  ->  0+VdN  (주사위 V개, 각 최댓값 N)
    if not 1 <= coins <= 1000:
        raise ValueError("코인(주사위 최댓값)은 1~1000이어야 합니다.")
    if not 1 <= value <= 100:
        raise ValueError("코인값(주사위 개수)은 1~100이어야 합니다.")

    return {
        "name": name.strip(),
        "raw": text.strip(),
        "coins": coins,
        "value": value,
        "sum": "합산값" in body,
        "cost": cost,
        "notes": notes,
    }


def roll_skill(skill: dict, mentality: int):
    """스킬을 0+VdN 으로 굴립니다. (V = 코인값, N = 코인 수)
    주사위마다 (50 + 정신력)% 확률로 최댓값 N, 아니면 0~N-1. 기존 /roll 과 같은 규칙입니다."""
    rate = max(0, min(100, 50 + mentality))
    n = skill["coins"]
    results = []
    for _ in range(skill["value"]):
        if random.random() < rate / 100:
            results.append(n)
        else:
            results.append(random.randint(0, n - 1))
    return results, rate


def load_skills() -> dict:
    """skills.json -> {스킬 이름: 파싱된 스킬}. 호출할 때마다 읽으므로 봇을 끄지 않고 수정 가능."""
    if not SKILL_FILE.exists():
        _atomic_write(SKILL_FILE, DEFAULT_SKILLS)
    try:
        lines = json.loads(SKILL_FILE.read_text(encoding="utf-8")).get("skills", [])
    except json.JSONDecodeError:
        print("skills.json 형식 오류 - 기본 목록을 사용합니다.")
        lines = DEFAULT_SKILLS["skills"]

    skills = {}
    for line in lines:
        try:
            skill = parse_skill(str(line))
        except ValueError as e:
            print(f"skills.json 스킬 건너뜀: {line!r} ({e})")
            continue
        skills[skill["name"]] = skill
    return skills


# ==================================
# 공용 헬퍼
# ==================================

def clip(text: str, limit: int = 1024) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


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

    embed.add_field(name="체력", value=f"`{ch['hp']}`", inline=True)
    embed.add_field(name="정신력", value=f"`{ch['mentality']:+d}`", inline=True)
    embed.add_field(name="코스트", value=f"`{ch['cost']}`", inline=True)

    embed.add_field(name="무기", value=ch["weapon"] or "없음", inline=True)
    embed.add_field(name="방어구", value=ch["armor"] or "없음", inline=True)
    embed.add_field(name="아티팩트", value=ch["artifact"] or "없음", inline=True)

    embed.add_field(
        name="아이템",
        value=clip("\n".join(f"• {i}" for i in ch["items"]) or "없음"),
        inline=False,
    )
    embed.add_field(
        name="상태이상",
        value=clip("\n".join(f"• {s}" for s in ch["statuses"]) or "없음"),
        inline=False,
    )
    catalog = load_skills()
    skill_lines = [
        f"• {catalog[n]['raw']}" if n in catalog else f"• {n} (skills.json 에 없음)"
        for n in ch["skills"]
    ]
    embed.add_field(
        name="스킬",
        value=clip("\n".join(skill_lines) or "없음"),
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


# ==================================
# TRPG 주사위
# ==================================

@bot.tree.command(
    name="roll",
    description="TRPG 주사위를 굴립니다. (예: 5+3d6)"
)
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
# 캐릭터 관리 UI
# ==================================

def split_list(text: str) -> list:
    return [s.strip() for s in re.split(r"[,\n]+", text) if s.strip()]


class EquipSelect(discord.ui.Select):
    """무기 / 방어구 / 아티팩트 드롭다운 (equipment.json 기반)"""

    def __init__(self, uid: str, slot: str, row: int):
        label, key = EQUIP_SLOTS[slot]
        self.uid = uid
        self.slot = slot
        current = CHARACTERS[uid].get(slot)

        options = [discord.SelectOption(label="없음", value=NONE_VALUE, default=current is None)]
        seen = set()
        for entry in load_equipment().get(key, []):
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
        CHARACTERS[self.uid][self.slot] = None if value == NONE_VALUE else value
        save_characters()
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid), view=ManageView(self.uid)
        )
        await refresh_sheet(self.uid)


class StatsModal(discord.ui.Modal, title="수치 · 소지품 수정"):
    def __init__(self, uid: str):
        super().__init__()
        self.uid = uid
        ch = CHARACTERS[uid]
        self.hp = discord.ui.TextInput(label="체력", default=str(ch["hp"]), max_length=9)
        self.mentality = discord.ui.TextInput(label="정신력", default=str(ch["mentality"]), max_length=9)
        self.cost = discord.ui.TextInput(label="코스트 (전투용)", default=str(ch["cost"]), max_length=9)
        self.items = discord.ui.TextInput(
            label="아이템 (쉼표/줄바꿈으로 구분)",
            style=discord.TextStyle.paragraph,
            required=False,
            default=", ".join(ch["items"])[:1000],
            max_length=1000,
        )
        self.statuses = discord.ui.TextInput(
            label="상태이상 (쉼표/줄바꿈으로 구분)",
            style=discord.TextStyle.paragraph,
            required=False,
            default=", ".join(ch["statuses"])[:1000],
            max_length=1000,
        )
        for item in (self.hp, self.mentality, self.cost, self.items, self.statuses):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            hp = int(self.hp.value)
            mentality = int(self.mentality.value)
            cost = int(self.cost.value)
        except ValueError:
            await reply_error(interaction, "체력 / 정신력 / 코스트는 정수여야 합니다.")
            return

        ch = CHARACTERS[self.uid]
        ch["hp"], ch["mentality"], ch["cost"] = hp, mentality, cost
        ch["items"] = split_list(self.items.value)
        ch["statuses"] = split_list(self.statuses.value)
        save_characters()

        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid), view=ManageView(self.uid)
        )
        await refresh_sheet(self.uid)


class SkillSelect(discord.ui.Select):
    """스킬 드롭다운 - 여러 개 선택 가능 (skills.json 기반)"""

    def __init__(self, uid: str, row: int):
        self.uid = uid
        owned = set(CHARACTERS[uid]["skills"])

        options = []
        for name, sk in list(load_skills().items())[:25]:
            body = sk["raw"].split(":", 1)[-1].strip() if ":" in sk["raw"] else sk["raw"]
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
                placeholder="스킬 선택 (여러 개 가능)",
                min_values=0,
                max_values=len(options),
                options=options,
                row=row,
            )
        else:
            # 선택지가 비어 있으면 Discord 가 거부하므로 안내용 비활성 드롭다운
            super().__init__(
                placeholder="skills.json 에 스킬이 없습니다",
                options=[discord.SelectOption(label="없음", value="__none__")],
                disabled=True,
                row=row,
            )

    async def callback(self, interaction: discord.Interaction):
        ch = CHARACTERS[self.uid]
        shown = {o.value for o in self.options}
        # 드롭다운에 보이지 않는(25개 초과) 기존 스킬은 그대로 유지
        keep = [n for n in ch["skills"] if n not in shown]
        ch["skills"] = keep + list(self.values)
        save_characters()
        await interaction.response.edit_message(
            embed=build_sheet_embed(self.uid), view=ManageView(self.uid)
        )
        await refresh_sheet(self.uid)


class ManageView(discord.ui.View):
    def __init__(self, uid: str):
        super().__init__(timeout=900)
        self.uid = uid
        for row, slot in enumerate(EQUIP_SLOTS):     # 행 0~2: 무기 / 방어구 / 아티팩트
            self.add_item(EquipSelect(uid, slot, row))
        self.add_item(SkillSelect(uid, row=3))        # 행 3: 스킬

    @discord.ui.button(label="수치 · 소지품 수정", style=discord.ButtonStyle.primary, row=4)
    async def edit_stats(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(StatsModal(self.uid))


# ==================================
# 캐릭터 명령어
# ==================================

@bot.tree.command(name="등록", description="사용자 ID로 캐릭터를 생성합니다. (체력 100 / 정신력 0)")
@app_commands.describe(user="등록할 사용자 (멘션 또는 ID)", name="캐릭터 이름 (생략 시 디스코드 표시 이름)")
async def register(interaction: discord.Interaction, user: discord.User, name: Optional[str] = None):
    uid = str(user.id)
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터이거나 서버 관리 권한이 있어야 등록할 수 있습니다.")
        return
    if uid in CHARACTERS:
        await reply_error(interaction, f"이미 등록된 캐릭터입니다: **{CHARACTERS[uid]['name']}**")
        return

    CHARACTERS[uid] = new_character(name or user.display_name)
    save_characters()
    await interaction.response.send_message(
        f"**{CHARACTERS[uid]['name']}** 등록 완료! (체력 100 / 정신력 0)\n"
        "`/시공록` 으로 상태창을, `/캐릭터관리` 로 장비·스킬을 설정하세요."
    )


@bot.tree.command(name="시공록", description="캐릭터 상태창을 띄웁니다. 변경 시 이 메시지가 자동으로 수정됩니다.")
@app_commands.describe(user="대상 사용자 (생략 시 본인)")
async def sheet(interaction: discord.Interaction, user: Optional[discord.User] = None):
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
@app_commands.describe(user="대상 사용자 (생략 시 본인)")
async def manage(interaction: discord.Interaction, user: Optional[discord.User] = None):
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


# ==================================
# 스킬 사용
# ==================================

async def skill_autocomplete(interaction: discord.Interaction, current: str):
    target = getattr(interaction.namespace, "user", None)
    uid = str(getattr(target, "id", target) or interaction.user.id)
    ch = CHARACTERS.get(uid)
    if not ch:
        return []
    return [
        app_commands.Choice(name=n[:100], value=n[:100])
        for n in ch["skills"]
        if current.lower() in n.lower()
    ][:25]


@bot.tree.command(name="스킬사용", description="보유한 스킬을 사용합니다. (코스트 차감)")
@app_commands.describe(skill="사용할 스킬", user="사용자 (생략 시 본인)")
@app_commands.autocomplete(skill=skill_autocomplete)
async def use_skill(interaction: discord.Interaction, skill: str, user: Optional[discord.User] = None):
    uid = str((user or interaction.user).id)
    ch = CHARACTERS.get(uid)
    if not ch:
        await reply_error(interaction, "등록되지 않은 사용자입니다. `/등록` 을 먼저 해주세요.")
        return
    if not can_manage(interaction, uid):
        await reply_error(interaction, "본인 캐릭터이거나 서버 관리 권한이 있어야 합니다.")
        return

    if skill not in ch["skills"]:
        await reply_error(interaction, f"`{skill}` 스킬을 보유하고 있지 않습니다. `/캐릭터관리` 에서 선택하세요.")
        return
    found = load_skills().get(skill)
    if not found:
        await reply_error(interaction, f"`{skill}` 스킬이 skills.json 에 없습니다.")
        return
    if ch["cost"] < found["cost"]:
        await reply_error(
            interaction,
            f"코스트가 부족합니다. (필요 {found['cost']} / 보유 {ch['cost']})"
        )
        return

    results, rate = roll_skill(found, ch["mentality"])
    total = sum(results)
    ch["cost"] -= found["cost"]
    save_characters()

    embed = discord.Embed(
        title=f"{ch['name']} 님의 스킬 — {found['name']}",
        description=f"# {total}",
        color=discord.Color.orange(),
    )
    embed.add_field(
        name="주사위 공식",
        value=f"`0+{found['value']}d{found['coins']}` ({found['coins']}코인 / 코인값 +{found['value']})",
        inline=True,
    )
    embed.add_field(name="정신력", value=f"`{ch['mentality']:+d}`", inline=True)
    embed.add_field(name="최댓값 출현 확률", value=f"`{rate}%`", inline=True)
    embed.add_field(
        name="개별 주사위",
        value=" · ".join(f"**{r}**" if r == found["coins"] else str(r) for r in results),
        inline=False,
    )
    embed.add_field(name="계산식", value=f"`0 + {' + '.join(map(str, results))} = {total}`", inline=False)
    embed.add_field(
        name="코스트",
        value=f"`-{found['cost']}` → 남은 코스트 `{ch['cost']}`",
        inline=False,
    )
    if found["notes"]:
        embed.add_field(
            name="효과 / 조건",
            value=clip("\n".join(f"• {n}" for n in found["notes"])),
            inline=False,
        )

    await interaction.response.send_message(embed=embed)
    await refresh_sheet(uid)


# ==================================
# 봇 실행
# ==================================

@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f"로그인 완료: {bot.user}")


TOKEN = os.getenv("DISCORD_BOT_TOKEN")

if not TOKEN:
    raise RuntimeError("DISCORD_BOT_TOKEN 환경변수가 설정되지 않았습니다.")

bot.run(TOKEN)
