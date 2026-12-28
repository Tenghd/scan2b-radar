"""新浪财经 国内期货行情抓取（实时快照 + K 线）。"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Iterable, List

import requests

QUOTE_URL = "https://hq.sinajs.cn/list={codes}"
KLINE_URL = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_{sym}=/"
    "InnerFuturesNewService.getDailyKLine?symbol={sym}"
)
MIN_URL = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_{sym}_{p}=/"
    "InnerFuturesNewService.getFewMinLine?symbol={sym}&type={p}"
)

HEADERS = {
    "Referer": "https://finance.sina.com.cn",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
}

_session = requests.Session()
_session.headers.update(HEADERS)


@dataclass
class Quote:
    code: str
    name: str
    last: float
    prev_settle: float
    open: float
    high: float
    low: float
    bid: float
    ask: float
    bid_vol: int
    ask_vol: int
    volume: int
    open_interest: int
    time: str
    date: str
    exchange: str = ""

    @property
    def change(self) -> float:
        if not self.prev_settle:
            return 0.0
        return self.last - self.prev_settle

    @property
    def pct(self) -> float:
        if not self.prev_settle:
            return 0.0
        return self.change / self.prev_settle * 100.0

    @property
    def clock(self) -> str:
        t = self.time or ""
        if len(t) == 6 and t.isdigit():
            return "%s:%s:%s" % (t[0:2], t[2:4], t[4:6])
        return t

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "name": self.name,
            "last": self.last,
            "prev_settle": self.prev_settle,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "bid": self.bid,
            "ask": self.ask,
            "bid_vol": self.bid_vol,
            "ask_vol": self.ask_vol,
            "volume": self.volume,
            "open_interest": self.open_interest,
            "change": round(self.change, 3),
            "pct": round(self.pct, 3),
            "time": self.clock,
            "date": self.date,
            "exchange": self.exchange,
        }


def _to_float(s: str) -> float:
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def _to_int(s: str) -> int:
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def fetch_quotes(codes: Iterable[str], timeout: float = 10.0) -> List[Quote]:
    """批量拉取快照。codes 是不带前缀的品种代码，如 ['RB', 'I', 'M']。"""
    codes = [c.upper() for c in codes]
    out: List[Quote] = []
    CHUNK = 40
    for i in range(0, len(codes), CHUNK):
        chunk = codes[i : i + CHUNK]
        # 纯品种代码才加 0，完整合约直接用
        def _nf(c):
            c = c.upper()
            return "nf_" + (c + "0" if c.isalpha() else c)
        url = QUOTE_URL.format(codes=",".join(_nf(c) for c in chunk))
        resp = _session.get(url, timeout=timeout)
        resp.raise_for_status()
        text = resp.content.decode("gbk", errors="replace")
        out.extend(_parse_quotes(text))
    return out


def _parse_quotes(text: str) -> List[Quote]:
    quotes: List[Quote] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("var hq_str_nf_"):
            continue
        m = re.match(r'var hq_str_nf_([A-Za-z0-9]+)="(.*)";?$', line)
        if not m:
            continue
        raw_code, payload = m.group(1), m.group(2)
        if not payload:
            continue
        f = payload.split(",")
        if len(f) < 18:
            continue
        code = re.sub(r"\d+$", "", raw_code)  # RB0 -> RB
        quotes.append(
            Quote(
                code=code,
                name=f[0],
                last=_to_float(f[8]),
                prev_settle=_to_float(f[10]),
                open=_to_float(f[2]),
                high=_to_float(f[3]),
                low=_to_float(f[4]),
                bid=_to_float(f[6]),
                ask=_to_float(f[7]),
                bid_vol=_to_int(f[11]),
                ask_vol=_to_int(f[12]),
                open_interest=_to_int(f[13]),
                volume=_to_int(f[14]),
                exchange=f[15] if len(f) > 15 else "",
                time=f[1],
                date=f[17] if len(f) > 17 else "",
            )
        )
    return quotes


def _jsonp_to_list(text: str) -> list:
    m = re.search(r"=\s*\((\[.*\])\)\s*;?\s*$", text, re.S)
    if not m:
        m = re.search(r"(\[.*\])", text, re.S)
    if not m:
        return []
    return json.loads(m.group(1))


def _norm_sym(code: str) -> str:
    sym = code.upper()
    if sym.isalpha():
        sym += "0"
    return sym


def _fetch_raw(sym: str, period: str, timeout: float = 15.0) -> List[dict]:
    """直接抓某个周期，不做 30m 合成（内部用）。"""
    if period == "day":
        url = KLINE_URL.format(sym=sym)
    else:
        url = MIN_URL.format(sym=sym, p=period)
    resp = _session.get(url, timeout=timeout)
    resp.raise_for_status()
    rows = _jsonp_to_list(resp.content.decode("utf-8", errors="replace"))
    out = []
    for r in rows:
        try:
            out.append(
                {
                    "d": r.get("d") or r.get("date"),
                    "o": float(r.get("o") or 0),
                    "h": float(r.get("h") or 0),
                    "l": float(r.get("l") or 0),
                    "c": float(r.get("c") or 0),
                    "v": float(r.get("v") or 0),
                    "p": float(r.get("p") or 0),
                }
            )
        except (TypeError, ValueError):
            continue
    return out


def _kline30_synth(sym: str, timeout: float = 15.0) -> List[dict]:
    """30 分钟线用 5 分钟合成。新浪原生 30m 在「跳休市的桶」（10:45 / 11:15 / 13:45 /
    14:15 / 14:45 / 15:00 / 22:00 等）上偶尔把开盘价取成最低价，会把微阴标成阳，
    直接毁掉实体包裹判定。这里保留原生 30m 的时间网格（与同花顺切法一致），
    只用落在 (上一根 30m, 本根 30m] 区间的 5 分钟 K 重算 o/h/l/c/v。"""
    r30 = _fetch_raw(sym, "30", timeout)
    if not r30:
        return r30
    try:
        r5 = _fetch_raw(sym, "5", timeout)
    except Exception:  # noqa: BLE001
        return r30
    if not r5:
        return r30
    out = []
    j = 0
    n5 = len(r5)
    prev_d = r30[0]["d"]
    for b in r30:
        t = b["d"]
        while j < n5 and r5[j]["d"] <= prev_d:
            j += 1
        g = []
        jj = j
        while jj < n5 and r5[jj]["d"] <= t:
            g.append(r5[jj])
            jj += 1
        if g:
            j = jj
            out.append({
                "d": t,
                "o": g[0]["o"],
                "h": max(x["h"] for x in g),
                "l": min(x["l"] for x in g),
                "c": g[-1]["c"],
                "v": sum(x["v"] for x in g),
                "p": b.get("p", 0.0),
            })
        else:
            out.append(b)
        prev_d = t
    return out


def fetch_kline(code: str, period: str = "day", timeout: float = 15.0) -> List[dict]:
    """period: day / 5 / 15 / 30 / 60。返回 [{d,o,h,l,c,v,p}, ...] 按时间升序。
    period="30" 走 5 分钟合成（见 _kline30_synth），开收与看盘软件一致。"""
    sym = _norm_sym(code)   # 纯品种代码加 0 变主力连续；完整合约（如 SI2501）直接用
    if period == "30":
        return _kline30_synth(sym, timeout)
    if period == "day":
        url = KLINE_URL.format(sym=sym)
    else:
        url = MIN_URL.format(sym=sym, p=period)
    resp = _session.get(url, timeout=timeout)
    resp.raise_for_status()
    rows = _jsonp_to_list(resp.content.decode("utf-8", errors="replace"))
    out = []
    for r in rows:
        try:
            out.append(
                {
                    "d": r.get("d") or r.get("date"),
                    "o": float(r.get("o") or 0),
                    "h": float(r.get("h") or 0),
                    "l": float(r.get("l") or 0),
                    "c": float(r.get("c") or 0),
                    "v": float(r.get("v") or 0),
                    "p": float(r.get("p") or 0),
                }
            )
        except (TypeError, ValueError):
            continue
    return out


if __name__ == "__main__":
    t0 = time.time()
    for q in fetch_quotes(["RB", "I", "M", "SC", "AU", "LC"]):
        print(f"{q.code:<3} {q.name:<6} {q.last:>10.2f} {q.change:>+8.2f} {q.pct:>+6.2f}%  "
              f"量{q.volume:>9,} 仓{q.open_interest:>9,}")
    print("elapsed %.2fs" % (time.time() - t0))
