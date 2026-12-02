# -*- coding: utf-8 -*-
"""复刻 LocationMocker 的跑道轨迹算法，绘制 20 圈轨迹图。"""
import math
import random
from PIL import Image, ImageDraw, ImageFont

# ---------- 跑道几何（与 TrackRoutePlanner 一致） ----------
STRAIGHT = 84.39
RADIUS = 36.5
LANE_HALF = 4.0
TOTAL = 2 * STRAIGHT + 2 * math.pi * RADIUS
MIN_A, MAX_A, FIRST_MIN_A = 13.0, 40.0, 24.0
MAX_SEG = 160
START_LIMIT = 3.2
DETAIL_WL, DETAIL_AMP, MAN_AMP = 32.0, 0.85, 1.6
INT_MAX = 2147483647.0


def track_point(d):
    """按弧长返回 (位置, 切线)。逆时针：右直道→上半圆→左直道→下半圆。

    衔接点必须严格对齐：
      右直道终点 (R, +h) = 上半圆 theta=0
      上半圆终点 (-R, +h) = 左直道起点
      左直道终点 (-R, -h) = 下半圆 theta=π
      下半圆终点 (R, -h) = 右直道起点
    """
    d = d % TOTAL
    half = STRAIGHT / 2
    if d < STRAIGHT:                       # 右侧直道，向上
        return (RADIUS, -half + d), (0.0, 1.0)
    d -= STRAIGHT
    arc = math.pi * RADIUS
    if d < arc:                            # 上半圆：theta 0 → π
        theta = d / RADIUS
        px = RADIUS * math.cos(theta)
        py = half + RADIUS * math.sin(theta)
        return (px, py), (-math.sin(theta), math.cos(theta))
    d -= arc
    if d < STRAIGHT:                       # 左侧直道，向下
        return (-RADIUS, half - d), (0.0, -1.0)
    d -= STRAIGHT
    theta = math.pi + d / RADIUS           # 下半圆：theta π → 2π
    px = RADIUS * math.cos(theta)
    py = -half + RADIUS * math.sin(theta)
    return (px, py), (-math.sin(theta), math.cos(theta))


# ---------- 噪声与平滑 ----------
def hash_unit(n):
    h = n * 374761393 + 668265263
    h = (h ^ (h >> 13)) & 0xFFFFFFFF
    h = (h * 1274126177) & 0xFFFFFFFF
    h = (h ^ (h >> 16)) & 0xFFFFFFFF
    return (h & 0x7FFFFFFF) / INT_MAX * 2.0 - 1.0


def value_noise(x):
    c = math.floor(x)
    f = x - c
    s = f * f * (3 - 2 * f)
    return hash_unit(int(c)) + (hash_unit(int(c) + 1) - hash_unit(int(c))) * s


def fractal(x):
    v = 0.0
    amp, freq, norm = 1.0, 1.0, 0.0
    for o in range(3):
        v += value_noise(x * freq + o * 37.1) * amp
        norm += amp
        amp *= 0.55
        freq *= 2.3
    return v / norm if norm > 0 else 0.0


def smooth_step(t):
    return t * t * (3.0 - 2.0 * t)


# ---------- 轨迹游标（复刻 NaturalRunCursor） ----------
class Cursor:
    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.last_lap = -1
        self.centers = []
        self.values = []
        self.lap_start = 0.0
        self.next_lap_start = None
        self.noise_seed = 0.0
        self.man_c = []
        self.man_a = []
        self.man_w = []

    def pick_lap(self):
        rng = self.rng
        self.noise_seed = rng.uniform(0, 1000)
        pairs = []
        covered = 0.0
        start = self.next_lap_start if self.next_lap_start is not None \
            else rng.uniform(-START_LIMIT, START_LIMIT)
        self.lap_start = start
        current = start
        side = -1.0 if current >= 0 else 1.0
        base = rng.uniform(MIN_A, MAX_A)
        left = 3 + rng.randint(0, 4)
        while covered < TOTAL - 0.5 and len(pairs) < MAX_SEG:
            if left <= 0:
                base = rng.uniform(MIN_A, MAX_A - 13) if base >= 30 else rng.uniform(MAX_A - 7, MAX_A)
                left = 3 + rng.randint(0, 4)
            if not pairs:
                ang = rng.uniform(FIRST_MIN_A, MAX_A)
            else:
                ang = max(MIN_A, min(MAX_A, base + rng.uniform(-2.5, 2.5)))
            mag = rng.uniform(2.4, 3.2)
            target = side * mag
            lateral = abs(target - current)
            if lateral < 1.0:
                side = -side
                continue
            longitudinal = max(lateral / math.tan(math.radians(ang)), 0.5)
            covered = min(covered + longitudinal, TOTAL)
            pairs.append((covered, target))
            current = target
            side = -side
            left -= 1
        self.centers = [p[0] for p in pairs]
        self.values = [p[1] for p in pairs]
        self.next_lap_start = self.values[-1] if self.values else 0.0
        # 机动脉冲
        n = 2 + rng.randint(0, 2)
        self.man_c = [rng.uniform(0, TOTAL) for _ in range(n)]
        self.man_a = [rng.uniform(-1, 1) for _ in range(n)]
        self.man_w = [rng.uniform(9, 18) for _ in range(n)]

    def hold_target(self, d):
        if not self.centers:
            return self.lap_start
        first = self.centers[0]
        if d <= first:
            if first <= 1e-6:
                return self.values[0]
            return self.lap_start + (self.values[0] - self.lap_start) * smooth_step(d / first)
        i = 0
        while i < len(self.centers) - 1 and d > self.centers[i]:
            i += 1
        current = self.values[i]
        previous = self.values[i - 1]
        s, e = self.centers[i - 1], self.centers[i]
        span = e - s
        if span <= 1e-6:
            return current
        return previous + (current - previous) * smooth_step(min(max((d - s) / span, 0.0), 1.0))

    def lane_offset(self, d):
        hold = self.hold_target(d)
        detail = fractal(d / DETAIL_WL + self.noise_seed) * DETAIL_AMP
        man = sum(self.man_a[i] * math.exp(-((d - self.man_c[i]) ** 2) / (2 * self.man_w[i] ** 2))
                  for i in range(len(self.man_c))) * MAN_AMP
        return max(-LANE_HALF, min(LANE_HALF, hold + detail + man))


# ---------- 生成 20 圈 ----------
LAPS = 20
STEP = 1.0
cursor = Cursor(seed=20261130)
samples = []
for lap in range(LAPS):
    cursor.pick_lap()
    d = 0.0
    while d < TOTAL:
        pos, tan = track_point(d)
        off = cursor.lane_offset(d)
        nx, ny = -tan[1], tan[0]
        samples.append((pos[0] + nx * off, pos[1] + ny * off, lap))
        d += STEP

# ---------- 绘制 ----------
SCALE = 11.0
MARGIN = 90
W = int((2 * RADIUS + 2 * LANE_HALF) * SCALE) + MARGIN * 2
H = int((STRAIGHT + 2 * RADIUS + 2 * LANE_HALF) * SCALE) + MARGIN * 2 + 70

img = Image.new('RGB', (W, H), (14, 18, 28))
draw = ImageDraw.Draw(img, 'RGBA')


def to_px(x, y):
    return (MARGIN + (x + RADIUS + LANE_HALF) * SCALE,
            MARGIN + (y + STRAIGHT / 2 + RADIUS + LANE_HALF) * SCALE)


# 跑道边线
for edge in (-LANE_HALF - 0.6, LANE_HALF + 0.6):
    pts = []
    d = 0.0
    while d <= TOTAL:
        pos, tan = track_point(d)
        nx, ny = -tan[1], tan[0]
        pts.append(to_px(pos[0] + nx * edge, pos[1] + ny * edge))
        d += 2.0
    draw.line(pts, fill=(70, 80, 100, 160), width=2)

# 中心线
pts = []
d = 0.0
while d <= TOTAL:
    pos, _ = track_point(d)
    pts.append(to_px(*pos))
    d += 2.0
draw.line(pts, fill=(50, 60, 78, 120), width=1)

# 20 圈轨迹（按圈号渐变）
per_lap = len(samples) // LAPS
for lap in range(LAPS):
    seg = samples[lap * per_lap:(lap + 1) * per_lap + 1]
    if lap == LAPS - 1:
        seg = samples[lap * per_lap:]
    t = lap / max(LAPS - 1, 1)
    color = (int(70 + 160 * t), int(150 + 70 * t), int(255 - 90 * t), 200)
    pts = [to_px(x, y) for x, y, _ in seg]
    draw.line(pts, fill=color, width=2)

# 起点标记
sx, sy = to_px(samples[0][0], samples[0][1])
draw.ellipse([sx - 6, sy - 6, sx + 6, sy + 6], fill=(255, 210, 60))

img2 = img.copy()
ImageDraw.Draw(img2)

try:
    font = ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', 22)
    font_s = ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', 15)
except Exception:
    font = ImageFont.load_default()
    font_s = font

d2 = ImageDraw.Draw(img2)
d2.text((MARGIN, 26), 'LocationMocker 20 圈轨迹模拟', font=font, fill=(235, 240, 250))
info = (f'跑道 {TOTAL:.1f} 米 · 20 圈合计 {TOTAL * LAPS / 1000:.2f} 公里  ·  '
        f'折返角度 13–40°（首段 ≥24°）· 横向 ±{LANE_HALF:.0f} 米')
d2.text((MARGIN, 58), info, font=font_s, fill=(150, 165, 190))
d2.text((MARGIN, H - 46), '颜色由深到浅表示第 1 → 20 圈；黄点为起点', font=font_s, fill=(150, 165, 190))

out = r'D:\校园跑定位系统\docs\track-20-laps.png'
img2.save(out)
print('saved', out, img2.size, 'points', len(samples))
