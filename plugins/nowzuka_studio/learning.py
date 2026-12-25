"""What the page's owner likes: ratings that steer later choices, rules added to every video, and clips collected for training."""
from __future__ import annotations

import re
import shutil
from collections import Counter
from pathlib import Path

LIKED, DISLIKED = "Good", "Not good"
# Each reason points at the choices that caused it. A rating without a reason counts for all of them.
REASONS = {
    "Does not look real": ("style", "light"), "Movement looks wrong": ("camera", "turn"), "Face or hands look bad": ("style", "camera"),
    "Story is not clear": ("hook", "turn", "ending"), "Voice or sound": (),
}
MAX_RATINGS, MAX_RULES = 400, 300
ENOUGH_CLIPS = 20


def scores(ratings) -> dict[str, float]:
    """0 to 1 for each rated choice. Unrated choices are worth 0.5, and one rating moves a score only part of the way."""
    good, bad = Counter(), Counter()
    for rating in ratings:
        direction = rating.get("direction") or {}
        if rating.get("good"):
            good.update(direction.values())
            continue
        reasons = rating.get("reasons") or []
        parts = {part for reason in reasons for part in REASONS.get(reason, ())} if reasons else set(direction)
        bad.update(value for part, value in direction.items() if part in parts)
    return {choice: (good[choice] + 1) / (good[choice] + bad[choice] + 2) for choice in set(good) | set(bad)}


def rate(memory, made, verdict, reasons) -> None:
    """One rating per video: rating it again replaces the first."""
    if not made:
        raise ValueError("Make a video first.")
    if verdict not in (LIKED, DISLIKED):
        raise ValueError("Choose Good or Not good.")
    entry = {"file": made["file"], "idea": made["idea"], "direction": made["direction"], "good": verdict == LIKED, "reasons": [] if verdict == LIKED else list(reasons or [])}
    ratings = [rating for rating in memory.load()["ratings"] if rating.get("file") != made["file"]]
    memory.save(ratings=(ratings + [entry])[-MAX_RATINGS:])


def summary(memory) -> str:
    ratings = memory.load()["ratings"]
    if not ratings:
        return "No ratings yet. Rate a finished video on the Make page and later videos will lean towards what you like."
    good = sum(bool(rating.get("good")) for rating in ratings)
    lines = [f"{good} of {len(ratings)} rated videos were good."]
    ranked = sorted(scores(ratings).items(), key=lambda item: item[1])
    best, worst = [name for name, score in ranked[::-1] if score > 0.6][:3], [name for name, score in ranked if score < 0.4][:3]
    if best:
        lines.append("**Used more often:** " + "; ".join(best) + ".")
    if worst:
        lines.append("**Used less often:** " + "; ".join(worst) + ".")
    problems = Counter(reason for rating in ratings for reason in rating.get("reasons") or [])
    if problems:
        lines.append("**Most common problem:** " + problems.most_common(1)[0][0].lower() + ".")
    return "\n\n".join(lines)


def clips(folder) -> list[Path]:
    return sorted(Path(folder).glob("clip_*.mp4")) if Path(folder).is_dir() else []


def add_clip(folder, video, description) -> int:
    """Copy a clip with its description beside it, the layout that video LoRA trainers read. Returns how many there are."""
    description = re.sub(r"\s+", " ", str(description or "")).strip()
    if not video or not Path(video).is_file():
        raise ValueError("Choose a clip first.")
    if len(description.split()) < 5:
        raise ValueError("Describe the clip in at least five words: who, where and what happens.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    number = max([int(path.stem.split("_")[1]) for path in clips(folder)], default=0) + 1
    shutil.copyfile(video, folder / f"clip_{number:03d}.mp4")
    (folder / f"clip_{number:03d}.txt").write_text(description, encoding="utf-8")
    return len(clips(folder))


def clip_status(folder) -> str:
    count = len(clips(folder))
    if count < ENOUGH_CLIPS:
        return f"**{count} of {ENOUGH_CLIPS} clips collected.** {ENOUGH_CLIPS} to 50 short clips in one clear style are a sensible start."
    return f"**{count} clips collected.** That is enough for a first training run. They are in `{folder}`."
