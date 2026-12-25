"""Frame-by-frame editing. Changes are kept as a short list and applied to the video in one pass when it is saved."""
from __future__ import annotations

import subprocess
import tempfile
import threading
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageStat

from . import finish

FPS = finish.FPS
DRAW_FIRST = "Choose the brush beside the frame and draw first."
POSITIONS = {"Bottom": 2, "Middle": 5, "Top": 8}  # ASS alignment codes


def open_project(path) -> dict:
    info = finish.probe(path)
    if not info["width"]:
        raise ValueError("This file has no video.")
    folder = Path(tempfile.mkdtemp(prefix="nowzuka_edit_"))
    if not info["steady"] or info["width"] % 2 or info["height"] % 2:
        path = finish.steady_copy(path, folder / "source.mp4")
        info = finish.probe(path)
    return {"path": str(path), "folder": str(folder), "frames": finish.count_frames(path), "width": info["width"], "height": info["height"], "audio": info["audio"], "changes": []}


def check_range(project, first, last) -> tuple[int, int]:
    """1-based frame numbers as shown on screen, turned into 0-based ones."""
    first, last = int(first), int(last or first)
    if not 1 <= first <= last <= project["frames"]:
        raise ValueError(f"Choose frames from 1 to {project['frames']}, with the last one after the first.")
    return first - 1, last - 1


def with_change(project, kind, first, last, image=None) -> dict:
    change = {"kind": kind, "first": first, "last": last}
    if image is not None:
        change["image"] = str(Path(project["folder"]) / f"change_{len(list(Path(project['folder']).glob('change_*.png')))}.png")
        image.save(change["image"])
    return {**project, "changes": project["changes"] + [change]}


def strokes_of(project, value):
    """What was drawn on the canvas, as a transparent picture, or None."""
    strokes = Image.new("RGBA", (project["width"], project["height"]))
    for layer in (value or {}).get("layers") or []:
        strokes.alpha_composite(layer.convert("RGBA").resize(strokes.size, Image.Resampling.LANCZOS))
    return strokes if strokes.getbbox() else None


def paint(project, first, last, value) -> dict:
    """Lay the drawn strokes on every chosen frame. A picture uploaded in place of a single frame is kept whole."""
    strokes, value = strokes_of(project, value), value or {}
    if first == last and value.get("background") is not None:
        picture = value["composite"].convert("RGB").resize((project["width"], project["height"]), Image.Resampling.LANCZOS)
        shown = value["background"].convert("RGB").resize(picture.size, Image.Resampling.LANCZOS)
        # the browser returns the frame slightly compressed, so only a clear difference is a new picture
        if ImageStat.Stat(ImageChops.difference(shown, frame(project, first)).convert("L")).mean[0] > 8:
            return with_change(project, "picture", first, last, picture)
    if strokes is None:
        raise ValueError(DRAW_FIRST)
    return with_change(project, "strokes", first, last, strokes)


def hold(project, first, last) -> dict:
    if first == 0:
        raise ValueError("The first frame has no frame before it.")
    return with_change(project, "hold", first, last)


def delete(project, first, last) -> dict:
    project = with_change(project, "delete", first, last)
    if len(deleted_frames(project)) >= project["frames"]:
        raise ValueError("At least one frame must stay.")
    return project


def deleted_frames(project) -> set[int]:
    return {frame for change in project["changes"] if change["kind"] == "delete" for frame in range(change["first"], change["last"] + 1)}


def describe(project) -> str:
    names = {"picture": "Edited picture", "strokes": "Drawing", "hold": "Replaced with the frame before", "delete": "Deleted", "fix": "Fixed with AI"}
    lines = [f"{number}. {names[change['kind']]}: " + (f"frame {change['first'] + 1}" if change["first"] == change["last"] else f"frames {change['first'] + 1} to {change['last'] + 1}")
             for number, change in enumerate(project["changes"], 1)]
    return "\n".join(lines) or "No frame changes yet."


def _source_frame(project, index) -> Image.Image:
    size = (project["width"], project["height"])
    command = [finish.binary("ffmpeg"), "-v", "error", "-ss", f"{max(0.0, (index - 0.5) / FPS):.5f}", "-i", project["path"], "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    data = subprocess.run(command, capture_output=True).stdout
    if len(data) != size[0] * size[1] * 3:
        raise RuntimeError(f"Could not read frame {index + 1}.")
    return Image.frombytes("RGB", size, data)


def frame(project, index) -> Image.Image:
    """One frame with the changes made so far, except deletions."""
    def build(position, changes):
        for number in range(len(changes) - 1, -1, -1):
            change = changes[number]
            if change["first"] <= position <= change["last"]:
                if change["kind"] == "picture":
                    return Image.open(change["image"]).convert("RGB")
                if change["kind"] == "fix":
                    return Image.open(Path(change["folder"]) / f"{position}.png").convert("RGB")
                if change["kind"] == "hold":
                    return build(change["first"] - 1, changes[:number])
                if change["kind"] == "strokes":
                    return _lay(build(position, changes[:number]), Image.open(change["image"]))
        return _source_frame(project, position)
    return build(index, project["changes"])


def _lay(picture, strokes) -> Image.Image:
    picture = picture.convert("RGB")
    picture.paste(strokes, (0, 0), strokes)
    return picture


TEXT_STYLES = ["Simple", "Cinematic title"]


def _caption_file(folder, text, position, width, height, style="Simple", begin=0.0, end=0.0) -> str:
    """Subtitles are drawn by libass, which joins Hindi and Malayalam letters correctly. Nirmala UI is Windows' font for them."""
    text = text.replace("\\", "/").replace("{", "(").replace("}", ")").strip().replace("\r", "").replace("\n", "\\N")
    title = style == TEXT_STYLES[1]
    if title:  # rises gently while it fades in, over a soft shadow, and fades out before the end
        base = {"Bottom": 0.74 if height > width * 1.5 else 0.86, "Middle": 0.5, "Top": 0.16}[position] * height  # Instagram covers the bottom fifth of a Reel
        rise = height * 0.012
        text = f"{{\\an5\\blur1.2\\fad(700,500)\\move({width / 2:.0f},{base + rise:.0f},{width / 2:.0f},{base:.0f},0,900)}}{text}"
    stamp = lambda seconds: f"{int(seconds // 3600)}:{int(seconds // 60 % 60):02d}:{seconds % 60:05.2f}"
    span = f"{stamp(begin + 0.4)},{stamp(end - 0.15)}" if title and end - begin > 2 else "0:00:00.00,9:00:00.00"
    size, margin = round(min(width, height) * (0.085 if title else 0.065)), round(height * 0.12)
    (Path(folder) / "caption.ass").write_text(
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\n\n[V4+ Styles]\n"
        "Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV\n"
        f"Style: Caption,Nirmala UI,{size},&H00FFFFFF,&H00000000,&H64000000,-1,1,{max(2, size // (26 if title else 14))},{max(2, size // 22) if title else 1},{POSITIONS[position]},{width // 14},{width // 14},{margin}\n\n"
        f"[Events]\nFormat: Layer,Start,End,Style,Text\nDialogue: 0,{span},Caption,{text}\n", encoding="utf-8")
    return "caption.ass"


def rendered(project, first, stop):
    """The raw RGB pictures of frames first to stop, with the changes applied. Deleted frames are included."""
    width, height = project["width"], project["height"]
    size, held = width * height * 3, {}
    images = {change["image"]: Image.open(change["image"]).copy() for change in project["changes"] if "image" in change}
    decoder = [finish.binary("ffmpeg"), "-v", "error", "-i", project["path"], "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    with subprocess.Popen(decoder, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as reader:
        try:
            for index in range(stop):
                data = reader.stdout.read(size)
                if len(data) != size:
                    raise RuntimeError(f"Could not read frame {index + 1}.")
                for number, change in enumerate(project["changes"]):
                    if change["kind"] == "hold" and index == change["first"] - 1:
                        held[number] = data  # with the changes made before this one
                    if change["first"] <= index <= change["last"]:
                        if change["kind"] == "picture":
                            data = images[change["image"]].tobytes()
                        elif change["kind"] == "strokes":
                            data = _lay(Image.frombytes("RGB", (width, height), data), images[change["image"]]).tobytes()
                        elif change["kind"] == "fix":
                            data = Image.open(Path(change["folder"]) / f"{index}.png").convert("RGB").tobytes()
                        elif change["kind"] == "hold":
                            data = held[number]
                if index >= first:
                    yield data
        finally:
            reader.kill()


def encode(pictures, size, arguments, cwd=None) -> None:
    """Send raw RGB pictures to FFmpeg as input 0. arguments: everything after that input."""
    command = [finish.binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", str(FPS), "-i", "-", *map(str, arguments)]
    errors = []
    with subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd) as writer:
        listener = threading.Thread(target=lambda: errors.append(writer.stderr.read()), daemon=True)
        listener.start()
        try:
            for picture in pictures:
                try:
                    writer.stdin.write(picture)
                except OSError:
                    break  # the encoder stopped; its message is reported below
        finally:
            try:
                writer.stdin.close()
            except OSError:
                pass
            writer.wait()
            listener.join()
    if writer.returncode:
        raise RuntimeError(f"Saving failed: {b''.join(errors).decode('utf-8', 'replace').strip()[-400:]}")


def play_part(project, first, last, context=0) -> str:
    """A small file of just these frames, with their sound, to check them."""
    first, stop = max(0, first - context), min(project["frames"], last + 1 + context)
    target = Path(project["folder"]) / f"part_{len(list(Path(project['folder']).glob('part_*.mp4')))}.mp4"
    sound = ["-ss", f"{first / FPS:.5f}", "-t", f"{(stop - first) / FPS:.5f}", "-i", Path(project["path"]).resolve(), "-map", "0:v", "-map", "1:a:0", *finish.SOUND] if project["audio"] else ["-map", "0:v"]
    encode(rendered(project, first, stop), (project["width"], project["height"]), [*sound, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", target])
    return str(target)


def fix_inputs(project, first, last, start, length, working_size, strokes, sound) -> tuple[Path, Path, Image.Image | None]:
    """The section for H3, a mask video that is white where it may draw, and the painted area at full size (None: the whole frame)."""
    size, small = (project["width"], project["height"]), tuple(int(side) for side in working_size.split("x"))
    folder = Path(tempfile.mkdtemp(prefix="fix_", dir=project["folder"]))
    guide, mask = folder / "guide.mp4", folder / "mask.mp4"
    lossless = ["-c:v", "libx264", "-crf", "4", "-pix_fmt", "yuv420p"]
    audio = ["-ss", f"{start / FPS:.5f}", "-t", f"{length / FPS:.5f}", "-i", Path(project["path"]).resolve(), "-map", "[v]", "-map", "1:a:0", "-c:a", "aac"] if sound else ["-map", "[v]"]
    split = audio.index("-map")  # FFmpeg wants every input before the filter
    encode(rendered(project, start, start + length), size, [*audio[:split], "-filter_complex", f"[0:v]scale={small[0]}:{small[1]}:flags=lanczos,setsar=1[v]", *audio[split:], *lossless, guide])
    area = None
    if strokes is not None:
        grow = max(3, min(size) // 60)
        area = strokes.getchannel("A").point(lambda level: 255 * (level > 20)).resize(small, Image.Resampling.BILINEAR)
        area = area.filter(ImageFilter.MaxFilter(2 * max(1, grow * small[0] // size[0]) + 1)).point(lambda level: 255 * (level > 60))
    white = (area or Image.new("L", small, 255)).convert("RGB").tobytes()
    black = bytes(len(white))
    encode((white if first <= index <= last else black for index in range(start, start + length)), small, ["-map", "0:v", *lossless, mask])
    if area is not None:
        area = area.resize(size, Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(max(2, min(size) // 90)))
    return guide, mask, area


def keep_fix(project, first, last, start, generated, area) -> dict:
    """Lay the new pictures over the old ones: only in the chosen frames and area, easing in and out over a few frames."""
    width, height = size = project["width"], project["height"]
    folder = Path(tempfile.mkdtemp(prefix="fixed_", dir=project["folder"]))
    command = [finish.binary("ffmpeg"), "-v", "error", "-i", str(generated), "-map", "0:v:0", "-vf", f"scale={width}:{height}:flags=lanczos", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    ease = min(3, (last - first + 1) // 4)
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as reader:
        try:
            for index, old in enumerate(rendered(project, start, last + 1), start):
                new = reader.stdout.read(width * height * 3)
                if len(new) != width * height * 3:
                    raise RuntimeError("The new pictures are shorter than the part to fix.")
                if index < first:
                    continue
                before = 1.0 if first == 0 else (index - first + 1) / (ease + 1)
                after = 1.0 if last == project["frames"] - 1 else (last - index + 1) / (ease + 1)
                level = min(1.0, before, after)
                blend = (area or Image.new("L", size, 255)).point(lambda value: round(value * level))
                Image.composite(Image.frombytes("RGB", size, new), Image.frombytes("RGB", size, old), blend).save(folder / f"{index}.png", compress_level=1)
        finally:
            reader.kill()
    return {**project, "changes": project["changes"] + [{"kind": "fix", "first": first, "last": last, "folder": str(folder)}]}


def save(project, target, start=0.0, end=0.0, brightness=0.0, contrast=1.0, colour=1.0, sharpen=0.0, caption="", position="Bottom", volume=1.0, progress=None, look="Natural", text_style="Simple") -> Path:
    """Write the edited video. start and end are seconds of the original to keep between; end 0 keeps everything to the end."""
    width, height, total = project["width"], project["height"], project["frames"]
    first, stop = round(start * FPS), min(total, round(end * FPS)) if end else total
    removed = deleted_frames(project)
    kept = [index for index in range(first, stop) if index not in removed]
    if not kept:
        raise ValueError("Nothing is left to save. Check the start, end and deleted frames.")
    filters = [f"eq=brightness={brightness:.3f}:contrast={contrast:.3f}:saturation={colour:.3f}"] if (brightness, contrast, colour) != (0, 1, 1) else []
    if sharpen:
        filters.append(f"unsharp=5:5:{sharpen}:5:5:0")
    words = [f"subtitles={_caption_file(project['folder'], caption, position, width, height, text_style, 0, len(kept) / FPS)}"] if caption.strip() else []
    if finish.LOOKS[look][0]:  # the text stays clean on top of the graded picture
        graph = f"[0:v]{','.join(filters + ['format=yuv420p'])}[plain];{finish.grade(look, width, height, 'plain', 'graded')};[graded]{','.join(words + ['format=yuv420p'])}[v]"
    else:
        graph = f"[0:v]{','.join(filters + words + ['format=yuv420p'])}[v]"
    # The sound of removed frames goes with them, so voice and picture stay together.
    spans, sound = [], []
    for index in kept:
        if spans and spans[-1][1] == index:
            spans[-1][1] = index + 1
        else:
            spans.append([index, index + 1])
    if project["audio"]:
        count = len(spans)
        graph += f";[1:a]{finish.STEREO},apad,atrim=0:{total / FPS:.5f}" + (f",asplit={count}" if count > 1 else "") + "".join(f"[s{number}]" for number in range(count))
        graph += "".join(f";[s{number}]atrim={begin / FPS:.5f}:{finish_at / FPS:.5f},asetpts=PTS-STARTPTS[p{number}]" for number, (begin, finish_at) in enumerate(spans))
        graph += ";" + "".join(f"[p{number}]" for number in range(count)) + f"concat=n={count}:v=0:a=1,volume={volume:.3f},alimiter=limit=0.95:level=0[a]"
        sound = ["-map", "[a]", *finish.SOUND]
    wanted = set(kept)

    def pictures():
        for index, data in enumerate(rendered(project, 0, stop)):
            if progress and index % 24 == 0:
                progress(index / stop, desc="Saving the edited video")
            if index in wanted:
                yield data

    encode(pictures(), (width, height), ["-i", Path(project["path"]).resolve(), "-filter_complex", graph, "-map", "[v]", *sound, *finish.ENCODE, Path(target).resolve()], project["folder"])
    return Path(target)
