from __future__ import annotations

BUILTIN_MC_GLOSSARY_EN_ZH: dict[str, str] = {
    "Creeper": "苦力怕",
    "Enderman": "末影人",
    "Ender Dragon": "末影龙",
    "Wither": "凋灵",
    "Warden": "监守者",
    "Allay": "悦灵",
    "Villager": "村民",
    "Pillager": "掠夺者",
    "Ravager": "劫掠兽",
    "Blaze": "烈焰人",
    "Ghast": "恶魂",
    "Shulker": "潜影贝",
    "Piglin": "猪灵",
    "Hoglin": "疣猪兽",
    "Phantom": "幻翼",
    "Axolotl": "美西螈",
    "Sniffer": "嗅探兽",
    "Breeze": "旋风人",
    "Overworld": "主世界",
    "Nether": "下界",
    "The End": "末地",
    "Stronghold": "要塞",
    "Bastion Remnant": "堡垒遗迹",
    "Trial Chambers": "试炼密室",
    "Redstone": "红石",
    "Emerald": "绿宝石",
    "Diamond": "钻石",
    "Netherite": "下界合金",
    "Obsidian": "黑曜石",
    "Bedrock": "基岩",
    "Amethyst": "紫水晶",
    "Command Block": "命令方块",
    "Enchantment": "附魔",
    "Enchanting Table": "附魔台",
    "Brewing Stand": "酿造台",
    "Beacon": "信标",
    "Elytra": "鞘翅",
    "Totem of Undying": "不死图腾",
    "Nether Star": "下界之星",
    "Advancement": "进度",
    "Spawnpoint": "重生点",
}


def build_active_glossary(
    source_lang: str,
    target_lang: str,
    custom_glossary: dict[str, str] | None = None,
) -> dict[str, str]:
    merged: dict[str, str] = {}
    if source_lang in ("en", "auto") and target_lang == "zh-CN":
        merged.update(BUILTIN_MC_GLOSSARY_EN_ZH)
    if custom_glossary:
        for k, v in custom_glossary.items():
            if k.strip() and v.strip():
                merged[k.strip()] = v.strip()
    return merged


def match_glossary_in_texts(texts: list[str], glossary: dict[str, str]) -> dict[str, str]:
    if not glossary or not texts:
        return {}
    joined = "\n".join(texts).lower()
    matched: dict[str, str] = {}
    for src, dst in glossary.items():
        if src.lower() in joined:
            matched[src] = dst
    return matched
