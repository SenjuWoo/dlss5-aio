"""Draws plain poster art for made-up games: covers_demo.py <out folder>."""
import math, struct, sys, zlib
from pathlib import Path
W, H = 300, 450
def hexc(s): return tuple(int(s[i:i+2], 16) for i in (1, 3, 5))
def mix(a, b, t): return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))
def noise(seed):
    def f(x):
        n = math.sin(x * 12.9898 + seed * 78.233) * 43758.5453; return n - math.floor(n)
    return f
def ridge(seed, base, amp, step):
    f = noise(seed)
    def y(x):
        t = x / step; i = math.floor(t); u = t - i; u = u * u * (3 - 2 * u)
        return base - amp * (f(i) * (1 - u) + f(i + 1) * u) - amp * .25 * (f(i * 3 + math.floor(u * 3)) - .5)
    return y
def cover(style, top, bottom, a, b, seed):
    top, bottom, a, b = map(hexc, (top, bottom, a, b)); r = [ridge(seed + i, H * (.62 + .13 * i), 90 - 18 * i, 70 - 12 * i) for i in range(3)]
    f = noise(seed); stars = [(f(i) * W, f(i + 99) * H * .55, .6 + f(i + 7)) for i in range(60)]
    def px(x, y):
        c = mix(top, bottom, min(1, y / (H * .8)))
        if style == "hills":
            d = math.hypot(x - W * .66, y - H * .33)
            if d < 46: c = a
            elif d < 90: c = mix(a, c, min(1, .65 + (d - 46) / 125))
            for i, g in enumerate(r):
                if y > g(x): c = mix(b, hexc("#0b0d10"), .22 * i + (y - g(x)) / 600)
        elif style == "orbit":
            for sx, sy, s in stars:
                if abs(x - sx) < s and abs(y - sy) < s: c = mix(c, (255, 255, 255), .7)
            d = math.hypot(x - W * .42, y - H * .5); rr = math.hypot((x - W * .42) * .42 + (y - H * .5) * .9, ((x - W * .42) * .9 - (y - H * .5) * .42) * .3)
            if d < 82: c = mix(a, hexc("#0b0d10"), max(0, min(.85, (x + y - W * .42 - H * .5) / 150 + .3)))
            if 108 < rr * 3.2 < 122 and not (d < 82 and y < H * .5): c = b
        elif style == "road":
            hz = H * .52
            if y > hz:
                t = (y - hz) / (H - hz); half = 8 + 150 * t; cx = W * .5 + 40 * math.sin(t * 3); c = mix(b, hexc("#0b0d10"), .25)
                if abs(x - cx) < half: c = hexc("#1c1f24")
                if abs(x - cx) < 1 + 5 * t and int(12 / (t + .12)) % 2: c = a
            elif math.hypot(x - W * .5, y - hz) < 78 and int(y / 9) % 3: c = a
        elif style == "city":
            for i in range(3):
                bw = 46 - 10 * i; k = math.floor(x / bw + i * .4); top_ = H * (.32 + .16 * i) + 90 * f(k + 31 * i)
                if y > top_:
                    c = mix(b, hexc("#0b0d10"), .2 + .28 * i); u = (x / bw + i * .4 - k)
                    if .2 < u < .8 and int(y / 9) % 2 and f(k * 7 + int(y / 9) + int(u * 5) * 13) > .62: c = mix(a, c, .25)
        elif style == "wave":
            for i in range(9):
                yy = H * .36 + i * 30 + 16 * math.sin(x / 38 + i * .9 + seed)
                if y > yy: c = mix(a, b, i / 8)
            if math.hypot(x - W * .3, y - H * .2) < 34: c = hexc("#f3ead6")
        elif style == "shard":
            g = 0
            for i in range(7):
                ang = seed + i * .9; g += 1 if (x - W / 2) * math.cos(ang) + (y - H * .46) * math.sin(ang) > 20 * math.sin(i * 2.1) else 0
            d = max(abs(x - W / 2) * 1.15, abs(y - H * .46) * .62)
            if d < 105: c = mix(a, b, g / 7)
        return c
    rows = bytearray()
    for y in range(H):
        rows.append(0)
        for x in range(W):
            p = px(x + .25, y + .25); q = px(x + .75, y + .75)
            rows += bytes(int((p[i] + q[i]) / 2) for i in range(3))
    def ch(k, d): return struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(bytes(rows), 9)) + ch(b"IEND", b"")
SET = {"Harbor Lights": ("wave", "#20303f", "#4b6a78", "#5f97a8", "#16323f", 3), "Cold Meridian": ("hills", "#2b3a52", "#c98f6b", "#f2d3a0", "#3a4860", 5),
 "Paper Rally": ("road", "#c9553f", "#eeb56a", "#f7e3b5", "#7a6a3c", 2), "Quiet Orbit": ("orbit", "#12131f", "#2a2440", "#b9a4e0", "#e6d8b8", 8),
 "Glass Frontier Online": ("shard", "#16211f", "#28423c", "#bfe3d2", "#2f6f63", 1.3), "Night Freight": ("city", "#141a2b", "#3d3358", "#f0c56b", "#4b4a72", 4),
 "Salt and Copper": ("hills", "#5b2f2a", "#d98a4e", "#ffe2a8", "#7a3f2e", 11), "Tide Engine": ("wave", "#e6c79a", "#d58a6a", "#c8574a", "#3b2440", 7),
 "Lantern Deep": ("orbit", "#0c1716", "#17302e", "#e0a24e", "#7fc2ad", 21), "Iron Orchard": ("city", "#3b4a3a", "#a9b07a", "#f4efc6", "#3f5240", 15)}
if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(4) as ex:
        for name, data in zip(SET, ex.map(cover, *zip(*SET.values()))): (out / f"{name}.png").write_bytes(data)
