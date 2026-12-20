"""Run this ONCE, inside your Replit, before shutting it down.

    python3 migration/export_replit_data.py

It writes replit_export.json next to main.py. Download that file and use
import_replit_data.py on the new host to load it into the new database.
"""
import json

from replit import db


def to_plain(value):
  if isinstance(value, dict) or hasattr(value, "items"):
    return {str(k): to_plain(v) for k, v in value.items()}
  if isinstance(value, (list, tuple)) or hasattr(value, "__iter__") and not isinstance(value, (str, bytes)):
    return [to_plain(v) for v in value]
  return value


data = {key: to_plain(db[key]) for key in db.keys()}

with open("replit_export.json", "w", encoding="utf-8") as file:
  json.dump(data, file, ensure_ascii=False, indent=2)

print("Exported keys:", ", ".join(data.keys()))
print("guild_symbols entries:", len(data.get("guild_symbols", {})))
