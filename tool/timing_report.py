"""Summarise kcauto timing logs (KCAUTO_TIMING=1, see kcauto/util/timing.py).

    uv run python tool/timing_report.py log/2026-12-21-14-35-38.log [--top 15]

Reads [TIMING] lines and prints, slowest first:
  - per phase: total seconds across loops
  - per operation (kind + asset/API/caller/region): count, total, max
    (depth=0 only, so nested calls are not counted twice)
  - nav moves (from -> to) with clicks
  - expedition returns (how much earlier than the API time they were received)
  - the gaps between consecutive log lines (>= --gap seconds), which also
    works on logs written without KCAUTO_TIMING
"""

import argparse
import collections
import re
import sys
from datetime import datetime

LINE = re.compile(r"^\[(\w+)\]\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] (.*)")


def parse_fields(text):
    out = {}
    for part in text.split():
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
    return out


def read(path):
    rows, timing = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = LINE.match(line)
            if not m:
                continue
            t = datetime.strptime(m[2], "%Y-%m-%d %H:%M:%S")
            if m[1] == "TIMING":
                rec = parse_fields(m[3])
                rec["_t"] = t
                timing.append(rec)
            else:
                rows.append((t, m[3].strip()))
    return rows, timing


def op_key(r):
    kind = r.get("kind", "?")
    if kind == "api":
        return f"api {r.get('targets', '-')} <- {r.get('caller', '?')}"
    if kind == "sleep":
        return f"sleep {r.get('caller', '?')} base={r.get('base', '?')}"
    if kind in ("nav", "page"):
        return f"{kind} {r.get('from', '?')} -> {r.get('to', '?')}"
    name = r.get("asset") or r.get("region") or "-"
    return f"{kind} {name}"


def agg_add(agg, key, sec):
    a = agg[key]
    a[0] += 1
    a[1] += sec
    a[2] = max(a[2], sec)


def report(path, top=15, gap=3.0, out=sys.stdout):
    rows, timing = read(path)
    p = lambda *a: print(*a, file=out)  # noqa: E731
    if rows:
        span = (rows[-1][0] - rows[0][0]).total_seconds()
        p(f"範圍 {rows[0][0]:%H:%M:%S}~{rows[-1][0]:%H:%M:%S}，共 {span / 60:.1f} 分；"
          f"[TIMING] 行 {len(timing)} 筆")

    loops = [r for r in timing if r.get("kind") == "loop"]
    if loops:
        phases = collections.Counter()
        kinds = collections.defaultdict(lambda: [0, 0.0, 0.0])
        for r in loops:
            for k, v in r.items():
                if k.startswith("ph_"):
                    phases[k[3:]] += float(v)
                elif k.startswith("k_"):
                    n, tot, mx = v.split("/")
                    a = kinds[k[2:]]
                    a[0] += int(n)
                    a[1] += float(tot)
                    a[2] = max(a[2], float(mx))
        total = sum(float(r.get("sec", 0)) for r in loops)
        p(f"\n== 各階段合計（{len(loops)} 輪，{total:.0f} 秒）")
        for name, sec in phases.most_common():
            p(f"{sec:8.1f}s  {sec / total * 100 if total else 0:5.1f}%  {name}")
        p("\n== 各類操作合計（含低於門檻；巢狀呼叫各自計入，不可直接相加）")
        for kind, (n, tot, mx) in sorted(kinds.items(), key=lambda x: -x[1][1]):
            p(f"{tot:8.1f}s  {n:5d} 次  平均 {tot / n:5.2f}s  最長 {mx:5.2f}s  {kind}")

    ops = collections.defaultdict(lambda: [0, 0.0, 0.0])
    for r in timing:
        if r.get("kind") in ("loop", "exp_return") or r.get("depth", "0") != "0":
            continue
        agg_add(ops, op_key(r), float(r.get("sec", 0)))
    if ops:
        p(f"\n== 超過門檻的操作（depth=0），合計秒數前 {top}")
        for key, (n, tot, mx) in sorted(ops.items(), key=lambda x: -x[1][1])[:top]:
            p(f"{tot:8.1f}s  {n:4d} 次  最長 {mx:6.2f}s  {key}")

    navs = [r for r in timing if r.get("kind") == "nav"]
    if navs:
        p(f"\n== nav 單次最慢前 {min(top, len(navs))}")
        for r in sorted(navs, key=lambda r: -float(r.get("sec", 0)))[:top]:
            p(f"{float(r['sec']):6.2f}s  {r['_t']:%H:%M:%S}  {r.get('from', '?')} -> "
              f"{r.get('to', '?')}  點擊 {r.get('clicks', '?')}")

    exps = [r for r in timing if r.get("kind") == "exp_return"]
    if exps:
        p("\n== 遠征實收（early_vs_api = 比 API 回港時間早幾秒收到）")
        for r in exps:
            p(f"第 {r.get('fleet')} 艦隊  API {r.get('api')}  判斷 {r.get('predicted')}  "
              f"實收 {r.get('received')}  early_vs_api={r.get('early_vs_api')}  "
              f"判斷後等 {r.get('after_predict', '-')}s  撲空 {r.get('misses', '-')}")

    gaps = collections.defaultdict(lambda: [0, 0.0, 0.0])
    for (t1, m1), (t2, _m2) in zip(rows, rows[1:]):
        g = (t2 - t1).total_seconds()
        if g >= gap:
            k = re.sub(r"\[ assets/([^ ]+?)\.png.*", r"<\1>", m1)
            k = re.sub(r"\d+(\.\d+)?", "#", k)[:90]
            agg_add(gaps, k, g)
    if gaps:
        tot = sum(a[1] for a in gaps.values())
        p(f"\n== ≥{gap:g} 秒的空檔（依空檔前一行分類），合計 {tot / 60:.1f} 分，前 {top}")
        for k, (n, t, mx) in sorted(gaps.items(), key=lambda x: -x[1][1])[:top]:
            p(f"{t:6.0f}s  {n:3d} 次  最長 {mx:4.0f}s  {k}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("log")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--gap", type=float, default=3.0)
    a = ap.parse_args(argv)
    report(a.log, a.top, a.gap)


if __name__ == "__main__":
    main()
