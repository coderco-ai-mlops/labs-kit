"""Spark's own hash and random number functions, so rows land in the same partitions as on a real cluster.

- Murmur3_x86_32 with seed 42 is what hash() and hash partitioning use: repartition(n, "col") sends a row
  to partition pmod(hash(col), n).
- XORShiftRandom is what rand(seed) uses, seeded with seed + partition index, and what a round-robin
  repartition(n) uses to pick the partition it starts from.
"""

import struct

_M32 = 0xFFFFFFFF
_M64 = 0xFFFFFFFFFFFFFFFF


def _signed32(x: int) -> int:
    x &= _M32
    return x - (1 << 32) if x >= 1 << 31 else x


def _signed64(x: int) -> int:
    x &= _M64
    return x - (1 << 64) if x >= 1 << 63 else x


def _rotl(x: int, r: int) -> int:
    x &= _M32
    return ((x << r) | (x >> (32 - r))) & _M32


def _mix_k(k: int) -> int:
    k = (k * 0xCC9E2D51) & _M32
    k = _rotl(k, 15)
    return (k * 0x1B873593) & _M32


def _mix_h(h: int, k: int) -> int:
    h ^= k
    h = _rotl(h, 13)
    return (h * 5 + 0xE6546B64) & _M32


def _fmix(h: int, length: int) -> int:
    h ^= length
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & _M32
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & _M32
    h ^= h >> 16
    return h


# ---- Spark's Murmur3_x86_32 (org.apache.spark.unsafe.hash) ----------------------

def hash_int(value: int, seed: int) -> int:
    return _signed32(_fmix(_mix_h(seed & _M32, _mix_k(value & _M32)), 4))


def hash_long(value: int, seed: int) -> int:
    value &= _M64
    h = _mix_h(seed & _M32, _mix_k(value & _M32))
    h = _mix_h(h, _mix_k(value >> 32))
    return _signed32(_fmix(h, 8))


def hash_bytes(data: bytes, seed: int) -> int:
    """hashUnsafeBytes: whole 4-byte words, then each remaining byte on its own (as Spark does it)."""
    h = seed & _M32
    n = len(data)
    aligned = n - n % 4
    for i in range(0, aligned, 4):
        h = _mix_h(h, _mix_k(struct.unpack_from("<I", data, i)[0]))
    for i in range(aligned, n):
        b = data[i]
        h = _mix_h(h, _mix_k((b - 256 if b > 127 else b) & _M32))
    return _signed32(_fmix(h, n))


def hash_double(value: float, seed: int) -> int:
    if value == 0:
        value = 0.0   # -0.0 hashes like 0.0
    if value != value:
        bits = 0x7FF8000000000000   # Java's canonical NaN
    else:
        bits = struct.unpack("<q", struct.pack("<d", value))[0]
    return hash_long(bits, seed)


def hash_float(value: float, seed: int) -> int:
    if value == 0:
        value = 0.0
    bits = 0x7FC00000 if value != value else struct.unpack("<i", struct.pack("<f", value))[0]
    return hash_int(bits, seed)


def hasher(kind: str):
    """The function that folds one value of a Spark type into a running hash."""
    import datetime as dt
    epoch = dt.date(1970, 1, 1)
    epoch_ts = dt.datetime(1970, 1, 1)

    def h_str(v, seed):
        return hash_bytes(v.encode("utf-8"), seed)

    def h_bool(v, seed):
        return hash_int(1 if v else 0, seed)

    def h_date(v, seed):
        return hash_int((v - epoch).days, seed)

    def h_ts(v, seed):
        delta = v.replace(tzinfo=None) - epoch_ts
        return hash_long(delta.days * 86_400_000_000 + delta.seconds * 1_000_000 + delta.microseconds, seed)

    def h_decimal(v, seed):
        sign, digits, exponent = v.as_tuple()
        return hash_long(int(v.scaleb(-exponent)) if digits else 0, seed)

    return {"bigint": hash_long, "int": hash_int, "smallint": hash_int, "tinyint": hash_int, "double": hash_double,
            "float": hash_float, "string": h_str, "boolean": h_bool, "date": h_date, "timestamp": h_ts,
            "timestamp_ntz": h_ts, "decimal": h_decimal, "void": None}.get(kind)


def hash_rows(columns: list, kinds: list, seed: int = 42) -> list:
    """hash(col1, col2, ...) for every row: each non-null value is folded into the hash in turn."""
    fns = [hasher(kind) for kind in kinds]
    for kind, fn in zip(kinds, fns):
        if fn is None and kind != "void":
            from pyspark._practice import not_included
            raise NotImplementedError(not_included(f"hashing a column of type {kind}"))
    out = []
    for values in zip(*columns) if columns else []:
        h = seed
        for fn, value in zip(fns, values):
            if value is not None and fn is not None:
                h = fn(value, h)
        out.append(h)
    return out


# ---- Scala's MurmurHash3 and Spark's XORShiftRandom ------------------------------

def _scala_bytes_hash(data: bytes, seed: int) -> int:
    h = seed & _M32
    n = len(data)
    i = 0
    while n - i >= 4:
        k = data[i] | (data[i + 1] << 8) | (data[i + 2] << 16) | (data[i + 3] << 24)
        h = _mix_h(h, _mix_k(k))
        i += 4
    k = 0
    rest = n - i
    if rest == 3:
        k ^= data[i + 2] << 16
    if rest >= 2:
        k ^= data[i + 1] << 8
    if rest >= 1:
        k ^= data[i]
        h ^= _mix_k(k)
    return _fmix(h, n)


class XORShiftRandom:
    """org.apache.spark.util.random.XORShiftRandom."""

    def __init__(self, seed: int):
        data = struct.pack(">q", _signed64(seed))
        low = _scala_bytes_hash(data, 0x3C074A61)
        high = _scala_bytes_hash(data, low)
        self.seed = ((high << 32) | (low & _M32)) & _M64

    def _next(self, bits: int) -> int:
        s = self.seed
        s ^= (s << 21) & _M64
        s ^= s >> 35
        s ^= (s << 4) & _M64
        self.seed = s
        return _signed32(s & ((1 << bits) - 1))

    def next_double(self) -> float:
        return (((self._next(26) & 0x3FFFFFF) << 27) + (self._next(27) & 0x7FFFFFF)) * (1.0 / (1 << 53))

    def next_gaussian(self):
        # java.util.Random.nextGaussian (polar method)
        if getattr(self, "_spare", None) is not None:
            value, self._spare = self._spare, None
            return value
        import math
        while True:
            v1 = 2 * self.next_double() - 1
            v2 = 2 * self.next_double() - 1
            s = v1 * v1 + v2 * v2
            if 0 < s < 1:
                break
        multiplier = math.sqrt(-2 * math.log(s) / s)
        self._spare = v2 * multiplier
        return v1 * multiplier

    def next_int(self, bound: int) -> int:
        r = self._next(31)
        m = bound - 1
        if bound & m == 0:
            return _signed32((bound * r) >> 31)
        u = r
        while True:
            r = u % bound
            if _signed32(u - r + m) < 0:
                u = self._next(31)
                continue
            return r
