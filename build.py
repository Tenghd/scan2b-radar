# -*- coding: utf-8 -*-
"""2B 扫描 · 静态站生成器（GitHub Actions 每 10 分钟跑一次，产物是 index.html）

流程：contracts.json（品种→主力合约）→ 并行拉新浪 30m K 线 → scan2b.scan_rows
     → 写 index.html（内嵌 JSON，手机端 canvas 画 K 线）
用法：python build.py            # 正常扫描
     python build.py --limit 8   # 只扫 8 个品种，调试用
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from scan2b import core, sina  # noqa: E402

# 合约拉不到数据时往后找的月份（2702 拉不到 → 2703/2705/2707...）
NEXT_MONTHS = ["03", "05", "07", "09", "11", "01", "02", "04", "06", "08", "10", "12"]
KEEP_BARS = 90          # 每个信号附带多少根 30m K 线给前端画图


def load_json(name, default=None):
    p = os.path.join(HERE, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def candidate_contracts(prod, main):
    """主力合约 + 后续几个月份，用于换月兜底。"""
    out = [main]
    m = str(main or "")
    if len(m) <= len(prod) + 4 and m.startswith(prod):
        yymm = m[len(prod):]
        if len(yymm) == 4 and yymm.isdigit():
            yy = int(yymm[:2])
            base = int(yymm[2:])
            for k in range(1, 13):
                mm = base + 1 + k
                ny = yy + (mm - 1) // 12
                nm = (mm - 1) % 12 + 1
                out.append("%s%02d%02d" % (prod, ny % 100, nm))
    seen, uniq = set(), []
    for c in out:
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq[:6]


def fetch_one(prod, main):
    """返回 (prod, contract, rows, err)"""
    err = ""
    for ct in candidate_contracts(prod, main):
        try:
            rows = sina.fetch_kline(ct, "30")
        except Exception as exc:  # noqa: BLE001
            err = "%s:%s" % (ct, exc.__class__.__name__)
            continue
        if rows and len(rows) >= 120:
            return prod, ct, rows, ""
        err = "%s:空" % ct
    return prod, main, [], err or "无数据"


def trade_day_label(start):
    """交易日标签：夜盘 21:00 起算下一个交易日。
    周五夜盘归属下周一，所以不能简单 +1 天（会算出周六）。
    节假日没有日历，只能按周末保守跳。
    """
    if start.hour < 20:
        return start.strftime("%Y-%m-%d")
    d = start + dt.timedelta(days=1)
    while d.weekday() >= 5:          # 5=周六 6=周日
        d += dt.timedelta(days=1)
    return d.strftime("%Y-%m-%d")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=os.path.join(HERE, "index.html"))
    args = ap.parse_args()

    contracts = load_json("contracts.json", {})
    names = load_json("names.json", {})
    items = sorted(contracts.items())
    if args.limit:
        items = items[: args.limit]

    t0 = time.time()
    results, skipped, used = {}, [], {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(fetch_one, p, c) for p, c in items]
        for f in futs:
            prod, ct, rows, err = f.result()
            if rows:
                results[prod] = rows
                used[prod] = ct
            else:
                skipped.append("%s(%s)" % (prod, err))

    start = core.trade_day_start()
    rows_out = []
    dropped = cross = 0
    for prod in sorted(results):
        st = {}
        try:
            sigs = core.scan_rows(results[prod], start, tick=0.0, stat=st)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            skipped.append(prod + "(解析失败)")
            continue
        dropped += st.get("range_dropped", 0)
        cross += st.get("cross_dropped", 0)
        for s in sigs:
            s["prod"] = prod
            s["name"] = names.get(prod, prod)
            s["code"] = used[prod]
            rows_out.append(s)

    order = {"A": 0, "B": 1, "C": 2}
    rows_out.sort(key=lambda r: (order.get(r["grade"], 3), str(r.get("bar_t") or ""),
                                 0 if r.get("status") else 0), reverse=False)
    rows_out.sort(key=lambda r: order.get(r["grade"], 3))

    # 给每行附 K 线（信号位置前后）
    for r in rows_out:
        rows = results.get(r["prod"]) or []
        dts = [x["d"] for x in rows]
        try:
            i = dts.index(r["bar_t"])
        except ValueError:
            i = len(rows) - 1
        a = max(0, i - KEEP_BARS + 1)
        r["bars"] = [[x["d"][5:16], x["o"], x["h"], x["l"], x["c"]] for x in rows[a:i + 1]]
        r["i_sig"] = i - a

    # 数据截止到哪根 30m K（取所有品种最后一根的众数，避免个别冷门品种带偏）
    # 页面顶部显示这个，用户可以直接和看盘软件对齐，不用猜「是不是滞后了」
    from collections import Counter
    kl_cnt = Counter()
    for _p, _rows in results.items():
        if _rows:
            kl_cnt[_rows[-1]["d"]] += 1
    k_last = kl_cnt.most_common(1)[0][0] if kl_cnt else ""
    k_last_forming = False
    if k_last:
        try:
            k_last_forming = dt.datetime.strptime(k_last, "%Y-%m-%d %H:%M:%S") > dt.datetime.now()
        except ValueError:
            pass

    payload = {
        "trade_day": trade_day_label(start),
        "window_start": start.strftime("%Y-%m-%d %H:%M"),
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "k_last": k_last,
        "k_last_forming": k_last_forming,
        "n_prod": len(items),
        "n_ok": len(results),
        "n_rows": len(rows_out),
        "n_a": sum(1 for r in rows_out if r["grade"] == "A"),
        "range_dropped": dropped,
        "cross_dropped": cross,
        "skipped": skipped,
        "cost_s": round(time.time() - t0, 1),
        "rows": rows_out,
    }

    tpl = open(os.path.join(HERE, "template.html"), encoding="utf-8").read()
    js = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = tpl.replace("/*__DATA__*/null", js)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(html)

    # 单独再写一份 data.json：页面打开后会定时用 ?t=时间戳 拉它，
    # 绕开 GitHub Pages 的 10 分钟 CDN 缓存，手机上不用等整页刷新。
    with open(os.path.join(os.path.dirname(args.out), "data.json"), "w", encoding="utf-8") as f:
        f.write(js)
    print("扫 %d 品种（成功 %d）· 候选 %d（A %d）· 剔除 震荡%d 十字%d · %.1fs → %s"
          % (len(items), len(results), len(rows_out), payload["n_a"], dropped, cross,
             payload["cost_s"], args.out))
    if skipped:
        print("缺：", ", ".join(skipped[:12]), "..." if len(skipped) > 12 else "")


if __name__ == "__main__":
    main()