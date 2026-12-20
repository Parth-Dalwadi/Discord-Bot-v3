"""Load a replit_export.json into the new database file.

    python3 migration/import_replit_data.py replit_export.json

Run from the project folder (next to main.py) with the bot stopped.
Existing keys in the new database are overwritten by the export.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from db_store import DB_PATH, db

if len(sys.argv) != 2:
  sys.exit("Usage: python3 migration/import_replit_data.py replit_export.json")

with open(sys.argv[1], "r", encoding="utf-8") as file:
  data = json.load(file)

db.update(data)

print("Imported keys:", ", ".join(data.keys()))
print("guild_symbols entries:", len(db.get("guild_symbols", {})))
print("Written to:", os.path.abspath(DB_PATH))
