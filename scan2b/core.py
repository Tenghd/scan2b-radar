# -*- coding: utf-8 -*-
"""全品种 30 分钟「关键位 + 实体包裹 2B」当日扫描（只做提示，不下单、不碰策略）。

口径（用户 2026-12-23 确认版，在 12-22 版基础上放宽了三处）：
- 数据：全市场主力合约（market.db ts_live），30m K 线用「交易分钟连续切」的同花顺/东财/新浪切法
  （09:30 / 10:00 / 10:45 / 11:15 / 13:45 / 14:15 / 14:45 / 15:00），不是天勤的按交易时段切法。
- 关键位：摆动高低点（左右各 piv_w=5 根 30m 确认）聚成区间
  ±max(zone_atr×ATR, zone_min_pct×价)；≥ min_touch=2 次触碰才算「关键位」。
- 2B 形态 = 实体包裹：
    压力位做空：前一根阳线、当前阴线，且 阴开盘 ≥ 前收 且 阴收盘 ≤ 前开（阴实体包住阳实体）；
    支撑位做多：对称（阳实体包住前一根阴实体）。
    极值 ext = max(高[t-1], 高[t]) / min(低[t-1], 低[t])。
- 极值落在哪里（三种来源，按优先级，同一根 K 线同一方向只出一行）：
    ① 关键位：ext 落在区间 ± poke_atr×ATR 内（原口径）；
    ② 假突破（2026-12-23 新增）：关键位被收盘越过区间边 + break_atr×ATR 后不立刻作废，
       保留 fb_win 根「待确认」；窗口内出现实体包裹，且 ext 刺穿区间边 ≤ fb_poke_atr×ATR、
       信号K收盘又收回区间边内（±poke_atr×ATR），算「假突破 2B」（如纯碱 1043 破 1035 收回 1036）；
       窗口内收盘继续越过区间边 + fb_poke_atr×ATR → 真突破，作废；
    ③ 前高/前低参考位（2026-12-23 新增）：没有区间命中时，取信号K之前 ref_look=20 根里
       （不含被包K和信号K两根）的最高/最低，±max(zone_atr×ATR, 0.2%) 为带，
       ext 落在带 ± poke_atr×ATR 内 → 算「前高参考/前低参考」（如鸡蛋 09:30 顶在昨高 2928 下方 2915）。
- 品质门槛（ATR 倍数）：被包实体 ≥ q_prev、包裹实体 ≥ q_curr、包裹余量 ≥ q_eng、
  覆盖倍数（包裹实体/被包实体）≥ q_cover。
- 趋势极值（2026-12-23 晚 v4：只留趋势里的 2B，震荡区间不做）：
  ① ext 必须是最近 swing_look=30 根的最高/最低（容差 ext_tol_atr×ATR，允许次高/次低）——
     箱体里第 N 次碰顶/碰底（前面 30 根里就有更高的顶）直接淘汰（粳米 RR 12-22 21:30 就是这种）；
  ② 从腿起点（leg_win=10 根内最低/最高）走到 ext 的这段，最大逆行回撤 ≤ leg_dd_frac=45%×腿长
     ——边走边大幅来回拉锯的深回撤 = 震荡，淘汰；
  ③ 腿长 ≥ leg_atr=1.2×ATR，且这段里顺势 K 线占比 ≥ leg_dir_frac=50%（阴/阳线太杂不做）；
  不满足以上任一条 = 不是 2B，直接不出行（drop_range=True，不再降级成 B 显示）。

只挑「当日交易日」的 30m K 线：上一个工作日 21:00 夜盘起 → 现在。
"""
from __future__ import annotations

import datetime as _dt

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

P = dict(
    piv_w=5, zone_atr=0.35, zone_min_pct=0.002, min_touch=2, break_atr=0.25, poke_atr=0.5,
    fb_win=4, fb_poke_atr=2.0, ref_look=20,
    q_prev=0.15, q_curr=0.30, q_eng=0.15, q_cover=1.20,         # 包裹实体 ≥1.2 倍被包实体
    # 2026-12-24 晚（用户：实体太小的不算 2B，顶多算十字）
    q_bc_min=0.35,        # 信号K实体 ≥0.35ATR，否则当十字星，不算 2B、直接不出行
    q_body_hl=0.30,       # 信号K实体 / 当根全幅 ≥0.30（长影线小实体 = 十字）
    eng_tol_ticks=1.0,         # 实体包裹容差：包裹K的实体边差 ≤ 1 个最小变动价位也算包住
                           #（鸡蛋 12-22 14:45 阴 O2923 比前阳收 2924 差 1 点，实体却是 1.46 倍，肉眼就是包住）
    prev_tail=4,               # 无夜盘品种（当日首根在早盘）：把上一交易日尾盘这 4 根也算进当日窗口
    piv_look=20, leg_win=10, leg_atr=1.2, leg_dir_frac=0.50, ext_tol_atr=1.0,
    # 趋势 vs 震荡（2026-12-23 晚加，针对粳米 RR 那种箱体里第 N 次碰顶）：
    swing_look=30,        # 极值必须是近 30 根（不是 20 根）的同向最高/最低（容差仍 ext_tol_atr×ATR）
    leg_dd_frac=0.45,     # 从腿起点走到极值的路上，最大逆行回撤 ≤ 腿长×45%（回撤太深=拉锯=震荡）
    drop_range=True,      # 震荡区间/非趋势极值：不算 2B，直接不出行（不是降级到 B）
    # 趋势转折品质（2026-12-24 加，按用户 5 张实盘蓝框案例 + 七年回测定：
    # 只做「临近极值那 10 根干净 + 20 根净位移够」的，七年从 -51R 抬到 +2.3R）
    leg_clean_frac=0.60,  # 极值前 10 根里顺势K占比 ≥ 60%（七年标定：60% 合计 +3.4R；55% 掉到 -18R；65% 只 +2.3R）
    leg_clean_run=1,      # 且最长连续反向 K ≤ 1 根
    disp_win=20,          # 净位移回看 20 根
    disp_atr=2.5,         # 净位移 ≥ 2.5×ATR（趋势规模不够的不算 A 级）
    disp_max_atr=7.0,     # 净位移上限：追超过 7ATR 才出 2B = 位置被吃掉，不做（见 _clean_leg 注释）
    # 第二条通道（2026-12-24 七年标定，并集最好：82 笔 / 胜率 72% / 合计 +7.0R / 回撤 -5.5%）：
    # 反抽允许 2 根，但顺势要 ≥67% 且净位移 ≥3×ATR —— 大趋势里的一次回抽不算脏腿（鸡蛋 2928 那个蓝框）
    leg_alt_frac=0.67, leg_alt_run=2, disp_alt_atr=3.0,
    # 大级别环境（2026-12-24 晚加，用户两个反例）：
    #   沪金 AU2702 782.5 只是下跌里的反弹顶（大级别上面还有 796.7）→ 不是趋势终点的 2B，不做；
    #   粳米 RR2702 3449~3510 整体箱体，上下边都出 2B 也不做（扫损太快）。
    macro_win=240,        # 大级别回看 240 根 30m（≈10 个交易日）
    macro_retr=0.45,      # H1「只是反抽」：极值必须吃掉这段区间 ≥45%
                          #   沪金 782.5 前面跌 53 点只反弹 9.9 点 = 18% → 剔（用户：该抓的是底部做多 2B，这种反弹顶不做）
                          #   用户认可的菜粕 49% / 鸡蛋 81% / 纯碱 90% / 玻璃 98% → 留
                          #   七年回测（bt182 R45）：74 笔 胜率 75.7% 合计 +11.1R 期望 +0.150R（基线 82 笔 +7.0R / 0.086R）
    sig_gap=8,
)
BAR_MIN = 30  # 30 分钟周期
_ZSTATE = {"关键位": 0, "假突破": 1, "前高参考": 2, "前低参考": 2}


# --------------------------------------------------------------------------- #
# 指标 / 关键位
# --------------------------------------------------------------------------- #
def atr_ewm(h, l, c, n=14):
    """与回测 df30 缓存一致：TR 的 ewm(alpha=1/n, adjust=False)。"""
    size = len(c)
    out = [float("nan")] * size
    if size < 2:
        return out
    prev = h[0] - l[0]
    out[0] = prev
    a = 1.0 / n
    pc = c[0]
    for i in range(1, size):
        tr = max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc))
        prev = a * tr + (1 - a) * prev
        out[i] = prev
        pc = c[i]
    return out


def build_snap(o, h, l, c, a30, P=P):
    """逐根 30m 给出当下「还在观察」的关键位（含被突破后待确认的假突破窗口）。

    返回 (snap, zinfo)：
      snap[t] = ((kind, lo, hi, center, zid, zst), ...)   kind=1 压力 / -1 支撑；zst=0 正常 / 1 假突破待确认
      zinfo[zid] = dict(kind, touches, born, last, brk)
    """
    n = len(o)
    W = int(P["piv_w"])
    snap = [()] * n
    zinfo = {}
    if n < 2 * W + 2:
        return snap, zinfo
    hv = sliding_window_view(h, 2 * W + 1).max(axis=1)   # hv[k] = max(h[k : k+2W+1])  (k 为窗口左端)
    lv = sliding_window_view(l, 2 * W + 1).min(axis=1)
    hp = sliding_window_view(h, W).max(axis=1)            # hp[k] = max(h[k : k+W])
    lp = sliding_window_view(l, W).min(axis=1)
    z_atr, z_pct, mt, brk = P["zone_atr"], P["zone_min_pct"], P["min_touch"], P["break_atr"]
    fw, fpk = int(P["fb_win"]), P["fb_poke_atr"]
    zones, alive, keyz = [], [], []
    pend = {}                        # zid -> 首次收盘突破的那根 t
    nz = 0

    def add_zone(kind, p, aw, t):
        nonlocal nz
        tol = max(z_atr * aw, z_pct * p)
        best, bd = None, 1e18
        for z in alive:
            if z[1] != kind:
                continue
            d = abs(p - z[4])
            if d <= tol and d < bd:
                best, bd = z, d
        if best is not None:
            tc = best[5] + 1
            cen = (best[4] * best[5] + p) / tc
            best[4] = cen
            best[2] = cen - tol
            best[3] = cen + tol
            best[5] = tc
            if tc == mt:
                keyz.append(best)
            return
        nz += 1
        z = [nz, kind, p - tol, p + tol, p, 1, t, t, None]
        zones.append(z)
        alive.append(z)
        if mt <= 1:
            keyz.append(z)

    for t in range(n):
        a = a30[t]
        if np.isfinite(a) and a > 0:
            br = []
            for z in alive:
                if z[1] == 1 and c[t] > z[3] + brk * a:
                    br.append(z)
                elif z[1] == -1 and c[t] < z[2] - brk * a:
                    br.append(z)
            for z in br:
                alive.remove(z)
                if z in keyz:
                    # 不立刻作废：进「假突破待确认」窗口，等它收回或走远
                    pend[z[0]] = t
                    z[8] = t
            for zid in list(pend.keys()):
                z = zones[zid - 1]
                bt = pend[zid]
                dead = (t - bt > fw)
                if not dead:
                    if z[1] == 1 and c[t] > z[3] + fpk * a:
                        dead = True          # 收盘继续走高 = 真突破
                    elif z[1] == -1 and c[t] < z[2] - fpk * a:
                        dead = True
                if dead:
                    pend.pop(zid, None)
                    if z in keyz:
                        keyz.remove(z)
        k = t - W
        if k >= W and np.isfinite(a30[k]) and a30[k] > 0:
            aw = a30[k]
            if h[k] >= hv[k - W] and h[k] > hp[k - W]:
                add_zone(1, float(h[k]), aw, t)
            if l[k] <= lv[k - W] and l[k] < lp[k - W]:
                add_zone(-1, float(l[k]), aw, t)
        snap[t] = tuple((z[1], z[2], z[3], z[4], z[0], 1 if z[0] in pend else 0) for z in keyz)
    for z in zones:
        zinfo[z[0]] = dict(kind=int(z[1]), touches=int(z[5]), born=int(z[6]), last=int(z[7]),
                           brk=(int(z[8]) if z[8] is not None else None))
    return snap, zinfo


# --------------------------------------------------------------------------- #
# 2B 实体包裹 / 品质 / 趋势极值
# --------------------------------------------------------------------------- #
def _engulf_at(t, dirn, o, h, l, c, a, tol=0.0):
    """tol: 绝对价差容差（最小变动价位的倍数），包裹K的实体边差在 tol 内也算包住。
    容差只在「包裹实体 ≥ q_cover 倍被包实体」时才给，避免把实体反而更小的近包住放进来。"""
    ot, ct, ot1, ct1 = o[t], c[t], o[t - 1], c[t - 1]
    bp0 = abs(ct1 - ot1)
    bc0 = abs(ct - ot)
    tol = tol if bc0 >= P["q_cover"] * bp0 else 0.0
    if dirn < 0:  # 顶部：前阳，现阴，阴实体包住阳实体
        if not (ct1 > ot1 and ct < ot):
            return False, None, None
        ok = (ot >= ct1 - tol) and (ct <= ot1 + tol)
        ext = max(h[t - 1], h[t])
        eng = (ot - ct1) + (ot1 - ct)
    else:         # 底部：前阴，现阳，阳实体包住阴实体
        if not (ct1 < ot1 and ct > ot):
            return False, None, None
        ok = (ot <= ct1 + tol) and (ct >= ot1 - tol)
        ext = min(l[t - 1], l[t])
        eng = (ct - ot1) + (ct1 - ot)
    if not ok:
        return False, None, None
    bp = abs(ct1 - ot1)
    bc = abs(ct - ot)
    aa = a if (np.isfinite(a) and a > 0) else float("nan")
    q = dict(bp=bp / aa, bc=bc / aa, eng=eng / aa, cover=bc / max(bp, 1e-9))
    return True, float(ext), q


def _quality_ok(q, P=P):
    return (q["bp"] >= P["q_prev"] and q["bc"] >= P["q_curr"]
            and q["eng"] >= P["q_eng"] and q["cover"] >= P["q_cover"])


def _trend_ok(t, dirn, ext, o, h, l, c, a, P=P):
    """趋势极值（2026-12-23 晚 v4，剔除震荡区间）：
    1) ext 是近 swing_look=30 根的同向最高/最低（容差 ext_tol_atr×ATR，容纳次高/次低）；
       —— 箱体里第 N 次碰顶，30 根内前面就有更高的顶，直接淘汰（粳米 RR）。
    2) 从 leg 起点（leg_win=10 根内最低/最高）走到 ext 的这段路上，
       最大逆行回撤 ≤ leg_dd_frac×腿长（来回拉锯的深回撤 = 震荡，淘汰）；
    3) 腿长 ≥ leg_atr×ATR，腿内顺势 K 线占比 ≥ leg_dir_frac。
    """
    L, M, S = P["piv_look"], P["leg_win"], P["swing_look"]
    k0 = max(0, t - L + 1)
    s0 = max(0, t - S + 1)
    m0 = max(0, t - M + 1)
    if not (a > 0):
        return False
    tolx = P["ext_tol_atr"] * a
    if dirn < 0:
        if ext < h[s0:t + 1].max() - tolx:
            return False
        leg = ext - l[m0:t + 1].min()
        i0 = m0 + int(np.argmin(l[m0:t + 1]))
        dd = float((np.maximum.accumulate(h[i0:t]) - c[i0:t]).max()) if t > i0 else 0.0
    else:
        if ext > l[s0:t + 1].min() + tolx:
            return False
        leg = h[m0:t + 1].max() - ext
        i0 = m0 + int(np.argmax(h[m0:t + 1]))
        dd = float((c[i0:t] - np.minimum.accumulate(l[i0:t])).max()) if t > i0 else 0.0
    if leg < P["leg_atr"] * a:
        return False
    if dd > P["leg_dd_frac"] * leg:
        return False
    b0, b1 = m0, t - 1               # 腿的 K 线（不含包裹K那根）
    if b1 < b0:
        return False
    body = c[b0:b1 + 1] - o[b0:b1 + 1]
    same = int((body > 0).sum()) if dirn < 0 else int((body < 0).sum())
    return (same / max(1, b1 - b0 + 1)) >= P["leg_dir_frac"]


def _clean_leg(t, dirn, ext, o, h, l, c, a, P=P):
    """2026-12-24：趋势转折品质（用户 5 张实盘蓝框案例的共同点）。

    返回 (ok, frac, max_run, disp_atr)：
      frac     —— 极值前 leg_win 根里「顺势 K」占比（顶部=阳线、底部=阴线）
      max_run  —— 这段里最长连续反向 K 根数（来回反包的锯齿腿）
      disp_atr —— |ext − disp_win 根前收盘| / ATR，趋势规模
    ok = frac ≥ leg_clean_frac 且 max_run ≤ leg_clean_run 且 disp ≥ disp_atr。
    七年回测（bt179 G5）：过了这三条的 A 级，七年 +2.3R；不过的整体 -0.30R/笔。
    """
    M = int(P["leg_win"])
    m0 = max(0, t - M + 1)
    b1 = t - 1
    if b1 <= m0:
        return False, 0.0, 99, 0.0
    body = c[m0:b1 + 1] - o[m0:b1 + 1]
    n = len(body)
    same = int((body > 0).sum()) if dirn < 0 else int((body < 0).sum())
    frac = same / max(1, n)
    opp = (body <= 0) if dirn < 0 else (body >= 0)
    mx = cur = 0
    for v in opp:
        cur = cur + 1 if v else 0
        mx = max(mx, cur)
    W = int(P["disp_win"])
    c0 = float(c[max(0, t - W)])
    disp = abs(float(ext) - c0) / a if (a and a > 0) else 0.0
    ok_main = (frac >= P["leg_clean_frac"] and mx <= P["leg_clean_run"] and disp >= P["disp_atr"])
    ok_alt = (frac >= P["leg_alt_frac"] and mx <= P["leg_alt_run"] and disp >= P["disp_alt_atr"])
    # 2026-12-24 晚（用户：筛选有问题，怪不得回测不佳）——
    #   位移是个「上限」不是「下限」：追了 5~8 个 ATR 才出 2B，位置已经被吃掉了。
    #   七年（bt185）：位移 3~5ATR 的 40 笔期望 +0.233；5~8ATR 的 34 笔期望 -0.063。
    #   74 笔加「≤7ATR」后 64 笔、胜率 79.7%、期望 0.246（基线 0.150）、合计 +15.7R。
    disp_max = P.get("disp_max_atr")
    if disp_max and disp > disp_max:
        return False, frac, mx, disp
    return (ok_main or ok_alt), frac, mx, disp


def _macro_ok(t, dirn, ext, h, l, a, P=P):
    """大级别环境：是不是「只是反抽」？（2026-12-24 晚，按用户沪金那个反例定的）

    取近 macro_win 根（≈10 个交易日）的高低区间，看极值吃掉了这个区间的多少：
      做空 —— 从区间最低往上走，走到 ext 走了 (ext-lm)/(hm-lm)；
      做多 —— 从区间最高往下走，走到 ext 走了 (hm-ext)/(hm-lm)。
    小于 macro_retr（45%）= 只是大趋势里的一次反抽，不是这段趋势的终点：
      沪金 AU2702 782.5 顶：前面跌 53 点(20.1ATR)，只反弹 9.9 点 = 18% → 剔
        （用户原话：前面大一级是下跌，该抓的是底部的做多 2B，但底部没出 2B，所以这个反弹顶不做）
      用户认可的菜粕 2232=49% / 鸡蛋 2928=81% / 纯碱 1043=90% / 玻璃 924=98% → 留

    已知挡不住的：粳米 RR2702 那种「横盘箱体上下沿」——240 根里它也吃掉了 54%，
    箱体识别试过极值唯一/中轴穿越次数/同一价位触碰次数三种量化，都会把用户认可的例子一起杀掉，
    所以箱体继续靠人眼+删除按钮处理（页面有「只看 A 级」和删除）。

    返回 (ok, why, hi, lo)。七年回测（bt182）：74 笔 / 胜率 75.7% / 合计 +11.1R / 期望 +0.150R。
    """
    W = int(P["macro_win"])
    n_have = t + 1
    k0 = max(0, n_have - W)
    hm = float(h[k0:n_have].max())
    lm = float(l[k0:n_have].min())
    if n_have < 60:
        return True, "", hm, lm                     # K 线太少不做判断
    rng = hm - lm
    if rng <= 0:
        return True, "", hm, lm
    back = (ext - lm) if dirn < 0 else (hm - ext)
    frac = back / rng
    if frac < P["macro_retr"]:
        return False, "只是反抽(只吃掉这段%.0f%%)" % (100.0 * frac), hm, lm
    return True, "", hm, lm


# --------------------------------------------------------------------------- #
# 「当日交易日」窗口
# --------------------------------------------------------------------------- #
def trade_day_start(now: _dt.datetime | None = None) -> _dt.datetime:
    """当前交易日的起点：最近一个工作日 21:00（夜盘开盘）。"""
    now = now or _dt.datetime.now()
    for back in range(0, 12):
        day = (now - _dt.timedelta(days=back)).date()
        if day.weekday() >= 5:      # 周六/周日没有夜盘
            continue
        t = _dt.datetime.combine(day, _dt.time(21, 0))
        if t <= now:
            return t
    return _dt.datetime.combine(now.date(), _dt.time(0, 0))


def _parse_d(s: str) -> _dt.datetime:
    s = str(s)
    if len(s) >= 19:
        return _dt.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
    if len(s) >= 16:
        return _dt.datetime.strptime(s[:16], "%Y-%m-%d %H:%M")
    return _dt.datetime.strptime(s[:10], "%Y-%m-%d")


# --------------------------------------------------------------------------- #
# 扫描一个品种
# --------------------------------------------------------------------------- #
def scan_rows(rows, start_dt, now=None, P=P, tick=0.0, stat=None):
    """rows: [{d,o,h,l,c,v}, ...] 30m K 线（按时间升序，最后一根可能是正在走的 bar）。
    start_dt: 当日交易日起点（trade_day_start）。
    tick: 品种最小变动价位（用于实体包裹容差 = eng_tol_ticks × tick）。
    stat: 可选 dict，回填 {"range_dropped": 被趋势过滤剔掉的行数}。
    返回落在 [start_dt, ...] 内的所有「关键位 / 假突破 / 前高前低参考 + 实体包裹 2B」候选。
    2026-12-23 v4 起：震荡区间/非趋势极值的候选（_trend_ok=False）直接不出行。
    """
    n = len(rows)
    if n < 2 * int(P["piv_w"]) + 6:
        return []
    dts = [_parse_d(r["d"]) for r in rows]
    o = np.array([float(r["o"]) for r in rows])
    h = np.array([float(r["h"]) for r in rows])
    l = np.array([float(r["l"]) for r in rows])
    c = np.array([float(r["c"]) for r in rows])
    a30 = np.asarray(atr_ewm(h.tolist(), l.tolist(), c.tolist(), 14), float)
    snap, zinfo = build_snap(o, h, l, c, a30, P)
    poke = P["poke_atr"]
    gap = int(P["sig_gap"])
    tol_abs = float(tick) * float(P["eng_tol_ticks"]) if tick else 0.0
    RL = int(P["ref_look"])
    fpk = P["fb_poke_atr"]

    # 当日第一根
    i0 = n
    for i, d in enumerate(dts):
        if d >= start_dt:
            i0 = i
            break
    if i0 >= n:
        return []
    i_first = i0
    if i0 > 0 and 9 <= dts[i0].hour < 20:
        # 无夜盘品种（鸡蛋/生猪/苹果等）：当日第一根就是早盘，把上一交易日尾盘 prev_tail 根也算进当日窗口
        k = i0 - 1
        while k >= 0 and dts[k].date() < dts[i0].date() and (i0 - k) <= int(P["prev_tail"]):
            k -= 1
        i0 = k + 1

    now = now or _dt.datetime.now()
    out = []
    last_sig = {}
    for t in range(max(i0, 6), n):
        a_now, a1 = a30[t], a30[t - 1]
        if not (np.isfinite(a_now) and a_now > 0 and np.isfinite(a1) and a1 > 0):
            continue
        # 新浪 30m 的时间戳是「这根 K 的收盘时间」（14:45 表示 14:15–14:45），
        # 所以收盘时间还没到 = 这根正在走。之前多加了 BAR_MIN，把已收盘的 K 也标成
        # 盘中（14:10 时 13:45 那根其实早收了），导致页面上「盘中」比实际晚一根。
        forming = dts[t] > now
        zt = snap[t]
        # 同一根 K 线、同一方向 → 只留最优先的一条（关键位 > 假突破 > 前高/前低参考）
        cands = {}

        def push(dirn, ext, q, lo, hi, center, zid, zstate, touches):
            old = cands.get(dirn)
            if old is None or _ZSTATE[zstate] < _ZSTATE[old["zone_state"]]:
                cands[dirn] = dict(dirn=dirn, ext=ext, q=q, lo=lo, hi=hi, center=center,
                                   zid=zid, zone_state=zstate, touches=touches)

        # ---- ① 关键位区间（正常） / ② 假突破待确认
        for (kind, lo, hi, center, zid, zst) in zt:
            dirn = -1 if kind == 1 else 1
            if t - last_sig.get(zid, -999) < gap:
                continue
            ok, ext, q = _engulf_at(t, dirn, o, h, l, c, a1, tol_abs)
            if not ok:
                continue
            if zst == 0:
                cond = (lo <= ext <= hi + poke * a1) if dirn < 0 else (hi >= ext >= lo - poke * a1)
                zstate = "关键位"
            else:
                if dirn < 0:   # 假突破：冲过压力区上沿又收回
                    cond = (hi < ext <= hi + fpk * a1) and (c[t] <= hi + poke * a1)
                else:          # 假突破：跌破支撑区下沿又收回
                    cond = (lo > ext >= lo - fpk * a1) and (c[t] >= lo - poke * a1)
                zstate = "假突破"
            if not cond:
                continue
            push(dirn, ext, q, lo, hi, center, zid, zstate, int(zinfo.get(zid, {}).get("touches", 0)))

        # ---- ③ 前高/前低参考位（没有区间命中时才看）
        if not cands:
            kb, ke = max(0, t - 1 - RL), t - 2
            if ke >= kb + 2:
                for dirn in (-1, 1):
                    ok, ext, q = _engulf_at(t, dirn, o, h, l, c, a1, tol_abs)
                    if not ok:
                        continue
                    if dirn < 0:
                        zstate = "前高参考"
                        ref = float(h[kb:ke + 1].max())
                    else:
                        zstate = "前低参考"
                        ref = float(l[kb:ke + 1].min())
                    tol = max(P["zone_atr"] * a1, P["zone_min_pct"] * ref)
                    if (ref - tol - poke * a1) <= ext <= (ref + tol + poke * a1):
                        push(dirn, ext, q, ref - tol, ref + tol, ref, None, zstate, 0)

        for dirn in (-1, 1):
            cd = cands.get(dirn)
            if not cd:
                continue
            ext, q, lo, hi, center, zid, zstate = (cd["ext"], cd["q"], cd["lo"], cd["hi"],
                                                   cd["center"], cd["zid"], cd["zone_state"])
            q_ok = _quality_ok(q, P)
            # 2026-12-24 晚（用户原话：2B 结构实体部分都太小的都不算 2B 结构，顶多算十字）
            #   信号K实体 <0.35ATR，或实体只占当根全幅不到 30%（长影线小实体）= 十字星 → 不出行。
            #   七年 74 笔里信号K实体最小 0.38ATR、实体/全幅最小 0.31，这一刀不损失任何回测样本。
            #   注意：**不要**顺手把「前一根实体也要求大」——那会砍掉 33 笔、合计 R 从 +11.1 掉到 +1.1，
            #   因为「大阴线包小阳」那批恰恰是最好赚的（被砍的 33 笔期望 +0.30R）。
            hl_body = abs(c[t] - o[t]) / max(h[t] - l[t], 1e-9)
            if q["bc"] < P["q_bc_min"] or hl_body < P["q_body_hl"]:
                if stat is not None:
                    stat["cross_dropped"] = stat.get("cross_dropped", 0) + 1
                continue
            trend_ok = _trend_ok(t, dirn, ext, o, h, l, c, a_now, P)
            if (not trend_ok) and P.get("drop_range", True):
                if stat is not None:
                    stat["range_dropped"] = stat.get("range_dropped", 0) + 1
                continue                # 震荡区间/非趋势极值：不算 2B，不出行
            grade = "A" if (q_ok and trend_ok) else ("B" if (q_ok or trend_ok) else "C")
            # 2026-12-24：趋势转折品质（腿干净 + 净位移够）→ 决定 A / B
            clean_ok, cfrac, crun, cdisp = _clean_leg(t, dirn, ext, o, h, l, c, a_now, P)
            if grade == "A" and not clean_ok:
                grade = "B"
            # 2026-12-24 晚：大级别环境（极值要是 10 天这个趋势的最高/最低；窄箱不做）
            macro_ok, mwhy, mhi, mlo = _macro_ok(t, dirn, ext, h, l, a_now, P)
            if grade == "A" and not macro_ok:
                grade = "B"
            whys = []
            if not clean_ok:
                if cfrac < P["leg_clean_frac"]:
                    whys.append("腿里反抽多(顺势%.0f%%)" % (100 * cfrac))
                if crun > P["leg_clean_run"]:
                    whys.append("连续反向%d根" % crun)
                if cdisp < P["disp_atr"]:
                    whys.append("净位移仅%.1fATR" % cdisp)
            if not macro_ok and mwhy:
                whys.append(mwhy)
            why = "；".join(whys)
            # 信号K之后有没有破过极值
            if t + 1 < n:
                if dirn < 0:
                    broken_after = bool(h[t + 1:].max() > ext + 1e-9)
                else:
                    broken_after = bool(l[t + 1:].min() < ext - 1e-9)
            else:
                broken_after = False
            # 对面最近的关键位（止盈参考）：做多看上方压力，做空看下方支撑（待确认的假突破区间不算）
            opp = None
            for (k2, lo2, hi2, cen2, zid2, zs2) in zt:
                if zs2 == 1:
                    continue
                if dirn > 0 and k2 == 1 and cen2 > ext:
                    if opp is None or cen2 < opp[2]:
                        opp = (lo2, hi2, cen2)
                if dirn < 0 and k2 == -1 and cen2 < ext:
                    if opp is None or cen2 > opp[2]:
                        opp = (lo2, hi2, cen2)
            if zid is not None:
                last_sig[zid] = t
            out.append(dict(
                dir=int(dirn),
                kind="压力位做空" if dirn < 0 else "支撑位做多",
                ext=round(ext, 4),
                zone_lo=round(float(lo), 4), zone_hi=round(float(hi), 4),
                zone_center=round(float(center), 4), zone_touches=int(cd["touches"]),
                zone_state=zstate,
                bar_t=rows[t]["d"], forming=bool(forming),
                o=round(float(o[t]), 4), h=round(float(h[t]), 4),
                l=round(float(l[t]), 4), c=round(float(c[t]), 4),
                prev_o=round(float(o[t - 1]), 4), prev_c=round(float(c[t - 1]), 4),
                atr=round(float(a_now), 4),
                q_bp=round(float(q["bp"]), 3), q_bc=round(float(q["bc"]), 3),
                q_eng=round(float(q["eng"]), 3), q_cover=round(float(q["cover"]), 3),
                q_ok=bool(q_ok), trend_ok=bool(trend_ok), grade=grade,
                clean_ok=bool(clean_ok), leg_frac=round(float(cfrac), 2),
                leg_run=int(crun), disp_atr=round(float(cdisp), 2), why=why,
                macro_ok=bool(macro_ok), macro_hi=round(float(mhi), 4), macro_lo=round(float(mlo), 4),
                broken_after=bool(broken_after),
                prev_tail=bool(t < i_first),
                opp_lo=(round(float(opp[0]), 4) if opp else None),
                opp_hi=(round(float(opp[1]), 4) if opp else None),
                opp_center=(round(float(opp[2]), 4) if opp else None),
            ))
    return out
