# -*- coding: utf-8 -*-
"""门禁：只在 30 分钟 K 收盘后的窗口内真正构建。

cron-job.org 每分钟打一次 dispatch，绝大部分落在「没有新 K」的时刻，
这一层几秒就把任务退掉，不浪费构建时间。
真正的构建只发生在 K 收盘后 90 秒内 —— 保证收盘后第一时间就有新扫描结果。

实测（2026-12-28 10:00 那根）：新浪 30m 的收盘价在 10:00:10 前后就已定版，
之后多次轮询不再变化。

窗口取 130 秒的理由：cron-job.org 的 cron 是整分第 0 秒触发，30m K 收盘也都
落在整分，所以 dispatch 相对收盘的偏移恒为 60 秒；再叠上 GitHub 排队与启动
的 5-40 秒，gate 实际执行时间在收盘后 65-100 秒，130 秒窗口一定能接住。
若某次排队特别久（>70 秒），下一个整分的 dispatch 还能补一次。

用法：python3 gate.py            # 输出 go=true / go=false 给 $GITHUB_OUTPUT
     python3 gate.py --force    # 强制通过（手动触发用）
"""
import sys
import time

# 30m K 的收盘时刻（北京时间，秒）。新浪 30m 网格：09:30 10:00 10:45 11:15
# 13:45 14:15 14:45 15:00；夜盘 21:30 到 02:30 每 30 分钟一根。
CLOSES = [
    9 * 3600 + 30 * 60, 10 * 3600, 10 * 3600 + 45 * 60, 11 * 3600 + 15 * 60,
    13 * 3600 + 45 * 60, 14 * 3600 + 15 * 60, 14 * 3600 + 45 * 60, 15 * 3600,
    21 * 3600 + 30 * 60, 22 * 3600, 22 * 3600 + 30 * 60, 23 * 3600,
    23 * 3600 + 30 * 60, 0, 30 * 60, 3600, 3600 + 30 * 60,
    2 * 3600, 2 * 3600 + 30 * 60,
]
WINDOW = 130      # 收盘后多少秒内算有效窗口


def main():
    if "--force" in sys.argv:
        print("go=true")
        return
    t = time.localtime()
    sec = t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec
    dist = [(sec - c) % 86400 for c in CLOSES]   # 距每个收盘点过去了多少秒
    go = any(d <= WINDOW for d in dist)
    prev = min(dist)                             # 距上一次收盘
    nxt = 86400 - max(dist)                      # 距下一次收盘
    print("go=%s" % ("true" if go else "false"))
    print("# now=%02d:%02d:%02d  距上一次K收盘 %ds，距下一次 %ds（窗口≤%ds）"
          % (t.tm_hour, t.tm_min, t.tm_sec, prev, nxt, WINDOW))


if __name__ == "__main__":
    main()
