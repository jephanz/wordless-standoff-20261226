#!/usr/bin/env python3
"""Wordless Standoff: a robot vacuum duels one stubborn sock at high noon.

Pure Python 3 standard library. Draws a 1024x1024 PNG with a small
supersampling rasteriser and a hand-rolled PNG encoder (zlib + struct).
No text appears anywhere in the picture.
"""
import math
import os
import struct
import sys
import zlib

SIZE = 1024
SS = 2  # supersampling factor for anti-aliasing


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


class Canvas:
    def __init__(self, size=SIZE, ss=SS):
        self.size = size
        self.ss = ss
        self.w = size * ss
        self.buf = bytearray(self.w * self.w * 3)

    # ---- low level spans -------------------------------------------------
    def _span(self, y, x0, x1, color):
        if y < 0 or y >= self.w:
            return
        x0 = max(0, x0)
        x1 = min(self.w - 1, x1)
        if x1 < x0:
            return
        i = (y * self.w + x0) * 3
        n = x1 - x0 + 1
        self.buf[i:i + n * 3] = bytes(color) * n

    def _span_blend(self, y, x0, x1, color, alpha):
        if y < 0 or y >= self.w:
            return
        x0 = max(0, x0)
        x1 = min(self.w - 1, x1)
        if x1 < x0:
            return
        buf = self.buf
        ia = 1.0 - alpha
        cr, cg, cb = color
        i = (y * self.w + x0) * 3
        for _ in range(x0, x1 + 1):
            buf[i] = int(buf[i] * ia + cr * alpha)
            buf[i + 1] = int(buf[i + 1] * ia + cg * alpha)
            buf[i + 2] = int(buf[i + 2] * ia + cb * alpha)
            i += 3

    # ---- shapes (coordinates in 1024 space) ------------------------------
    def rect(self, x, y, w, h, color, alpha=1.0):
        s = self.ss
        x0, x1 = int(x * s), int((x + w) * s) - 1
        for yy in range(int(y * s), int((y + h) * s)):
            if alpha >= 1.0:
                self._span(yy, x0, x1, color)
            else:
                self._span_blend(yy, x0, x1, color, alpha)

    def vgrad(self, x, y, w, h, top, bottom):
        s = self.ss
        x0, x1 = int(x * s), int((x + w) * s) - 1
        rows = int(h * s)
        for r in range(rows):
            self._span(int(y * s) + r, x0, x1, lerp(top, bottom, r / max(1, rows - 1)))

    def ellipse(self, cx, cy, rx, ry, color, alpha=1.0):
        s = self.ss
        cx, cy, rx, ry = cx * s, cy * s, rx * s, ry * s
        y0, y1 = int(cy - ry), int(cy + ry)
        for yy in range(y0, y1 + 1):
            t = (yy - cy) / ry
            if abs(t) > 1.0:
                continue
            dx = rx * math.sqrt(1.0 - t * t)
            if alpha >= 1.0:
                self._span(yy, int(cx - dx), int(cx + dx), color)
            else:
                self._span_blend(yy, int(cx - dx), int(cx + dx), color, alpha)

    def circle(self, cx, cy, r, color, alpha=1.0):
        self.ellipse(cx, cy, r, r, color, alpha)

    def poly(self, pts, color, alpha=1.0):
        s = self.ss
        pts = [(x * s, y * s) for x, y in pts]
        ys = [p[1] for p in pts]
        y0, y1 = int(min(ys)), int(max(ys))
        n = len(pts)
        for yy in range(y0, y1 + 1):
            nodes = []
            for i in range(n):
                x1, y1p = pts[i]
                x2, y2p = pts[(i + 1) % n]
                if y1p == y2p:
                    continue
                if (y1p <= yy < y2p) or (y2p <= yy < y1p):
                    nodes.append(x1 + (yy - y1p) * (x2 - x1) / (y2p - y1p))
            nodes.sort()
            for i in range(0, len(nodes) - 1, 2):
                if alpha >= 1.0:
                    self._span(yy, int(nodes[i]), int(nodes[i + 1]), color)
                else:
                    self._span_blend(yy, int(nodes[i]), int(nodes[i + 1]), color, alpha)

    def line(self, x1, y1, x2, y2, width, color, alpha=1.0):
        dist = math.hypot(x2 - x1, y2 - y1)
        steps = max(1, int(dist / max(1.0, width * 0.35)))
        for i in range(steps + 1):
            t = i / steps
            self.circle(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, width / 2.0, color, alpha)

    def polyline(self, pts, width, color, alpha=1.0, close=False):
        seq = list(pts) + ([pts[0]] if close else [])
        for i in range(len(seq) - 1):
            self.line(seq[i][0], seq[i][1], seq[i + 1][0], seq[i + 1][1], width, color, alpha)

    def ellipse_outline(self, cx, cy, rx, ry, width, color, alpha=1.0,
                        a0=0.0, a1=2 * math.pi):
        steps = max(24, int(max(rx, ry) * abs(a1 - a0) / 6))
        pts = [(cx + rx * math.cos(a0 + (a1 - a0) * i / steps),
                cy + ry * math.sin(a0 + (a1 - a0) * i / steps)) for i in range(steps + 1)]
        self.polyline(pts, width, color, alpha)

    def star(self, cx, cy, r_out, r_in, color, rot=-math.pi / 2):
        pts = []
        for i in range(10):
            r = r_out if i % 2 == 0 else r_in
            a = rot + i * math.pi / 5
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        self.poly(pts, color)

    # ---- output ----------------------------------------------------------
    def downsample(self):
        s = self.ss
        w, size = self.w, self.size
        src = self.buf
        out = bytearray(size * size * 3)
        if s == 1:
            return bytes(src)
        area = s * s
        for y in range(size):
            for x in range(size):
                r = g = b = 0
                base = (y * s * w + x * s) * 3
                for dy in range(s):
                    i = base + dy * w * 3
                    for _ in range(s):
                        r += src[i]
                        g += src[i + 1]
                        b += src[i + 2]
                        i += 3
                j = (y * size + x) * 3
                out[j] = r // area
                out[j + 1] = g // area
                out[j + 2] = b // area
        return bytes(out)


def write_png(path, size, rgb):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = bytearray()
    stride = size * 3
    for y in range(size):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)


# Palette --------------------------------------------------------------------
INK = (43, 32, 28)
WALL_TOP = (246, 220, 170)
WALL_BOT = (232, 190, 128)
FLOOR = (176, 118, 66)
FLOOR_D = (146, 94, 50)
RUG = (166, 58, 46)
RUG_D = (122, 40, 34)
RUG_CREAM = (240, 214, 166)
SOFA = (96, 122, 110)
SOFA_D = (74, 98, 88)
VAC_BODY = (52, 62, 70)
VAC_TOP = (222, 228, 226)
VAC_TOP_D = (188, 198, 196)
TEAL = (38, 150, 150)
ORANGE = (238, 132, 52)
HAT = (146, 96, 52)
HAT_D = (112, 70, 38)
SOCK = (244, 238, 224)
SOCK_SH = (216, 206, 186)
RED = (196, 52, 48)
DUST = (226, 206, 178)
GOLD = (240, 184, 64)


def draw_room(c):
    c.vgrad(0, 0, SIZE, 585, WALL_TOP, WALL_BOT)
    # floor
    c.rect(0, 585, SIZE, SIZE - 585, FLOOR)
    for i in range(7):
        y = 610 + i * 62
        c.line(0, y, SIZE, y, 4, FLOOR_D, alpha=0.55)
    for i in range(9):
        x = 60 + i * 118
        c.line(x, 585, x - 90, SIZE, 4, FLOOR_D, alpha=0.4)
    c.rect(0, 575, SIZE, 12, (196, 150, 96))  # skirting
    # window with blinds, top right: the high-noon light source
    c.rect(742, 58, 224, 300, (250, 238, 200))
    c.rect(742, 58, 224, 300, (255, 252, 230), alpha=0.0)
    for i in range(11):
        y = 74 + i * 26
        c.rect(742, y, 224, 13, (214, 178, 122))
        c.rect(742, y + 13, 224, 4, (255, 246, 214))
    c.polyline([(742, 58), (966, 58), (966, 358), (742, 358)], 10, (150, 106, 62), close=True)
    c.line(854, 58, 854, 358, 8, (150, 106, 62))
    # light stripes slanting across the room
    for i in range(4):
        x = 700 - i * 150
        c.poly([(x, 360), (x + 120, 360), (x - 60, 1024), (x - 200, 1024)],
               (255, 236, 180), alpha=0.16)
    # wall clock, both hands straight up: high noon
    c.circle(512, 150, 86, (150, 106, 62))
    c.circle(512, 150, 74, (252, 246, 230))
    for i in range(12):
        a = i * math.pi / 6
        r1 = 58 if i % 3 else 52
        c.line(512 + r1 * math.sin(a), 150 - r1 * math.cos(a),
               512 + 66 * math.sin(a), 150 - 66 * math.cos(a), 6 if i % 3 == 0 else 4, INK)
    c.line(512, 150, 512, 96, 11, INK)      # minute hand up
    c.line(512, 150, 512, 112, 15, RED)     # hour hand up too
    c.circle(512, 150, 10, INK)
    # framed cactus picture, top left
    c.rect(70, 70, 190, 240, (150, 106, 62))
    c.rect(86, 86, 158, 208, (250, 228, 182))
    c.circle(200, 128, 26, GOLD)
    c.poly([(86, 294), (150, 238), (212, 294)], (206, 140, 84))
    c.poly([(140, 294), (205, 252), (244, 294)], (188, 122, 72))
    draw_cactus(c, 140, 262, 0.62)
    # sofa along the back wall
    c.rect(120, 452, 784, 128, SOFA_D)
    c.rect(120, 452, 784, 34, SOFA)
    for i in range(3):
        x = 150 + i * 252
        c.rect(x, 470, 224, 96, SOFA)
        c.rect(x, 470, 224, 14, (112, 140, 128))
    c.rect(96, 478, 52, 104, SOFA_D)
    c.rect(876, 478, 52, 104, SOFA_D)
    # cactus houseplant, far left
    c.poly([(38, 560), (104, 560), (94, 640), (48, 640)], (176, 92, 58))
    c.rect(34, 544, 76, 20, (150, 74, 46))
    draw_cactus(c, 71, 548, 1.15)


def draw_cactus(c, x, base_y, scale):
    green = (74, 138, 84)
    dark = (56, 112, 66)
    h = 120 * scale
    w = 17 * scale
    c.line(x, base_y, x, base_y - h, w * 2, green)
    c.line(x, base_y - h * 0.55, x - 34 * scale, base_y - h * 0.55, w * 1.5, green)
    c.line(x - 34 * scale, base_y - h * 0.55, x - 34 * scale, base_y - h * 0.85, w * 1.5, green)
    c.line(x, base_y - h * 0.7, x + 34 * scale, base_y - h * 0.7, w * 1.5, green)
    c.line(x + 34 * scale, base_y - h * 0.7, x + 34 * scale, base_y - h * 0.98, w * 1.5, green)
    for dx in (-0.45, 0.0, 0.45):
        c.line(x + dx * w, base_y - 6, x + dx * w, base_y - h + 8, 3, dark, alpha=0.6)
    c.circle(x, base_y - h - 4, 7 * scale, (232, 110, 130))


def draw_rug(c):
    rug = [(218, 596), (806, 596), (962, 946), (62, 946)]
    c.poly(rug, RUG)
    inner = [(252, 622), (772, 622), (906, 918), (118, 918)]
    c.polyline(rug, 10, RUG_D, close=True)
    c.polyline(inner, 7, RUG_CREAM, close=True)
    mid = [(236, 609), (789, 609), (934, 932), (90, 932)]
    c.polyline(mid, 5, GOLD, alpha=0.8, close=True)
    # diamond pattern rows, shrinking with perspective
    for row, (y, r, n) in enumerate([(668, 17, 7), (748, 23, 7), (842, 30, 7)]):
        spread = 250 + row * 52
        for i in range(n):
            x = 512 - spread + 2 * spread * i / (n - 1)
            c.poly([(x, y - r), (x + r * 0.72, y), (x, y + r), (x - r * 0.72, y)],
                   RUG_CREAM if (i + row) % 2 == 0 else GOLD, alpha=0.75)
            c.circle(x, y, r * 0.22, RUG_D, alpha=0.8)
    # fringe along the near edge
    for i in range(37):
        x = 76 + i * 24.5
        c.line(x, 946, x - 4, 978, 6, RUG_CREAM, alpha=0.9)


def dust_puff(c, x, y, r, alpha=0.85):
    for dx, dy, rr in [(-0.7, 0.15, 0.62), (0.0, -0.25, 0.85), (0.7, 0.15, 0.62), (0.0, 0.25, 0.7)]:
        c.circle(x + dx * r, y + dy * r, rr * r, DUST, alpha=alpha)


def draw_vacuum(c):
    cx, cy = 282, 668
    # long shadow raking toward the viewer-left
    c.ellipse(cx - 46, cy + 118, 252, 44, (70, 34, 26), alpha=0.35)
    # dust trail kicked up behind
    dust_puff(c, 96, 756, 40, 0.75)
    dust_puff(c, 150, 786, 30, 0.65)
    dust_puff(c, 70, 712, 26, 0.55)
    # wheels peeking under the body
    c.ellipse(cx - 130, cy + 104, 40, 26, (28, 28, 32))
    c.ellipse(cx + 128, cy + 104, 40, 26, (28, 28, 32))
    # main disc body: dark bumper band, pale top deck
    c.ellipse(cx, cy + 30, 218, 118, VAC_BODY)
    c.ellipse(cx, cy - 8, 218, 110, VAC_TOP)
    c.ellipse(cx, cy - 18, 184, 86, (238, 242, 240))
    c.ellipse_outline(cx, cy + 30, 218, 118, 7, INK, a0=0.2, a1=math.pi - 0.2)
    # front bumper shading + sensor strip facing the sock
    c.ellipse_outline(cx, cy + 30, 218, 118, 10, (30, 38, 44), a0=0.15, a1=math.pi - 0.15)
    c.ellipse_outline(cx + 150, cy + 34, 78, 52, 16, (24, 30, 36), a0=-0.7, a1=0.9)
    for i in range(3):
        c.circle(cx + 196, cy + 8 + i * 26, 7, TEAL)
    # top-deck details: dustbin lid seam, buttons, glowing ring
    c.ellipse_outline(cx - 84, cy - 22, 92, 52, 6, VAC_TOP_D, alpha=0.9)
    c.circle(cx - 150, cy + 18, 17, TEAL)
    c.circle(cx - 150, cy + 18, 8, (210, 250, 246))
    c.circle(cx - 104, cy + 34, 12, ORANGE)
    c.ellipse_outline(cx + 58, cy - 34, 120, 58, 5, TEAL, alpha=0.55, a0=math.pi * 1.05, a1=math.pi * 1.75)
    # LiDAR turret with a squinting sensor eye, glaring right
    tx, ty = cx + 118, cy - 78
    c.ellipse(tx, ty + 16, 64, 30, VAC_BODY)
    c.ellipse(tx, ty, 64, 34, (66, 78, 88))
    c.ellipse(tx, ty - 8, 48, 22, (92, 106, 118))
    c.ellipse(tx + 28, ty + 2, 32, 20, (250, 252, 252))          # eye white
    c.circle(tx + 43, ty + 2, 12, INK)                            # pupil locked right
    c.circle(tx + 48, ty - 3, 4, (255, 255, 255))
    c.line(tx - 2, ty - 24, tx + 58, ty - 9, 12, INK)             # angry brow
    c.line(tx + 2, ty + 20, tx + 56, ty + 13, 8, INK)             # squint lid
    # cowboy hat, tilted low over the deck
    hx, hy = cx - 92, cy - 104
    c.ellipse(hx + 6, hy + 26, 158, 36, HAT_D)
    c.ellipse(hx, hy + 16, 158, 36, HAT)
    c.ellipse(hx - 6, hy - 22, 88, 58, HAT)
    c.ellipse(hx - 6, hy - 44, 62, 34, (162, 110, 62))
    c.ellipse(hx - 6, hy - 52, 40, 18, HAT_D, alpha=0.55)         # crown dent
    c.poly([(hx - 92, hy + 2), (hx + 80, hy - 8), (hx + 82, hy + 16), (hx - 90, hy + 26)], (96, 58, 34))
    c.star(hx - 4, hy + 4, 17, 7.5, GOLD)
    c.ellipse_outline(hx, hy + 16, 158, 36, 6, HAT_D, a0=0.1, a1=math.pi - 0.1)
    # side brush: the gunslinger's hand, hovering by its "holster",
    # bristle fingers twitching toward the sock
    bx, by = cx + 240, cy + 34
    c.line(cx + 182, cy + 58, bx, by, 20, VAC_BODY)
    for ang in (-1.05, -0.62, -0.2, 0.24, 0.68, 1.12):
        ex = bx + 66 * math.cos(ang)
        ey = by + 60 * math.sin(ang)
        mx = bx + 34 * math.cos(ang - 0.22)
        my = by + 30 * math.sin(ang - 0.22)
        c.polyline([(bx, by), (mx, my), (ex, ey)], 10, (250, 214, 110))
        c.circle(ex, ey, 8, (255, 232, 160))
    c.circle(bx, by, 23, ORANGE)
    c.circle(bx, by, 11, (196, 96, 36))
    dust_puff(c, bx + 44, by + 66, 26, 0.75)
    # sweat bead of pure concentration
    c.circle(tx - 66, ty - 34, 10, (140, 206, 238))
    c.poly([(tx - 76, ty - 34), (tx - 56, ty - 34), (tx - 66, ty - 58)], (140, 206, 238))


def draw_sock(c):
    # long shadow
    c.ellipse(742, 772, 168, 34, (70, 34, 26), alpha=0.35)
    # body outline: upright leg leaning in, toe planted toward the vacuum
    body = [(676, 368), (792, 350), (806, 560), (822, 640), (812, 700),
            (770, 730), (700, 742), (640, 738), (608, 714), (604, 678),
            (630, 648), (676, 632), (672, 500)]
    c.poly(body, SOCK)
    # shading down the back of the leg and under the foot
    c.poly([(756, 356), (792, 350), (806, 560), (822, 640), (812, 700),
            (770, 730), (742, 734), (758, 560)], SOCK_SH, alpha=0.75)
    c.poly([(640, 738), (700, 742), (770, 730), (762, 704), (660, 712)], SOCK_SH, alpha=0.6)
    # ribbing lines on the leg
    for i in range(5):
        x = 700 + i * 22
        c.line(x, 452, x + 8, 622, 5, SOCK_SH, alpha=0.8)
    # cuff stripes (the sock's war paint)
    c.poly([(676, 368), (792, 350), (796, 392), (678, 410)], RED)
    c.poly([(678, 410), (796, 392), (798, 416), (679, 434)], TEAL)
    c.poly([(679, 434), (798, 416), (800, 442), (680, 460)], RED)
    for i in range(6):
        x = 692 + i * 18
        c.line(x, 364 - i * 2, x + 2, 452 - i * 2, 4, (0, 0, 0), alpha=0.14)
    # toe cap + heel patch, with stitched seams
    c.poly([(604, 678), (630, 648), (676, 632), (684, 692), (658, 736),
            (640, 738), (608, 714)], TEAL)
    c.poly([(756, 636), (822, 640), (812, 700), (770, 730), (738, 724),
            (742, 668)], RED)
    c.polyline([(676, 632), (684, 692), (658, 736)], 5, INK, alpha=0.45)
    c.polyline([(756, 636), (742, 668), (738, 724)], 5, INK, alpha=0.45)
    # ankle wrinkles: this sock has been through things
    c.polyline([(682, 626), (712, 640), (744, 634)], 5, SOCK_SH)
    c.polyline([(688, 646), (716, 658), (746, 652)], 5, SOCK_SH)
    # outline, drawn last so the silhouette stays crisp
    c.polyline(body + [(676, 368)], 9, INK)
    # defiant face on the leg, glaring left at the vacuum
    c.ellipse(706, 512, 21, 24, (255, 255, 255))
    c.ellipse(750, 506, 21, 24, (255, 255, 255))
    c.circle(694, 514, 9.5, INK)
    c.circle(738, 508, 9.5, INK)
    c.circle(697, 510, 3, (255, 255, 255))
    c.circle(741, 504, 3, (255, 255, 255))
    c.line(682, 478, 726, 496, 12, INK)   # brows slanting down toward rival
    c.line(774, 472, 734, 492, 12, INK)
    # gritted mouth
    c.polyline([(700, 566), (716, 556), (732, 566), (748, 556), (762, 564)], 8, INK)
    # sheriff star pinned to its chest
    c.star(730, 612, 26, 11, GOLD)
    c.circle(730, 612, 7, (196, 140, 40))
    # sweat drop + tremble lines: brave, but not *that* brave
    c.circle(646, 470, 11, (140, 206, 238))
    c.poly([(635, 470), (657, 470), (646, 442)], (140, 206, 238))
    for dx, dy in [(-38, -70), (-52, -6), (-40, 58)]:
        c.line(676 + dx, 520 + dy, 656 + dx, 536 + dy, 7, INK, alpha=0.55)
    # dust scuffed up by the planted toe
    dust_puff(c, 606, 752, 28, 0.8)
    dust_puff(c, 668, 766, 22, 0.6)


def draw_tumbleweed(c):
    # a dust bunny rolling through the middle of the duel
    x, y, r = 548, 818, 40
    c.ellipse(x + 8, y + 52, 62, 14, (70, 34, 26), alpha=0.3)
    for dx, dy, rr in [(-30, 8, 34), (0, -16, 42), (32, 10, 34), (-12, 24, 36), (18, 26, 32)]:
        c.circle(x + dx, y + dy, rr, (196, 186, 170), alpha=0.92)
    for i in range(14):
        a = i * 2.399963  # golden angle twigs
        x1 = x + 14 * math.cos(a)
        y1 = y + 12 * math.sin(a)
        x2 = x + 54 * math.cos(a + 0.5)
        y2 = y + 46 * math.sin(a + 0.5)
        c.line(x1, y1, x2, y2, 5, (150, 138, 120), alpha=0.85)
    c.circle(x - 14, y - 6, 6, INK)   # it has seen things
    c.circle(x + 14, y - 6, 6, INK)
    # a faint dust trail behind it
    dust_puff(c, x - 78, y + 34, 20, 0.45)
    dust_puff(c, x - 118, y + 44, 14, 0.35)


def draw_scene(c):
    draw_room(c)
    draw_rug(c)
    # long high-noon shadows raking across the rug toward the viewer
    c.poly([(150, 748), (478, 748), (372, 912), (66, 912)], (80, 36, 28), alpha=0.20)
    c.poly([(622, 736), (818, 736), (736, 900), (552, 900)], (80, 36, 28), alpha=0.18)
    draw_vacuum(c)
    draw_sock(c)
    draw_tumbleweed(c)


def main(argv):
    out = argv[1] if len(argv) > 1 else "/output/entry.png"
    canvas = Canvas()
    draw_scene(canvas)
    rgb = canvas.downsample()
    parent = os.path.dirname(os.path.abspath(out))
    os.makedirs(parent, exist_ok=True)
    write_png(out, SIZE, rgb)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
