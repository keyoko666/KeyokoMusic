"""GUI-thread caches bounded by size or time."""
from collections import OrderedDict
import time


class Pixmaps(OrderedDict):
    def __init__(self, limit):
        super().__init__()
        self.limit, self.cost = limit, 0

    def get(self, key, default=None):
        if key in self:
            self.move_to_end(key)
        return super().get(key, default)

    def __setitem__(self, key, value):
        def size(pm):
            return pm.width() * pm.height() * 4
        if key in self:
            self.cost -= size(self.pop(key))
        super().__setitem__(key, value)
        self.cost += size(value)
        while self.cost > self.limit and len(self) > 1:
            self.cost -= size(self.popitem(last=False)[1])


class ExpiringKeys(dict):
    def __init__(self, ttl):
        super().__init__()
        self.ttl = ttl

    def __contains__(self, key):
        return self.get(key, 0) > time.monotonic()

    def add(self, key):
        if len(self) >= 2048:
            self.pop(next(iter(self)))
        self[key] = time.monotonic() + self.ttl

    def update(self, keys):
        for key in keys:
            self.add(key)
