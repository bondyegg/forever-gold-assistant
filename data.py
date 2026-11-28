"""SQLite persistence, source adapters and read-only imports."""
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
import csv
import hashlib
import io
import json
from math import isfinite
import os
from pathlib import Path
import re
import sqlite3
import string
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile

from engine import Quote

AH = "https://api.ahledger.com/v1"
TSM = "https://public-data.tradeskillmaster.com/forever"
FDB = "https://foreverdb.net/api/v1"
OPENAI = "https://api.openai.com/v1"
MAX_BYTES = 24_000_000
SEED = Path(__file__).with_name("catalog.json")
ALCHEMY_REFERENCE = Path(__file__).with_name("alchemy_reference.tsv")
DEFAULT = dict(name="My Character", level=37, gold=0, region="us", realm="normal",
               faction="horde", skills={"alchemy": 279}, known=[], inventory={},
               tools=[], cooldowns={}, favor=0, perks={"working_overtime": 4},
               risk="balanced", hours=24)


@contextmanager
def database(path):
    db = sqlite3.connect(path, timeout=12)
    try:
        with db:
            yield db
    finally:
        db.close()


def setup(path):
    with database(path) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, fetched REAL NOT NULL,
                observed REAL, etag TEXT, content TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS catalog(kind TEXT NOT NULL, id TEXT NOT NULL,
                origin TEXT NOT NULL, record TEXT NOT NULL, PRIMARY KEY(kind,id,origin));
            CREATE TABLE IF NOT EXISTS ledger(profile TEXT NOT NULL, hash TEXT NOT NULL,
                item TEXT, kind TEXT NOT NULL, at INTEGER NOT NULL, qty INTEGER NOT NULL,
                unit INTEGER NOT NULL, PRIMARY KEY(profile,hash));
        """)
        add_catalog(db, json.loads(SEED.read_text(encoding="utf-8")), "reference")
        if ALCHEMY_REFERENCE.exists():
            source = "https://ahledger.com/developers"
            recipes, items = [], {}
            for line in ALCHEMY_REFERENCE.read_text(encoding="utf-8").splitlines():
                key, name, skill, output, count, materials = line.split("\t")
                recipes.append({"id": key, "name": name, "profession": "alchemy", "skill": skill,
                                "item": output, "qty": count, "mats": dict(part.split(":") for part in materials.split(",")),
                                "incomplete": True, "source": source})
                items[output] = {"id": output, "name": name}
            add_catalog(db, {"items": list(items.values()), "recipes": recipes}, "reference-base")


def read_state(db, key, default=None):
    row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def write_state(db, key, value):
    db.execute("INSERT OR REPLACE INTO state VALUES (?,?)", (key, json.dumps(value, ensure_ascii=False)))


def market(profile):
    return f"forever.{profile['realm']}.{profile['faction']}.{profile['region']}"


def catalog(db):
    result = {"items": {}, "recipes": {}, "sources": {}}
    for kind, key, record in db.execute("""SELECT kind,id,record FROM catalog
        ORDER BY CASE origin WHEN 'reference-base' THEN 0 WHEN 'ah-catalog' THEN 1
        WHEN 'reference' THEN 2 WHEN 'ahledger' THEN 3 WHEN 'foreverdb' THEN 4 ELSE 5 END"""):
        result[kind].setdefault(key, {}).update(json.loads(record))
    return result


def integer(value, minimum=0, maximum=10**14):
    if isinstance(value, bool) or not re.fullmatch(r"-?\d+", str(value).strip()):
        raise ValueError(f"Expected an integer, got {str(value)[:30]!r}.")
    value = int(value)
    if not minimum <= value <= maximum:
        raise ValueError(f"Number outside {minimum}–{maximum}.")
    return value


def item_id(value):
    return str(integer(value, 1, 10**9))


def string_list(value):
    if not isinstance(value, list) or any(not isinstance(word, str) or not word.strip() for word in value):
        raise ValueError("Expected an array of nonempty strings.")
    return value


def add_catalog(db, content, origin):
    for kind in ("items", "recipes", "sources"):
        rows = content.get(kind, [])
        if not isinstance(rows, list):
            raise ValueError(f"{kind} must be an array.")
        for row in rows:
            row = dict(row)
            key = str(row["id"])
            if kind == "items":
                key = item_id(key)
                for field in ("sell", "buy"):
                    if row.get(field) is not None:
                        row[field] = integer(row[field])
            if kind == "recipes":
                key = item_id(key)
                row.update(id=key, item=item_id(row["item"]), qty=integer(row["qty"], 1, 1000),
                           skill=integer(row["skill"], 0, 300),
                           mats={item_id(k): integer(n, 1, 1000) for k, n in row["mats"].items()},
                           tools=string_list(row.get("tools", [])))
                if not row["mats"] or not row.get("name") or not row.get("profession"):
                    raise ValueError("Recipe requires name, profession and reagents.")
                for field in ("level", "learn", "learn_level", "favor", "cooldown"):
                    if row.get(field) is not None:
                        row[field] = integer(row[field])
                if row.get("recipe_item") is not None:
                    row["recipe_item"] = item_id(row["recipe_item"])
                if row.get("acquisition") and (not isinstance(row["acquisition"], list) or
                    any(not isinstance(entry, dict) for entry in row["acquisition"])):
                    raise ValueError("Recipe acquisition must contain objects.")
                if row.get("bands"):
                    row["bands"] = [integer(n, 0, 1000) for n in row["bands"]]
                    if len(row["bands"]) != 4 or row["bands"] != sorted(row["bands"]):
                        raise ValueError("Invalid skill colors.")
                if row.get("cooldown_group"):
                    row["cooldown_group"] = str(row["cooldown_group"])
            db.execute("INSERT OR REPLACE INTO catalog VALUES (?,?,?,?)",
                       (kind, key, origin, json.dumps(row, ensure_ascii=False)))
    return sum(len(content.get(kind, [])) for kind in ("items", "recipes", "sources"))


class ProviderRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, target):
        if urlsplit(request.full_url).netloc != urlsplit(target).netloc or urlsplit(target).scheme != "https":
            raise HTTPError(request.full_url, code, "Provider redirect refused", headers, file)
        return super().redirect_request(request, file, code, message, headers, target)


def http(url, headers=None, body=None):
    request = Request(url, data=body, headers={"User-Agent": "ForeverGoldAssistant/1.0", **(headers or {})})
    with build_opener(ProviderRedirect()).open(request, timeout=12) as response:
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Response is bigger than the reader limit.")
        return raw.decode("utf-8-sig"), response.headers


def date(value):
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).timestamp()


def optional_int(value):
    return integer(value) if value not in ("", None) else None


def real(value, maximum=None):
    if value in (None, ""):
        return None
    value = float(value)
    if not isfinite(value) or value < 0 or (maximum is not None and value > maximum):
        raise ValueError("Invalid market statistic.")
    return value


def parse_ah(raw, scope):
    lines = raw.splitlines()
    if not lines:
        raise ValueError("AHledger returned an empty response.")
    format_id, label, timestamp, count = lines[0].split("|")
    if format_id != "AHL1" or label.replace("/", ".") != scope:
        raise ValueError("AHledger table format or market mismatch.")
    result = {}
    for line in lines[1:]:
        parts = line.split(":")
        if len(parts) != 9:
            raise ValueError("Invalid AHledger row.")
        key, med, ask, stock, week, month, _, _, volume = parts
        result[item_id(key)] = dict(ask=optional_int(ask) or 0, median=optional_int(med) or 0,
                                   supply=optional_int(stock), week=optional_int(week) or 0,
                                   month=optional_int(month) or 0,
                                   volume=None if not volume else integer(volume) / 10)
    if len(result) != integer(count):
        raise ValueError("AHledger table row count mismatch.")
    return integer(timestamp), result


def parse_tsm(raw, region):
    reader = csv.DictReader(io.StringIO(raw))
    expected = {"itemId", "name", "updatedAt", "saleRate" if region else "minBuyout"}
    if not expected.issubset(reader.fieldnames or []):
        raise ValueError("TSM CSV header mismatch.")
    stamp, result = None, {}
    for row in reader:
        key = item_id(row["itemId"])
        stamp = stamp or date(row["updatedAt"])
        fields = dict(name=row["name"])
        if region:
            fields.update(rate=real(row["saleRate"], 1), regional_volume=real(row.get("soldPerDay")),
                          avg_sale=optional_int(row.get("avgSalePrice")))
        else:
            fields.update(ask=optional_int(row["minBuyout"]) or 0,
                          median=optional_int(row.get("marketValue")) or 0)
        result[key] = fields
    if not stamp or not result:
        raise ValueError("TSM returned no dated data.")
    return stamp, result


def apphelper_path(configured=""):
    if configured:
        return Path(configured)
    relative = Path("_forever_/Interface/AddOns/TradeSkillMaster_AppHelper/AppData.lua")
    roots = [Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "World of Warcraft"]
    roots.extend(Path(f"{drive}:/World of Warcraft") for drive in string.ascii_uppercase[2:])
    return next((root / relative for root in roots if (root / relative).is_file()), None)


def parse_apphelper(raw, profile, slug=None):
    """Decode the limited AppHelper pricing grammar. Never execute Lua."""
    tags = {"AUCTIONDB_NON_COMMODITY_DATA", "AUCTIONDB_NON_COMMODITY_SCAN_STAT", "AUCTIONDB_REGION_SALE"}
    house = slug or f"{profile['realm']}-{profile['faction']}"
    area = f"forever-{profile['region']}"
    lookup = {}
    blocks = re.compile(r'\.LoadData\("([A-Z_]+)","([^"]+)",\[\[return \{downloadTime=(\d+),fields=\{([^}]+)\},data=\{(.*?)\}\}\]\]\)', re.DOTALL)
    for tag, scope, stamp, fields, content in blocks.findall(raw):
        if tag not in tags or scope.lower() != (area if tag == "AUCTIONDB_REGION_SALE" else house):
            continue
        names = re.findall(r'"(\w+)"', fields)
        if not names or names[0] != "itemString":
            continue
        rows = {}
        for entry in re.findall(r"\{([^{}]*)\}", content):
            key, *values = entry.split(",")
            key = key.strip('"')
            if not key.isascii() or not key.isdecimal() or len(values) != len(names) - 1:
                continue
            if not all(re.fullmatch(r"[0-9A-Va-v]+", value) for value in values):
                continue
            rows[key] = {field: int(value, 32) for field, value in zip(names[1:], values)}
        if rows:
            lookup[tag] = (integer(stamp), rows)
    feeds = {}
    minimums = lookup.get("AUCTIONDB_NON_COMMODITY_DATA")
    valuations = lookup.get("AUCTIONDB_NON_COMMODITY_SCAN_STAT")
    region = lookup.get("AUCTIONDB_REGION_SALE")
    # Realm entries are regionless in this file. Only import them alongside the matching region header.
    if minimums and (region or re.search(r'\.LoadData\("AUCTIONDB_REGION_STAT","' + re.escape(area) + '"', raw, re.I)):
        stamp, rows = minimums
        market_values = valuations[1] if valuations and valuations[0] == stamp else {}
        feeds["TSM AppHelper market"] = (stamp, {
            key: {"ask": row["minBuyout"], "median": market_values.get(key, {}).get("marketValue", row.get("marketValueRecent", 0)),
                  "auctions": row.get("numAuctions")}
            for key, row in rows.items() if "minBuyout" in row
        })
    if region:
        stamp, rows = region
        feeds["TSM AppHelper region"] = (stamp, {
            key: {"rate": row["regionSalePercent"] / 1000, "regional_volume": row["regionSoldPerDay"] / 1000,
                  "avg_sale": row.get("regionSale")}
            for key, row in rows.items() if 0 <= row.get("regionSalePercent", -1) <= 1000 and "regionSoldPerDay" in row
        })
    return feeds


def sync_apphelper(path, profile, settings, report):
    source = apphelper_path(settings.get("tsm_apphelper", ""))
    if not source:
        return
    try:
        if source.stat().st_size > MAX_BYTES:
            raise ValueError("File is too large.")
        scope = market(profile)
        slug = settings.get("tsm_slugs", {}).get(scope)
        feeds = parse_apphelper(source.read_text(encoding="utf-8-sig"), profile, slug)
        if not feeds:
            report("TSM AppHelper · matching market/region data unavailable")
            return
        with database(path) as db:
            for name, (stamp, rows) in feeds.items():
                key = f"{scope}:{name}"
                cached = cache_read(db, key)
                if not cached or (cached[1] or 0) < stamp:
                    cache_put(db, key, stamp, None, rows)
                    report(f"{name} · {len(rows):,} items")
    except (OSError, ValueError) as error:
        report(f"TSM AppHelper · {error}")


def cache_read(db, key):
    return db.execute("SELECT fetched,observed,etag,content FROM cache WHERE key=?", (key,)).fetchone()


def cache_put(db, key, observed, etag, data):
    db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?,?,?)",
               (key, time.time(), observed, etag, json.dumps(data, ensure_ascii=False, separators=(",", ":"))))


def sync_market(path, profile, settings, report):
    scope = market(profile)
    slug = settings.get("tsm_slugs", {}).get(scope) or f"{profile['realm']}-{profile['faction']}"
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise ValueError("Invalid TSM slug.")
    urls = [
        ("AHledger", f"{AH}/pricetable/{scope}", 1800, lambda raw: parse_ah(raw, scope)),
        ("TSM market", f"{TSM}/{profile['region']}/realm/{slug}/items.csv", 10800, lambda raw: parse_tsm(raw, False)),
        ("TSM region", f"{TSM}/{profile['region']}/region/items.csv", 86400, lambda raw: parse_tsm(raw, True)),
    ]
    for name, url, ttl, parser in urls:
        key = f"{scope}:{name}"
        with database(path) as db:
            current = cache_read(db, key)
            last_try = read_state(db, f"try:{key}", 0)
        if current and time.time() - current[0] < ttl:
            report(f"{name} · cache")
            continue
        if time.time() - last_try < 120:
            report(f"{name} · retry pause")
            continue
        with database(path) as db:
            write_state(db, f"try:{key}", time.time())
        headers = {"If-None-Match": current[2]} if current and current[2] else {}
        if name == "AHledger" and settings.get("ahl_key"):
            headers["Authorization"] = f"Bearer {settings['ahl_key']}"
        try:
            raw, meta = http(url, headers)
            stamp, data = parser(raw)
        except HTTPError as error:
            if error.code == 304 and current:
                with database(path) as db:
                    db.execute("UPDATE cache SET fetched=? WHERE key=?", (time.time(), key))
                report(f"{name} · 304")
            else:
                report(f"{name} · HTTP {error.code} · {url}")
        except (OSError, ValueError) as error:
            report(f"{name} · {error}")
        else:
            with database(path) as db:
                cache_put(db, key, stamp, meta.get("ETag"), data)
            report(f"{name} · {len(data):,} items")


def quotes_for(db, profile):
    scope = market(profile)
    prices, status = {}, {}
    for name, max_age in (("TSM AppHelper region", 3), ("TSM region", 3),
                          ("TSM AppHelper market", 1), ("TSM market", 1), ("AHledger", 1)):
        result = cache_read(db, f"{scope}:{name}")
        if not result:
            continue
        _, observed, _, raw = result
        usable = bool(observed and -900 <= time.time() - observed <= 86400 * max_age)
        status[name] = (observed, usable)
        if not usable:
            continue
        for key, value in json.loads(raw).items():
            q = prices.setdefault(key, Quote())
            if name.endswith("region"):
                if value.get("rate") is not None:
                    q.rate = value["rate"]
                if value.get("regional_volume") is not None:
                    q.regional_volume = value["regional_volume"]
                q.name = value.get("name") or q.name
            elif name.endswith("market"):
                if not value["ask"] and q.ask:
                    continue
                q.ask, q.median = value["ask"], value["median"]
                q.name = value.get("name") or q.name
                q.source = name
                if value.get("auctions") is not None:
                    q.auctions = value["auctions"]
            else:
                for field in ("ask", "median", "supply", "week", "month", "volume"):
                    setattr(q, field, value[field])
                q.source = "AHledger"
    return prices, status


def item_metadata(path, key, settings):
    headers = {"Authorization": f"Bearer {settings['ahl_key']}"} if settings.get("ahl_key") else {}
    raw, _ = http(f"{AH}/items/{item_id(key)}?game=forever", headers)
    response = json.loads(raw)
    item = response.get("item", response)
    value = next((item[k] for k in ("vendorSell", "vendorValue", "vendorSellPrice", "sellPrice", "sell")
                  if item.get(k) is not None), None)
    if value is None:
        raise ValueError("AHledger response has no recognized vendor sell field.")
    with database(path) as db:
        add_catalog(db, {"items": [{"id": key, "name": item["name"], "sell": integer(value),
                                    "source": "https://ahledger.com/developers"}]}, "ahledger")


def ah_catalog(payload, profession):
    """Retain verified recipe structure; the feed does not attest to learn/tool conditions."""
    if not isinstance(payload.get("recipes"), list):
        raise ValueError("AHledger catalog response has no recipe list.")
    items, recipes = {}, {}
    source = "https://ahledger.com/developers"
    for row in payload["recipes"]:
        try:
            base, product = row["recipe"], row["result"]
            key = item_id(base["spellId"])
            output = item_id(product["id"])
            skill = integer(base["skillRequired"], 0, 1000)
            if skill > 300:
                continue
            materials = {}
            for reagent in row["reagents"]:
                reagent_id = item_id(reagent["id"])
                materials[reagent_id] = materials.get(reagent_id, 0) + integer(reagent["qty"], 1, 1000)
                items[reagent_id] = {"id": reagent_id, "name": reagent["name"], "source": source}
            if not materials:
                continue
            record = {"id": key, "name": base["name"], "profession": profession, "skill": skill,
                      "item": output, "qty": integer(product["qtyMin"], 1, 1000), "mats": materials,
                      "reported_acquisition": base.get("acquisition"), "incomplete": True, "source": source}
            if key not in recipes:
                recipes[key] = record
                items[output] = {"id": output, "name": product.get("name") or base["name"], "source": source}
        except (KeyError, TypeError, ValueError):
            continue
    return {"items": list(items.values()), "recipes": list(recipes.values())}


def sync_ah_catalog(path, profile, settings, report, force=False):
    from urllib.parse import urlencode
    scope = market(profile)
    headers = {"Authorization": f"Bearer {settings['ahl_key']}"} if settings.get("ahl_key") else {}
    professions = {slug: slug.replace("-", " ").title() for slug in
                   ("alchemy", "blacksmithing", "cooking", "engineering", "first-aid", "leatherworking", "mining", "tailoring")}
    professions["first-aid"] = "First Aid"
    for profession in sorted(set(profile["skills"]) & set(professions)):
        key = f"ah-catalog:{scope}:{profession}"
        with database(path) as db:
            prior = read_state(db, key, 0)
        if not force and time.time() - prior < 86400:
            continue
        with database(path) as db:
            write_state(db, key, time.time())
        query = urlencode({"profession": professions[profession], "all": 1})
        try:
            raw, _ = http(f"{AH}/crafting/{scope}?{query}", headers)
            payload = json.loads(raw)
            if payload.get("market", "").replace("/", ".") != scope:
                raise ValueError("AHledger catalog market mismatch.")
            content = ah_catalog(payload, profession)
            if not content["recipes"]:
                raise ValueError("No usable item recipes returned.")
            with database(path) as db:
                reviewed = {row[0] for row in db.execute("SELECT id FROM catalog WHERE kind='recipes' AND origin='reference'")}
                content["recipes"] = [row for row in content["recipes"] if row["id"] not in reviewed]
                add_catalog(db, content, "ah-catalog")
            report(f"AHledger catalog · {profession} · {len(content['recipes'])} supplemental recipes")
        except (OSError, ValueError) as error:
            report(f"AHledger catalog · {profession} · {error}")


def provider_status(settings, report):
    """Verify account access using metadata endpoints, without sending player data."""
    from urllib.parse import quote
    model = quote(os.environ.get("FGA_OPENAI_MODEL", "gpt-4.1-mini"), safe="")
    providers = (
        ("ForeverDB", "fdb_key", f"{FDB}/meta", "X-API-Key", ""),
        ("OpenAI", "openai_key", f"{OPENAI}/models/{model}", "Authorization", "Bearer "),
    )
    for name, key, url, header, prefix in providers:
        if not settings.get(key):
            report(f"{name} · API key required")
            continue
        try:
            raw, _ = http(url, {header: prefix + settings[key]})
            payload = json.loads(raw)
            expected = "data" if name == "ForeverDB" else "id"
            if not isinstance(payload, dict) or "error" in payload or expected not in payload:
                raise ValueError("Unexpected API response.")
            report(f"{name} · authenticated")
        except HTTPError as error:
            report(f"{name} · HTTP {error.code}")
        except (OSError, ValueError) as error:
            report(f"{name} · {error}")


def sync_vendor_values(path, profile, settings, report):
    with database(path) as db:
        reference = catalog(db)
        quotes, status = quotes_for(db, profile)
        scope = market(profile)
        key = f"vendor-sync:{scope}"
        prior = read_state(db, key, 0)
        if not status.get("AHledger", (None, False))[1] or time.time() - prior < 10800:
            return
        write_state(db, key, time.time())
    items = reference["items"]
    missing = {recipe["item"] for recipe in reference["recipes"].values()
               if recipe["profession"] in profile["skills"] and not recipe.get("incomplete")}
    candidates = [
        (min(q.week, q.month, q.median) * 0.95 - q.ask, key) for key, q in quotes.items()
        if q.ask and q.week and q.month and q.median and q.supply and q.volume and
        q.ask < profile["gold"] and min(q.week, q.month, q.median) > q.ask * 1.2
    ]
    targets = sorted(missing.intersection(quotes)) + [key for _, key in sorted(candidates, reverse=True)]
    targets = list(dict.fromkeys(key for key in targets if items.get(key, {}).get("sell") is None))[:12]
    count = 0
    for key in targets:
        try:
            item_metadata(path, key, settings)
            count += 1
        except HTTPError as error:
            if error.code in (401, 403, 429, 503):
                report(f"AHledger item metadata · HTTP {error.code}")
                break
        except ValueError:
            continue
        except OSError as error:
            report(f"AHledger item metadata · {error}")
            break
    if count:
        report(f"AHledger · {count} vendor values")


def history(profile, key, settings):
    headers = {"Authorization": f"Bearer {settings['ahl_key']}"} if settings.get("ahl_key") else {}
    raw, _ = http(f"{AH}/prices/{market(profile)}/{item_id(key)}?range=7d", headers)
    payload = json.loads(raw)
    if payload["market"].replace("/", ".") != market(profile):
        raise ValueError("History market mismatch.")
    return [(date(row["t"]), integer(row["median"])) for row in payload["series"] if row.get("median")]


def fdb_recipe(record, profession, build):
    products = record.get("products") or record.get("creates") or record.get("product") or record.get("result")
    if isinstance(products, list):
        products = products[0] if len(products) == 1 else None
    if not isinstance(products, dict):
        raise ValueError("No single item output.")
    recipe_item = products.get("itemId") or products.get("id") or (products.get("item") or {}).get("id")
    skill = record["skill"]
    if not isinstance(skill, dict):
        skill = {"required": skill}
    learned = record.get("learnedFrom") or {}
    sources = learned.get("sources", []) if isinstance(learned, dict) else []
    mats = {}
    for row in record["reagents"]:
        key = item_id(row.get("itemId") or row.get("id") or (row.get("item") or {}).get("id"))
        mats[key] = integer(row.get("count") or row.get("quantity"), 1)
    bands = [skill.get(k) for k in ("orange", "yellow", "green", "grey")]
    if bands[-1] is None:
        bands[-1] = skill.get("gray")
    known_cooldown = record.get("cooldownSeconds")
    req = skill.get("required", record.get("requiredSkill", skill.get("orange")))
    result = dict(id=item_id(record.get("spellId") or record["id"]), profession=profession, name=record["name"],
                item=item_id(recipe_item), mats=mats, qty=integer(products.get("min") or products.get("count"), 1, 1000),
                skill=integer(req, 0, 300),
                bands=bands if all(n is not None for n in bands) else None,
                level=record.get("requiredLevel") or record.get("learnAtLevel"), learn=record.get("trainerCost"),
                cooldown=known_cooldown, tools=[], restrictions=True,
                incomplete=True, build=build, acquisition=sources,
                source="https://foreverdb.net/developers")
    for field in ("level", "learn", "cooldown"):
        if result[field] is not None:
            result[field] = integer(result[field])
    if not isinstance(sources, list):
        result["acquisition"] = []
    else:
        result["acquisition"] = [source for source in sources if isinstance(source, dict)]
    if result.get("bands"):
        result["bands"] = [integer(value, 0, 1000) for value in result["bands"]]
        if result["bands"] != sorted(result["bands"]):
            result["bands"] = None
    return result


def sync_fdb(path, profession, settings, report):
    key = settings.get("fdb_key")
    if not key:
        raise ValueError("ForeverDB API key is required.")
    if not re.fullmatch(r"[a-z-]+", profession):
        raise ValueError("Invalid profession slug.")
    headers = {"X-API-Key": key}
    mapped, rejected = [], 0
    for offset in range(0, 2000, 100):
        raw, _ = http(f"{FDB}/professions/{profession}?limit=100&offset={offset}", headers)
        answer = json.loads(raw)
        build = answer.get("meta", {}).get("build")
        payload = answer["data"]
        records = payload.get("recipes") if isinstance(payload, dict) else None
        if not isinstance(records, list):
            raise ValueError("ForeverDB response did not include the documented recipe list.")
        for row in records:
            try:
                mapped.append(fdb_recipe(row, profession, build))
            except (KeyError, TypeError, ValueError, AttributeError):
                rejected += 1
        # Keep the provider response alongside the formatted records for review.
        with database(path) as db:
            cache_put(db, f"foreverdb:{profession}:{offset}", time.time(), None, answer)
        if len(records) < 100:
            break
        time.sleep(2.1)
    with database(path) as db:
        # Keep reviewed acquisition details authoritative for their records.
        reviewed = {row[0] for row in db.execute("SELECT id FROM catalog WHERE kind='recipes' AND origin='reference'")}
        mapped = [row for row in mapped if str(row["id"]) not in reviewed]
        count = add_catalog(db, {"recipes": mapped}, "foreverdb")
    report(f"ForeverDB · {count} mapped · {rejected} incomplete/unsupported")
    for resource in ("merchants-favor", "posts"):
        raw, _ = http(f"{FDB}/{resource}", headers)
        with database(path) as db:
            cache_put(db, f"foreverdb:{resource}", time.time(), None, json.loads(raw))


def read_imports(path):
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            members = [member for member in archive.infolist() if member.filename.lower().endswith(".csv")]
            if not members or sum(member.file_size for member in members) > MAX_BYTES:
                raise ValueError("ZIP requires CSV files within the size limit.")
            return [(member.filename, archive.read(member).decode("utf-8-sig")) for member in members]
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Import is too large.")
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() != ".lua":
        return [(path.name, text)]
    # Parse only documented legacy CSV fields. Never evaluate Lua.
    pattern = r'\["(?:[^"\r\n]*[.@])?csv(Sales|Buys|Purchases)"\]\s*=\s*"((?:\\.|[^"\\])*)"'
    imports = []
    for kind, content in re.findall(pattern, text, re.IGNORECASE | re.DOTALL):
        escapes = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "\n": "\n"}
        decoded = re.sub(r"\\(.)", lambda match: escapes.get(match[1], match[0]), content, flags=re.DOTALL)
        imports.append((kind + ".csv", decoded))
    if not imports:
        raise ValueError("This SavedVariables layout has no supported plain CSV fields. Export Ledger CSV from TSM Desktop.")
    return imports


def norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def ledger_rows(text, filename):
    reader = csv.DictReader(io.StringIO(text))
    fields = {norm(name) for name in reader.fieldnames or []}
    if not fields & {"itemstring", "item", "itemid"} or not {"quantity", "price", "time"} <= fields:
        return
    for original in reader:
        row = {norm(k): v for k, v in original.items() if k}
        combined = norm(" ".join(row.get(k, "") or "" for k in ("type", "action", "recordtype")))
        if "auction" in combined and "sale" not in combined and "buy" not in combined:
            continue
        if "sale" in combined or "sold" in combined or combined == "sell" or "sales" in norm(filename):
            kind = "sale"
        elif any(word in combined or word in norm(filename) for word in ("expense", "purchase", "buy")):
            kind = "buy"
        else:
            continue
        item = re.fullmatch(r"(?:i:)?(\d+)(?::.*)?", row.get("itemstring") or row.get("itemid") or row["item"])
        if not item:
            continue
        digest = hashlib.sha256(json.dumps(original, sort_keys=True).encode()).hexdigest()
        yield (digest, item.group(1), kind, integer(row["time"], 1), integer(row["quantity"], 1),
               integer(row["price"]))


def import_ledger(db, path, profile):
    count = 0
    occurrences = {}
    for filename, text in read_imports(path):
        for digest, *record in ledger_rows(text, filename):
            index = occurrences.get(digest, 0)
            occurrences[digest] = index + 1
            count += db.execute("INSERT OR IGNORE INTO ledger VALUES (?,?,?,?,?,?,?)",
                                (profile, f"{digest}:{index}", *record)).rowcount
    return count


def realized(db, profile):
    inventory, totals = {}, {}
    unmatched = 0
    for key, kind, stamp, quantity, unit in db.execute("""SELECT item,kind,at,qty,unit FROM ledger
        WHERE profile=? ORDER BY at,kind,rowid""", (profile,)):
        lot = inventory.setdefault(key, deque())
        if kind == "buy":
            lot.append([quantity, unit])
            continue
        day = datetime.fromtimestamp(stamp).date().isoformat()
        while quantity and lot:
            used = min(quantity, lot[0][0])
            totals[day] = totals.get(day, 0) + used * (unit * 95 // 100 - lot[0][1])
            lot[0][0] -= used
            quantity -= used
            if not lot[0][0]:
                lot.popleft()
        unmatched += quantity
    return list(sorted(totals.items())), unmatched
