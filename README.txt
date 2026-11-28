FOREVER GOLD ASSISTANT 1.1
Windows 10/11 x64 • Portable

KURULUM
ZIP dosyasının tamamını bir klasöre çıkar. Forever Gold Assistant.exe
dosyasını aç. Python yüklemen gerekmez. Sağ üstteki EN/TR düğmesi dili
değiştirir.

İLK KULLANIM
1. Karakter sekmesinde profili kontrol et. Varsayılan profil My Character,
   US Normal Horde, level 37, Alchemy 279 ve Working Overtime rank 4.
   Güncel sermayeni gir. Başlangıçta gold 0, tarif ve envanter listeleri
   boş. Profili kaydet. Profil seçicisindeki main ilk profildir.
2. Tarifler sekmesinden öğrendiğin tarifleri işaretle. Listede spell ID
   kullanılır. Envanter item ID ile girilir. Örnek envanter {"8925": 5}.
   Philosopher's Stone için Araçlar alanına ["philosophers-stone"] yaz.
   Fermenter ve diğer istasyonları sadece erişimin varsa ekle.
3. Veriyi eşitle. Her kaynağın tarama zamanı alt çubukta, istek sonucu
   Veri ve dışa aktarım sekmesinde. Yerel veri yoksa uygun piyasa CSV
   veya AHledger AHL1 tablosunu elle içe aktarabilirsin.
   TSM Desktop verisi varsa AppHelper/AppData.lua otomatik okunur.
   Özel kurulumda Veri ve dışa aktarım > TSM AppHelper ile seç.
4. Fırsatlar'da bir satırı seçerek maliyetleri ve alış listesini gör.
   Her satır aynı başlangıç bütçesini kullanan bağımsız bir senaryo.
   Nakit rezervi %50 / %30 / %15. Yalnızca senin girdilerinle çalışır.
5. Piyasa'da eşya seç veya sayısal item ID ara. Hedef örnekleri <2.50
   ve >5. Yeni eşitlemelerde eşik tutuyorsa panelde gösterilir.
6. Bir tarifin cooldown'ını Fırsatlar üzerinden başlat ya da Karakter
   alanında örnekteki biçimi gir {"alchemy-transmute":"2026-11-30T21:15:00"}.
   Açık uygulama süre bittiğinde sesli uyarı verir ve panoda gösterir.

DATA & CALCULATIONS
Market data by AHledger • https://ahledger.com/developers
Pricing data from TradeSkillMaster • https://tradeskillmaster.com/public-data
ForeverDB.net • https://foreverdb.net/developers

AHledger estimates market-specific sales/day; TSM regional sale rate
is used as a posting proxy. TSM Desktop AppHelper can supply prices,
auction counts and regional figures when public CSV is unavailable.
Regional volume is displayed separately from local sales/day.
The 7d/30d column reports median change.
Prices older than 24 hours, and regional sale rates older than 3 days,
are excluded. Cache refresh windows are 30m for AHledger, 3h for TSM
market data and 24h for TSM regional data. Override the TSM market slug
in Data using the slug from your TSM market page if the default differs.
Prices and supply are snapshot estimates. A flip targets historical
reversion and is sized to one unit. Quantity caps apply a conservative
share of observed volume. Deposit is returned on a sale and modeled
as a loss on unsuccessful postings. Unverified vendor values, missing
volume, unavailable tools and incomplete eligibility block suggestions.
Listing durations 2/8/24 use 5%/20%/60% of vendor value, with the
official minimum 1 copper and a separate 5% faction AH cut.

Ledger uses supported item sale/buy CSV rows (itemString, quantity,
price per unit in copper, time in Unix seconds, and a sale/buy type
or file name). ZIP CSV files are read in place. Lua import only looks
for plain csvSales/csvBuys/csvPurchases fields, and never runs
Lua. Export from TSM Desktop if your SavedVariables layout differs.
Ledger chart matches purchases to sales using FIFO and deducts 5%
from gross sale prices. Crafted sales without a purchase lot and
recorded relist expenses aren't included in that chart.

Leveling selects the lowest modeled raw cost per skill point out of
eligible learned recipes. Skill chance and Working Overtime are modeled
estimates. Favor calculator uses your observed rewards and applies
Performance Bonus to crates. Some recipe Sell or Learn values remain
blank pending confirmation. Calculate plans from current game facts.

CATALOG
App starts with 90 source-linked Alchemy recipes and structured
notes from Blizzard, Wowhead, ForeverDB, AHledger and profession guides. See
Data > Sources and Recipes > Source. No guide articles are copied.
AHledger's catalog sync can extend the list for supported professions
without an API key. Starred skill ranks are source references. Use
Recipes > Verify requirements to supply the confirmed in-game skill,
level, cooldown and station requirements. New-recipe purchases still
require a verified acquisition path and cost. Where input prices are
available but demand is missing, the recipe details show a break-even
price per unit rather than a recommendation.
Enter a ForeverDB API key in Data for optional profession and Favor
sync. A supported, normalized recipe can be added using catalog.json
as a template in app/. Prices and training costs in custom imports are
in copper. A recipe without a verified cooldown/station requirement
should have "incomplete": true until reviewed. For an AH recipe book,
recipe_item must be its item ID. Omit learn for a market-valued book.
Use tools ["fermenter"] or other applicable tool keys for prerequisites.
Use faction, level, learn_level, favor, and restrictions to add gates.
Profession sync stores provider evidence; imported records with
unverified acquisition details are excluded from recommendations.

EXPORTS AND PRIVACY
Export for ChatGPT produces JSON of engine results and data coverage.
The optional OpenAI API button sends a calculation summary on click.
The local advisor works from engine results without an API key.
Test API access queries ForeverDB metadata and OpenAI model access
without submitting character details or buying a model response.
Keys are held in memory, or supplied via OPENAI_API_KEY,
AHLEDGER_API_KEY and FOREVERDB_API_KEY environment variables. The
default OpenAI model can be changed through FGA_OPENAI_MODEL.
TSM export's first line contains item IDs for Groups > Import.
The operation prices below it are templates to paste into TSM.
Local files: %LOCALAPPDATA%\ForeverGoldAssistant\forever.sqlite3
and app.log. Close the app before backing up the database.

The application does not interact with the WoW game client.
Windows launcher uses the bundled Python/Tk runtime (see licenses).
