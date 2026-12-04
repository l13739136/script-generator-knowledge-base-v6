#!/usr/bin/env python3
"""短剧主档校验器。

用法：
    python3 validate.py series.json [--schema ../schemas/series.schema.json]

输出：每条问题一行，JSON 格式 {rule, level, message, locator}
level: block（阻断）/ warn（警告）
退出码：存在 block 时为 1，否则 0。
"""
import json
import sys
import os
from pathlib import Path

try:
    import jsonschema
except ImportError:
    jsonschema = None


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def derive_class(c):
    if c.get("special_subject"):
        return "I"
    invest = c.get("invest_cny", 0)
    if c.get("ai_generated"):
        return "I" if invest >= 800_000 else "II" if invest >= 300_000 else "III"
    return "I" if invest >= 3_000_000 else "II" if invest >= 1_000_000 else "III"


def check(data):
    issues = []

    def add(rule, level, message, locator=""):
        issues.append({"rule": rule, "level": level, "message": message, "locator": locator})

    comp = data.get("compliance", {})
    derived = derive_class(comp)
    if comp.get("class") and comp["class"] != derived:
        add("G0.CLASS", "block",
            f"compliance.class 手填 {comp['class']}，按额度/题材推导应为 {derived}", "compliance.class")
    if comp.get("ai_generated") and not comp.get("ai_label_required"):
        add("G0.AI_LABEL", "block", "AI 微短剧必须设置 ai_label_required=true", "compliance")
    fmt = data.get("format", {})
    if fmt.get("target_duration_sec", 0) > 1200:
        add("G0.DURATION", "block", "单集超过 1200 秒，不属于微短剧范畴", "format.target_duration_sec")

    eps = data.get("episodes", [])
    count = fmt.get("episode_count", len(eps))
    nums = []
    for ep in eps:
        eid = ep.get("id", "")
        try:
            nums.append(int(eid.replace("EP", "")))
        except ValueError:
            add("G2.EP_ID", "block", f"集 ID 格式错误：{eid}", eid)
        hook = ep.get("hook", {})
        if hook.get("at_sec", 99) > 5:
            add("G2.HOOK", "warn", f"{eid} 钩子出现在 {hook.get('at_sec')} 秒，建议前 5 秒", eid)
        if not ep.get("end_cliff", {}).get("type"):
            add("G2.CLIFF", "block", f"{eid} 缺少集末悬念类型", eid)
        scenes = ep.get("scenes", [])
        total = sum(s.get("duration_sec", 0) for s in scenes)
        target = ep.get("duration_sec", 0)
        if target and abs(total - target) > target * 0.15:
            add("G3.DURATION", "block",
                f"{eid} 场次时长合计 {total}s 与集时长 {target}s 偏差超过 15%", eid)
        for sc in scenes:
            for f in ("purpose", "conflict", "turn"):
                if len(sc.get(f, "")) < 4:
                    add("G3.SCENE_TRIPLE", "block",
                        f"{sc.get('id')} 缺少 {f}（场景三要素）", sc.get("id"))
            if sc.get("duration_sec", 0) > 180:
                add("G3.SCENE_LEN", "warn", f"{sc.get('id')} 单场超过 180 秒", sc.get("id"))
            for cid in sc.get("characters", []):
                if not cid.startswith("CHAR-"):
                    add("G3.CHAR_ID", "block", f"{sc.get('id')} 人物引用格式错误：{cid}", sc.get("id"))
            place = sc.get("place", "")
            if not place.startswith("SCENE-"):
                add("G3.PLACE_ID", "block", f"{sc.get('id')} 场景引用格式错误：{place}", sc.get("id"))

    if nums and sorted(nums) != list(range(min(nums), min(nums) + len(nums))):
        add("G2.EP_SEQ", "block", "集号不连续", "episodes")

    pay = data.get("business", {}).get("paywall_episodes", [])
    if pay and pay != sorted(pay):
        add("G2.PAYWALL_ORDER", "block", "付费卡点集号未递增", "business.paywall_episodes")
    if pay and pay[-1] > count:
        add("G2.PAYWALL_RANGE", "block", "付费卡点集号超过总集数", "business.paywall_episodes")
    if len(pay) >= 2 and count >= 40:
        for a, b in zip(pay, pay[1:]):
            if not 10 <= b - a <= 30:
                add("G2.PAYWALL_GAP", "warn", f"卡点间隔 {a}→{b} 为 {b-a} 集，参考区间 10–30", "business.paywall_episodes")

    for fs in data.get("foreshadowing", []):
        p = fs.get("plant", {}).get("ep", 0)
        o = fs.get("payoff", {}).get("ep", 0)
        if o <= p:
            add("G2.FS_ORDER", "block", f"{fs.get('id')} 回收集 {o} 不晚于埋设集 {p}", fs.get("id"))
        if fs.get("status") == "planted" and count and p == count:
            add("G2.FS_OPEN", "warn", f"{fs.get('id')} 至今未回收", fs.get("id"))

    for ch in data.get("characters", []):
        if not ch.get("voice", {}).get("register"):
            add("G3.VOICE", "block", f"{ch.get('id')} 缺少 voice.register（对白无法区分）", ch.get("id"))
        if not ch.get("flaw"):
            add("G3.FLAW", "block", f"{ch.get('id')} 缺少 flaw（冲突无来源）", ch.get("id"))

    return issues


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    path = Path(sys.argv[1])
    data = load(path)
    schema_path = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).parent.parent / "schemas" / "series.schema.json"
    issues = []
    if jsonschema and schema_path.exists():
        try:
            jsonschema.validate(data, load(schema_path))
        except jsonschema.ValidationError as e:
            issues.append({
                "rule": "SCHEMA", "level": "block",
                "message": e.message,
                "locator": "/".join(str(p) for p in e.absolute_path),
            })
    issues.extend(check(data))
    for i in issues:
        print(json.dumps(i, ensure_ascii=False))
    blocks = sum(1 for i in issues if i["level"] == "block")
    print(f"# {len(issues)} issues, {blocks} blocking", file=sys.stderr)
    return 1 if blocks else 0


if __name__ == "__main__":
    sys.exit(main())
