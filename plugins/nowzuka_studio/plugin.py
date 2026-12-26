import random
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

import gradio as gr

from shared.gradio.progress import WangpProgress
from shared.utils.plugins import WAN2GPPlugin

from . import director, editor, finish, learning, screen

ROOT = Path(__file__).resolve().parents[2]
MEMORY = director.Memory(ROOT / "settings" / "nowzuka_studio.json")
NEW, EXTEND, SOUND = "New video", "Extend a video", "Add sound to a video"
ERRORS = (ValueError, RuntimeError, OSError)


def h3_ready() -> bool:
    return any((ROOT / folder / director.H3_FILE).is_file() for folder in ("ckpts", "."))


class Stopped(Exception):
    pass


class NowzukaStudioPlugin(WAN2GPPlugin):
    def setup_ui(self):
        self.request_global("server_config")
        self.request_component("state")  # the API session finds the browser session through it, and it must be asked for before the page is built
        self.add_tab(tab_id="NowzukaStudio", label="Nowzuka Studio", component_constructor=self.create_ui)

    def folder(self) -> Path:
        folder = Path(self.server_config.get("save_path") or "outputs")
        return folder if folder.is_absolute() else ROOT / folder

    def new_file(self, kind) -> Path:
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"nowzuka_{datetime.now():%Y-%m-%d_%Hh%Mm%Ss}_{kind}.mp4"

    def create_ui(self, api_session):
        active = {"job": None, "busy": False, "stop": False}

        def generate(settings, progress, label, start, end):
            """Run one WanGP task and return its final file. start and end place it on the whole progress bar."""
            if active["stop"]:
                raise Stopped

            class Callbacks:
                ratio = start

                def on_status(self, status):
                    if status := str(status or "").strip():
                        progress(self.ratio, desc=f"{label}: {status}")

                def on_progress(self, update):
                    done = max(0.0, min(1.0, float(getattr(update, "progress", 0) or 0) / 100))
                    self.ratio = start + (end - start) * done
                    progress(self.ratio, desc=f"{label}: {getattr(update, 'status', '') or 'Working'}")

            job = active["job"] = api_session.submit_task(settings, callbacks=Callbacks())
            try:
                if active["stop"]:
                    job.cancel()
                result = job.result()
            finally:
                active["job"] = None
            if active["stop"] or result.cancelled:
                raise Stopped
            if not result.success or not result.generated_files:
                raise RuntimeError(str(result.errors[0]) if result.errors else "WanGP finished without making a file.")
            return result.generated_files[-1]

        def guarded(work):
            """One job at a time, with readable errors. Stop leaves the screen as it is."""
            if active["busy"]:
                raise gr.Error("Nowzuka Studio is already working.")
            active.update(busy=True, stop=False)
            try:
                return work()
            except Stopped:
                gr.Info("Stopped.")
                return gr.skip()
            except ERRORS as error:
                raise gr.Error(str(error)) from None
            finally:
                active["busy"] = False

        def stop():
            active["stop"] = True
            job = active["job"]
            if job is not None and not job.done:
                job.cancel()

        self.generate, self.guarded, self.stop = generate, guarded, stop
        with gr.Column(elem_id="nowzuka"):
            gr.HTML(screen.stylesheet(), elem_classes="nz-plain", padding=False)
            with gr.Tabs() as pages:
                with gr.Tab("Make", id="make"):
                    finished, send_to_edit = self.create_make()
                with gr.Tab("Edit", id="edit"):
                    source, saved, send_to_extend, opened = self.create_edit()
                with gr.Tab("Learn", id="learn") as learn_page:
                    self.create_learn(learn_page)
        mode, extend_source, show_mode, mode_outputs = self.extend_parts
        send_to_edit.click(lambda path: (gr.update(selected="edit"), path) if path else (gr.update(), gr.update()), inputs=[finished], outputs=[pages, source]).then(
            opened[0], inputs=[source], outputs=opened[1], show_progress="hidden")
        send_to_extend.click(lambda path: (gr.update(selected="make"), EXTEND, path) if path else (gr.update(), gr.update(), gr.update()),
                             inputs=[saved], outputs=[pages, mode, extend_source]).then(show_mode, inputs=[mode], outputs=mode_outputs, show_progress="hidden")

    def create_make(self):
        generate, guarded, stop = self.generate, self.guarded, self.stop

        def speak(words, voice, language, length, on_camera, progress, start, end):
            """The words at a calm pace that suits the length of the video."""
            middle = (start + end) / 2
            path = generate(director.voice_settings(words, voice, language), progress, "Voice", start, middle)
            calm = director.calm_length(finish.probe(path)["seconds"], length, on_camera)
            return generate(director.voice_settings(words, voice, language, calm), progress, "Voice, natural pace", middle, end) if calm else path

        def test_voice(words, voice, language, mode, source, seconds, speaker, progress=WangpProgress()):
            def work():
                length = director.check_seconds(round(finish.probe(source)["seconds"]) if mode == SOUND and source else seconds)
                path = speak(words, voice, language, length, speaker == director.ON_CAMERA, progress, 0.0, 1.0)
                try:
                    director.voice_speed(finish.probe(path)["seconds"], length)
                except ValueError as error:
                    gr.Warning(str(error))
                return path
            return guarded(work)

        def make_bed(idea, length, sounds, music, folder, progress, start, end):
            """The separate sound track, or None when no sound was chosen."""
            tasks = director.sound_tasks(idea, length, sounds or [], music)
            step, tracks = (end - start) / max(1, len(tasks)), []
            for index, task in enumerate(tasks):
                label = "Music" if task["kind"] == "music" else "Sound"
                tracks.append((task["kind"], task["seconds"], generate(task["settings"], progress, label, start + step * index, start + step * (index + 1))))
            return finish.sound_bed(tracks, folder / "bed.wav", length) if tracks else None

        def record(words, voice, language, own_voice, length, on_camera, progress, end):
            return own_voice or speak(words, voice, language, length, on_camera, progress, 0.0, end)

        def pace(recording, length, on_camera):
            """The speed of the voice and the quiet before it."""
            spoken = finish.probe(recording)["seconds"]
            speed = director.voice_speed(spoken, length, on_camera)
            if on_camera and director.silent_seconds(spoken, length, speed) > 0.9:
                gr.Warning(f"The words fill only {spoken / speed:.0f} of {length} seconds, so the lips may keep moving after the last word. Write a longer line for a better match.")
            return speed, director.SPEAKER_LEAD if on_camera else director.VOICE_LEAD

        def move_lips(source, voice, seconds, folder, progress, start, end, strength):
            """The same video with a mouth that follows the voice. The tool's own settings keep the original mouth, so they are raised for this task only."""
            voiced = finish.replace_sound(source, folder / "voiced.mp4", seconds, None, 0, None, 0, voice)
            tools = self.server_config.setdefault("spatial_upsamplers", {})
            before = tools.get("taomate_fvsr")
            noise, guidance = director.LIPS[strength]
            # 512 fits a face in a 1080p Reel, and 1024 takes several times longer
            tools["taomate_fvsr"] = {**(before or {}), "noise": noise, "audio_guidance": guidance, "working_size": "512"}
            try:
                return generate(director.lip_settings(voiced), progress, "Lips", start, end)
            finally:
                if before is None:
                    tools.pop("taomate_fvsr", None)
                else:
                    tools["taomate_fvsr"] = before

        def add_sound(source, idea, speaker, words, voice, language, own_voice, lips, sounds, music, sound_level, own_sound, own_level, folder, progress):
            info = finish.probe(source)
            if not info["width"]:
                raise ValueError("That file has no video.")
            length = director.check_seconds(round(info["seconds"]))
            director.sound_tasks(idea, length, sounds or [], music)  # a wrong choice is reported now, not after the slow steps
            fitted, start = None, 0.0
            if speaker != director.NO_VOICE:
                start = 0.4
                recording = record(words, voice, language, own_voice, length, speaker == director.ON_CAMERA, progress, start)
                speed, lead = pace(recording, length, speaker == director.ON_CAMERA)
                fitted = finish.fit_voice(recording, folder / "voice.wav", speed, lead, info["seconds"])
                if speaker == director.ON_CAMERA:
                    dry, fitted = fitted, finish.fit_voice(recording, folder / "scene.wav", speed, lead + director.LIP_DELAY, info["seconds"], finish.IN_SCENE)
                    source, start = move_lips(source, dry, info["seconds"], folder, progress, start, 0.85, lips), 0.85
            try:
                bed = make_bed(idea, length, sounds, music, folder, progress, start, 0.95)
            except (Stopped, *ERRORS) as error:
                if not fitted:
                    raise
                bed = None  # keep the voice and the lips
                gr.Warning(f"The voice was saved without background sound. {error}")
            if not bed and not fitted and not own_sound:
                raise ValueError("Choose a sound, music or a voice first.")
            return finish.replace_sound(source, self.new_file("sound"), info["seconds"], bed, sound_level / 100, own_sound, own_level / 100, fitted)

        def make(mode, model, idea, person, character, framing, source, seconds, shape, clarity, detail, look, sharpen, speaker, words, voice, language, own_voice, lips, sounds, music, sound_level, own_sound, own_level, progress=WangpProgress()):
            def work():
                if mode == SOUND:
                    if not source:
                        raise ValueError("Choose the video to add sound to.")
                    with tempfile.TemporaryDirectory(prefix="nowzuka_") as name:
                        target = add_sound(source, idea, speaker, words, voice, language, own_voice, lips, sounds, music, sound_level, own_sound, own_level, Path(name), progress)
                    return str(target), {"file": str(target), "idea": idea, "direction": {}}, gr.update(visible=True), None, []
                length, extend, on_camera = director.check_seconds(seconds), mode == EXTEND, speaker == director.ON_CAMERA
                if extend and not source:
                    raise ValueError("Choose the video to extend.")
                spoken = speaker != director.NO_VOICE
                with tempfile.TemporaryDirectory(prefix="nowzuka_") as name:
                    folder, tail, original, fitted, guide, bed, start = Path(name), None, source, None, None, None, 0.0
                    size, frame = director.finished_size(shape, clarity), shape
                    if extend:
                        progress(0.0, desc="Reading the video to extend")
                        info = finish.probe(source)
                        if not info["width"]:
                            raise ValueError("The file to extend has no video.")
                        frame = director.nearest_format(info["width"], info["height"])
                        size = min((director.finished_size(frame, choice) for choice in (director.P720, director.P1080)), key=lambda option: abs(option[0] - info["width"]))
                        if not info["steady"]:
                            original = finish.steady_copy(original, folder / "steady.mp4")
                        if (info["width"], info["height"]) != size:
                            original = finish.framed_copy(original, folder / "framed.mp4", size)
                        working = director.FORMATS[frame][2 if clarity == director.ULTRA else 1]
                        tail = finish.working_tail(original, folder / "tail.mp4", working, director.TAIL_FRAMES)
                    wan = model != director.H3
                    if wan:
                        director.sound_tasks(idea, length, sounds or [], music)  # a wrong choice is reported now, not after the picture is made
                        scripts, direction = director.write_wan_scripts(MEMORY, director.with_person(idea, person), length, speaks=on_camera, framing=framing)
                    else:
                        script, direction = director.write_script(MEMORY, director.with_person(idea, person), length, speaker, sounds or [], music, extend)
                    if spoken:
                        start = 0.05
                        recording = record(words, voice, language, own_voice, length, on_camera, progress, start)
                        speed, lead = pace(recording, length, on_camera)
                        full = director.frame_count(director.part_count(length)) / director.FPS + 1
                        fitted = finish.fit_voice(recording, folder / "voice.wav", speed, lead, full)
                        dry = fitted
                        if on_camera and model != director.H3:
                            fitted = finish.fit_voice(recording, folder / "scene.wav", speed, lead + director.LIP_DELAY, full, finish.IN_SCENE)
                        if on_camera:  # H3's timeline starts with the repeated end of the source
                            before = director.TAIL_FRAMES / director.FPS if extend else 0
                            guide = finish.fit_voice(recording, folder / "guide.wav", speed, lead + before, full + before)
                    if wan:
                        chosen = director.find_character(MEMORY, character)
                        seed = int(chosen["seed"]) if chosen else random.randrange(1, 2 ** 31)  # a saved character always starts from the same seed
                        clips, step = [], ((0.7 if on_camera else 0.9) - start) / len(scripts)
                        for index, script in enumerate(scripts):
                            label = f"Shot {index + 1} of {len(scripts)}" if len(scripts) > 1 else "Video"
                            clips.append(generate(director.wan_settings(script, model, shape, clarity, detail, seed), progress, label, start + step * index, start + step * (index + 1)))
                        progress(0.7 if on_camera else 0.9, desc="Smoothing the movement")
                        raw = finish.join_shots(clips, folder / "shots.mp4", length)
                        if on_camera:
                            try:
                                raw = move_lips(raw, dry, length, folder, progress, 0.71, 0.9, lips)
                            except (Stopped, *ERRORS) as error:
                                gr.Warning(f"The video was saved without lip sync. Use {SOUND} to try again. {error}")
                        try:
                            bed = make_bed(idea, length, sounds, music, folder, progress, 0.91, 0.96)
                        except (Stopped, *ERRORS) as error:  # never lose a finished picture because of its sound
                            gr.Warning(f"The video was saved without generated sound. Use {SOUND} to try again. {error}")
                    else:
                        raw = generate(director.video_settings(script, length, frame, clarity, detail, guide, tail), progress, "Video", start, 0.96)
                    progress(0.97, desc="Finishing the Instagram file")
                    target = self.new_file("extended" if extend else "video")
                    part = folder / "part.mp4" if extend else target
                    finish.finish_video(raw, part, size, length, fitted, 0 if on_camera and not wan or not sounds and music == 'No music' else sound_level / 100, own_sound, own_level / 100, director.SHARPEN[sharpen],
                                        director.TAIL_FRAMES if extend else 0, extend, bed, wan, "Natural" if extend else look)
                    if extend:
                        finish.join(original, part, target)
                    made = {"file": str(target), "idea": idea, "direction": direction}
                    return str(target), made, gr.update(visible=True), None, []
            return guarded(work)

        def show_mode(mode):
            extend, sound = mode == EXTEND, mode == SOUND
            story = gr.update(label="What the video shows") if sound else gr.update(label="What happens next" if extend else "What the video shows", value="")
            return (story, gr.update(visible=extend or sound, label="Video to add sound to" if sound else "Video to extend"), gr.update(visible=not extend),
                    gr.update(maximum=director.MAX_EXTENSION if extend else director.MAX_SECONDS, value=5), "Add sound" if sound else "Extend video" if extend else "Make video", gr.update(visible=False), gr.update(visible=not sound), gr.update(visible=not sound), gr.update(visible=not sound))

        def check(mode, model, idea, source, seconds, speaker, words, own_voice):
            """Ask for what is missing, or go straight on."""
            words = words or ("recorded" if own_voice else "")
            if mode == SOUND:
                if not source:
                    raise gr.Error("Choose the video to add sound to.")
                if director.missing("ready", speaker, words)[1]:
                    raise gr.Error("Write what the voice should say, or choose No voice on the Voice tab.")
                return time.time(), gr.update(visible=False), gr.update(), gr.update(), gr.update()
            if mode == EXTEND and model != director.H3:
                raise gr.Error("Only MiniMax H3 can extend a video. Choose it on the Picture tab. The first time, it downloads about 20 GB.")
            if mode == EXTEND and not source:
                raise gr.Error("Choose the video to extend.")
            try:
                scenes, parts = len(director.split_scenes(idea)), director.part_count(seconds)
            except ValueError as error:
                raise gr.Error(str(error)) from None
            if scenes > parts:
                raise gr.Error(f"{scenes} scenes need at least {scenes * 5} seconds. Make the video longer or use fewer lines.")
            thin, silent = director.missing(idea, speaker, words)
            if thin or silent:
                return gr.update(), gr.update(visible=True), gr.update(visible=thin), gr.update(visible=silent), gr.update(visible=not silent and bool(director.clean(idea)))
            return time.time(), gr.update(visible=False), gr.update(), gr.update(), gr.update()

        def answer(idea, words, who, where, action, say, speaker):
            idea, words = director.with_answers(idea, who, where, action), say if director.clean(say) else words
            thin, silent = director.missing(idea, speaker, words)
            if not director.clean(idea):
                raise gr.Error("Answer at least who or what is in the video.")
            if silent:
                raise gr.Error("Write what the voice should say, or choose No voice on the Voice tab.")
            return idea, words, time.time(), gr.update(visible=False), "", "", "", ""

        def rate(made, verdict, reasons):
            if not verdict:
                return gr.update()
            try:
                learning.rate(MEMORY, made, verdict, reasons)
            except ERRORS as error:
                raise gr.Error(str(error)) from None
            return gr.update(visible=verdict == learning.DISLIKED)

        def collect(path, made):
            try:
                count = learning.add_clip(self.folder() / "nowzuka_training", path, (made or {}).get("idea"))
            except ERRORS as error:
                raise gr.Error(str(error)) from None
            gr.Info(f"Added. Training clips so far: {count}.")

        def draw_looks(look, shape, progress=WangpProgress()):
            def work():
                pictures = []
                for index in range(director.LOOK_COUNT):
                    seed, share = random.randrange(1, 2 ** 31), 1 / director.LOOK_COUNT
                    path = generate(director.look_settings(look, shape, seed), progress, f"Portrait {index + 1} of {director.LOOK_COUNT}", index * share, (index + 1) * share)
                    pictures.append((str(path), seed))
                return gr.update(value=[path for path, _ in pictures], visible=True, selected_index=0), pictures, 0
            return guarded(work)

        def keep_character(name, look, voice, language, pictures, position):
            try:
                path, seed = pictures[position] if pictures else ("", random.randrange(1, 2 ** 31))
                if path:  # the outputs folder gets cleaned up, so the chosen face is kept beside the settings
                    kept = MEMORY.path.parent / "nowzuka_characters"
                    kept.mkdir(parents=True, exist_ok=True)
                    path = shutil.copy(path, kept / f"{seed}{Path(path).suffix}")
                names = director.save_character(MEMORY, name, look, seed, voice, language, path)
            except ERRORS as error:
                raise gr.Error(str(error)) from None
            gr.Info(f"{director.clean(name)} is saved.")
            return gr.update(choices=names, value=director.clean(name))

        def cast(name):
            chosen = director.find_character(MEMORY, name)
            if not chosen:
                return "", gr.update(), gr.update(), gr.update(value=None, visible=False)
            picture = chosen.get("picture")
            return (chosen["look"], gr.update(value=chosen["voice"]) if chosen.get("voice") in director.VOICES else gr.update(),
                    gr.update(value=chosen["language"]) if chosen.get("language") in director.LANGUAGES else gr.update(),
                    gr.update(value=picture, visible=True) if picture and Path(picture).is_file() else gr.update(value=None, visible=False))

        go, made = gr.State(0.0), gr.State(None)
        looks, chosen_look = gr.State([]), gr.State(0)
        mode = gr.Radio([NEW, EXTEND, SOUND], value=NEW, show_label=False, container=False)
        with gr.Column(elem_id="nz-duration") as duration:
            timeline = gr.HTML(screen.strip(5, ""), padding=False)
            seconds = gr.Slider(0, director.MAX_SECONDS, value=5, step=1, label="Drag to set the length in seconds", elem_id="nz-seconds")
            with gr.Row(elem_id="nz-presets"):
                presets = [(value, gr.Button(f"{value} s", size="sm")) for value in (5, 10, 15, 30, 60)]
        with gr.Row():
            with gr.Column(scale=6):
                source = gr.Video(label="Video to extend", sources=["upload"], height=240, visible=False)
                with gr.Tabs():
                    with gr.Tab("Story"):
                        idea = gr.Textbox(label="What the video shows", lines=5, info="Each line is one scene. Say who, where and what happens.",
                                          placeholder="An old tea seller in Fort Kochi pours chai from high up\nCustomers laugh and drink as rain begins")
                        with gr.Column() as shot_box:
                            framing = gr.Radio(list(director.FRAMING), value=next(iter(director.FRAMING)), label="Camera", info="Faces look best close. Choose Place or object for scenes without people.")
                            with gr.Row():
                                character = gr.Dropdown(director.character_names(MEMORY), value=director.NO_CHARACTER, label="Character", info="Your own recurring person. Fills in the look and the voice.", scale=3)
                                face = gr.Image(show_label=False, height=150, visible=False, interactive=False, scale=1, min_width=90)
                            person = gr.Textbox(label="Main person", placeholder="A Malayali fisherman of about 60, dark brown skin, short grey hair, white stubble, faded blue shirt",
                                                info="Optional. Used in every scene, so the person changes less between shots.")
                            with gr.Accordion("Create a character", open=False):
                                cast_name = gr.Textbox(label="Name")
                                cast_look = gr.Textbox(label="Look", lines=4, info="Age, hair, face, clothes, and one or two things nobody else has. Bold details stay the same between videos, small ones do not.")
                                look_button = gr.Button(f"Draw {director.LOOK_COUNT} portraits")
                                look_gallery = gr.Gallery(label="Choose a face", columns=2, height=520, object_fit="contain", visible=False, interactive=False)
                                gr.Markdown("The voice and language chosen on the Voice tab are saved with the character.")
                                cast_button = gr.Button("Save character", variant="primary")
                    with gr.Tab("Voice"):
                        speaker = gr.Radio(director.SPEAKERS, value=director.NO_VOICE, label="Who speaks", info="Person on camera speaks also moves the lips. The voice and lip models download the first time.")
                        with gr.Column(visible=False) as voice_box:
                            words = gr.Textbox(label="What the voice says", lines=3, placeholder="Some journeys start in a cup.")
                            with gr.Row():
                                voice = gr.Dropdown(list(director.VOICES), value=next(iter(director.VOICES)), label="Voice")
                                language = gr.Dropdown(list(director.LANGUAGES), value=next(iter(director.LANGUAGES)), label="Language")
                            own_voice = gr.Audio(label="Or use your own recording", sources=["upload", "microphone"], type="filepath")
                            gr.Markdown("A real person's recording always sounds the most natural. It is used instead of the words above.")
                            lips = gr.Radio(list(director.LIPS), value="Strong", label="Lip movement", info="For Person on camera speaks. Stronger follows the words more and may change the face a little.")
                            voice_button = gr.Button("Listen to the voice first")
                            voice_audio = gr.Audio(label="Voice", interactive=False)
                    with gr.Tab("Sound"):
                        silent_note = gr.Markdown("Sound is made separately after the picture and laid under it. The sound model downloads about 2 GB the first time, and music about 1 GB more.")
                        with gr.Column() as sound_box:
                            sounds = gr.CheckboxGroup(list(director.SOUNDS), value=[director.MATCH], label="Background sounds")
                            with gr.Row():
                                music = gr.Dropdown(list(director.MUSIC), value="No music", label="Music")
                                sound_level = gr.Slider(0, 100, value=60, step=5, label="Volume")
                        with gr.Accordion("Use your own music or sound", open=False):
                            own_sound = gr.Audio(label="Your file", sources=["upload"], type="filepath")
                            own_level = gr.Slider(0, 100, value=50, step=5, label="Its volume")
                    with gr.Tab("Picture") as picture_tab:
                        model = gr.Radio(director.MODELS, value=director.WAN_LARGE, label="Model", info="Wan is already on this laptop. Wan large needs one extra 317 MB file the first time. MiniMax H3 downloads about 20 GB the first time.")
                        shape = gr.Radio(list(director.FORMATS), value=next(iter(director.FORMATS)), label="Instagram format")
                        clarity = gr.Radio(director.CLARITY, value=director.ULTRA, label="Resolution", info="Ultra draws the picture itself larger, which faces need. The others enlarge a smaller picture.")
                        detail = gr.Radio(list(director.DETAIL), value="Balanced", label="Detail", visible=False)
                        look = gr.Radio(list(finish.LOOKS), value="Cinematic", label="Film look", info="Colour grade, glow, vignette and film grain. It can also be added to a finished video on the Edit page.")
                        sharpen = gr.Radio(list(director.SHARPEN), value="Off", label="Sharpening")
                with gr.Column(visible=False, elem_id="nz-ask") as ask:
                    gr.Markdown("### A few details will make this better")
                    with gr.Column(visible=False) as ask_story:
                        who = gr.Textbox(label="Who or what is in it?", placeholder="A fisherman in his sixties with a white mundu")
                        where = gr.Textbox(label="Where does it happen?", placeholder="A misty beach near Kochi at sunrise")
                        action = gr.Textbox(label="What happens?", placeholder="He pulls in the net and finds a glass bottle")
                    with gr.Column(visible=False) as ask_voice:
                        say = gr.Textbox(label="What should the voice say?", placeholder="The sea always gives something back.")
                    with gr.Row():
                        answer_button = gr.Button("Use these answers", variant="primary")
                        skip_button = gr.Button("Make it without them")
                recap = gr.Markdown(elem_id="nz-recap")
                with gr.Row():
                    make_button = gr.Button("Make video", variant="primary", scale=4)
                    stop_button = gr.Button("Stop", scale=1)
            with gr.Column(scale=5, elem_id="nz-monitor"):
                status = WangpProgress.component()
                video = gr.Video(label="Your video", height=560, interactive=False)
                with gr.Column(visible=False) as review:
                    verdict = gr.Radio([learning.LIKED, learning.DISLIKED], label="How is it? Your answer shapes the next videos.")
                    reasons = gr.CheckboxGroup(list(learning.REASONS), label="What is wrong?", visible=False)
                with gr.Row():
                    sound_button = gr.Button("Add sound")
                    extend_button = gr.Button("Extend")
                    edit_button = gr.Button("Edit")
                    collect_button = gr.Button("Add to training clips")

        # duration strip and the one-line recap follow every choice
        gr.on([seconds.change, idea.change, mode.change], lambda length, text, kind: screen.strip(length, text, kind == EXTEND), inputs=[seconds, idea, mode], outputs=[timeline],
              show_progress="hidden", trigger_mode="always_last")
        # the bar starts at 0 so that it lines up with the strip, but a video lasts at least 5 seconds
        seconds.release(lambda value: max(director.MIN_SECONDS, value), inputs=[seconds], outputs=[seconds], show_progress="hidden")
        recap_inputs = [mode, model, seconds, shape, clarity, speaker, words, language, sounds, music, own_sound]
        recap.value = screen.recap(False, model.value, 5, shape.value, clarity.value, speaker.value, "", language.value, sounds.value, music.value, None)
        gr.on([component.change for component in recap_inputs], lambda kind, *rest: screen.recap("sound" if kind == SOUND else kind == EXTEND, *rest), inputs=recap_inputs, outputs=[recap],
              show_progress="hidden", trigger_mode="always_last")
        for value, button in presets:
            button.click(lambda kind, value=value: min(value, director.MAX_EXTENSION) if kind == EXTEND else value, inputs=[mode], outputs=[seconds], show_progress="hidden")

        mode_outputs = [idea, source, shape, seconds, make_button, ask, duration, picture_tab, shot_box]
        mode.input(show_mode, inputs=[mode], outputs=mode_outputs, show_progress="hidden")
        speaker.change(lambda choice, kind: (gr.update(visible=choice != director.NO_VOICE), gr.update(visible=choice != director.ON_CAMERA or kind != director.H3)), inputs=[speaker, model],
                       outputs=[voice_box, sound_box], show_progress="hidden")

        def show_model(kind, choice):
            h3 = kind == director.H3
            return (gr.update(visible=choice != director.ON_CAMERA or not h3), gr.update(visible=not h3),
                    gr.update(choices=[director.P720, director.P1080] if kind == director.WAN_SMALL else director.CLARITY, value=director.ULTRA if kind == director.WAN_LARGE else director.P1080), gr.update(visible=kind != director.WAN_LARGE))

        model.change(show_model, inputs=[model, speaker], outputs=[sound_box, silent_note, clarity, detail], show_progress="hidden")
        def reuse(kind, path, last):
            if not path:
                raise gr.Error("Make a video first.")
            return kind, path, (last or {}).get("idea") or gr.update()

        for button, kind in ((sound_button, SOUND), (extend_button, EXTEND)):
            button.click(lambda path, last, kind=kind: reuse(kind, path, last), inputs=[video, made], outputs=[mode, source, idea], show_progress="hidden").success(
                show_mode, inputs=[mode], outputs=mode_outputs, show_progress="hidden")
        WangpProgress.bind(voice_button.click, test_voice, inputs=[words, voice, language, mode, source, seconds, speaker], outputs=[voice_audio], component=status)
        make_button.click(check, inputs=[mode, model, idea, source, seconds, speaker, words, own_voice], outputs=[go, ask, ask_story, ask_voice, skip_button], show_progress="hidden")
        answer_button.click(answer, inputs=[idea, words, who, where, action, say, speaker], outputs=[idea, words, go, ask, who, where, action, say], show_progress="hidden")
        skip_button.click(lambda: (time.time(), gr.update(visible=False)), outputs=[go, ask], show_progress="hidden")
        WangpProgress.bind(go.change, make, inputs=[mode, model, idea, person, character, framing, source, seconds, shape, clarity, detail, look, sharpen, speaker, words, voice, language, own_voice, lips, sounds, music, sound_level, own_sound, own_level],
                           outputs=[video, made, review, verdict, reasons], component=status)
        stop_button.click(stop, queue=False)
        gr.on([verdict.input, reasons.input], rate, inputs=[made, verdict, reasons], outputs=[reasons], show_progress="hidden")
        collect_button.click(collect, inputs=[video, made])
        WangpProgress.bind(look_button.click, draw_looks, inputs=[cast_look, shape], outputs=[look_gallery, looks, chosen_look], component=status)

        def choose_look(event: gr.SelectData):
            return event.index

        look_gallery.select(choose_look, outputs=[chosen_look], show_progress="hidden")
        character.change(cast, inputs=[character], outputs=[person, voice, language, face], show_progress="hidden")
        cast_button.click(keep_character, inputs=[cast_name, cast_look, voice, language, looks, chosen_look], outputs=[character], show_progress="hidden")
        self.extend_parts = mode, source, show_mode, mode_outputs
        return video, edit_button

    def create_learn(self, page):
        folder = self.folder() / "nowzuka_training"

        def add(path, description):
            try:
                learning.add_clip(folder, path, description)
            except ERRORS as error:
                raise gr.Error(str(error)) from None
            return learning.clip_status(folder), None, ""

        def save_rules(text):
            text = director.clean(text)
            if len(text) > learning.MAX_RULES:
                raise gr.Error(f"Keep it under {learning.MAX_RULES} characters. This is {len(text)}.")
            try:
                MEMORY.save(rules=text)
            except OSError as error:
                raise gr.Error(str(error)) from None
            gr.Info("Saved. Every new video follows this.")
            return text

        with gr.Row():
            with gr.Column():
                gr.Markdown("### What it has learned")
                learned = gr.Markdown()
                gr.Markdown("### Always follow")
                rules = gr.Textbox(show_label=False, container=False, lines=4, placeholder="People wear everyday Kerala clothes. Streets look lived in, not perfect.")
                rules_button = gr.Button("Save", variant="primary")
            with gr.Column():
                gr.Markdown("### Training clips")
                clip_count = gr.Markdown()
                clip = gr.Video(label="A clip you filmed or have the right to use", sources=["upload"], height=260)
                description = gr.Textbox(label="Describe the clip", lines=2, placeholder="A woman in a yellow saree buys flowers at a crowded Kochi market")
                clip_button = gr.Button("Add clip")
                gr.Markdown("Collecting clips does not train the model yet. Training needs a rented graphics card with far more memory than this laptop has. The clips are saved in the layout that training needs.")
        page.select(lambda: (learning.summary(MEMORY), learning.clip_status(folder), MEMORY.load()["rules"]), outputs=[learned, clip_count, rules], show_progress="hidden")
        rules_button.click(save_rules, inputs=[rules], outputs=[rules])
        clip_button.click(add, inputs=[clip, description], outputs=[clip_count, clip, description])

    def create_edit(self):
        def attempt(work):
            try:
                return work()
            except ERRORS as error:
                raise gr.Error(str(error)) from None

        def view(project, number):
            number = max(1, min(project["frames"], int(number or 1)))
            picture = editor.frame(project, number - 1)
            state = " (deleted)" if number - 1 in editor.deleted_frames(project) else ""
            label = f"Frame {number} of {project['frames']}, {(number - 1) / director.FPS:.2f} seconds{state}"
            return gr.update(value={"background": picture, "layers": [], "composite": picture}, label=label)

        def open_video(path):
            if not path:
                return None, gr.update(visible=False), gr.update(), gr.update(), gr.update(), "", 0, 0
            def work():
                project = editor.open_project(path)
                return (project, gr.update(visible=True), gr.update(maximum=project["frames"], value=1), view(project, 1), 1, editor.describe(project), 0, round(project["frames"] / director.FPS, 2))
            return attempt(work)

        def show(project, number):
            return attempt(lambda: view(project, number)) if project else gr.update()

        def step(project, number, change):
            return max(1, min(project["frames"], int(number) + change)) if project else number

        def changed(project, number, work):
            def apply():
                if not project:
                    raise ValueError("Choose a video first.")
                updated = work(project)
                return updated, view(updated, number), editor.describe(updated)
            return attempt(apply)

        def paint(project, number, last, value):
            return changed(project, number, lambda p: editor.paint(p, *editor.check_range(p, number, max(int(last or 0), int(number))), value))

        def hold(project, number, last):
            return changed(project, number, lambda p: editor.hold(p, *editor.check_range(p, number, max(int(last or 0), int(number)))))

        def delete(project, number, last):
            return changed(project, number, lambda p: editor.delete(p, *editor.check_range(p, number, max(int(last or 0), int(number)))))

        def play(project, number, last):
            def work():
                if not project:
                    raise ValueError("Choose a video first.")
                return gr.update(value=editor.play_part(project, *editor.check_range(project, number, max(int(last or 0), int(number))), context=12), visible=True)
            return attempt(work)

        def fix(project, number, last, value, prompt, change, detail, lips, progress=WangpProgress()):
            def work():
                if not project:
                    raise ValueError("Choose a video first.")
                if not h3_ready():
                    raise ValueError("Fixing a part needs MiniMax H3, which is not on this laptop yet. Make one video with it first. It downloads about 20 GB.")
                first, end = editor.check_range(project, number, max(int(last or 0), int(number)))
                begin, length = director.fix_section(first, end, project["frames"])
                shape, lips_on = director.nearest_format(project["width"], project["height"]), bool(lips and project["audio"])
                director.fix_settings(prompt, length, shape, detail, change, "", "", True, lips_on)  # refuse a bad request before any slow work
                progress(0.0, desc="Preparing the part to fix")
                guide, mask, area = editor.fix_inputs(project, first, end, begin, length, director.FORMATS[shape][1], editor.strokes_of(project, value), lips_on)
                settings = director.fix_settings(prompt, length, shape, detail, change, guide, mask, min(project["width"], project["height"]) > 800, lips_on)
                new = self.generate(settings, progress, "Fix", 0.02, 0.95)
                progress(0.96, desc="Blending the new part in")
                updated = editor.keep_fix(project, first, end, begin, new, area)
                return updated, view(updated, number), editor.describe(updated), gr.update(value=editor.play_part(updated, first, end, context=12), visible=True)
            return self.guarded(work)

        def undo(project, number):
            return changed(project, number, lambda p: {**p, "changes": p["changes"][:-1]})

        def save(project, start, end, brightness, contrast, colour, look, sharpen, caption, text_style, position, volume, progress=WangpProgress()):
            def work():
                if not project:
                    raise ValueError("Choose a video first.")
                return str(editor.save(project, self.new_file("edited"), start or 0, end or 0, brightness / 100, 1 + contrast / 100, 1 + colour / 100, director.SHARPEN[sharpen],
                                       caption or "", position, volume / 100, progress, look, text_style)), gr.update(visible=True)
            return attempt(work)

        project = gr.State(None)
        with gr.Accordion("Video to edit", open=True):
            source = gr.Video(show_label=False, sources=["upload"], height=240)
        with gr.Column(visible=False) as tools:
            with gr.Row(equal_height=True):
                back = gr.Button("Previous frame", scale=1)
                number = gr.Slider(1, 2, value=1, step=1, label="Frame", scale=6, elem_id="nz-frame")
                forward = gr.Button("Next frame", scale=1)
            with gr.Row():
                with gr.Column(scale=6):
                    canvas = gr.ImageEditor(label="Frame", type="pil", image_mode="RGBA", layers=False, height=640, sources=["upload"], transforms=[], brush=gr.Brush(default_size=28))
                    gr.Markdown("To draw or mark an area, choose the brush beside the frame first.")
                with gr.Column(scale=5):
                    last = gr.Number(value=1, precision=0, label="Last frame of the part", info="The part starts at the frame you see. 24 frames are one second.")
                    with gr.Tabs():
                        with gr.Tab("Fix with AI"):
                            fix_prompt = gr.Textbox(label="How should this part look?", lines=3, info="Paint over the bad area to change only that. Paint nothing to redo the whole picture. Up to 5 seconds at a time.",
                                                    placeholder="His right hand has five normal fingers and holds the glass firmly")
                            fix_change = gr.Radio(list(director.FIX_STRENGTH), value="Completely", label="How much to change")
                            fix_detail = gr.Radio(list(director.DETAIL), value="Best", label="Detail")
                            fix_lips = gr.Checkbox(value=False, label="Match lips to the voice")
                            with gr.Row():
                                fix_button = gr.Button("Fix this part", variant="primary", scale=4)
                                stop_button = gr.Button("Stop", scale=1)
                            fix_status = WangpProgress.component()
                        with gr.Tab("Frames"):
                            paint_button = gr.Button("Keep my drawing", variant="primary")
                            hold_button = gr.Button("Replace with the frame before")
                            delete_button = gr.Button("Delete")
                        with gr.Tab("Whole video"):
                            with gr.Row():
                                start = gr.Number(value=0, label="Start at second")
                                end = gr.Number(value=0, label="End at second")
                            look = gr.Radio(list(finish.LOOKS), value="Natural", label="Film look")
                            brightness = gr.Slider(-30, 30, value=0, step=1, label="Brightness")
                            contrast = gr.Slider(-50, 50, value=0, step=1, label="Contrast")
                            colour = gr.Slider(-100, 100, value=0, step=1, label="Colour")
                            volume = gr.Slider(0, 150, value=100, step=5, label="Volume")
                            sharpen = gr.Radio(list(director.SHARPEN), value="Off", label="Sharpening")
                            caption = gr.Textbox(label="Text on the video", lines=2)
                            text_style = gr.Radio(editor.TEXT_STYLES, value="Cinematic title", label="Text style")
                            position = gr.Radio(list(editor.POSITIONS), value="Bottom", label="Text position")
                    play_button = gr.Button("Play this part")
                    part = gr.Video(label="This part, with half a second around it", height=300, interactive=False, visible=False)
                    with gr.Accordion("Changes", open=True):
                        changes = gr.Markdown()
                        undo_button = gr.Button("Undo last change", size="sm")
            save_button = gr.Button("Save edited video", variant="primary")
            status = WangpProgress.component()
            with gr.Column(visible=False) as result:
                saved = gr.Video(label="Edited video", height=480, interactive=False)
                extend_button = gr.Button("Extend this video")

        opened = [project, tools, number, canvas, last, changes, start, end]
        source.upload(open_video, inputs=[source], outputs=opened)
        source.clear(lambda: open_video(None), outputs=opened)
        number.change(show, inputs=[project, number], outputs=[canvas], show_progress="hidden")
        number.change(lambda value: value, inputs=[number], outputs=[last], show_progress="hidden")
        back.click(lambda p, n: step(p, n, -1), inputs=[project, number], outputs=[number], show_progress="hidden")
        forward.click(lambda p, n: step(p, n, 1), inputs=[project, number], outputs=[number], show_progress="hidden")
        play_button.click(play, inputs=[project, number, last], outputs=[part])
        WangpProgress.bind(fix_button.click, fix, inputs=[project, number, last, canvas, fix_prompt, fix_change, fix_detail, fix_lips], outputs=[project, canvas, changes, part], component=fix_status)
        stop_button.click(self.stop, queue=False)
        paint_button.click(paint, inputs=[project, number, last, canvas], outputs=[project, canvas, changes])
        hold_button.click(hold, inputs=[project, number, last], outputs=[project, canvas, changes])
        delete_button.click(delete, inputs=[project, number, last], outputs=[project, canvas, changes])
        undo_button.click(undo, inputs=[project, number], outputs=[project, canvas, changes])
        WangpProgress.bind(save_button.click, save, inputs=[project, start, end, brightness, contrast, colour, look, sharpen, caption, text_style, position, volume], outputs=[saved, result], component=status)
        return source, saved, extend_button, (open_video, opened)
