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
MODELS = {
    "Lightest: HyperFlow 14B, 6 steps": ("minimax_h3_fl2va_hyperflow", 6),
    "More detail: H3 Pruned 20B, 8 steps": ("minimax_h3_fl2va_pruned_pdd", 8),
    "Quick draft: pi-H3 20B, 4 steps": ("minimax_h3_fl2va_pruned_pi_dwd_4step", 4),
}
ONE_TAKE = "One generation"
LINKED = "Linked 5-second parts (less memory)"
METHODS = [ONE_TAKE, LINKED]
LEVELS = ["Safe", "Creative", "Wild"]
MUSIC = {
    "No music": "N/A",
    "Upbeat": "An upbeat instrumental with crisp percussion that builds to a clean final hit.",
    "Cinematic": "A restrained cinematic instrumental, low strings rising to one clear final chord.",
    "Calm": "A soft, slow instrumental with gentle keys that fades under the last moment.",
}
HISTORY_LIMIT = 60

STYLES = {
    "Safe": [
        "photorealistic, natural colours, shallow depth of field",
        "clean documentary realism with true-to-life skin and materials",
        "polished commercial photography with crisp detail",
        "warm cinematic realism with soft film grain",
        "bright travel-film realism with rich but natural colour",
        "intimate handheld realism with a natural, unposed feeling",
    ],
    "Creative": [
        "handmade stop-motion with visible clay fingerprints and felt textures",
        "layered paper-cut animation with real shadows between the layers",
        "painterly 3D animation with visible brush strokes on every surface",
        "miniature diorama photography with tilt-shift focus",
        "retro-futurist film look with chrome, enamel and tungsten colour",
        "ink-and-wash animation where colour blooms into wet paper",
        "macro photography that turns tiny details into landscapes",
        "bold screen-print look with three flat inks and visible paper grain",
    ],
    "Wild": [
        "a world stitched entirely from embroidery thread, every movement pulling new stitches",
        "living stained glass, light passing through moving coloured panes",
        "a scene built from folded maps that crease and refold as it moves",
        "liquid-metal realism where surfaces ripple before they take shape",
        "bioluminescent deep-sea world where every object gives off its own light",
        "chalk drawing on dark slate that lifts off the surface into full 3D",
        "sculpted smoke that holds precise, detailed forms",
        "a mosaic of thousands of small moving tiles that settle into each image",
    ],
}
CAMERAS = {
    "Safe": [
        "a slow, steady push-in", "a smooth sideways tracking move", "a gentle half-circle around the subject",
        "a stable low angle that rises to eye level", "a handheld follow from just behind", "a slow pull-back that reveals the place",
    ],
    "Creative": [
        "a camera gliding at ground level between foreground objects", "a move that begins inside a reflection and turns to the real scene",
        "an overhead view that spirals down to eye level", "a long tracking move that passes behind objects and finds the subject changed",
        "an extreme close-up that pulls back in one unbroken move", "a camera attached to the moving object at the centre of the action",
    ],
    "Wild": [
        "a camera that falls upward as the horizon rotates", "a move that passes through a keyhole-sized gap into a vast space",
        "a camera that orbits while the background moves at a different speed", "a point of view that shrinks from human scale to the scale of dust",
        "a continuous dive through one surface after another", "a camera that follows a shadow instead of the thing casting it",
    ],
}
LIGHTS = [
    "low golden sun with long shadows", "soft overcast daylight", "blue-hour light mixed with warm windows",
    "one hard beam of light through dust", "wet night streets lit by coloured signs", "flickering firelight against deep shadow",
    "bright midday sun with crisp shadows", "pale dawn light through mist", "cool moonlight with one warm practical lamp",
    "light rippling up from water",
]
HOOKS = [
    "the action is already under way in the first frame", "the first frame is a striking close detail that is not yet explained",
    "a sudden movement enters from the edge of the frame", "everything is still except for one small moving thing",
    "the subject turns sharply toward something out of view", "an object lands in the centre of the frame",
]
TURNS = {
    "Safe": [
        "a small obstacle appears and is handled with confidence", "a closer view reveals the skill or detail behind the action",
        "the pace lifts as the action reaches its busiest moment", "a new element enters and changes the mood",
    ],
    "Creative": [
        "the setting is revealed to be a very different size than it seemed", "an everyday object nearby begins to react to the action",
        "the season changes around the subject in a few seconds", "the reflection does something slightly different from the subject",
        "the background quietly rearranges itself to help the subject", "colour spreads from the point of contact into a muted world",
    ],
    "Wild": [
        "gravity changes direction and the scene calmly adapts", "the ground opens like a page onto a second version of the place",
        "time runs backward for everything except the subject", "sound becomes visible and pushes objects aside",
        "the subject's shadow separates and takes over the action", "the sky lowers until it can be touched and reshaped",
    ],
}
ENDINGS = [
    "a clear final image that completes the idea, held still for a beat", "a last detail that makes the opening image mean something new",
    "a wide reveal of everything the action has changed", "a composition that matches the first frame, so the clip loops cleanly",
    "a quiet close-up on the result, with one last small movement",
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


def choose_direction(level, history, rng) -> dict:
    if level not in LEVELS:
        raise ValueError("Choose Safe, Creative or Wild.")
    pools = {"style": STYLES[level], "camera": CAMERAS[level], "light": LIGHTS, "hook": HOOKS, "turn": TURNS[level], "ending": ENDINGS}
    return {name: _pick(pool, history, rng) for name, pool in pools.items()}


def speech_warning(line) -> str:
    words, room = len(clean(line).split()), 10  # 0.4 s a word plus a second of margin, in the 5-second closing part
    return f"The spoken line has {words} words. About {room} fit in the closing part, so it may be cut off or rushed." if words > room else ""


def build_prompt(idea, direction, seconds, method=ONE_TAKE, look="", line="", language="English", music="No music") -> str:
    idea, look, line = clean(idea), clean(look), clean(line)
    if not idea:
        raise ValueError("Write your idea first.")
    if seconds not in FRAMES:
        raise ValueError("Choose 5, 10 or 15 seconds.")
    if music not in MUSIC:
        raise ValueError("Unknown music choice.")
    style = f"Visual style: {direction['style']}. Lighting: {direction['light']}." + (f" Series look: {_sentence(look)}" if look else "")
    speech = f" The main character, or an off-screen narrator if there is none, says clearly (S1) <d>[{clean(language) or 'English'}] {line}</d>" if line else ""
    keep = "Keep the same subject, clothes, colours and place."
    opening = f"{_sentence(idea)} Opening: {direction['hook']}. Camera: {direction['camera']}."
    turn = f"The action develops: {direction['turn']}."
    ending = f"The scene ends on {direction['ending']}.{speech}"
    sound = "overall_soundscape: Detailed natural sound that matches each visible action and the place" + (", kept low under the voice." if line else ".")
    score = f"non_diegetic_music: {MUSIC[music]}"

    def block(shots):
        return "\n".join((f"integrated_multimodal_description: {shots}", sound, score))

    if seconds == 5:
        return block(f"[Shot 1] {style} {opening} {turn} {ending}")
    if method == LINKED:
        # Each paragraph is its own window. The 18-frame overlap carries picture and sound across the join.
        follow = f"[Shot 1] Continue directly from <Picture 1>. {keep} {style} The scene is: {_sentence(idea)}"
        parts = [block(f"[Shot 1] {style} {opening}")]
        if seconds == 15:
            parts += [block(f"{follow} {turn}"), block(f"{follow} {ending}")]
        else:
            parts.append(block(f"{follow} {turn} {ending}"))
        commands = ["[/duration=5s]"] + ["[/duration=5s,/overlap=18]"] * (len(parts) - 1)
        anchor = "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n"
        return "\n\n".join(f"{command}{anchor if index else ''}{part}" for index, (command, part) in enumerate(zip(commands, parts)))
    if method != ONE_TAKE:
        raise ValueError("Unknown generation method.")
    if seconds == 10:
        return block(f"[Shot 1] {style} {opening} [Shot 2] At 00:05.000, cut to a new viewpoint. {keep} {turn} {ending}")
    return block(f"[Shot 1] {style} {opening} [Shot 2] At 00:05.000, cut to a new viewpoint. {keep} {turn} "
                 f"[Shot 3] At 00:10.000, cut to the closing view. {keep} {ending}")


def write_scripts(memory: Memory, idea, level, seconds, method, look, line, language, music, takes, rng=None) -> list[str]:
    """One prompt per take, each with a different direction, remembered so that later videos avoid it."""
    rng, scripts = rng or random.SystemRandom(), []
    with _lock:
        history = memory.load()["history"]
        for _ in range(max(1, min(4, int(takes)))):
            direction = choose_direction(level, history, rng)
            scripts.append(build_prompt(idea, direction, seconds, method, look, line, language, music))
            history = history + list(direction.values())
        memory.save(history=history, look=clean(look))
    return scripts


def build_settings(prompt, seconds, method, shape, model) -> dict:
    if not str(prompt or "").strip():
        raise ValueError("The script is empty.")
    try:
        (model_type, steps), resolution, frames = MODELS[model], SHAPES[shape], FRAMES[seconds]
    except KeyError as error:
        raise ValueError(f"Unknown choice: {error.args[0]}") from None
    linked = method == LINKED and seconds > 5
    return {
        "model_type": model_type, "prompt": str(prompt).strip(), "multi_prompts_gen_type": "PW", "resolution": resolution,
        "video_length": frames, "num_inference_steps": steps, "guidance_scale": 1, "guidance_phases": 1, "image_mode": 0, "seed": -1,
        "sliding_window_size": LINKED_WINDOW if linked else FRAMES[15], "sliding_window_overlap": 18 if linked else 1, "prompt_enhancer": "",
    }
