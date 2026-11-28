"""Copper-denominated portfolio calculations. No network or UI dependencies."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from math import ceil, floor
import time

GOLD = Decimal(10000)
RISK = {
    "conservative": (.50, .08, .85, .11, 2),
    "balanced": (.30, .20, .93, .06, 1),
    "aggressive": (.15, .35, .98, .025, .5),
}
DEPOSIT_RATE = {2: 5, 8: 20, 24: 60}


def copper(value):
    amount = Decimal(str(value).replace(",", ".").strip()) * GOLD
    if not amount.is_finite() or not 0 <= amount <= 10**14:
        raise ValueError("Gold must be nonnegative and finite.")
    return int(amount.to_integral_value(rounding=ROUND_FLOOR))


def gold(value):
    if value is None:
        return "—"
    return f"{Decimal(int(value)) / GOLD:,.4f} g"


def deposit(vendor, count, hours=24):
    return max(1, vendor * count * DEPOSIT_RATE[hours] // 100)


def payout(total):
    return total * 95 // 100


def expected_deposit(initial, chance, failures):
    if chance is None:
        return ceil(initial * failures)
    return ceil(initial * min(failures, (1 - chance) / chance)) if chance > 0 else ceil(initial * failures)


@dataclass
class Quote:
    ask: int = 0
    median: int = 0
    supply: int | None = None
    week: int = 0
    month: int = 0
    volume: float | None = None
    rate: float | None = None
    name: str = ""
    source: str = ""
    auctions: int | None = None
    regional_volume: float | None = None

    @property
    def trend(self):
        return self.week / self.month - 1 if self.week and self.month else None


def check_recipe(recipe, profile, now, check_skill=True):
    result = []
    known = recipe["id"] in profile["known"]
    if recipe.get("incomplete"):
        result.append("unverified station, cooldown or acquisition")
    if check_skill and profile["skills"].get(recipe["profession"], 0) < recipe["skill"]:
        result.append("profession skill")
    if recipe.get("level") is None and not known:
        result.append("unknown character level requirement")
    if profile["level"] < (recipe.get("level") or 0):
        result.append("character level")
    if recipe.get("faction") and profile["faction"] != recipe["faction"]:
        result.append("faction")
    if not set(recipe.get("tools", [])).issubset(profile["tools"]):
        result.append("tool/station")
    group = recipe.get("cooldown_group") or recipe["id"]
    if recipe.get("cooldown") and profile["cooldowns"].get(group, 0) > now:
        result.append("cooldown")
    if not known:
        if recipe.get("learn") is None and not recipe.get("recipe_item"):
            result.append("unknown training cost/availability")
        if recipe.get("restrictions"):
            result.append("unverified additional requirements")
        if profile["favor"] < recipe.get("favor", 0):
            result.append("Merchant's Favor")
        if profile["level"] < recipe.get("learn_level", 0):
            result.append("trainer level")
    return result


def item_cost(item_id, quantity, items, quotes, vendor_discount=0):
    metadata = items.get(item_id, {})
    vendor = metadata.get("buy")
    if vendor is not None:
        vendor = ceil(vendor * (100 - vendor_discount) / 100)
    quote = quotes.get(item_id, Quote())
    # The minimum buyout does not reveal depth. Price larger batches at the median.
    depth = quote.supply if quote.supply is not None else quote.auctions
    market = max(quote.ask, quote.median) if quote.ask and depth is not None and depth >= quantity else None
    if vendor is not None and (market is None or vendor <= market):
        return vendor, "Vendor"
    return (market, "AH") if market is not None else (None, "—")


def craft_cost(recipe, crafts, profile, items, quotes):
    cash, full, shopping = 0, 0, []
    for item_id, per_craft in recipe["mats"].items():
        needed = per_craft * crafts
        held = min(needed, profile["inventory"].get(item_id, 0))
        missing = needed - held
        unit, source = item_cost(item_id, max(1, missing), items, quotes,
                                 min(10, profile["perks"].get("bartering", 0) * 5))
        if unit is None and not missing:
            unit = items.get(item_id, {}).get("sell")
        if unit is None:
            return None
        cash += unit * missing
        full += unit * needed
        if missing:
            shopping.append({"item": item_id, "quantity": missing, "unit": unit, "source": source})
    return cash, full, shopping


def price_preview(recipe, profile, items, quotes):
    """A price threshold independent of character eligibility or sales estimates."""
    prices = craft_cost(recipe, 1, profile, items, quotes)
    if prices is None:
        return None
    _, full_cost, _ = prices
    output = recipe["qty"]
    vendor = items.get(recipe["item"], {}).get("sell")
    posting = deposit(vendor, output, profile["hours"]) if vendor is not None else None
    before_deposit = ceil(full_cost * 100 / (95 * output))
    with_failed_posting = ceil((full_cost + posting) * 100 / (95 * output)) if posting is not None else None
    return before_deposit, with_failed_posting


def listing(quote, item, risk, hours, output):
    _, fraction, price_factor, _, failures = RISK[risk]
    if not quote.ask or quote.volume is None or quote.supply is None or item.get("sell") is None:
        return None
    price = floor(min(quote.ask, quote.week or quote.median or quote.ask) * price_factor)
    if not price:
        return None
    horizon = max(1, hours / 24)
    # Market volume is shared by all sellers. Competition trims the share further.
    depth = 1 / (1 + quote.supply / max(1, quote.volume * 3))
    units = max(0, floor(quote.volume * horizon * fraction * depth))
    return price, units // output, failures


def recommendations(profile, recipes, items, quotes, now=None):
    now = time.time() if now is None else now
    risk = profile["risk"]
    reserve, _, _, roi, _ = RISK[risk]
    budget = floor(profile["gold"] * (1 - reserve))
    hours = profile["hours"]
    opportunities, blocked = [], {}
    for recipe in recipes:
        key = recipe["id"]
        output = recipe.get("qty", 0)
        item_id = recipe.get("item")
        quote = quotes.get(item_id, Quote())
        item = items.get(item_id, {})
        reasons = check_recipe(recipe, profile, now)
        terms = listing(quote, item, risk, hours, output) if output > 0 else None
        if not recipe["mats"] or not terms:
            reasons.append("missing quote, volume, vendor value or recipe data")
        if reasons:
            blocked[key] = reasons
            continue
        price, cap, failures = terms
        # Respect the smallest confirmed output, even when a recipe can proc more.
        if recipe.get("cooldown"):
            cap = min(cap, 1)
        learned = key in profile["known"]
        entry = 0 if learned else recipe.get("learn")
        acquisition = []
        if not learned and recipe.get("recipe_item") and entry is None:
            recipe_item = recipe["recipe_item"]
            if profile["inventory"].get(recipe_item, 0):
                entry = 0
            else:
                book = quotes.get(recipe_item, Quote())
                if not book.ask or not book.supply:
                    blocked[key] = ["missing recipe listing"]
                    continue
                entry = book.ask
                acquisition = [dict(item=recipe_item, quantity=1, unit=entry, source="AH")]
        if entry is None:
            blocked[key] = ["unverified acquisition"]
            continue
        first_cost = craft_cost(recipe, 1, profile, items, quotes)
        if first_cost is None:
            blocked[key] = ["missing ingredient quotes"]
            continue
        initial = deposit(item["sell"], output, hours)
        loss = expected_deposit(initial, quote.rate, failures)
        margin = payout(price * output) - first_cost[1] - loss
        if margin <= 0 or margin < first_cost[1] * roi:
            blocked[key] = ["net margin below risk threshold"]
            continue
        low, high = 0, min(cap, 500)
        while low < high:
            middle = (low + high + 1) // 2
            costs = craft_cost(recipe, middle, profile, items, quotes)
            if costs and costs[0] + initial * middle + entry <= budget:
                low = middle
            else:
                high = middle - 1
        if not low:
            blocked[key] = ["budget or sales-volume cap"]
            continue
        quantity = low
        cash, economic, shopping = craft_cost(recipe, quantity, profile, items, quotes)
        net = quantity * (payout(price * output) - loss) - economic - entry
        amortization = ceil(entry / margin) if entry else 0
        kind = "Craft" if learned else "Learn"
        if not learned and net < 0:
            kind = "Investment"
        opportunities.append(dict(kind=kind, key=key, item=item_id, name=recipe["name"],
                                  amount=quantity, output=quantity * output, unit_price=price,
                                  capital=cash + entry + initial * quantity, net=net, margin=margin,
                                  deposit=initial * quantity, deposit_loss=loss * quantity,
                                  shopping=acquisition + shopping, amortization=amortization, learn=entry,
                                  favor=0 if learned else recipe.get("favor", 0), volume=quote.volume,
                                  supply=quote.supply, trend=quote.trend, source=quote.source))
    for item_id, quote in quotes.items():
        item = items.get(item_id, {})
        terms = listing(quote, item, risk, hours, 1)
        if not terms or not terms[1] or not quote.ask or not quote.supply or not quote.week or not quote.month:
            continue
        # Flip is a reversion estimate. Require a sustained baseline and a single
        # cheapest unit because the public scan does not describe listing depth.
        target = floor(min(quote.week, quote.month, quote.median or quote.week) * RISK[risk][2])
        initial = deposit(item["sell"], 1, hours)
        loss = expected_deposit(initial, quote.rate, terms[2])
        cost = quote.ask
        net = payout(target) - cost - loss
        if cost + initial > budget or net <= 0 or net < cost * roi:
            continue
        opportunities.append(dict(kind="Flip", key=item_id, item=item_id,
                                  name=item.get("name") or quote.name or item_id, amount=1, output=1,
                                  unit_price=target, capital=cost + initial, net=net, margin=net,
                                  deposit=initial, deposit_loss=loss, amortization=0, learn=0, favor=0,
                                  shopping=[dict(item=item_id, quantity=1, unit=cost, source="AH")],
                                  volume=quote.volume, supply=quote.supply, trend=quote.trend, source=quote.source))
    return sorted(opportunities, key=lambda row: (-row["net"], row["capital"], row["name"])), blocked


def skill_chance(skill, bands, rank):
    orange, yellow, green, gray = bands
    if skill < orange or skill >= gray:
        return 0
    # Classic color model approximation. The perk boosts the base chance by 4% per rank.
    if skill < yellow:
        return 1
    base = (gray - skill) / (2 * (gray - green)) if skill >= green else (
        1 - (skill - yellow) / (2 * (green - yellow)))
    return min(1., base * (1 + .04 * rank))


def leveling(profile, profession, target, recipes, items, quotes):
    current = profile["skills"].get(profession, 0)
    choices = []
    for recipe in recipes:
        if recipe["profession"] != profession or recipe.get("cooldown") or not recipe.get("bands"):
            continue
        if recipe["id"] not in profile["known"] or check_recipe(recipe, profile, time.time(), False):
            continue
        cost = craft_cost(recipe, 1, profile, items, quotes)
        if cost:
            choices.append((recipe, cost[1]))
    route = []
    for skill in range(current, min(300, target)):
        options = []
        for recipe, cost in choices:
            if skill >= recipe["skill"]:
                chance = skill_chance(skill, recipe["bands"], profile["perks"].get("working_overtime", 0))
                if chance:
                    options.append((cost / chance, recipe["name"], 1 / chance))
        if not options:
            return route, skill
        cost, name, crafts = min(options)
        if route and route[-1]["recipe"] == name:
            route[-1]["end"] = skill + 1
            route[-1]["crafts"] += crafts
            route[-1]["cost"] += cost
        else:
            route.append(dict(start=skill, end=skill + 1, recipe=name, cost=cost, crafts=crafts))
    return route, None


def merchant_favor(current, target, reward, crates, bonus_rank, cost, is_crate):
    if reward < 1 or min(current, target, crates, cost) < 0 or not 0 <= bonus_rank <= 3:
        raise ValueError("Check the Favor inputs.")
    average = reward * (1 + .05 * bonus_rank) if is_crate else reward
    remaining = max(0, target - current)
    return current + crates * average, ceil(remaining / average), ceil(remaining / reward), cost / average
