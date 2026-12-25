"""FFmpeg steps: fit the voice, then make an exact-length Instagram file."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path


def _binary(name):
    try:
        from shared.utils.video_decode import resolve_media_binary
        return resolve_media_binary(name) or name
    except ImportError:
        return name


def _run(command) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as error:
        raise RuntimeError(f"Could not start {Path(command[0]).name}: {error}") from None
    if done.returncode:
        raise RuntimeError(f"{Path(command[0]).stem} failed: {done.stderr.strip()[-400:]}")
    return done.stdout


def probe(path) -> dict:
    data = json.loads(_run([_binary("ffprobe"), "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", str(path)]))
    return {"seconds": float(data["format"]["duration"]), "audio": any(stream["codec_type"] == "audio" for stream in data["streams"])}


def fit_voice(source, target, speed, lead, seconds) -> Path:
    """Speed the voice up slightly if needed, set an even level, add the lead-in and pad with silence to the given length."""
    filters = f"atempo={speed:.4f},loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,adelay={int(lead * 1000)}:all=1,asetpts=N/SR/TB,apad"
    _run([_binary("ffmpeg"), "-y", "-v", "error", "-i", str(source), "-af", filters, "-t", f"{seconds:.3f}", "-ac", "2", "-c:a", "pcm_s16le", str(target)])
    return Path(target)


def finish_video(source, target, size, seconds, voice=None, mix=True) -> Path:
    """Fill the frame at the finished size and cut to length. mix keeps the location sound, lowered while the voice speaks."""
    width, height = size
    info = probe(source)
    if info["seconds"] < seconds - 0.1:
        raise RuntimeError(f"The generated video is only {info['seconds']:.1f} seconds long.")
    command = [_binary("ffmpeg"), "-y", "-v", "error", "-i", str(source)]
    graph = [f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height},setsar=1,format=yuv420p[v]"]
    if voice:
        command += ["-i", str(voice)]
    if voice and mix and info["audio"]:
        graph.append("[1:a]asplit[key][say];[0:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.6[place];"
                     "[place][key]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400[low];"
                     "[low][say]amix=inputs=2:normalize=0:duration=longest,alimiter=limit=0.9:level=0[a]")
    elif voice:
        graph.append("[1:a]alimiter=limit=0.9:level=0[a]")
    elif info["audio"]:
        graph.append("[0:a]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a]")
    command += ["-filter_complex", ";".join(graph), "-map", "[v]"]
    if voice or info["audio"]:
        command += ["-map", "[a]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    command += ["-t", f"{seconds:.3f}", "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-movflags", "+faststart", str(target)]
    _run(command)
    return Path(target)
