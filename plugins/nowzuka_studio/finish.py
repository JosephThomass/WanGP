"""FFmpeg steps: fit the voice, make exact-length Instagram files, prepare and join extensions."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

FPS = 24
ENCODE = ["-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
SOUND = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
STEREO = "aresample=48000,aformat=channel_layouts=stereo"


# Colour grades. Each: (curves and colour, strength of the glow around bright areas, vignette angle, film grain)
LOOKS = {
    "Natural": ("", 0, 0, 0),
    "Cinematic": ("curves=all='0/0.02 0.25/0.21 0.5/0.5 0.75/0.8 1/0.98',colorbalance=rs=-0.05:gs=0.01:bs=0.07:rm=0.03:bm=-0.03:rh=0.05:gh=0.02:bh=-0.06,eq=saturation=0.95", 0.4, "PI/9", 5),
    "Warm and festive": ("curves=all='0/0.01 0.25/0.24 0.5/0.51 0.75/0.77 1/1',colorbalance=rs=0.01:bs=-0.01:rm=0.025:bm=-0.03:rh=0.025:gh=0.01:bh=-0.03,eq=saturation=1.0", 0.15, "PI/12", 3),
    "Moody": ("curves=all='0/0 0.25/0.16 0.5/0.42 0.75/0.73 1/0.95',colorbalance=rs=-0.06:gs=0.01:bs=0.09:rm=-0.02:bm=0.02:rh=0.03:bh=-0.03,eq=saturation=0.75", 0.3, "PI/7", 6),
}


def grade(look, width, height, source, target) -> str:
    """A filter graph from [source] to [target] that gives the picture a film look. Empty for Natural."""
    colours, glow, vignette, grain = LOOKS[look]
    if not colours:
        return ""
    small = f"{width // 8 * 2}:{height // 8 * 2}"
    return (f"[{source}]format=gbrp,{colours},format=gbrp,split[{source}k][{source}g];"
            f"[{source}g]curves=all='0/0 0.62/0 1/1',scale={small}:flags=bilinear,gblur=sigma={width / 90:.1f},scale={width}:{height}:flags=bilinear[{source}h];"
            f"[{source}k][{source}h]blend=all_mode=screen:all_opacity={glow},format=yuv420p,vignette={vignette},noise=c0s={grain}:c0f=t+u[{target}]")


def binary(name):
    try:
        from shared.utils.video_decode import resolve_media_binary
        return resolve_media_binary(name) or name
    except ImportError:
        return name


def run(command, cwd=None) -> str:
    try:
        done = subprocess.run([str(part) for part in command], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd)
    except OSError as error:
        raise RuntimeError(f"Could not start {Path(command[0]).name}: {error}") from None
    if done.returncode:
        raise RuntimeError(f"{Path(command[0]).stem} failed: {done.stderr.strip()[-400:]}")
    return done.stdout


def ffmpeg(*arguments, cwd=None) -> None:
    run([binary("ffmpeg"), "-y", "-v", "error", *arguments], cwd)


def probe(path) -> dict:
    data = json.loads(run([binary("ffprobe"), "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,avg_frame_rate,r_frame_rate:stream_side_data=rotation",
                           "-of", "json", path]))
    streams = data.get("streams", [])
    video = next((stream for stream in streams if stream["codec_type"] == "video"), {})
    rotation = next((int(side["rotation"]) for side in video.get("side_data_list", []) if "rotation" in side), 0)
    width, height = video.get("width", 0), video.get("height", 0)
    if rotation % 180:
        width, height = height, width
    steady = video.get("avg_frame_rate") == video.get("r_frame_rate") == f"{FPS}/1" and not rotation
    return {"seconds": float(data.get("format", {}).get("duration") or 0), "width": width, "height": height, "steady": steady,
            "audio": any(stream["codec_type"] == "audio" for stream in streams)}


def count_frames(path) -> int:
    return int(run([binary("ffprobe"), "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path]).strip().strip(","))


def gain(path, target) -> str:
    """One fixed volume change that brings a file to the target loudness. Automatic levelling would pump: noise swells wherever nobody speaks."""
    done = subprocess.run([binary("ffmpeg"), "-hide_banner", "-i", str(path), "-map", "0:a:0", "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        loudness = float(json.loads(done.stderr[done.stderr.rindex("{"):done.stderr.rindex("}") + 1])["input_i"])
    except (ValueError, KeyError):
        loudness = float("-inf")
    return f"volume={max(-30.0, min(30.0, target - loudness)):.2f}dB" if loudness > -60 else "volume=1"


# A narrator is close and clean. A person in the picture keeps their full voice, with a faint, soft trace of the place around it. Distinct echoes or cut bass sound hollow.
STUDIO = "highpass=f=75,equalizer=f=3200:t=q:w=1:g=1.5,acompressor=threshold=0.12:ratio=2:attack=15:release=160"
# many tiny reflections at uneven distances blend into the place, about 20 dB under the voice
REFLECTIONS = {11: .035, 17: .033, 23: .03, 31: .032, 37: .027, 47: .03, 59: .025, 67: .027, 79: .023, 89: .024, 103: .02, 113: .021, 131: .017, 149: .015}
IN_SCENE = ("highpass=f=65,equalizer=f=3000:t=q:w=0.8:g=-1.5,lowpass=f=11000,acompressor=threshold=0.2:ratio=1.5:attack=30:release=250,"
            f"aecho=1:1:{'|'.join(map(str, REFLECTIONS))}:{'|'.join(map(str, REFLECTIONS.values()))}")


def fit_voice(source, target, speed, lead, seconds, tone=STUDIO) -> Path:
    """Speed the voice up slightly if needed, set an even level, add the lead-in and pad with silence to the given length."""
    toned = Path(target).with_name(f"{Path(target).stem}_toned.wav")
    pace = f"atempo={speed:.4f}," if abs(speed - 1) > 0.02 else ""  # a stretch nobody would notice is not worth its artefacts
    ffmpeg("-i", source, "-af", f"aresample=48000,{gain(source, -18)},{pace}{tone}", "-ac", "2", "-c:a", "pcm_s16le", toned)
    filters = f"{gain(toned, -14)},alimiter=limit=0.84:level=0,adelay={int(lead * 1000)}:all=1,asetpts=N/SR/TB,apad"
    ffmpeg("-i", toned, "-af", filters, "-t", f"{seconds:.3f}", "-ac", "2", "-c:a", "pcm_s16le", target)
    return Path(target)


def mix(inputs, graph, seconds, generated, start, place, place_volume, own_sound, own_volume, voice) -> None:
    """Add the sound inputs and filters that end in [a]. generated: the audio stream of the video itself, read from start."""
    beds = []
    def add(path, *options):
        inputs.extend([*options, "-i", path])
        return inputs.count("-i") - 1
    if place_volume > 0 and (place or generated):
        stream = f"[{add(place)}:a]" if place else f"[{generated}]atrim=start={start:.5f},asetpts=PTS-STARTPTS,"
        graph.append(f"{stream}{STEREO},volume={place_volume * (0.8 if voice else 1):.3f}[place]")
        beds.append("[place]")
    if own_sound and own_volume > 0:
        graph.append(f"[{add(own_sound, '-stream_loop', '-1')}:a]{STEREO},atrim=0:{seconds:.3f},{gain(own_sound, -18)},volume={own_volume:.3f},afade=t=out:st={max(0, seconds - 1):.3f}:d=1[own]")
        beds.append("[own]")
    if voice:
        graph.append(f"[{add(voice)}:a]{STEREO}[voice]")
    bed = beds[0] if beds else ""
    if len(beds) == 2:
        graph.append("[place][own]amix=inputs=2:normalize=0:duration=longest[bed]")
        bed = "[bed]"
    if voice and bed:
        graph.append(f"[voice]asplit[key][say];{bed}[key]sidechaincompress=threshold=0.09:ratio=1.5:attack=200:release=1400[low];"
                     "[low][say]amix=inputs=2:normalize=0:duration=longest,alimiter=limit=0.9:level=0,apad[a]")
    else:
        graph.append(f"{'[voice]' if voice else bed or 'anullsrc=r=48000:cl=stereo,'}alimiter=limit=0.9:level=0,apad[a]")


def sound_bed(tracks, target, seconds) -> Path:
    """tracks: (kind, seconds, file). Effects play one after the other, music lies under them, and both get an even level."""
    inputs, graph, labels = [], [], []
    for index, (kind, length, path) in enumerate(tracks):
        inputs += ["-i", path]
        level = -20 if kind == "music" and len(tracks) > 1 else -17
        fade = 1 if kind == "music" else 0.15
        graph.append(f"[{index}:a]{STEREO},{gain(path, level)},apad,atrim=0:{length:.3f},afade=t=in:d=0.1,afade=t=out:st={length - fade:.3f}:d={fade}[t{index}]")
    effects = [f"[t{index}]" for index, track in enumerate(tracks) if track[0] == "effects"]
    labels = [f"[t{index}]" for index, track in enumerate(tracks) if track[0] == "music"]
    if len(effects) > 1:
        graph.append("".join(effects) + f"concat=n={len(effects)}:v=0:a=1[effects]")
        effects = ["[effects]"]
    labels += effects
    graph.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=longest,alimiter=limit=0.9:level=0[a]")
    ffmpeg(*inputs, "-filter_complex", ";".join(graph), "-map", "[a]", "-t", f"{seconds:.3f}", "-c:a", "pcm_s16le", target)
    return Path(target)


def replace_sound(source, target, seconds, place, place_volume, own_sound, own_volume, voice) -> Path:
    """The same picture, untouched, with new sound."""
    inputs, graph = ["-i", source], []
    mix(inputs, graph, seconds, None, 0, place, place_volume, own_sound, own_volume, voice)
    ffmpeg(*inputs, "-filter_complex", ";".join(graph), "-map", "0:v:0", "-map", "[a]", "-t", f"{seconds:.3f}", "-c:v", "copy", *SOUND, "-movflags", "+faststart", target)
    return Path(target)


def finish_video(source, target, size, seconds, voice=None, place_volume=0.6, own_sound=None, own_volume=0.6, sharpen=0.0, skip_frames=0, stretch=False, place=None, natural=False, look="Natural") -> Path:
    """One finished file at the exact size and length.

    place_volume: level of the generated sound (0 removes it). It dips while the voice speaks, and so does own_sound, which repeats to fill
    the video. skip_frames: leave out the start that repeats the source of an extension. stretch: undo the small stretch of working_tail.
    place: a separate sound file for a video without generated sound. natural: softer edges, calmer colours and fine
    camera noise, for Wan's hard, glossy look."""
    width, height = size
    info, start = probe(source), skip_frames / FPS
    if info["seconds"] < start + seconds - 0.1:
        raise RuntimeError(f"The generated video is only {info['seconds']:.1f} seconds long.")
    fill = f"scale={width}:{height}:flags=lanczos" if stretch else f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height}"
    sharp = ",gblur=sigma=1.1,eq=saturation=0.8:contrast=0.95:brightness=0.01" if natural else ""
    sharp += f",unsharp=5:5:{sharpen}:5:5:0" if sharpen else ""
    sharp += ",noise=c0s=4:c0f=t+u" if natural else ""
    inputs, graph = ["-i", source], [f"[0:v]trim=start_frame={skip_frames},setpts=PTS-STARTPTS,{fill}{sharp},setsar=1,format=yuv420p[{'plain' if LOOKS[look][0] else 'v'}]"]
    graph += [grade(look, width, height, "plain", "v")] if LOOKS[look][0] else []
    mix(inputs, graph, seconds, "0:a" if info["audio"] else None, start, place, place_volume, own_sound, own_volume, voice)
    ffmpeg(*inputs, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-t", f"{seconds:.3f}", "-r", FPS, *ENCODE, *SOUND, target)
    return Path(target)


def steady_copy(source, target) -> Path:
    """The same video at a constant 24 frames a second, upright and with even dimensions, so that frame numbers are exact."""
    ffmpeg("-i", source, "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"fps={FPS},scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1", *ENCODE, *SOUND, target)
    return Path(target)


def framed_copy(source, target, size) -> Path:
    width, height = size
    ffmpeg("-i", source, "-map", "0:v:0", "-map", "0:a:0?", "-vf",
           f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height},setsar=1", *ENCODE, *SOUND, target)
    return Path(target)


def working_tail(source, target, working_size, frames) -> Path:
    """The last frames at H3's working size, without sound: a voice in it would make H3 invent more speech."""
    width, height = working_size.split("x")
    first = count_frames(source) - frames
    if first < 0:
        raise ValueError(f"The video to extend must last at least {frames / FPS:.0f} seconds.")
    ffmpeg("-i", source, "-an", "-vf", f"trim=start_frame={first},setpts=PTS-STARTPTS,scale={width}:{height}:flags=lanczos,setsar=1", "-r", FPS,
           "-c:v", "libx264", "-crf", "8", "-pix_fmt", "yuv420p", target)
    return Path(target)


def join(first, second, target) -> Path:
    """Two finished files of the same size, one after the other, with tiny sound fades that hide a click at the join."""
    info = [probe(first), probe(second)]
    graph = []
    for index, (path, part) in enumerate(zip((first, second), info)):
        length = count_frames(path) / FPS
        fade = f"afade=t=out:st={length - 0.04:.4f}:d=0.04" if index == 0 else "afade=t=in:d=0.04"
        sound = f"[{index}:a]{STEREO},apad,atrim=0:{length:.5f},{fade}" if part["audio"] else f"anullsrc=r=48000:cl=stereo,atrim=0:{length:.5f}"
        graph += [f"[{index}:v]setpts=PTS-STARTPTS,setsar=1,format=yuv420p[v{index}]", f"{sound},asetpts=PTS-STARTPTS[a{index}]"]
    graph.append("[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
    ffmpeg("-i", first, "-i", second, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-r", FPS, *ENCODE, *SOUND, target)
    return Path(target)


def join_shots(clips, target, seconds) -> Path:
    """Clips of 5 seconds or more, one after the other at 24 frames a second. In-between frames are drawn where a clip has fewer, so movement stays smooth."""
    lengths, graph = [min(5, seconds - 5 * index) for index in range(len(clips))], []
    for index, length in enumerate(lengths):
        graph.append(f"[{index}:v]minterpolate=fps={FPS}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,tpad=stop_mode=clone:stop_duration=1,trim=end_frame={round(length * FPS)},"
                     f"setpts=PTS-STARTPTS,setsar=1,format=yuv420p[v{index}]")
    graph.append("".join(f"[v{index}]" for index in range(len(clips))) + f"concat=n={len(clips)}:v=1:a=0[v]")
    ffmpeg(*(part for clip in clips for part in ("-i", clip)), "-filter_complex", ";".join(graph), "-map", "[v]", "-an", "-r", FPS, "-c:v", "libx264", "-crf", "8", "-pix_fmt", "yuv420p", target)
    return Path(target)
