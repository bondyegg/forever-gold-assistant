# Forever Gold Assistant

Forever Gold Assistant is a Windows desktop tool for World of Warcraft: Forever. It combines auction-house pricing and profession recipes to calculate crafting margins, deposits, break-even prices, and material costs. It runs independently of the game client.

## Run from source

Use Windows 10 or 11 with Python 3.10 and Tkinter.

```powershell
python app.py
python -m unittest -v
```

The app stores settings and imported data locally in SQLite. See [README.txt](README.txt) for usage and packaging details.

## Data sources

- Pricing data from [TradeSkillMaster](https://tradeskillmaster.com/public-data), with a read-only local AppHelper fallback.
- Market and recipe data from [AHledger](https://ahledger.com/developers).
- Optional profession and recipe data from [ForeverDB.net](https://foreverdb.net).
- Individual catalog records link to their sources.
