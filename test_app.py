import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from data import (DEFAULT, ah_catalog, add_catalog, cache_put, catalog, database, import_ledger, item_metadata,
                  market, parse_ah, parse_apphelper, parse_tsm, provider_status, quotes_for, read_state, realized, setup, sync_market,
                  write_state)
from engine import Quote, deposit, leveling, merchant_favor, payout, price_preview, recommendations


class AssistantTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.db = self.directory / "test.sqlite3"
        setup(self.db)
        self.now = int(time.time())
        self.profile = copy.deepcopy(DEFAULT)
        self.profile.update(gold=2000000, tools=["philosophers-stone"])
        with database(self.db) as conn:
            result = catalog(conn)
        self.recipes = result["recipes"]
        self.items = result["items"]
        # Captured live US Normal Horde rows, reduced to the three relevant items.
        raw = (f"AHL1|forever/normal/horde/us|{self.now}|3\n"
               "12359:2596:2518:7803:2686:2884:1500:13521:93465\n"
               "12360:350005:340000:86:387033:429638:189997:507600:3152\n"
               "12363:134848:132598:266:143833:151233:70000:400000:2378\n")
        self.stamp, self.rows = parse_ah(raw, market(self.profile))
        self.quotes = {key: Quote(**row, source="AHledger") for key, row in self.rows.items()}

    def offers(self, recipe="17187", quotes=None):
        return recommendations(self.profile, [self.recipes[recipe]], self.items,
                               self.quotes if quotes is None else quotes, self.now)

    def test_net_cash_and_investment(self):
        rows, _ = self.offers()
        entry = next(row for row in rows if row["key"] == "17187")
        self.assertEqual(entry["amount"], 1)
        self.assertEqual(entry["unit_price"], 316200)
        self.assertEqual(entry["capital"], 190444)
        self.assertEqual(entry["net"], 109946)
        self.assertEqual(entry["amortization"], 1)
        self.assertEqual(deposit(0, 1), 1)
        self.assertEqual(deposit(5000, 2, 8), 2000)
        self.assertEqual(payout(316200), 300390)

    def test_requirements_and_cash_block(self):
        self.profile["level"] = 34
        self.assertIn("character level", self.offers()[1]["17187"])
        self.profile["level"] = 37
        self.profile["skills"]["alchemy"] = 274
        self.assertIn("profession skill", self.offers()[1]["17187"])
        self.profile["skills"]["alchemy"] = 279
        self.profile["tools"] = []
        self.assertIn("tool/station", self.offers()[1]["17187"])
        self.profile["tools"] = ["philosophers-stone"]
        self.profile["cooldowns"]["alchemy-transmute"] = self.now + 50
        self.assertIn("cooldown", self.offers()[1]["17187"])
        self.profile["cooldowns"].clear()
        self.profile["gold"] = 100
        self.assertIn("budget or sales-volume cap", self.offers()[1]["17187"])

    def test_no_fake_market_opportunities(self):
        self.assertEqual(self.offers(quotes={})[0], [])
        with database(self.db) as conn:
            cache_put(conn, f"{market(self.profile)}:AHledger", self.now - 86500, None, self.rows)
            quotes, status = quotes_for(conn, self.profile)
        self.assertFalse(status["AHledger"][1])
        self.assertEqual(quotes, {})

    def test_profile_persistence_and_ledger_import(self):
        header = "itemString,quantity,price,time\n"
        path = self.directory / "ledger.zip"
        with ZipFile(path, "w") as z:
            z.writestr("Purchases.csv", header + "i:12360,2,30000,1795885437\n")
            z.writestr("Sales.csv", header + "i:12360,1,50000,1795885438\n")
        with database(self.db) as conn:
            write_state(conn, "profile", self.profile)
            self.assertEqual(import_ledger(conn, path, "main"), 2)
            self.assertEqual(import_ledger(conn, path, "main"), 0)
        with database(self.db) as conn:
            self.assertEqual(read_state(conn, "profile"), self.profile)
            rows, unmatched = realized(conn, "main")
            self.assertEqual(rows[0][1], 17500)
            self.assertEqual(unmatched, 0)
            self.assertEqual(realized(conn, "other"), ([], 0))

    def test_saved_variables_is_read_only(self):
        path = self.directory / "SavedVariables.lua"
        text = 'db = { ["r@Example@internal@csvSales"] = "itemString,quantity,price,time\\ni:12360,1,50000,1795885438\\n" }'
        path.write_text(text, encoding="utf-8")
        with database(self.db) as conn:
            self.assertEqual(import_ledger(conn, path, "main"), 1)
            self.assertEqual(realized(conn, "main")[1], 1)
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_tsm_schema_and_missing_rates(self):
        stamp, rows = parse_tsm("itemId,name,marketValue,minBuyout,updatedAt\n"
                              "12360,Arcanite Bar,350005,340000,2026-11-28T17:00:00Z", False)
        self.assertGreater(stamp, 1790000000)
        self.assertEqual(rows["12360"]["ask"], 340000)
        _, stats = parse_tsm("itemId,name,updatedAt,saleRate,soldPerDay\n"
                             "12360,Arcanite Bar,2026-11-28T17:00:00Z,,", True)
        self.assertIsNone(stats["12360"]["rate"])
        with self.assertRaises(ValueError):
            parse_ah("AHL1|forever/normal/horde/eu|0|0", market(self.profile))

    def test_http_adapter_and_cache_policy(self):
        scope = market(self.profile)
        mock_ahl = f"AHL1|forever/normal/horde/us|{self.now}|1\n12360:350005:340000:86:387033:429638:189997:507600:3152"
        date = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now))
        items_csv = f"itemId,name,updatedAt,minBuyout\n12360,Arcanite Bar,{date},340001"
        region_csv = f"itemId,name,updatedAt,saleRate\n12360,Arcanite Bar,{date},0.25"
        messages = []
        with patch("data.http", side_effect=[(mock_ahl, {"ETag": "one"}), (items_csv, {}), (region_csv, {})]) as fetch:
            sync_market(self.db, self.profile, {}, messages.append)
            sync_market(self.db, self.profile, {}, messages.append)
            self.assertEqual(fetch.call_count, 3)
        with database(self.db) as conn:
            quotes, status = quotes_for(conn, self.profile)
        self.assertEqual(quotes["12360"].ask, 340000)
        self.assertEqual(quotes["12360"].rate, .25)
        self.assertEqual(quotes["12360"].volume, 315.2)
        self.assertTrue(status["AHledger"][1])
        self.assertEqual(scope, "forever.normal.horde.us")

    def test_live_item_schema(self):
        with patch("data.http", return_value=('{"id":13423,"name":"Stonescale Oil","vendorSell":125}', {})):
            item_metadata(self.db, "13423", {})
        with database(self.db) as conn:
            self.assertEqual(catalog(conn)["items"]["13423"]["sell"], 125)

    def test_dynamic_recipe_price(self):
        quotes = {**self.quotes, "20002": Quote(ask=20000, median=20000, supply=80, week=21000,
                                                   month=21000, volume=200, rate=.75),
                  "20012": Quote(ask=50000, supply=1),
                  "13463": Quote(ask=100, median=100, supply=100),
                  "13464": Quote(ask=100, median=100, supply=100)}
        rows, _ = self.offers("24366", quotes)
        row = next(row for row in rows if row["key"] == "24366")
        self.assertEqual(row["learn"], 50000)
        self.assertEqual(row["shopping"][0]["item"], "20012")
        self.assertGreater(row["amortization"], 0)

    def test_leveling_and_favor(self):
        self.profile["known"] = ["17553"]
        quotes = {key: Quote(ask=100, median=100, supply=1000) for key in ("8838", "8839")}
        rows, stop = leveling(self.profile, "alchemy", 300, self.recipes.values(), self.items, quotes)
        self.assertIsNone(stop)
        self.assertEqual((rows[0]["start"], rows[0]["end"]), (279, 300))
        self.assertGreater(rows[0]["crafts"], 21)
        self.assertEqual(merchant_favor(0, 20, 10, 2, 2, 1100, True), (22, 2, 2, 100))
        self.assertEqual(merchant_favor(0, 20, 10, 2, 2, 1100, False), (20, 2, 2, 110))

    def test_local_tsm_data_and_market_boundary(self):
        raw = (f'select(2, ...).LoadData("AUCTIONDB_REGION_SALE","Forever-US",[[return '
               f'{{downloadTime={self.now},fields={{"itemString","regionSale","regionSoldPerDay","regionSalePercent"}},'
               'data={{12360,AM,U6,A2}}}]])\n'
               f'select(2, ...).LoadData("AUCTIONDB_NON_COMMODITY_DATA","Normal-Horde",[[return '
               f'{{downloadTime={self.now},fields={{"itemString","minBuyout","numAuctions","marketValueRecent"}},'
               'data={{12360,5KU,43,5L8}}}]])')
        parsed = parse_apphelper(raw, self.profile)
        self.assertEqual(parse_apphelper(raw, {**self.profile, "region": "eu"}), {})
        self.assertEqual(parsed["TSM AppHelper market"][1]["12360"]["ask"], int("5KU", 32))
        with database(self.db) as db:
            for name, (stamp, rows) in parsed.items():
                cache_put(db, f"{market(self.profile)}:{name}", stamp, None, rows)
            quotes, _ = quotes_for(db, self.profile)
        self.assertEqual(quotes["12360"].rate, .322)
        self.assertEqual(quotes["12360"].regional_volume, .966)
        self.assertIsNone(quotes["12360"].supply)
        self.assertIsNone(quotes["12360"].volume)

    def test_partially_priced_preview_and_unverified_skill(self):
        no_sales_data = dict(self.quotes)
        no_sales_data.pop("12360")
        self.assertEqual(price_preview(self.recipes["17187"], self.profile, self.items, no_sales_data), (144678, 147836))
        self.assertEqual(self.offers(quotes=no_sales_data)[0], [])
        content = ah_catalog({"recipes": [
            {"recipe": {"spellId": 1250788, "name": "Minor Mageblood Elixir", "skillRequired": 1, "acquisition": "trainer"},
             "result": {"id": 250339, "name": "Minor Mageblood Elixir", "qtyMin": 1},
             "reagents": [{"id": 785, "qty": 2, "name": "Mageroyal"}]}
        ]}, "alchemy")
        recipe = content["recipes"][0]
        self.profile["known"].append(recipe["id"])
        _, blocked = recommendations(self.profile, [recipe], self.items, self.quotes)
        self.assertIn("unverified station, cooldown or acquisition", blocked[recipe["id"]])
        self.assertGreaterEqual(len(self.recipes), 85)

    def test_credentials_route_to_correct_hosts(self):
        report = []
        with patch("data.http", side_effect=[('{"data":{}}', {}), ('{"id":"gpt-4.1-mini"}', {})]) as fetch:
            provider_status({"fdb_key": "test-fdb", "openai_key": "test-openai"}, report.append)
        self.assertEqual(fetch.call_args_list[0].args[1], {"X-API-Key": "test-fdb"})
        self.assertEqual(fetch.call_args_list[1].args[1], {"Authorization": "Bearer test-openai"})
        self.assertEqual(report, ["ForeverDB · authenticated", "OpenAI · authenticated"])


if __name__ == "__main__":
    unittest.main()
