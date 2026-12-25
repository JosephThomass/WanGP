"""Turns one idea into voice and MiniMax H3 video settings. No Gradio, GPU or WanGP imports, so it can be tested alone."""
from __future__ import annotations

import json
import os
import random
import re
import threading
from pathlib import Path

FPS = 24
MIN_SECONDS, MAX_SECONDS = 5, 60
# Name: (finished size, working size, larger working size). Working sizes are multiples of 32 and are doubled while decoding.
FORMATS = {
    "Reel or Story 9:16": ((1080, 1920), "480x832", "736x1280"),
    "Feed post 4:5": ((1080, 1350), "640x800", "896x1120"),
    "Square post 1:1": ((1080, 1080), "640x640", "896x896"),
    "Wide 16:9": ((1920, 1080), "832x480", "1280x736"),
}
DRAFT, HIGH, ULTRA = "Draft: check the idea", "High clarity", "Ultra clarity (much slower)"
QUALITIES = [DRAFT, HIGH, ULTRA]
NARRATOR, ON_CAMERA, NO_VOICE = "Narrator", "Person on camera speaks", "No voice"
SPEAKERS = [NARRATOR, ON_CAMERA, NO_VOICE]
VOICES = {
    "Woman, warm": "female, young adult, moderate pitch", "Woman, deep": "female, middle-aged, low pitch",
    "Man, friendly": "male, young adult, moderate pitch", "Man, deep": "male, middle-aged, low pitch",
}
LANGUAGES = {"English (Indian accent)": ("english", ", indian accent"), "English (American accent)": ("english", ", american accent"),
             "English (British accent)": ("english", ", british accent"), "Hindi": ("hindi", ""), "Malayalam": ("auto", "")}
VOICE_SEED = 4242  # a fixed seed keeps the page's voice as steady as the model allows
VOICE_LEAD = 0.3  # seconds of quiet before the first word
MAX_SPEEDUP = 1.15
LINKED_WINDOW = 141  # 5 s of new frames plus the 18-frame overlap, on the H3 frame grid
LOOKS = ["Everyday", "Documentary", "Cinematic"]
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


def check_seconds(seconds) -> int:
    seconds = int(seconds)
    if not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise ValueError(f"Choose a length from {MIN_SECONDS} to {MAX_SECONDS} seconds.")
    return seconds


def part_count(seconds) -> int:
    return -(-check_seconds(seconds) // 5)


def frame_count(parts) -> int:
    """Frames of the joined parts, on the H3 grid (107 + 17n). The first gives 124 frames and the others 123."""
    frames = 124 + 123 * (parts - 1)
    return 107 + 17 * -(-(frames - 107) // 17)


def voice_settings(text, voice, language) -> dict:
    text = re.sub(r"(?i)speaker\s*\d+\s*:", " ", clean(text)).strip()
    if not text:
        raise ValueError("Write what the voice should say, or choose No voice.")
    if voice not in VOICES or language not in LANGUAGES:
        raise ValueError("Unknown voice or language.")
    mode, accent = LANGUAGES[language]
    return {"model_type": "omnivoice", "prompt": text, "alt_prompt": VOICES[voice] + accent, "model_mode": mode, "audio_prompt_type": "",
            "multi_prompts_gen_type": "FG", "num_inference_steps": 32, "duration_seconds": 0, "seed": VOICE_SEED, "prompt_enhancer": ""}


def voice_speed(voice_seconds, seconds) -> float:
    """How much faster the voice must play to fit, or an error that names the length it needs."""
    room = check_seconds(seconds) - VOICE_LEAD - 0.2
    speed = max(1.0, voice_seconds / room)
    if speed <= MAX_SPEEDUP:
        return speed
    needed = int(-(-(voice_seconds + VOICE_LEAD + 0.2) // 1))
    advice = f"Choose at least {needed} seconds or shorten the words." if needed <= MAX_SECONDS else "Shorten the words."
    raise ValueError(f"The voice takes {voice_seconds:.0f} seconds, but the video is {seconds} seconds. {advice}")


def split_scenes(idea) -> list[str]:
    return [scene for scene in map(clean, re.split(r"[\r\n]+", str(idea or ""))) if scene]


def build_prompt(idea, direction, seconds, speaker=NARRATOR, look="", rng=random) -> str:
    """One H3 prompt per 5-second part. Each line of the idea is a scene, and the scenes share the length evenly."""
    scenes, parts, look = split_scenes(idea), part_count(seconds), clean(look)
    if not scenes:
        raise ValueError("Write your idea first.")
    if len(scenes) > parts:
        raise ValueError(f"{len(scenes)} scenes need at least {len(scenes) * 5} seconds. Use fewer lines or a longer video.")
    if speaker not in SPEAKERS:
        raise ValueError("Unknown voice choice.")
    on_camera = speaker == ON_CAMERA
    style = f"{REAL} Shot as {direction['style']}. Lighting: {direction['light']}." + (f" Series look: {_sentence(look)}" if look else "")
    if on_camera:
        voice = " The main person faces the camera and is visibly speaking with natural lip movements synchronized, relaxed expression and small natural gestures."
        sound = "overall_soundscape: One clear speaking voice, close and clean."
    else:
        voice = " Nobody speaks. Lips stay closed or in natural silent movement."
        sound = "overall_soundscape: Realistic location sound that matches each visible action and the place. No voices, no narration."
    anchor = "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n"
    cameras, blocks, previous, run = [direction["camera"]], [], None, 0
    for index in range(parts):
        scene_index = index * len(scenes) // parts
        # A hard cut every 15 seconds stops small errors building up through the joins. A person speaking stays in one take.
        cut = index > 0 and (scene_index != previous or run == 3 and not on_camera)
        if index == 0 or cut:
            run = 0
            if cut:
                cameras.append(rng.choice([camera for camera in CAMERAS if camera != cameras[-1]]))
        scene, camera = _sentence(scenes[scene_index]), cameras[-1]
        if index == 0:
            command, text = "[/duration=5s]", f"[Shot 1] {style} {scene} Opening: {direction['hook']}. Camera: {camera}."
        elif cut:
            command, text = "[/duration=5s,/new_shot]", f"[Shot 1] {style} {scene} Keep the same main subject, face and clothes as described. Camera: {camera}."
        else:
            command = "[/duration=5s,/overlap=18]" + anchor
            text = f"[Shot 1] Continue directly from <Picture 1>. Keep the same subject, face, clothes, colours and place. {style} The scene is: {scene}"
        if index == parts - 1:
            text += f" The scene ends on {direction['ending']}."
        elif index > 0 or parts == 1:
            text += f" Then {TURNS[(TURNS.index(direction['turn']) + index - 1) % len(TURNS)]}."
        blocks.append("\n".join((f"{command}integrated_multimodal_description: {text}{voice}", sound, "non_diegetic_music: N/A")))
        previous, run = scene_index, run + 1
    return "\n\n".join(blocks)


def write_script(memory: Memory, idea, realism, seconds, speaker, look, rng=None) -> str:
    """A prompt with a fresh direction, remembered so that later videos avoid it."""
    rng = rng or random.SystemRandom()
    with _lock:
        history = memory.load()["history"]
        direction = choose_direction(realism, history, rng)
        script = build_prompt(idea, direction, seconds, speaker, look, rng)
        memory.save(history=history + list(direction.values()), look=clean(look))
    return script


def video_settings(script, seconds, shape, quality, voice_path=None) -> dict:
    """voice_path is given only for a person speaking on camera: H3 then draws the lips to that recording."""
    script, parts = str(script or "").strip(), part_count(seconds)
    if shape not in FORMATS or quality not in QUALITIES:
        raise ValueError("Unknown choice.")
    found = len(re.findall(r"integrated_multimodal_description:", script))
    if found != parts or len(re.split(r"\n\s*\n", script)) != parts:
        raise ValueError(f"The script has {found} parts, but {seconds} seconds needs {parts}. Press Write script again.")
    settings = {
        "model_type": "minimax_h3_fl2va_hyperflow", "prompt": script, "multi_prompts_gen_type": "PW", "resolution": FORMATS[shape][2 if quality == ULTRA else 1],
        "video_length": frame_count(parts), "num_inference_steps": 6 if quality == DRAFT else 8, "guidance_scale": 1, "guidance_phases": 1, "image_mode": 0,
        "seed": -1, "prompt_enhancer": "", "config": "text_encoder=distilled_4b", "spatial_upsampling": "" if quality == DRAFT else "h3_vae*2",
        "sliding_window_size": LINKED_WINDOW if parts > 1 else 124, "sliding_window_overlap": 18 if parts > 1 else 1, "audio_prompt_type": "",
    }
    if voice_path:
        settings.update(audio_prompt_type="AS", audio_guide=str(voice_path))
    return settings
