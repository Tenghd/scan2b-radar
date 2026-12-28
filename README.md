# 30m 关键位 · 实体包裹 2B 扫描站

全品种（63）国内商品期货主力合约 30 分钟「关键位 + 实体包裹 2B」扫描，由 GitHub Actions 每 10 分钟重建静态页，手机可直接看。

## 看页面

- 主地址：`https://raw.githack.com/Tenghd/scan2b-radar/main/index.html`
- 开了 GitHub Pages 后：`https://tenghd.github.io/scan2b-radar/`
- 手机可把地址添加到主屏幕（添加到桌面）当 App 用。

## 口径（与本地 8787 一致）

1. 关键位：摆动点（左右各 5 根 30m）聚区间，≥2 次触碰。
2. 2B = 实体包裹：顶部前阳现阴且阴实体包住阳实体；底部对称。
3. 极值三种来源：关键位 / 假突破待确认 / 前高前低参考。
4. 趋势极值：极值必须是近 30 根唯一最高/最低（容差 1ATR），腿长 ≥1.2ATR，腿内逆行回撤 ≤45%。
5. 震荡区间直接不出行：箱体第 N 次碰顶/底一律不算 2B。
6. 十字星不出行：信号 K 实体 <0.35ATR 或 实体/全幅 <30%。
7. 大级别：极值必须吃掉近 240 根（≈10 交易日）区间 ≥45%，否则判为「只是反抽」，降 B。
8. 位移上限：净位移 >7ATR 降 B（追太远位置已被吃掉）。

四层全过 = A 级。页面默认只看 A 级，A 级为空时自动落 B 级。

## 数据源

新浪财经合约级行情（`stock2.finance.sina.com.cn` 分钟线，30m 由 5m 合成，切法与同花顺一致）。无需 token。

## 文件

| 文件 | 作用 |
|---|---|
| `build.py` | 拉数据 → 扫描 → 生成 index.html |
| `scan2b/core.py` | 扫描逻辑（全部筛子在这里） |
| `scan2b/sina.py` | 新浪 30m/5m K 线 |
| `template.html` | 页面模板（深色、可展开 canvas K 线） |
| `contracts.json` | 品种 → 主力合约（换月时改这里） |
| `names.json` | 品种中文名 |
| `.github/workflows/scan.yml` | 定时器（每 10 分钟） |

## 本地跑

```bash
pip install requests numpy
python build.py            # 生成 index.html
python build.py --limit 8  # 调试
```

## 只做提示，不下单
