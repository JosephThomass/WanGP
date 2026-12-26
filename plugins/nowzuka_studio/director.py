"""Turns one idea into voice and MiniMax H3 video settings. No Gradio, GPU or WanGP imports, so it can be tested alone."""
from __future__ import annotations

import json
import os
import random
import re
import threading
from pathlib import Path

from . import learning

FPS = 24
MIN_SECONDS, MAX_SECONDS = 5, 60
# Name: (1080p size, working size, larger working size). Working sizes are multiples of 32.
FORMATS = {
    "Reel or Story 9:16": ((1080, 1920), "480x832", "736x1280"),
    "Post 4:5": ((1080, 1350), "640x800", "896x1120"),
    "Square 1:1": ((1080, 1080), "640x640", "896x896"),
}
H3, WAN_SMALL, WAN_LARGE = "MiniMax H3: lip sync, sounds, extend and fix", "Wan small: fast drafts", "Wan large: most real, slow"
MODELS = [WAN_LARGE, WAN_SMALL, H3]
WAN_ACCELERATOR = "https://huggingface.co/DeepBeepMeep/Wan2.1/resolve/main/loras_accelerators/Wan21_T2V_14B_lightx2v_cfg_step_distill_lora_rank32.safetensors"
H3_FILE = "MiniMax-H3-FL2VA-HyperFlow-Flash-14B_int8_convrot.safetensors"
P720, P1080, ULTRA = "720p: faster", "1080p", "1080p Ultra: best faces, slowest"
CLARITY = [P720, P1080, ULTRA]
DETAIL = {"Fast": 4, "Balanced": 6, "Best": 8}
SHARPEN = {"Off": 0.0, "Light": 0.4, "Strong": 0.9}
MATCH = "Match the scene"
SOUNDS = {
    MATCH: "realistic location sound that matches each visible action and the place", "Rain": "steady natural rain", "Thunder": "distant rolling thunder",
    "Wind": "soft wind", "Sea waves": "sea waves on a shore", "Birds": "birds calling", "Street traffic": "street traffic with a few horns",
    "Market crowd": "a busy market crowd with no clear words", "Cafe": "cafe cups and low background chatter with no clear words",
    "Cooking": "sizzling and kitchen sounds", "Footsteps": "clear footsteps", "Temple bells": "temple bells", "Applause": "applause",
}
MUSIC = {
    "No music": "N/A", "Soft piano": "a slow, soft solo piano", "Upbeat": "an upbeat modern instrumental with crisp percussion",
    "Cinematic": "restrained cinematic strings that slowly rise", "Christmas, warm": "warm gentle Christmas instrumental with soft sleigh bells, celesta, acoustic guitar and light strings, 90 BPM, joyful and tender", "Indian flute and tabla": "a gentle bansuri flute with light tabla",
}
NARRATOR, ON_CAMERA, NO_VOICE = "Narrator", "Person on camera speaks", "No voice"
SPEAKERS = [NARRATOR, ON_CAMERA, NO_VOICE]
VOICES = {
    "Woman, warm": "female, young adult, moderate pitch", "Woman, deep": "female, middle-aged, low pitch",
    "Man, friendly": "male, young adult, moderate pitch", "Man, deep": "male, middle-aged, low pitch",
}
LANGUAGES = {"English": ("english", ", indian accent"), "Hindi": ("hindi", ""), "Malayalam": ("auto", "")}
VOICE_SEED = 4242  # a fixed seed keeps the page's voice as steady as the model allows
VOICE_LEAD = 0.3  # seconds of quiet before the first word
LIP_DELAY = 0.02  # the redrawn mouth closes this much after the "m" sounds, measured on finished videos
SPEAKER_LEAD = 0.2  # a person on camera starts almost at once, because the filmed mouth moves from the first frame
MAX_SLOWDOWN = 0.88
MAX_SPEEDUP = 1.15
LINKED_WINDOW = 141  # 5 s of new frames plus the 18-frame overlap, on the H3 frame grid
TAIL_FRAMES = 48  # the end of a video that is shown to H3 when it is extended
MAX_EXTENSION = 30
MAX_FIX_FRAMES = 120
FIX_STRENGTH = {"A little": 0.5, "Medium": 0.75, "Completely": 1.0}
HISTORY_LIMIT = 60

# Every look is live-action. Nothing here asks for animation, fantasy or impossible events.
REAL = ("Live-action footage of a real place, filmed with a real camera. Natural skin with pores and small imperfections, real fabric and "
        "worn materials, correct weight and physics, natural motion blur, true-to-life colour.")
STYLES = [
    "phone video shot by someone who is there, natural exposure",
    "handheld mirrorless footage at 35mm, relaxed and unposed",
    "a simple eye-level shot at 28mm with everything in natural focus",
    "a candid 50mm shot from a few steps away",
    "travel-vlog footage with small natural hand movement",
    "observational documentary footage at 35mm",
    "a long-lens 135mm shot that watches from a distance",
    "close documentary detail at 85mm, focused on hands and tools",
    "a steady wide establishing shot at 24mm with real activity around the subject",
    "news-feature footage with available light only",
    "cinema-camera footage at 50mm with shallow depth of field",
    "85mm portrait framing with a softly blurred background",
    "anamorphic-style framing at 40mm with gentle film grain",
    "macro detail at 100mm with a very thin plane of focus",
    "a slow-motion shot at 50mm that shows texture and movement clearly",
]
# Wan looks most real as plain phone and documentary footage: polished lighting, thin focus and big camera moves give it away.
WAN_REAL = ("Ordinary live-action footage of a real place, recorded on a phone. Soft natural skin, plain fabric, gentle focus, natural motion blur, "
            "muted true-to-life colour.")
# Framing: (what Wan is told, whether it shows a person)
FRAMING = {
    "Person, close": ("Filmed close, from the waist up, with the main person large in the frame, in sharp focus and in view from start to finish.", True),
    "Person, full view": ("Filmed from a few steps away, with the main person in view from head to toe, in sharp focus, from start to finish.", True),
    "Place or object": ("The place or object fills the frame in sharp focus. No people in view.", False),
}
WAN_STYLES = STYLES[:6]
CAMERAS = [
    "a slow, steady push-in", "a smooth sideways tracking move", "a gentle quarter-circle around the subject", "a low angle that rises to eye level",
    "a handheld follow from just behind", "a slow pull-back that reveals the place", "a locked-off tripod shot with movement inside the frame",
    "a short tilt from the hands up to the face or main detail",
]
WAN_CAMERAS = ["a handheld shot that stays almost still, with tiny natural hand movement", "a locked-off tripod shot with movement inside the frame", "a slow, short push-in"]
LIGHTS = [
    "low golden sun with long shadows", "soft overcast daylight", "blue-hour sky mixed with warm shop and window light",
    "sunlight through a window into a darker room", "wet evening street with reflected shop lights", "bright midday sun with crisp shadows",
    "pale early-morning light with light haze", "warm indoor bulbs at night", "dappled shade under trees",
]
WAN_LIGHTS = ["soft overcast daylight", "ordinary flat midday light", "open shade on a bright day", "plain early-morning light", "bright daylight with a thin layer of cloud"]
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
    """Recent directions, ratings and rules, in one small JSON file."""

    def __init__(self, path):
        self.path = Path(path)

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        history, ratings, characters = data.get("history"), data.get("ratings"), data.get("characters")
        return {"history": [str(item) for item in history] if isinstance(history, list) else [], "rules": str(data.get("rules") or ""),
                "ratings": [item for item in ratings if isinstance(item, dict)] if isinstance(ratings, list) else [],
                "characters": [item for item in characters if isinstance(item, dict) and item.get("name") and item.get("look")] if isinstance(characters, list) else []}

    def save(self, **changes) -> None:
        with _lock:
            data = {**self.load(), **changes}
            data["history"] = data["history"][-HISTORY_LIMIT:]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)


def _pick(options, history, rng, scores):
    """An option not used lately, more likely when it was rated well. Once all were used, one of the least recently used half."""
    fresh = [option for option in options if option not in history]
    if not fresh:
        last_used = {option: len(history) - history[::-1].index(option) for option in options}
        fresh = sorted(options, key=last_used.get)[: max(1, len(options) // 2)]
    return rng.choices(fresh, weights=[scores.get(option, 0.5) ** 2 for option in fresh])[0]


def choose_direction(history, rng, scores=None, wan=False) -> dict:
    pools = {"style": WAN_STYLES if wan else STYLES, "camera": WAN_CAMERAS if wan else CAMERAS, "light": WAN_LIGHTS if wan else LIGHTS, "hook": HOOKS, "turn": TURNS, "ending": ENDINGS}
    return {name: _pick(pool, history, rng, scores or {}) for name, pool in pools.items()}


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


def voice_settings(text, voice, language, seconds=0) -> dict:
    """seconds: the length the words should take. The voice then speaks slower or faster by itself, which sounds natural where stretching a recording does not."""
    text = re.sub(r"(?i)speaker\s*\d+\s*:", " ", clean(text)).strip()
    if not text:
        raise ValueError("Write what the voice should say, or choose No voice.")
    if voice not in VOICES or language not in LANGUAGES:
        raise ValueError("Unknown voice or language.")
    mode, accent = LANGUAGES[language]
    return {"model_type": "omnivoice", "prompt": text, "alt_prompt": VOICES[voice] + accent, "model_mode": mode, "audio_prompt_type": "",
            "multi_prompts_gen_type": "FG", "num_inference_steps": 48, "duration_seconds": round(seconds, 2), "seed": VOICE_SEED, "prompt_enhancer": "",
            "custom_settings": {"adjust_speed_to_max_duration": "Yes" if seconds else "No"}}


def calm_length(voice_seconds, seconds, on_camera=False) -> float:
    """How long the words should take in a video of this length, or 0 when the first recording is already right. The voice model hurries, so spare time goes to a calmer pace."""
    lead = SPEAKER_LEAD if on_camera else VOICE_LEAD
    room = seconds - lead - 0.35
    target = min(room, voice_seconds * (1.4 if on_camera else 1.2))
    if voice_seconds > room * MAX_SPEEDUP or abs(target - voice_seconds) < 0.15:
        return 0
    return target


def silent_seconds(voice_seconds, seconds, speed) -> float:
    """How long a person on camera would move their lips after the last word."""
    return max(0.0, seconds - SPEAKER_LEAD - voice_seconds / speed)


def voice_speed(voice_seconds, seconds, on_camera=False) -> float:
    """How much faster the voice must play to fit, or an error that names the length it needs. On camera a short line is slowed a little to fill the shot."""
    room = check_seconds(seconds) - VOICE_LEAD - 0.2
    speed = max(MAX_SLOWDOWN if on_camera else 1.0, voice_seconds / room)
    if speed <= MAX_SPEEDUP:
        return speed
    needed = int(-(-(voice_seconds + VOICE_LEAD + 0.2) // 1))
    advice = f"Choose at least {needed} seconds or shorten the words." if needed <= MAX_SECONDS else "Shorten the words."
    raise ValueError(f"The voice takes {voice_seconds:.0f} seconds, but the video is {seconds} seconds. {advice}")


def split_scenes(idea) -> list[str]:
    return [scene for scene in map(clean, re.split(r"[\r\n]+", str(idea or ""))) if scene]


def sound_lines(speaker, sounds, music) -> str:
    if speaker == ON_CAMERA:  # H3 follows the recorded voice, which becomes the soundtrack
        return "overall_soundscape: One clear speaking voice, close and clean.\nnon_diegetic_music: N/A"
    if music not in MUSIC or any(sound not in SOUNDS for sound in sounds):
        raise ValueError("Unknown sound.")
    chosen = "; ".join(SOUNDS[sound] for sound in sounds)
    return f"overall_soundscape: {_sentence(chosen.capitalize()) + ' No voices, no narration.' if chosen else 'N/A'}\nnon_diegetic_music: {MUSIC[music]}"


def build_prompt(idea, direction, seconds, speaker=NARRATOR, sounds=(MATCH,), music="No music", extend=False, rng=random, rules="") -> str:
    """One H3 prompt per 5-second part. Each line of the idea is a scene, and the scenes share the length evenly.
    extend: the first part continues the end of an existing video instead of opening a new one."""
    scenes, parts = split_scenes(idea), part_count(seconds)
    if not scenes:
        raise ValueError("Write what happens next." if extend else "Write what the video shows.")
    if len(scenes) > parts:
        raise ValueError(f"{len(scenes)} scenes need at least {len(scenes) * 5} seconds. Use fewer lines or a longer video.")
    if speaker not in SPEAKERS:
        raise ValueError("Unknown voice choice.")
    on_camera, sound = speaker == ON_CAMERA, sound_lines(speaker, sounds, music)
    # An extension keeps the look it finds in the source, so it gets no lens or light of its own.
    style = REAL if extend else f"{REAL} Shot as {direction['style']}. Lighting: {direction['light']}."
    style += f" {_sentence(clean(rules))}" if clean(rules) else ""
    voice = (" The main person faces the camera and is visibly speaking with natural lip movements synchronized, relaxed expression and small natural gestures."
             if on_camera else " Nobody speaks. Lips stay closed or in natural silent movement.")
    anchor = "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n"
    camera, blocks, previous, run = direction["camera"], [], None, 0
    for index in range(parts):
        scene_index = index * len(scenes) // parts
        # A hard cut every 15 seconds stops small errors building up through the joins. A person speaking stays in one take.
        cut = index > 0 and (scene_index != previous or run == 3 and not on_camera)
        if cut:
            run, camera = 0, rng.choice([other for other in CAMERAS if other != camera])
        scene = _sentence(scenes[scene_index])
        if index == 0 and not extend:
            command, text = "[/duration=5s]", f"[Shot 1] {style} {scene} Opening: {direction['hook']}. Camera: {camera}."
        elif cut:
            command, text = "[/duration=5s,/new_shot]", f"[Shot 1] {style} {scene} Keep the same main subject, face and clothes as described. Camera: {camera}."
        else:
            command = "[/duration=5s,/overlap=18]" + anchor
            text = f"[Shot 1] Continue directly from <Picture 1>. Keep the same subject, face, clothes, colours, light and place. {style} The scene is: {scene}"
        if index == parts - 1:
            text += f" The scene ends on {direction['ending']}."
        elif index > 0:
            text += f" Then {TURNS[(TURNS.index(direction['turn']) + index - 1) % len(TURNS)]}."
        blocks.append(f"{command}integrated_multimodal_description: {text}{voice}\n{sound}")
        previous, run = scene_index, run + 1
    return "\n\n".join(blocks)


def write_script(memory: Memory, idea, seconds, speaker, sounds, music, extend=False, rng=None) -> tuple[str, dict]:
    """The prompt and the direction behind it. Later videos avoid the direction for a while, and ratings make its parts more or less likely."""
    rng = rng or random.SystemRandom()
    with _lock:
        saved = memory.load()
        direction = choose_direction(saved["history"], rng, learning.scores(saved["ratings"]))
        script = build_prompt(idea, direction, seconds, speaker, sounds, music, extend, rng, saved["rules"])
        memory.save(history=saved["history"] + list(direction.values()))
    return script, direction


def missing(idea, speaker, words) -> tuple[bool, bool]:
    """What to ask before making a video: whether the idea is too thin, and whether the voice has nothing to say."""
    return len(clean(idea).split()) < 6, speaker != NO_VOICE and not clean(words)


def with_answers(idea, who, where, action) -> str:
    """Put the answers into the idea's first scene."""
    scenes, answers = split_scenes(idea), [clean(who), clean(action), f"Place: {clean(where)}" if clean(where) else ""]
    first = " ".join(_sentence(part) for part in [scenes[0] if scenes else "", *answers] if part)
    return "\n".join([first, *scenes[1:]])


def finished_size(shape, clarity) -> tuple[int, int]:
    if shape not in FORMATS or clarity not in CLARITY:
        raise ValueError("Unknown choice.")
    width, height = FORMATS[shape][0]
    return (width * 2 // 3, height * 2 // 3) if clarity == P720 else (width, height)


def nearest_format(width, height) -> str:
    return min(FORMATS, key=lambda name: abs(width / height - FORMATS[name][0][0] / FORMATS[name][0][1]))


def video_settings(script, seconds, shape, clarity, detail, voice_path=None, source=None) -> dict:
    """voice_path: only for a person speaking on camera, H3 draws the lips to it. source: TAIL_FRAMES frames to continue from."""
    parts = part_count(seconds)
    if shape not in FORMATS or clarity not in CLARITY or detail not in DETAIL:
        raise ValueError("Unknown choice.")
    settings = {
        "model_type": "minimax_h3_fl2va_hyperflow", "prompt": script, "multi_prompts_gen_type": "PW", "resolution": FORMATS[shape][2 if clarity == ULTRA else 1],
        "video_length": frame_count(parts), "num_inference_steps": DETAIL[detail], "guidance_scale": 1, "guidance_phases": 1, "image_mode": 0,
        "seed": -1, "prompt_enhancer": "", "config": "text_encoder=distilled_4b", "spatial_upsampling": "" if clarity == P720 else "h3_vae*2",
        "sliding_window_size": LINKED_WINDOW if parts > 1 or source else 124, "sliding_window_overlap": 18 if parts > 1 or source else 1, "audio_prompt_type": "",
    }
    if voice_path:
        settings.update(audio_prompt_type="AS", audio_guide=str(voice_path))
    if source:
        settings.update(image_prompt_type="V", video_source=str(source), video_length=frame_count(parts) + 17 * 3)
    return settings


def fix_section(first, last, total) -> tuple[int, int]:
    """Start and length of the section H3 sees to redraw frames first to last (0-based): the part with as much around it as fits."""
    wanted = last - first + 1
    if wanted > MAX_FIX_FRAMES:
        raise ValueError(f"Fix at most {MAX_FIX_FRAMES // FPS} seconds at a time. Choose a shorter part.")
    lengths = [length for length in (107, 124, 141) if length <= total]
    if not lengths:
        raise ValueError("The video must last at least 4.5 seconds to fix a part of it.")
    length = next((length for length in lengths if length >= wanted + 24), lengths[-1])
    if wanted > length:
        raise ValueError("This part is too long for the length of the video. Choose a shorter part.")
    return max(0, min(first - (length - wanted) // 2, total - length)), length


def fix_settings(prompt, frames, shape, detail, change, guide, mask, sharp, lips) -> dict:
    """Redraw the white area of mask in guide. lips: the guide's own sound drives the mouth."""
    prompt = clean(prompt)
    if not prompt:
        raise ValueError("Write how this part should look.")
    if change not in FIX_STRENGTH or detail not in DETAIL:
        raise ValueError("Unknown choice.")
    voice = " The person is visibly speaking with natural lip movements synchronized." if lips else ""
    text = f"[Shot 1] {REAL} {_sentence(prompt)} Movement flows naturally from the frames before and into the frames after. Everything else stays the same.{voice}"
    return {
        "model_type": "minimax_h3_fl2va_hyperflow", "prompt": f"integrated_multimodal_description: {text}\noverall_soundscape: N/A\nnon_diegetic_music: N/A",
        "multi_prompts_gen_type": "PW", "resolution": FORMATS[shape][1], "video_length": frames, "num_inference_steps": DETAIL[detail], "guidance_scale": 1,
        "guidance_phases": 1, "image_mode": 0, "seed": -1, "prompt_enhancer": "", "config": "text_encoder=distilled_4b", "spatial_upsampling": "h3_vae*2" if sharp else "",
        "sliding_window_size": max(124, frames), "sliding_window_overlap": 1, "video_prompt_type": "GVA", "video_guide": str(guide), "video_mask": str(mask),
        "denoising_strength": FIX_STRENGTH[change], "masking_strength": 1.0, "mask_expand": 0, "audio_prompt_type": "KS" if lips else "",
    }


def with_person(idea, person) -> str:
    """The same description of the main person in every scene: the model draws each shot alone and only knows what its own prompt says."""
    person = clean(person)
    return "\n".join(f"{_sentence(person)} {scene}" for scene in split_scenes(idea)) if person else idea


def wan_prompts(idea, direction, seconds, rules="", rng=random, speaks=False, framing="Person, close") -> list[str]:
    """One plain prompt for each 5-second clip. Wan cannot continue a clip, so each one is its own shot of the scene."""
    scenes, parts = split_scenes(idea), part_count(seconds)
    if not scenes:
        raise ValueError("Write what the video shows.")
    if len(scenes) > parts:
        raise ValueError(f"{len(scenes)} scenes need at least {len(scenes) * 5} seconds. Use fewer lines or a longer video.")
    if framing not in FRAMING:
        raise ValueError("Unknown framing.")
    distance, people = FRAMING[framing]
    if speaks and not people:
        raise ValueError("A person can only speak when one is in view. Choose a Person framing on the Story tab.")
    face = " The person is in the middle of talking to the camera without pause, warm and lively, like a friend on a video call. The mouth opens wide and closes with every word, the jaw moves, teeth and tongue show, the eyebrows and head move a little." if speaks else " Calm, relaxed face with a natural expression." if people else ""
    look = WAN_REAL if people else WAN_REAL.replace("Soft natural skin, plain fabric, gentle focus", "Plain, worn materials")
    camera, prompts = direction["camera"], []
    for index in range(parts):
        if index:
            camera = rng.choice([other for other in WAN_CAMERAS if other != camera])
        # One simple action: extra story beats make Wan invent objects. Without the second sentence it often shows only hands.
        prompts.append(f"{_sentence(scenes[index * len(scenes) // parts])} {distance}{face} The camera makes {camera}. {_sentence(direction['light'].capitalize())} "
                       f"{_sentence(direction['style'].capitalize())} {look}" + (f" {_sentence(clean(rules))}" if clean(rules) else ""))
    return prompts


def write_wan_scripts(memory: Memory, idea, seconds, rng=None, speaks=False, framing="Person, close") -> tuple[list[str], dict]:
    rng = rng or random.SystemRandom()
    with _lock:
        saved = memory.load()
        direction = choose_direction(saved["history"], rng, learning.scores(saved["ratings"]), wan=True)
        prompts = wan_prompts(idea, direction, seconds, saved["rules"], rng, speaks, framing)
        memory.save(history=saved["history"] + list(direction.values()))
    return prompts, direction


def wan_settings(prompt, model, shape, clarity, detail, seed=-1) -> dict:
    """81 frames at 16 a second: just over 5 seconds. Shots of one video share a seed, which keeps their people and light alike."""
    if model not in (WAN_SMALL, WAN_LARGE) or shape not in FORMATS or clarity not in CLARITY or detail not in DETAIL:
        raise ValueError("Unknown choice.")
    settings = {"prompt": prompt, "multi_prompts_gen_type": "FG", "resolution": FORMATS[shape][2 if clarity == ULTRA and model == WAN_LARGE else 1], "video_length": 81, "guidance_phases": 1, "image_mode": 0, "seed": seed,
                "prompt_enhancer": "", "sample_solver": "unipc", "spatial_upsampling": ""}  # WanGP's Wan upscaling decoder is for pictures only, so 1080p is enlarged while finishing
    if model == WAN_LARGE:  # its accelerator was trained for exactly 4 LCM steps without guidance. Other solvers or more steps carve lines into skin and cloth.
        return {**settings, "model_type": "t2v", "num_inference_steps": 4, "sample_solver": "lcm", "guidance_scale": 1, "flow_shift": 5, "activated_loras": [WAN_ACCELERATOR], "loras_multipliers": "1"}
    return {**settings, "model_type": "t2v_1.3B", "num_inference_steps": {"Fast": 16, "Balanced": 24, "Best": 30}[detail], "guidance_scale": 5, "flow_shift": 5,
            "activated_loras": [], "loras_multipliers": "",
            "negative_prompt": "cartoon, animation, painting, plastic skin, extra fingers, deformed hands, distorted face, text, watermark, blurry, static image, cinematic lighting, dramatic lighting, "
                               "oversaturated, glossy, 3d render, airbrushed, objects appearing, objects changing shape"}


NO_CHARACTER = "No saved character"
LOOK_COUNT = 4


def look_settings(look, shape, seed) -> dict:
    """One still portrait from Wan large, to choose how a character looks before any video is made."""
    look = clean(look)
    if len(look.split()) < 6:
        raise ValueError("Describe the character first: age, hair, face, clothes and one thing nobody else has.")
    distance = FRAMING["Person, close"][0].replace("Filmed close", "Photographed close").replace(" from start to finish", "")
    prompt = f"{_sentence(look)} {distance} Looking into the camera with bright, curious eyes. {WAN_REAL}"
    return {**wan_settings(prompt, WAN_LARGE, shape, ULTRA, "Balanced", seed), "image_mode": 1, "batch_size": 1}


def save_character(memory: Memory, name, look, seed, voice, language, picture="") -> list[str]:
    """Save a character under a name, or replace the one that has it. Returns all names."""
    name, look = clean(name), clean(look)
    if not name or name == NO_CHARACTER:
        raise ValueError("Give the character a name.")
    if len(look.split()) < 6:
        raise ValueError("Describe how the character looks.")
    with _lock:
        others = [item for item in memory.load()["characters"] if item["name"] != name]
        memory.save(characters=others + [{"name": name, "look": look, "seed": int(seed), "voice": voice, "language": language, "picture": str(picture or "")}])
    return character_names(memory)


def character_names(memory: Memory) -> list[str]:
    return [NO_CHARACTER] + [item["name"] for item in memory.load()["characters"]]


def find_character(memory: Memory, name) -> dict | None:
    return next((item for item in memory.load()["characters"] if item["name"] == name), None)


def sound_tasks(idea, seconds, sounds, music) -> list[dict]:
    """Separate sound for a silent video: one effects track for each scene (one in all when it does not follow the scene), then the music.
    Each is made longer than needed, because generated sound dies away before its end. The extra is cut off."""
    if music not in MUSIC or any(sound not in SOUNDS for sound in sounds):
        raise ValueError("Unknown sound.")
    seconds, tasks = check_seconds(seconds), []
    base = {"audio_prompt_type": "", "multi_prompts_gen_type": "FG", "num_inference_steps": 8, "guidance_scale": 1, "sample_solver": "pingpong", "seed": -1, "prompt_enhancer": "",
            "negative_prompt": "poor quality, distorted, noisy, speech, talking, singing"}
    if sounds:
        extra = "; ".join(SOUNDS[sound] for sound in sounds if sound != MATCH)
        scenes = split_scenes(idea) if MATCH in sounds else [""]
        if not scenes:
            raise ValueError("Describe the video on the Story tab so the sound can match it, or untick Match the scene.")
        parts = part_count(seconds)
        scenes = scenes[:parts]
        starts = [next(index for index in range(parts) if index * len(scenes) // parts == number) * 5 for number in range(len(scenes))] + [seconds]
        for scene, start, end in zip(scenes, starts, starts[1:]):
            heard = " ".join(_sentence(part) for part in (f"Realistic location recording, close and natural: {scene}" if scene else "", extra.capitalize()) if part)
            tasks.append({"kind": "effects", "seconds": end - start, "settings": {**base, "model_type": "stable_audio3_small_sfx", "duration_seconds": end - start + 3,
                          "prompt": f"TrackType: SFX, {heard} No music, no voices."}})
    if music != "No music":
        tasks.append({"kind": "music", "seconds": seconds, "settings": {**base, "model_type": "stable_audio3_small", "duration_seconds": seconds + 10,
                      "prompt": f"TrackType: Music, VocalType: Instrumental, {MUSIC[music]}, clean recording"}})
    return tasks


# How strongly the voice may reshape the face: (noise, audio guidance). More also means the face may differ more from the original.
LIPS = {"Natural": (0.8, 4.0), "Strong": (0.9, 6.0), "Strongest": (0.95, 7.0)}


def lip_settings(video) -> dict:
    """Redraw the largest face so that its mouth says what the soundtrack says. The soundtrack should hold only the voice."""
    return {"mode": "edit_postprocessing", "prompt": "Lip sync", "image_mode": 0, "video_source": str(video), "spatial_upsampling": "taomatefvsr", "temporal_upsampling": "",
            "temporal_postprocessing_parameters": {}, "postprocessing_reference_images": [], "film_grain_intensity": 0, "film_grain_saturation": 0.5, "postprocess_audio": "",
            "repeat_generation": 1, "batch_size": 1, "seed": VOICE_SEED,
            "spatial_postprocessing_parameters": {"face_count": 1, "face_strength": 1.0, "follow_audio": "largest"}}
