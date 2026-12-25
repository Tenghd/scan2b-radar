# -*- coding: utf-8 -*-
"""自动选主力合约 → 覆写 contracts.json（换月不用手工改）。

判据：拉同一品种多个候选月份合约的 30m K 线，只留「最近 7 天内还有行情」的，
      比最近 6 根 30m 的成交量合计；只有当后一个候选明显更大（>1.2 倍）才换，
      天然偏近月，不会被偶尔异常成交的远月带跑。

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

LOOKAHEAD = 8      # 从当前合约月份往后最多看几个月份
ACTIVE_DAYS = 7    # 最后一根 K 在近 N 天内才算还在交易
SWITCH_RATIO = 1.2 # 后一个候选成交量超当前 1.2 倍才换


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
    try:
        rows = sina.fetch_kline(code, "30")
    except Exception:  # noqa: BLE001
        return None
    if not rows or len(rows) < 12:
        return None
    tail = rows[-6:]
    try:
        d = dt.datetime.strptime(str(tail[-1]["d"])[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        try:
            d = dt.datetime.strptime(str(tail[-1]["d"])[:16], "%Y-%m-%d %H:%M")
        except Exception:  # noqa: BLE001
            return None
    age = (dt.datetime.now() - d).days
    if age > ACTIVE_DAYS:
        return None
    vol = sum(float(x.get("v") or 0) for x in tail)
    oi = max(float(x.get("p") or 0) for x in tail)
    return dict(code=code, vol=vol, oi=oi, age=age, n=len(rows), last=str(tail[-1]["d"])[:16])


def pick(prod: str, cur: str):
    cands = candidates(prod, cur)
    probes = []
    for c in cands:
        info = probe(c)
        if info:
            probes.append(info)
    if not probes:
        return cur, "全部候选无数据，保留", []
    best = probes[0]
    for p in probes[1:]:
        if p["vol"] > max(best["vol"], 0) * SWITCH_RATIO:
            best = p
    why = "%s vol=%.0f (候选 %s)" % (best["code"], best["vol"],
                                     ",".join("%s:%.0f" % (x["code"], x["vol"]) for x in probes))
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
