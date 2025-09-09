import inspect
from telegram.ext import filters

print("--- Attributes of telegram.ext.filters ---")
# Print all attributes
for name in dir(filters):
    if not name.startswith('_'):
        print(name)

print("\n--- Filter Class Instances ---")
# Specifically print instances of the base filter class, which are the usable filters
from telegram.ext.filters import BaseFilter
for name, obj in inspect.getmembers(filters):
    if isinstance(obj, BaseFilter):
        print(f"Filter found: filters.{name}")
