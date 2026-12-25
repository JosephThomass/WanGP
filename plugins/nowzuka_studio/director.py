"""Turns one idea into MiniMax H3 prompts and task settings. No Gradio, GPU or WanGP imports, so it can be tested alone."""
from __future__ import annotations

import json
import os
import random
import re
import threading
from pathlib import Path

FPS = 24
# H3 frame counts follow 107 + 17n. 362 frames (15.08 s) is the longest official length of one generation.
FRAMES = {5: 124, 10: 243, 15: 362}
LINKED_WINDOW = 141  # 5 s of new frames plus the 18-frame overlap, on the H3 frame grid
SHAPES = {"Vertical 9:16": "480x832", "Wide 16:9": "832x480"}
H3, WAN = "MiniMax H3: up to 15 seconds, with sound", "Wan 2.1: 5 seconds, no sound"
ENGINES = [H3, WAN]
BEST, QUICK = "Best (sharper, slower)", "Quick test"
QUALITIES = [BEST, QUICK]
WAN_ACCELERATOR = "https://huggingface.co/DeepBeepMeep/Wan2.1/resolve/main/loras_accelerators/Wan21_T2V_14B_lightx2v_cfg_step_distill_lora_rank32.safetensors"
LOOKS = ["Everyday", "Documentary", "Cinematic"]
MUSIC = {
    "No music": "N/A",
    "Upbeat": "An upbeat instrumental with crisp percussion that builds to a clean final hit.",
    "Cinematic": "A restrained cinematic instrumental, low strings rising to one clear final chord.",
    "Calm": "A soft, slow instrumental with gentle keys that fades under the last moment.",
}
HISTORY_LIMIT = 60

# Every look is live-action. Nothing here asks for animation, fantasy or impossible events.
REAL = ("Live-action footage of a real place, filmed with a real camera. Natural skin with pores and small imperfections, real fabric and "
        "worn materials, correct weight and physics, natural motion blur, true-to-life colour.")
STYLES = {
    "Everyday": [
        "phone video shot by someone who is there, natural exposure", "handheld mirrorless footage at 35mm, relaxed and unposed",
        "a simple eye-level shot at 28mm with everything in natural focus", "a candid 50mm shot from a few steps away",
        "travel-vlog footage with small natural hand movement",
    ],
    "Documentary": [
        "observational documentary footage at 35mm", "a long-lens 135mm shot that watches from a distance",
        "close documentary detail at 85mm, focused on hands and tools", "a steady wide establishing shot at 24mm with real activity around the subject",
        "news-feature footage with available light only",
    ],
    "Cinematic": [
        "cinema-camera footage at 50mm with shallow depth of field", "85mm portrait framing with a softly blurred background",
        "anamorphic-style framing at 40mm with gentle film grain", "macro detail at 100mm with a very thin plane of focus",
        "a slow-motion shot at 50mm that shows texture and movement clearly",
    ],
}
CAMERAS = [
    "a slow, steady push-in", "a smooth sideways tracking move", "a gentle quarter-circle around the subject", "a low angle that rises to eye level",
    "a handheld follow from just behind", "a slow pull-back that reveals the place", "a locked-off tripod shot with movement inside the frame",
    "a short tilt from the hands up to the face or main detail",
]
LIGHTS = [
    "low golden sun with long shadows", "soft overcast daylight", "blue-hour sky mixed with warm shop and window light",
    "sunlight through a window into a darker room", "wet evening street with reflected shop lights", "bright midday sun with crisp shadows",
    "pale early-morning light with light haze", "warm indoor bulbs at night", "dappled shade under trees",
]
HOOKS = [
    "the action is already under way in the first frame", "the first frame is a very close real detail of the main action",
    "someone or something passes close to the lens and clears the view", "everything is quiet except for one clear movement",
    "the subject starts the main action straight away",
]
TURNS = [
    "a closer view shows the skill or detail behind the action", "the pace lifts as the action reaches its busiest moment",
    "a small everyday interruption happens and is handled naturally", "someone nearby reacts in a natural, believable way",
    "the wider surroundings come into view and explain the moment", "the result of the action becomes clearly visible",
]
ENDINGS = [
    "the finished result, held steady for a beat", "a natural expression or small gesture after the action", "a wide view of the whole place with life going on",
    "a composition close to the first frame, so the clip loops well", "a close detail of the result with one last small movement",
]

_lock = threading.RLock()


def clean(text) -> str:
    """One line of plain text: no WanGP window commands, H3 markup or prompt-variation braces."""
    text = re.sub(r"\[\s*/[^\]]*\]|<[^>]*>", " ", str(text or ""))
    return re.sub(r"\s+", " ", re.sub(r"[{}<>|]", " ", text)).strip()


def _sentence(text: str) -> str:
    return text if text[-1:] in ".!?।" else text + "."


class Memory:
    """Recent directions and the saved series look, in one small JSON file."""

    def __init__(self, path):
        self.path = Path(path)

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        history = data.get("history")
        return {"history": [str(item) for item in history] if isinstance(history, list) else [], "look": str(data.get("look") or "")}

    def save(self, **changes) -> None:
        with _lock:
            data = {**self.load(), **changes}
            data["history"] = data["history"][-HISTORY_LIMIT:]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)


def _pick(options, history, rng):
    """An option not used yet, or else one of the least recently used half."""
    fresh = [option for option in options if option not in history]
    if not fresh:
        last_used = {option: len(history) - history[::-1].index(option) for option in options}
        fresh = sorted(options, key=last_used.get)[: max(1, len(options) // 2)]
    return rng.choice(fresh)


def choose_direction(realism, history, rng) -> dict:
    if realism not in LOOKS:
        raise ValueError("Choose Everyday, Documentary or Cinematic.")
    pools = {"style": STYLES[realism], "camera": CAMERAS, "light": LIGHTS, "hook": HOOKS, "turn": TURNS, "ending": ENDINGS}
    return {name: _pick(pool, history, rng) for name, pool in pools.items()}


def speech_warning(line) -> str:
    words, room = len(clean(line).split()), 10  # 0.4 s a word plus a second of margin, in the 5-second closing part
    return f"The spoken line has {words} words. About {room} fit in the closing part, so it may be cut off or rushed." if words > room else ""


def build_prompt(idea, direction, seconds, engine=H3, look="", line="", language="English", music="No music") -> str:
    idea, look, line = clean(idea), clean(look), clean(line)
    if not idea:
        raise ValueError("Write your idea first.")
    if seconds not in FRAMES:
        raise ValueError("Choose 5, 10 or 15 seconds.")
    if music not in MUSIC:
        raise ValueError("Unknown music choice.")
    style = f"{REAL} Shot as {direction['style']}. Lighting: {direction['light']}." + (f" Series look: {_sentence(look)}" if look else "")
    opening = f"{_sentence(idea)} Opening: {direction['hook']}. Camera: {direction['camera']}."
    turn = f"Then {direction['turn']}."
    if engine == WAN:
        if seconds != 5:
            raise ValueError("Wan 2.1 makes 5-second videos on this laptop. Choose MiniMax H3 for 10 or 15 seconds.")
        return f"{_sentence(idea)} {style} Camera: {direction['camera']}. {turn}"
    if engine != H3:
        raise ValueError("Unknown model.")
    speech = f" The main character, or an off-screen narrator if there is none, says clearly (S1) <d>[{clean(language) or 'English'}] {line}</d>" if line else ""
    keep = "Keep the same subject, face, clothes, colours and place."
    ending = f"The scene ends on {direction['ending']}.{speech}"
    sound = "overall_soundscape: Realistic location sound that matches each visible action and the place" + (", kept low under the voice." if line else ".")
    score = f"non_diegetic_music: {MUSIC[music]}"

    def block(shots):
        return "\n".join((f"integrated_multimodal_description: {shots}", sound, score))

    if seconds == 5:
        return block(f"[Shot 1] {style} {opening} {turn} {ending}")
    # 10 and 15 seconds are joined 5-second windows, which keeps the memory peak close to that of one 5-second clip.
    # The 18-frame overlap carries picture and sound across each join.
    follow = f"[Shot 1] Continue directly from <Picture 1>. {keep} {style} The scene is: {_sentence(idea)}"
    parts = [block(f"[Shot 1] {style} {opening}")]
    if seconds == 15:
        parts += [block(f"{follow} {turn}"), block(f"{follow} {ending}")]
    else:
        parts.append(block(f"{follow} {turn} {ending}"))
    commands = ["[/duration=5s]"] + ["[/duration=5s,/overlap=18]"] * (len(parts) - 1)
    anchor = "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n"
    return "\n\n".join(f"{command}{anchor if index else ''}{part}" for index, (command, part) in enumerate(zip(commands, parts)))


def write_script(memory: Memory, idea, realism, seconds, engine, look, line, language, music, rng=None) -> str:
    """One prompt with a fresh direction, remembered so that later videos avoid it."""
    with _lock:
        history = memory.load()["history"]
        direction = choose_direction(realism, history, rng or random.SystemRandom())
        script = build_prompt(idea, direction, seconds, engine, look, line, language, music)
        memory.save(history=history + list(direction.values()), look=clean(look))
    return script


def build_settings(prompt, seconds, engine, shape, quality) -> dict:
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("The script is empty.")
    if shape not in SHAPES or quality not in QUALITIES or engine not in ENGINES or seconds not in FRAMES:
        raise ValueError("Unknown choice.")
    settings = {"prompt": prompt, "multi_prompts_gen_type": "PW", "resolution": SHAPES[shape], "guidance_scale": 1, "guidance_phases": 1,
                "image_mode": 0, "seed": -1, "prompt_enhancer": ""}
    if engine == WAN:
        if seconds != 5 or "integrated_multimodal_description:" in prompt:
            raise ValueError("This script is for MiniMax H3. Press Write script again for Wan 2.1, at 5 seconds.")
        # The accelerator needs 4 steps and no guidance pass: 4 model passes instead of the default 60.
        return {**settings, "multi_prompts_gen_type": "FG", "model_type": "t2v", "video_length": 81, "num_inference_steps": 4, "flow_shift": 2,
                "activated_loras": [WAN_ACCELERATOR], "loras_multipliers": "1"}
    best = quality == BEST
    return {
        **settings, "model_type": "minimax_h3_fl2va_hyperflow", "video_length": FRAMES[seconds], "num_inference_steps": 8 if best else 6,
        "spatial_upsampling": "h3_vae*2" if best else "", "config": "text_encoder=distilled_4b",
        "sliding_window_size": LINKED_WINDOW if seconds > 5 else FRAMES[5], "sliding_window_overlap": 18 if seconds > 5 else 1,
    }
