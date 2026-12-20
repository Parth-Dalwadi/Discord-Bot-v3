"""Drop-in replacement for `from replit import db`.

Behaves like the Replit database object for everything main.py uses:

    db["key"]                    read
    db["key"] = value            write
    db["key"][nested] = value    nested write (saved automatically)
    del db["key"][nested]        nested delete (saved automatically)
    db.keys(), `in`, .get()      normal dict behaviour

Data lives in one JSON file (default data/db.json, override with the DB_PATH
environment variable). Every change is written to disk straight away, using a
temp file + atomic rename, so a crash or `docker stop` cannot corrupt it.

Single process only: don't run two copies of the bot against the same file.
"""
import json
import os
import threading

DB_PATH = os.environ.get("DB_PATH", os.path.join("data", "db.json"))

_lock = threading.RLock()


def _wrap(value, root):
  """Deep-copy plain dict/list data into observed containers."""
  if isinstance(value, dict):
    new = ObservedDict()
    new._root = root
    for k, v in value.items():
      dict.__setitem__(new, str(k), _wrap(v, root))
    return new
  if isinstance(value, (list, tuple)):
    new = ObservedList()
    new._root = root
    for v in value:
      list.append(new, _wrap(v, root))
    return new
  return value


class ObservedDict(dict):
  _root = None

  def _changed(self):
    if self._root is not None:
      self._root._save()

  def __setitem__(self, key, value):
    dict.__setitem__(self, str(key), _wrap(value, self._root))
    self._changed()

  def __delitem__(self, key):
    dict.__delitem__(self, key)
    self._changed()

  def pop(self, *args):
    result = dict.pop(self, *args)
    self._changed()
    return result

  def popitem(self):
    result = dict.popitem(self)
    self._changed()
    return result

  def clear(self):
    dict.clear(self)
    self._changed()

  def update(self, *args, **kwargs):
    for k, v in dict(*args, **kwargs).items():
      dict.__setitem__(self, str(k), _wrap(v, self._root))
    self._changed()

  def setdefault(self, key, default=None):
    if key not in self:
      self[key] = default
    return self[key]


class ObservedList(list):
  _root = None

  def _changed(self):
    if self._root is not None:
      self._root._save()

  def __setitem__(self, index, value):
    if isinstance(index, slice):
      value = [_wrap(v, self._root) for v in value]
    else:
      value = _wrap(value, self._root)
    list.__setitem__(self, index, value)
    self._changed()

  def __delitem__(self, index):
    list.__delitem__(self, index)
    self._changed()

  def __iadd__(self, other):
    self.extend(other)
    return self

  def append(self, value):
    list.append(self, _wrap(value, self._root))
    self._changed()

  def extend(self, values):
    list.extend(self, [_wrap(v, self._root) for v in values])
    self._changed()

  def insert(self, index, value):
    list.insert(self, index, _wrap(value, self._root))
    self._changed()

  def remove(self, value):
    list.remove(self, value)
    self._changed()

  def pop(self, *args):
    result = list.pop(self, *args)
    self._changed()
    return result

  def clear(self):
    list.clear(self)
    self._changed()

  def sort(self, *args, **kwargs):
    list.sort(self, *args, **kwargs)
    self._changed()

  def reverse(self):
    list.reverse(self)
    self._changed()


class Database(ObservedDict):
  def __init__(self, path):
    dict.__init__(self)
    self._path = path
    self._root = self
    self._loading = True
    if os.path.exists(path):
      with open(path, "r", encoding="utf-8") as file:
        data = json.load(file)
      for k, v in data.items():
        dict.__setitem__(self, k, _wrap(v, self))
    self._loading = False

  def _save(self):
    if self._loading:
      return
    with _lock:
      folder = os.path.dirname(self._path)
      if folder:
        os.makedirs(folder, exist_ok=True)
      temp_path = self._path + ".tmp"
      with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(self, file, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
      os.replace(temp_path, self._path)


db = Database(DB_PATH)
