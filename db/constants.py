# Craft price of a regular (non-golden) card, by rarity name.
CRAFT_COST_BY_RARITY = {
    "free": 0,
    "common": 40,
    "rare": 100,
    "epic": 400,
    "legendary": 1600,
}

# The same prices keyed by Blizzard's numeric rarityId.
COST_OF_CARDS = {
    1: 0,
    2: 40,
    3: 100,
    4: 400,
    5: 1600,
    None: 0
}
