"""去重门审计：回答「pHash 到底准不准」——把判断依据摆出来，肉眼验收。

读 uploader 的两个指纹缓存 + upload.log 近 N 天命中/跳过计数，stdout 输出四段：
  1. pHash 近邻距离直方图（含 7-8 命中带 / 9-12 擦边带）
  2. 最相似 top 对（hex/文件/来源/时间/距离）——开图肉眼比对：
     命中带若多为真重复、擦边带若多为漏网 → 提 PHASH_THRESHOLD；反之维持
  3. 文案碰撞对（前缀一致分组内全对比对）+ OCR 覆盖率
  4. 门健康：近 N 天两道门命中/跳过计数（跳过多=依赖缺失预警）+ 缓存条目数

用法（.venv python，rapidocr/imagehash 不需要——只读缓存不重算指纹）:
  python tools/uploader/dedup_audit.py [--days 7] [--cache-dir DIR] [--log-file FILE] [--top 10]
"""
import argparse
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from difflib import SequenceMatcher

BASE = Path(__file__).parent
PHASH_CACHE = BASE / 'cache' / 'phash_cache.json'
TEXT_CACHE = BASE / 'cache' / 'text_cache.json'
LOG_FILE = BASE / 'logs' / 'upload.log'

# pHash 距离直方图分桶：7-8 是当前阈值命中带，9-12 是擦边带（漏网嫌疑区）
BINS = [(0, 2), (3, 4), (5, 6), (7, 8), (9, 12), (13, 64)]
BIN_LABEL = ['0-2(几乎同图)', '3-4', '5-6', '7-8(命中带)', '9-12(擦边带)', '>12']


def load_cache(path, window_hours):
    if not path.exists():
        return {}
    cutoff = datetime.now() - timedelta(hours=window_hours)
    out = {}
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except Exception as e:
        print(f"⚠ 缓存读取失败 {path}: {e}")
        return {}
    for k, v in raw.items():
        if not isinstance(v, dict) or not isinstance(v.get('time'), str):
            continue
        try:
            if datetime.fromisoformat(v['time']) >= cutoff:
                out[k] = v
        except ValueError:
            continue
    return out


def hamming(a, b):
    return (int(a, 16) ^ int(b, 16)).bit_count()


def log_health(log_path, days):
    """按固定关键词统计近 N 天日志：命中/放行/跳过（跳过多=门在 fail-open）"""
    marks = {
        'pHash命中(隔离)': '[pHash门] 近重复',
        'pHash放行': '[pHash门] 放行',
        'pHash跳过(fail-open)': 'pHash 指纹计算失败',
        '文本命中(隔离)': '[文本门] 文案重复',
        '文本放行': '[文本门] 放行',
        'OCR不可用(fail-open)': 'OCR 文案门不可用',
    }
    counts = {k: 0 for k in marks}
    if not log_path.exists():
        return counts, False
    cutoff = datetime.now() - timedelta(days=days)
    pat = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})')
    with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            m = pat.match(line)
            if not m:
                continue
            try:
                if datetime.strptime(m.group(1), '%Y-%m-%d %H:%M:%S') < cutoff:
                    continue
            except ValueError:
                continue
            for label, mark in marks.items():
                if mark in line:
                    counts[label] += 1
    return counts, True


def main():
    ap = argparse.ArgumentParser(description='去重门审计')
    ap.add_argument('--days', type=int, default=7, help='日志健康统计回看天数')
    ap.add_argument('--cache-dir', default=None, help='覆盖缓存目录（测试用）')
    ap.add_argument('--log-file', default=None, help='覆盖日志路径（测试用）')
    ap.add_argument('--top', type=int, default=10, help='最相似对展示条数')
    args = ap.parse_args()

    cache_dir = Path(args.cache_dir) if args.cache_dir else BASE / 'cache'
    phash = load_cache(cache_dir / 'phash_cache.json', 72)
    text = load_cache(cache_dir / 'text_cache.json', 168)

    print('=' * 60)
    print('去重门审计')
    print('=' * 60)

    # ── 1+2. pHash 距离分布与最相似对 ──
    keys = list(phash.keys())
    print(f'\n[1] pHash 指纹库: {len(keys)} 条（窗口 72h）')
    pairs = []
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            d = hamming(keys[i], keys[j])
            pairs.append((d, keys[i], keys[j]))
    hist = [0] * len(BINS)
    for d, _, _ in pairs:
        for bi, (lo, hi) in enumerate(BINS):
            if lo <= d <= hi:
                hist[bi] += 1
                break
    if pairs:
        print('    近邻距离分布（全库两两比对）:')
        bar_max = max(hist) or 1
        for bi, (lo, hi) in enumerate(BINS):
            bar = '#' * max(1, round(hist[bi] / bar_max * 50)) if hist[bi] else ''
            print(f'    {BIN_LABEL[bi]:<14} {hist[bi]:>6} {bar}')
    else:
        print('    库空或不足 2 条，无法比对')

    pairs.sort(key=lambda p: p[0])
    print(f'\n[2] 最相似 top{args.top} 对（开图肉眼比对——命中带该拦的都拦了吗？擦边带是真重复吗？）:')
    for d, a, b in pairs[:args.top]:
        ea, eb = phash[a], phash[b]
        print(f'    距离{d:>3}  {ea.get("source", "?")}/{ea.get("file", "?")} ({ea.get("time", "?")[:16]})')
        print(f'          ↔ {eb.get("source", "?")}/{eb.get("file", "?")} ({eb.get("time", "?")[:16]})  [{a} / {b}]')

    # ── 3. 文案碰撞 + OCR 覆盖率 ──
    print(f'\n[3] 文案指纹库: {len(text)} 条（窗口 168h）')
    if text:
        groups = {}
        for k, v in text.items():
            groups.setdefault(v.get('prefix', ''), []).append((k, v))
        collided = 0
        for prefix, items in sorted(groups.items(), key=lambda g: -len(g[1])):
            if len(items) < 2:
                continue
            print(f'    前缀「{prefix}」共 {len(items)} 条:')
            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    (ka, va), (kb, vb) = items[i], items[j]
                    ratio = SequenceMatcher(None, va.get('text', ''), vb.get('text', '')).ratio()
                    flag = '⚠ 达门槛(当时为何放行?)' if ratio >= 0.6 else ('(连载?)' if ratio >= 0.3 else '')
                    collided += 1
                    print(f'      相似度{ratio:.0%}  {va.get("file", "?")} ↔ {vb.get("file", "?")} {flag}')
        with_text = sum(1 for v in text.values() if v.get('text'))
        print(f'    OCR 覆盖率: {with_text}/{len(text)}（无文字纯图归 pHash 管）')
        if collided == 0:
            print('    近 7 天无前缀碰撞对')
    else:
        print('    库空')

    # ── 4. 门健康 ──
    log_path = Path(args.log_file) if args.log_file else LOG_FILE
    counts, found = log_health(log_path, args.days)
    print(f'\n[4] 门健康（近 {args.days} 天日志{"未找到: " + str(log_path) if not found else ""}）:')
    for k, v in counts.items():
        print(f'    {k}: {v}')
    if counts.get('pHash跳过(fail-open)', 0) > 0 or counts.get('OCR不可用(fail-open)', 0) > 0:
        print('    ⚠ 有门在 fail-open——检查是否用系统 python 跑了 uploader（应用 .venv）')


if __name__ == '__main__':
    main()
