"""The look of the tab: its stylesheet and the duration strip."""
from __future__ import annotations

from html import escape
from pathlib import Path

from . import director


def stylesheet() -> str:
    return f"<style>{Path(__file__).with_name('style.css').read_text(encoding='utf-8')}</style>"


def clock(seconds) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def strip(seconds, idea, extend=False) -> str:
    """The video laid out in time: one block for each scene, on a scale marked every 5 seconds."""
    seconds = min(director.MAX_SECONDS, max(director.MIN_SECONDS, int(seconds or 0)))
    scenes, parts = director.split_scenes(idea) or [""], director.part_count(seconds)
    full = director.MAX_EXTENSION if extend else director.MAX_SECONDS
    problem = f'<p class="nz-note">{len(scenes)} scenes need at least {len(scenes) * 5} seconds.</p>' if len(scenes) > parts else ""
    shown = scenes[:parts]
    # the same split as build_prompt, cut to the chosen length
    starts = [next(index for index in range(parts) if index * len(shown) // parts == number) * 5 for number in range(len(shown))] + [seconds]
    blocks = "".join(f'<span class="nz-scene" style="flex:{end - start} 1 0" title="{escape(scene)}"><b>{number}</b> {escape(scene) or "Your first scene"}</span>'
                     for number, (scene, start, end) in enumerate(zip(shown, starts, starts[1:]), 1))
    marks = "".join(f'<i style="left:{mark / full * 100:.3f}%">{clock(mark)}</i>' for mark in range(0, full + 1, 5 if extend else 10))
    count = f"{parts} part{'s' if parts > 1 else ''} to make"
    return (f'<div class="nz-strip"><div class="nz-head"><strong>{clock(seconds)}</strong><span>{"added to your video" if extend else "video length"}</span><span class="nz-count">{count}</span></div>'
            f'<div class="nz-track" style="--nz-steps:{full // 5}"><div class="nz-fill" style="width:{seconds / full * 100:.3f}%">{blocks}</div></div><div class="nz-marks">{marks}</div>{problem}</div>')


def recap(extend, model, seconds, shape, clarity, speaker, words, language, sounds, music, own_sound) -> str:
    """Everything chosen on the other tabs, in one line above the button."""
    voice = "no voice" if speaker == director.NO_VOICE else f"{speaker.lower()} in {language}" if director.clean(words) else f"{speaker.lower()}, words still empty"
    heard = [] if speaker == director.ON_CAMERA and model == director.H3 else [sound.lower() for sound in sounds or []] + ([music.lower()] if music != "No music" else [])
    heard += ["your own sound"] if own_sound else []
    seconds = max(director.MIN_SECONDS, int(seconds or 0))
    if extend == "sound":
        return f"New sound for your video. Voice: {voice}. Sound: {', '.join(heard) or 'none'}."
    picture = f"{seconds} more seconds" if extend else f"{shape}, {seconds} seconds"
    return f"{model.split(':')[0]}. {picture}, {clarity.split(':')[0]}. Voice: {voice}. Sound: {', '.join(heard) or 'none'}."
