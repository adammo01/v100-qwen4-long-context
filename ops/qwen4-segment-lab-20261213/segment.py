"""Offline candidate. One private cache per fixed tokenizer instance."""

import array
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import os
import sys
import threading
import time


CONTROL = frozenset(
    (
        "<|im_start|>system\n",
        "<|im_start|>assistant\n",
        "<|im_start|>user\n",
        "<|im_start|>tool\n",
        "<|im_end|>",
        "<|im_end|>\n",
        "\n<|im_end|>\n",
        "\n",
        "\n\n",
        "<think>",
        "</think>",
        "<tool_call>\n",
        "</tool_call>",
        "<|vision_start|><|image_pad|><|vision_end|>",
    )
)


class RequestControls:
    """Allowlisted template syntax only. No state retained between requests."""

    def __init__(self, original):
        self.raw = original
        self.scope = ContextVar("fixed_controls", default=None)
        self.hits = self.misses = self.bypass = self.peak = 0
        self.byte_limit = 16384

    @property
    def cache(self):
        return self.scope.get() or {}

    @property
    def retained_bytes(self):
        d = self.scope.get()
        if d is None:
            return 0
        return sys.getsizeof(d) + sum(
            sys.getsizeof(k) + sys.getsizeof(v) + sum(map(sys.getsizeof, v))
            for k, v in d.items()
        )

    @contextmanager
    def request(self, *_):
        token = self.scope.set({})
        try:
            yield
        finally:
            self.peak = max(self.peak, self.retained_bytes)
            self.scope.reset(token)

    def __call__(self, text, *, allow_special=False):
        d = self.scope.get()
        if (
            d is None
            or allow_special is not True
            or type(text) is not str
            or text not in CONTROL
        ):
            self.bypass += 1
            return self.raw(text, allow_special=allow_special)
        if text in d:
            self.hits += 1
            return list(d[text])
        self.misses += 1
        out = self.raw(text, allow_special=True)
        d[text] = tuple(out)
        if self.retained_bytes > self.byte_limit:
            del d[text]
        return out


class SegmentCache:
    """Caller must supply a trusted, tenant-scoped session ID, or None to bypass."""

    def __init__(
        self,
        original,
        byte_limit=8 * 1024**2,
        entry_limit=4096,
        short_policy="special",
        ttl=300,
        clock=time.monotonic,
    ):
        self.raw = original
        self.key = os.urandom(32)
        self.scope = ContextVar("segment_namespace", default=None)
        self.cache = OrderedDict()
        self.lock = threading.Lock()
        self.byte_limit = byte_limit
        self.entry_limit = entry_limit
        self.short_policy = short_policy
        self.clock, self.ttl, self.expires = clock, ttl, clock() + ttl
        self.storage = 0
        self.hits = self.misses = self.bypass = self.evicted = 0
        assert array.array("I").itemsize == 4

    @contextmanager
    def request(self, trusted_session, cache_salt=None):
        ns = None
        if (
            type(trusted_session) is str
            and trusted_session
            and (cache_salt is None or type(cache_salt) is str)
        ):
            h = hashlib.blake2b(key=self.key, digest_size=32)
            for v in (trusted_session, cache_salt):
                if v is None:
                    h.update(b"0")
                else:
                    raw = v.encode("utf-8")
                    h.update(b"1" + len(raw).to_bytes(8, "little"))
                    h.update(raw)
            ns = h.digest()
        token = self.scope.set(ns)
        try:
            yield
        finally:
            self.scope.reset(token)

    @property
    def retained_bytes(self):
        return sys.getsizeof(self.cache) + self.storage

    def _expire(self):
        now = self.clock()
        if now >= self.expires:
            self.cache.clear()
            self.storage = 0
            self.expires = now + self.ttl

    def __call__(self, text, *, allow_special=False):
        ns = self.scope.get()
        if (
            ns is None
            or type(text) is not str
            or type(allow_special) is not bool
            or not 1 <= len(text) <= 65536
            or (
                len(text) < 128
                and self.short_policy != "all"
                and not (allow_special and self.short_policy == "special")
            )
        ):
            self.bypass += 1
            return self.raw(text, allow_special=allow_special)
        # Strict UTF-8 avoids collisions from replacing malformed surrogate data.
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError:
            return self.raw(text, allow_special=allow_special)
        h = hashlib.blake2b(key=ns, digest_size=32)
        h.update(b"1" if allow_special else b"0")
        h.update(data)
        key = h.digest()
        with self.lock:
            self._expire()
            val = self.cache.get(key)
            if val is not None:
                self.cache.move_to_end(key)
                self.hits += 1
            else:
                self.misses += 1
        if val is not None:
            # No mutable list is shared with the tokenizer's caller.
            return memoryview(val).cast("I").tolist()
        result = self.raw(text, allow_special=allow_special)
        if len(result) > 32768:
            return result
        packed = array.array("I", result).tobytes()
        with self.lock:
            self._expire()
            if key not in self.cache:
                self.cache[key] = packed
                self.storage += sys.getsizeof(key) + sys.getsizeof(packed)
                while self.cache and (
                    len(self.cache) > self.entry_limit
                    or self.retained_bytes > self.byte_limit
                ):
                    k, v = self.cache.popitem(last=False)
                    self.evicted += 1
                    self.storage -= sys.getsizeof(k) + sys.getsizeof(v)
                if not self.cache:
                    self.cache.clear()
        return result
