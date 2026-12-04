#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分镜提示词编译器 / 校验器。

输入：符合 schemas/shots.schema.json 的 JSON。
输出：Seedance / Kling / H3 / Veo / Sora 五种方言的提示词。

用法：
    python compile_prompts.py lint    examples/shots.example.json
    python compile_prompts.py compile examples/shots.example.json --model seedance
    python compile_prompts.py compile examples/shots.example.json --model all --out out/
"""

import argparse
import json
import os
import re
import sys
from typing import Any

# ---------------------------------------------------------------- 词表

MOVEMENT_VERBS = [
    "推", "拉", "摇", "移", "环绕", "绕", "跟", "升降", "升", "降",
    "变焦", "手持", "滚转", "旋转", "俯冲", "升格",
    "push", "pull", "pan", "tilt", "truck", "orbit", "arc", "track",
    "dolly", "zoom", "pedestal", "crane", "roll",
]

# 抽象词：模型无法执行，必须换成具体可见信息
ABSTRACT_WORDS = [
    "悲伤", "愤怒", "震撼", "高级", "有张力", "氛围感", "电影感",
    "大片", "精致", "专业", "很有感觉", "情绪复杂",
    "sad", "angry", "cinematic", "epic", "moody",
]

EMOTION_MUSIC_WORDS = ["悲伤", "紧张", "温暖", "压抑", "sad", "tense", "warm"]

# 运镜中文 -> 英文（H3/Veo/Sora 需要英文运镜短语）
MOVEMENT_EN = {
    "极慢轻推": "pushes in with small amplitude at slow speed",
    "轻推": "pushes in with small amplitude",
    "推": "pushes in",
    "缓推": "pushes in at slow speed",
    "轻拉": "pulls out with small amplitude",
    "拉": "pulls out",
    "摇": "pans",
    "移": "trucks laterally",
    "环绕": "orbits the subject",
    "跟拍": "tracks the subject",
    "缓慢跟拍": "tracks the subject at slow speed",
    "升降": "pedestals vertically",
    "变焦": "zooms",
    "手持": "is handheld with slight drift",
    "固定": "holds static",
}


def mv_en(text: str) -> str:
    t = (text or "").strip()
    if t in MOVEMENT_EN:
        return MOVEMENT_EN[t]
    for k in sorted(MOVEMENT_EN, key=len, reverse=True):
        if k and k in t:
            return MOVEMENT_EN[k]
    return t


CINE_EN = {"固定": "static shot", "手持": "handheld"}


def mv_cine(text: str) -> str:
    t = (text or "").strip()
    if t in CINE_EN:
        return CINE_EN[t]
    return mv_en(t)


def _p(text: str) -> str:
    """补齐中文句末标点。"""
    t = (text or "").strip().rstrip("，,;；")
    if not t:
        return ""
    if t[-1] not in "。.！!？?":
        t += "。"
    return t


def _en_punct(text: str) -> str:
    """供 H3 使用：中文标点转英文，压缩空格。"""
    t = (text or "").strip()
    t = t.replace("。", ". ").replace("；", "; ").replace("，", ", ")
    t = re.sub(r"\s+", " ", t).strip()
    if t and t[-1] not in ".!?":
        t += "."
    return t

DEFAULT_NEGATIVE = [
    "画面内出现文字或字幕",
    "手指数量异常",
    "肢体扭曲",
    "背景人物面孔清晰",
    "镜头抖动",
]


def _need(obj: dict, key: str, where: str, problems: list) -> Any:
    if key not in obj or obj[key] in (None, "", []):
        problems.append(f"{where}: 缺少必填字段 {key}")
        return None
    return obj[key]


def _count_movements(text: str) -> int:
    t = text.lower()
    return sum(1 for v in MOVEMENT_VERBS if v.lower() in t)


# ---------------------------------------------------------------- lint

def lint(data: dict) -> list:
    problems: list = []

    for key in ("project", "style_anchor", "characters", "scenes", "shots"):
        _need(data, key, "根节点", problems)

    chars = data.get("characters", {}) or {}
    scenes = data.get("scenes", {}) or {}
    shots = data.get("shots", []) or []

    for cid, c in chars.items():
        if not re.match(r"^CHAR-\d{3}$", cid):
            problems.append(f"角色 ID 不合规：{cid}")
        _need(c, "name", cid, problems)
        lock = _need(c, "lock", cid, problems)
        if lock and len(lock) < 20:
            problems.append(f"{cid}: lock 过短（{len(lock)} 字），建议 40 字以上，覆盖 12 项字段")

    for sid, s in scenes.items():
        if not re.match(r"^SCENE-\d{3}$", sid):
            problems.append(f"场景 ID 不合规：{sid}")
        lock = _need(s, "lock", sid, problems)
        if lock and ("K" not in lock and "光" not in lock):
            problems.append(f"{sid}: lock 未指定光位或色温，跨镜光线会漂移")

    if not shots:
        problems.append("shots 为空")

    for sh in shots:
        sid = sh.get("id", "<无 id>")
        where = sid
        for key in ("scene", "shot_size", "movement", "duration", "action"):
            _need(sh, key, where, problems)

        if sh.get("scene") and sh["scene"] not in scenes:
            problems.append(f"{where}: 引用了未定义的场景 {sh['scene']}")

        for cid in sh.get("characters", []) or []:
            if cid not in chars:
                problems.append(f"{where}: 引用了未定义的角色 {cid}")

        mv = sh.get("movement") or ""
        n = _count_movements(mv)
        if n > 1:
            problems.append(f"{where}: 运镜写了 {n} 个动词（{mv}），一镜只能一个主运镜")
            problems.append(f"{where}: 拆成两个镜头，或用‘续写’分段")

        act = sh.get("action") or ""
        for w in ABSTRACT_WORDS:
            if w in act:
                problems.append(f"{where}: 动作含抽象词「{w}」，需换成可见动作")

        dur = sh.get("duration") or 0
        beats = act.count("，") + act.count(",") + 1 if act else 0
        limit = max(3, int(dur // 2) + 2)
        if beats > limit:
            problems.append(f"{where}: {dur}s 内写了 {beats} 个动作节拍，上限约 {limit}，会被压成摘要")

        model = sh.get("model", "") or ""
        if dur and dur > 15 and model.startswith("Seedance") and "2.5" not in model:
            problems.append(f"{where}: Seedance 2.0 单条上限 15s，当前 {dur}s")
        if dur and dur > 30:
            problems.append(f"{where}: 单段 {dur}s 超过 Seedance 2.5 单次上限 30s")

        for d in sh.get("dialogue", []) or []:
            sp = d.get("speaker")
            if sp not in chars:
                problems.append(f"{where}: 对白说话人 {sp} 未定义")
            if not (d.get("line") or "").strip():
                problems.append(f"{where}: 存在空台词")

        refs = sh.get("refs", []) or []
        if len(refs) > 3:
            problems.append(f"{where}: 参考图 {len(refs)} 张，超过 3 张会特征冲突")
        for r in refs:
            if not r.get("role"):
                problems.append(f"{where}: 参考图 {r.get('asset')} 未写明职责")
            if not r.get("exclude"):
                problems.append(f"{where}: 参考图 {r.get('asset')} 未写明「不采用什么」")

        mh = sh.get("must_hit", []) or []
        if len(mh) > 3:
            problems.append(f"{where}: must_hit {len(mh)} 条，超过 3 条模型会丢事件")

        beats = sh.get("beats", []) or []
        prev = -1.0
        for b in beats:
            bt = b.get("t")
            if bt is None:
                problems.append(f"{where}: 节拍缺少时间点 t")
                continue
            if bt <= prev:
                problems.append(f"{where}: 节拍时间未递增（{bt} 在 {prev} 之后）")
            if dur and bt > dur:
                problems.append(f"{where}: 节拍时间 {bt}s 超出段时长 {dur}s")
            prev = bt

        ph = sh.get("physics") or {}
        if ph:
            missing = [k for k in ("actor_part","approach","contact","force","response","world_motion_vector","screen_motion_vector","end_state") if not ph.get(k)]
            if missing:
                problems.append(f"{where}: 物理合同缺 {', '.join(missing)}")
        if sh.get("high_risk_physics") and sh.get("duration", 0) > 8:
            problems.append(f"{where}: 高风险物理链建议 ≤8s，当前 {sh['duration']}s")
        if sh.get("high_risk_physics") and not ph:
            problems.append(f"{where}: 标记为高风险物理但未写 physics 合同")

        neg = sh.get("negative", []) or []
        if len(neg) > 6:
            problems.append(f"{where}: 负向词 {len(neg)} 条，超过 6 条会削弱主指令")

        music = sh.get("music") or ""
        for w in EMOTION_MUSIC_WORDS:
            if w in music:
                problems.append(f"{where}: 配乐描述含情绪词「{w}」，改为乐器+速度+强弱")

    return problems


# ---------------------------------------------------------------- 组装工具

def _char_text(sh: dict, chars: dict) -> str:
    out = []
    for cid in sh.get("characters", []) or []:
        out.append(chars[cid]["lock"])
    return "；".join(out)


def _scene_text(sh: dict, scenes: dict) -> str:
    s = scenes.get(sh["scene"], {})
    return s.get("lock", "") + ("。" + s["light"] if s.get("light") else "")


def _neg_text(sh: dict, chars: dict) -> str:
    items = list(sh.get("negative") or [])
    for cid in sh.get("characters", []) or []:
        items += chars.get(cid, {}).get("negative") or []
    items = list(dict.fromkeys(items)) or DEFAULT_NEGATIVE
    return "、".join(items)


def _must_hit_text(sh: dict) -> str:
    items = sh.get("must_hit") or []
    if not items:
        return ""
    return "必须发生：" + "；".join(items) + "。"


def _ref_text(sh: dict, style: str) -> str:
    parts = []
    for i, r in enumerate(sh.get("refs", []) or [], start=1):
        if style == "seedance":
            seg = f"@Image{i} 提供{r['role']}"
            if r.get("exclude"):
                seg += f"，不采用其{r['exclude']}"
        elif style == "kling":
            seg = f"图{i} 提供{r['role']}"
            if r.get("exclude"):
                seg += f"（不采用{r['exclude']}）"
        else:
            seg = f"reference {i}: {r['role']}"
            if r.get("exclude"):
                seg += f" (exclude {r['exclude']})"
        parts.append(seg)
    return "；".join(parts)


def _dialogue_pairs(sh: dict, chars: dict) -> list:
    return [
        (chars[d["speaker"]]["name"], d["line"], d.get("off_screen", False))
        for d in (sh.get("dialogue") or [])
    ]


# ---------------------------------------------------------------- 方言

def to_seedance(data: dict, sh: dict) -> str:
    chars, scenes = data["characters"], data["scenes"]
    head = _ref_text(sh, "seedance")
    subj = _char_text(sh, chars)
    act = sh["action"]
    mov = sh["movement"]
    scene = _scene_text(sh, scenes)
    angle = f"{sh['angle']}，" if sh.get("angle") else ""
    lines = []
    if head:
        lines.append(head + "。")
    body = f"镜头 1：{angle}{sh['shot_size']}，{subj}。{_p(act)}{_p(scene)}镜头{mov}。{data['style_anchor']}。"
    lines.append(body)
    for name, line, off in _dialogue_pairs(sh, chars):
        tag = "画外音" if off else "说"
        lines.append(f"{name}{tag}：“{line}”")
    if _must_hit_text(sh):
        lines.append(_must_hit_text(sh))
    lines.append(f"约束：{_neg_text(sh, chars)}。")
    return "\n".join(lines)


def to_seedance25(data: dict, sh: dict) -> str:
    """Seedance 2.5 官方四段式：素材绑定 → 一句话 → 时间线 → 全片一致性。"""
    chars, scenes = data["characters"], data["scenes"]
    out = []
    head = _ref_text(sh, "seedance")
    if head:
        out.append(head + "。")
    names = "、".join(chars[c]["name"] for c in sh.get("characters", []) or []) or "主体"
    place = scenes.get(sh["scene"], {}).get("name", sh["scene"])
    summary = (
        f"一句话：{names}在{place}，{sh['action']}；"
        f"{data['style_anchor']}，镜头{sh['movement']}。"
    )
    out.append(summary)

    def seg(t0: float, t1: float, action: str, size: str = "") -> str:
        visuals = f"{size}，" if size else ""
        return f"{int(round(t0))}-{int(round(t1))} 秒：{visuals}{action}"

    beats = sh.get("beats") or []
    if len(beats) >= 2:
        for i, b in enumerate(beats):
            t0 = b["t"]
            t1 = beats[i + 1]["t"] if i + 1 < len(beats) else sh["duration"]
            out.append(seg(t0, t1, b["change"], b.get("shot_size", "")))
    else:
        out.append(seg(0, sh["duration"], sh["action"], sh["shot_size"]))

    out.append(
        f"全片保持：机位、光线与色温不变，{_p(_scene_text(sh, scenes))}{data['style_anchor']}。"
    )
    audio = []
    for name, line, off in _dialogue_pairs(sh, chars):
        audio.append(f"{name}{'（画外音）' if off else ''}说：{line}")
    if sh.get("ambient"):
        audio.append(f"环境声：{sh['ambient']}")
    if sh.get("sfx"):
        audio.append(f"音效：{sh['sfx']}")
    audio.append("只保留上述人声与环境声，不生成 music、BGM、score、instrumental、melody、ambient pad")
    out.append("音频：" + "；".join(audio) + "。")
    if _must_hit_text(sh):
        out.append(_must_hit_text(sh))
    out.append(f"约束：{_neg_text(sh, chars)}。")
    return "\n".join(out)


def to_kling(data: dict, sh: dict) -> str:
    chars, scenes = data["characters"], data["scenes"]
    out = []
    if sh.get("refs"):
        out.append(f"[素材用途] {_ref_text(sh, 'kling')}。")
    out.append(
        f"[整体设定] {_p(_scene_text(sh, scenes))}{data['style_anchor']}。"
    )
    dur = sh["duration"]
    out.append(f"[事件序列]\n0–{dur}s：{sh['shot_size']}，{_char_text(sh, chars)}。{sh['action']}。镜头{sh['movement']}。")
    for name, line, _ in _dialogue_pairs(sh, chars):
        out.append(f"对白：{name}：“{line}”")
    if _must_hit_text(sh):
        out.append(_must_hit_text(sh))
    out.append(f"[约束] {_neg_text(sh, chars)}。")
    return "\n".join(out)


def to_h3(data: dict, sh: dict) -> str:
    chars, scenes = data["characters"], data["scenes"]
    parts = [
        f"[Shot 1] {sh['shot_size']}, {_char_text(sh, chars)}",
        sh["action"],
        _scene_text(sh, scenes),
        f"The camera {mv_en(sh['movement'])}",
        data["style_anchor"],
    ]
    desc = " ".join(_en_punct(p) for p in parts if p)
    for name, line, off in _dialogue_pairs(sh, chars):
        phrase = "says in an off-screen voiceover" if off else "says"
        desc += f' {name} {phrase}: <d>[Chinese] {line}</d>'
    sound_parts = [x for x in (sh.get("ambient"), sh.get("sfx")) if x]
    payload = {
        "integrated_multimodal_description": desc,
        "overall_soundscape": " ".join(_en_punct(x) for x in sound_parts) or "Room tone, no notable effects.",
        "non_diegetic_music": sh.get("music") or "N/A",
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def to_veo(data: dict, sh: dict) -> str:
    chars, scenes = data["characters"], data["scenes"]
    out = [
        f"Cinematography: {sh['shot_size']}, {sh.get('angle', 'eye level')}, "
        f"{mv_cine(sh['movement'])}, {data['style_anchor']}.",
        f"Subject: {_char_text(sh, chars)}.",
        f"Action: {sh['action']}.",
        f"Context: {_p(_scene_text(sh, scenes))}",
        f"Style & Ambiance: {data['style_anchor']}.",
    ]
    audio = []
    if sh.get("ambient"):
        audio.append(f"Ambient: {sh['ambient']}")
    if sh.get("sfx"):
        audio.append(f"SFX: {sh['sfx']}")
    for name, line, _ in _dialogue_pairs(sh, chars):
        audio.append(f"Dialogue: {name}: {line}")
    if audio:
        out.append("Audio: " + " ".join(audio))
    if _must_hit_text(sh):
        out.append("Must hit: " + " ".join(sh["must_hit"]))
    out.append(f"Negative: {_neg_text(sh, chars)}.")
    return "\n".join(out)


def to_sora(data: dict, sh: dict) -> str:
    chars, scenes = data["characters"], data["scenes"]
    out = [
        f"Shot list: 1 shot, {sh['duration']} seconds, {data.get('aspect_ratio', '9:16')}.",
        f"Cinematography: {sh['shot_size']}, {sh.get('angle', 'eye level')}, "
        f"{mv_cine(sh['movement'])}, shallow focus.",
        f"Actions: {_char_text(sh, chars)}. {sh['action']}.",
        f"Lighting: {_p(_scene_text(sh, scenes))}",
        f"Dialogue: " + " ".join(f"{n}: {l}" for n, l, _ in _dialogue_pairs(sh, chars))
        if sh.get("dialogue") else "Dialogue: none.",
        f"Negative: {_neg_text(sh, chars)}.",
    ]
    return "\n".join(out)


DISPATCH = {
    "seedance": to_seedance,
    "seedance25": to_seedance25,
    "kling": to_kling,
    "h3": to_h3,
    "veo": to_veo,
    "sora": to_sora,
}


# ---------------------------------------------------------------- 主流程

def build(data: dict, model: str) -> str:
    blocks = []
    for sh in data["shots"]:
        blocks.append(f"## {sh['id']}  （{sh['duration']}s / {sh['shot_size']} / {sh['movement']}）\n")
        blocks.append("```")
        blocks.append(DISPATCH[model](data, sh))
        blocks.append("```\n")
    header = f"# {data['project']} {data.get('episode', '')} · {model}\n"
    return header + "\n".join(blocks)


def main() -> int:
    ap = argparse.ArgumentParser(description="分镜提示词编译器")
    ap.add_argument("mode", choices=["lint", "compile"])
    ap.add_argument("source")
    ap.add_argument("--model", default="all", choices=list(DISPATCH) + ["all"])
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    with open(args.source, encoding="utf-8") as f:
        data = json.load(f)

    problems = lint(data)
    if args.mode == "lint":
        if problems:
            print(f"发现 {len(problems)} 个问题：")
            for p in problems:
                print("  - " + p)
            return 1
        print("校验通过：0 个问题")
        return 0

    if problems:
        print(f"警告：存在 {len(problems)} 个问题，输出仍会生成，但请先修复：")
        for p in problems:
            print("  - " + p)
        print()

    models = list(DISPATCH) if args.model == "all" else [args.model]
    for m in models:
        text = build(data, m)
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            path = os.path.join(args.out, f"{data.get('episode', 'prompts')}_{m}.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            print(f"已写入 {path}")
        else:
            print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
