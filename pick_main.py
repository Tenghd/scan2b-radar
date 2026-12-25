# -*- coding: utf-8 -*-
"""自动选主力合约 → 覆写 contracts.json（换月不用手工改）。

判据（以持仓量为准，不用成交量）：
  拉同一品种多个候选月份合约的「日线」，只留「最近 7 天内还有行情」的，
  比最近 3 根日线的持仓量（新浪字段 p）。持仓量最大者 = 主力。
  切换需超过当前合约 1.05 倍，避免两边差不多时来回跳。

为何不用 30m：30m 是 5 分钟合成的，p 字段不可靠；冷门合约 30m 还会因没成交
留缺口，把「数据稀疏」误判成「已停交易」，导致拿次月合约顶上（BC 曾被误切）。

为何不用成交量：临交割月时资金先跑到次月，成交量会提前在次月放大（如 AL2703），
但持仓量仍在近月（AL2702 31.4万 vs AL2703 23.3万）；按成交量选会提前切到次月，
K 线连续性与天勤/同花顺看到的主力求不一致。

用法：python pick_main.py            # 更新 contracts.json
     python pick_main.py --dry      # 只看不改
     python pick_main.py --only RB,I # 只跑指定品种
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from scan2b import sina  # noqa: E402

LOOKAHEAD = 10     # 从当前合约月份往后最多看几个月份
ACTIVE_DAYS = 7    # 最后一根 K 在近 N 天内才算还在交易
SWITCH_RATIO = 1.05


def load(name, default=None):
    p = os.path.join(HERE, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def month_seq(start_ym: str, n: int):
    """start_ym 如 '2702' → ['2702','2703',...] 往后 n 个月。"""
    yy, mm = int(start_ym[:2]), int(start_ym[2:])
    out = []
    for k in range(n):
        m = mm - 1 + k
        y = yy + m // 12
        out.append("%02d%02d" % (y % 100, m % 12 + 1))
    return out


def candidates(prod: str, cur: str):
    ym = cur[len(prod):] if cur.startswith(prod) else ""
    if len(ym) != 4 or not ym.isdigit():
        ym = dt.date.today().strftime("%y%m")
    return [prod + m for m in month_seq(ym, LOOKAHEAD)]


def probe(code: str):
    # 用日线判断主力。30m 是 5 分钟合成的，p 字段不可靠；冷门合约 30m 还会
    # 因为没成交留下缺口，把「数据稀疏」误判成「已停交易」而盲目换月。
    try:
        rows = sina.fetch_kline(code, "day")
    except Exception:  # noqa: BLE001
        return None
    if not rows or len(rows) < 3:
        return None
    tail = rows[-3:]
    d = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            d = dt.datetime.strptime(str(tail[-1]["d"])[:19], fmt)
            break
        except Exception:  # noqa: BLE001
            continue
    if d is None:
        return None
    age = (dt.datetime.now() - d).days
    if age > ACTIVE_DAYS:
        return None
    oi = max(float(x.get("p") or 0) for x in tail)
    vol = sum(float(x.get("v") or 0) for x in tail)
    return dict(code=code, oi=oi, vol=vol, age=age, n=len(rows), last=str(tail[-1]["d"])[:16])


def pick(prod: str, cur: str):
    cands = candidates(prod, cur)
    probes = []
    for c in cands:
        info = probe(c)
        if info:
            probes.append(info)
    if not probes:
        return cur, "全部候选无数据，保留", ""
    if max(p["oi"] for p in probes) <= 0:
        key = lambda p: p["vol"]
    else:
        key = lambda p: p["oi"]
    best = max(probes, key=key)
    curp = next((p for p in probes if p["code"] == cur), None)
    if curp is not None and best["code"] != cur and key(best) <= key(curp) * SWITCH_RATIO:
        best = curp          # 优势不明显，不切
    why = "%s oi=%.0f vol=%.0f" % (best["code"], best["oi"], best["vol"])
    return best["code"], "", why


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    contracts = load("contracts.json", {})
    if args.only:
        want = [x.strip().upper() for x in args.only.split(",") if x.strip()]
        contracts = {k: v for k, v in contracts.items() if k in want}
    items = sorted(contracts.items())
    print("待选 %d 个品种…" % len(items))

    out, changed, bad = {}, [], []
    with ThreadPoolExecutor(max_workers=12) as ex:
        futs = {p: ex.submit(pick, p, c) for p, c in items}
        for prod, _ in items:
            try:
                code, note, why = futs[prod].result()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                out[prod] = contracts[prod]
                bad.append(prod)
                continue
            out[prod] = code
            if code != contracts[prod]:
                changed.append((prod, contracts[prod], code))
                print("  换月 %-3s %s → %s   %s" % (prod, contracts[prod], code, why))
            elif args.dry:
                print("  保持 %-3s %s   %s" % (prod, code, why))
            if note:
                bad.append(prod)
                print("  ! %-3s %s" % (prod, note))

    print("共 %d 个品种，换月 %d 个，无数据 %d 个" % (len(out), len(changed), len(bad)))
    if not args.dry and out:
        merged = dict(load("contracts.json", {}))
        merged.update(out)
        ordered = {k: merged[k] for k in sorted(merged)}
        with open(os.path.join(HERE, "contracts.json"), "w", encoding="utf-8") as f:
            json.dump(ordered, f, ensure_ascii=False, indent=1)
            f.write("\n")
        print("contracts.json 已更新")


if __name__ == "__main__":
    main()
