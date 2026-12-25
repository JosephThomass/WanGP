import tempfile
from datetime import datetime
from pathlib import Path

import gradio as gr

from shared.gradio.progress import WangpProgress
from shared.utils.plugins import WAN2GPPlugin

from . import director, editor, finish

ROOT = Path(__file__).resolve().parents[2]
MEMORY = director.Memory(ROOT / "settings" / "nowzuka_studio.json")
NEW, EXTEND = "New video", "Extend a video"
ERRORS = (ValueError, RuntimeError, OSError)


class Stopped(Exception):
    pass


class NowzukaStudioPlugin(WAN2GPPlugin):
    def setup_ui(self):
        self.request_global("server_config")
        self.add_tab(tab_id="NowzukaStudio", label="Nowzuka Studio", component_constructor=self.create_ui)

    def new_file(self, kind) -> Path:
        folder = Path(self.server_config.get("save_path") or "outputs")
        folder = folder if folder.is_absolute() else ROOT / folder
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
        with gr.Tabs() as pages:
            with gr.Tab("Make", id="make"):
                finished, send_to_edit = self.create_make()
            with gr.Tab("Edit", id="edit"):
                source, saved, send_to_extend, opened = self.create_edit()
        mode, extend_source, show_mode, mode_outputs = self.extend_parts
        send_to_edit.click(lambda path: (gr.update(selected="edit"), path) if path else (gr.update(), gr.update()), inputs=[finished], outputs=[pages, source]).then(
            opened[0], inputs=[source], outputs=opened[1], show_progress="hidden")
        send_to_extend.click(lambda path: (gr.update(selected="make"), EXTEND, path) if path else (gr.update(), gr.update(), gr.update()),
                             inputs=[saved], outputs=[pages, mode, extend_source]).then(show_mode, inputs=[mode], outputs=mode_outputs, show_progress="hidden")

    def create_make(self):
        generate, guarded, stop = self.generate, self.guarded, self.stop

        def test_voice(words, voice, language, seconds, progress=WangpProgress()):
            def work():
                path = generate(director.voice_settings(words, voice, language), progress, "Voice", 0.0, 1.0)
                try:
                    director.voice_speed(finish.probe(path)["seconds"], seconds)
                except ValueError as error:
                    gr.Warning(str(error))
                return path
            return guarded(work)

        def make(mode, idea, source, seconds, shape, clarity, detail, sharpen, speaker, words, voice, language, sounds, music, sound_level, own_sound, own_level, progress=WangpProgress()):
            def work():
                length, extend, on_camera = director.check_seconds(seconds), mode == EXTEND, speaker == director.ON_CAMERA
                if extend and not source:
                    raise ValueError("Choose the video to extend.")
                spoken = None if speaker == director.NO_VOICE else director.voice_settings(words, voice, language)
                with tempfile.TemporaryDirectory(prefix="nowzuka_") as name:
                    folder, tail, original, fitted, guide, start = Path(name), None, source, None, None, 0.0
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
                    script = director.write_script(MEMORY, idea, length, speaker, sounds or [], music, extend)
                    if spoken:
                        start = 0.05
                        recording = generate(spoken, progress, "Voice", 0.0, start)
                        speed = director.voice_speed(finish.probe(recording)["seconds"], length)
                        full = director.frame_count(director.part_count(length)) / director.FPS + 1
                        fitted = finish.fit_voice(recording, folder / "voice.wav", speed, director.VOICE_LEAD, full)
                        if on_camera:  # H3's timeline starts with the repeated end of the source
                            before = director.TAIL_FRAMES / director.FPS if extend else 0
                            guide = finish.fit_voice(recording, folder / "guide.wav", speed, director.VOICE_LEAD + before, full + before)
                    settings = director.video_settings(script, length, frame, clarity, detail, guide, tail)
                    raw = generate(settings, progress, "Video", start, 0.96)
                    progress(0.97, desc="Finishing the Instagram file")
                    target = self.new_file("extended" if extend else "video")
                    part = folder / "part.mp4" if extend else target
                    finish.finish_video(raw, part, size, length, fitted, 0 if on_camera or not sounds and music == 'No music' else sound_level / 100, own_sound, own_level / 100, director.SHARPEN[sharpen],
                                        director.TAIL_FRAMES if extend else 0, extend)
                    if extend:
                        finish.join(original, part, target)
                    return str(target)
            return guarded(work)

        def show_mode(mode):
            extend = mode == EXTEND
            return (gr.update(label="What happens next" if extend else "What the video shows", value=""), gr.update(visible=extend), gr.update(visible=not extend),
                    gr.update(label="Seconds to add" if extend else "Video length in seconds", maximum=director.MAX_EXTENSION if extend else director.MAX_SECONDS, value=5),
                    "Extend video" if extend else "Make video")

        with gr.Row():
            with gr.Column():
                mode = gr.Radio([NEW, EXTEND], value=NEW, show_label=False)
                source = gr.Video(label="Video to extend", sources=["upload"], height=260, visible=False)
                idea = gr.Textbox(label="What the video shows", lines=3, info="One line for one scene. Add more lines for more scenes.",
                                  placeholder="An old tea seller in Fort Kochi pours chai from high up\nCustomers laugh and drink as rain begins")
                seconds = gr.Slider(director.MIN_SECONDS, director.MAX_SECONDS, value=5, step=1, label="Video length in seconds", info="Every 5 seconds is one more part to make.")
                shape = gr.Radio(list(director.FORMATS), value=next(iter(director.FORMATS)), label="Instagram format")
                with gr.Accordion("Clarity", open=True):
                    clarity = gr.Radio(director.CLARITY, value=director.P1080, label="Resolution")
                    with gr.Row():
                        detail = gr.Radio(list(director.DETAIL), value="Best", label="Detail")
                        sharpen = gr.Radio(list(director.SHARPEN), value="Light", label="Sharpening")
                with gr.Accordion("Voice", open=True):
                    speaker = gr.Radio(director.SPEAKERS, value=director.NARRATOR, show_label=False)
                    with gr.Column() as voice_box:
                        words = gr.Textbox(label="What the voice says", lines=2, placeholder="Some journeys start in a cup.")
                        with gr.Row():
                            voice = gr.Dropdown(list(director.VOICES), value=next(iter(director.VOICES)), label="Voice type")
                            language = gr.Dropdown(list(director.LANGUAGES), value=next(iter(director.LANGUAGES)), label="Language")
                        voice_button = gr.Button("Listen to the voice first")
                        voice_audio = gr.Audio(label="Voice", interactive=False)
                with gr.Accordion("Sound", open=True):
                    with gr.Column() as sound_box:
                        sounds = gr.CheckboxGroup(list(director.SOUNDS), value=[director.MATCH], label="Background sounds")
                        with gr.Row():
                            music = gr.Dropdown(list(director.MUSIC), value="No music", label="Music")
                            sound_level = gr.Slider(0, 100, value=60, step=5, label="Sound and music volume")
                    own_sound = gr.Audio(label="Your own music or sound (optional)", sources=["upload"], type="filepath")
                    own_level = gr.Slider(0, 100, value=50, step=5, label="Your sound's volume")
                make_button = gr.Button("Make video", variant="primary")
                stop_button = gr.Button("Stop")
            with gr.Column():
                video = gr.Video(label="Finished video", height=600, interactive=False)
                status = WangpProgress.component()
                with gr.Row():
                    extend_button = gr.Button("Extend this video")
                    edit_button = gr.Button("Edit this video")

        mode_outputs = [idea, source, shape, seconds, make_button]
        mode.input(show_mode, inputs=[mode], outputs=mode_outputs, show_progress="hidden")
        speaker.change(lambda choice: (gr.update(visible=choice != director.NO_VOICE), gr.update(visible=choice != director.ON_CAMERA)), inputs=[speaker], outputs=[voice_box, sound_box], show_progress="hidden")
        extend_button.click(lambda path: (EXTEND, path) if path else (gr.update(), gr.update()), inputs=[video], outputs=[mode, source]).then(
            show_mode, inputs=[mode], outputs=mode_outputs, show_progress="hidden")
        WangpProgress.bind(voice_button.click, test_voice, inputs=[words, voice, language, seconds], outputs=[voice_audio], component=status)
        WangpProgress.bind(make_button.click, make, inputs=[mode, idea, source, seconds, shape, clarity, detail, sharpen, speaker, words, voice, language, sounds, music, sound_level, own_sound, own_level],
                           outputs=[video], component=status)
        stop_button.click(stop, queue=False)
        self.extend_parts = mode, source, show_mode, mode_outputs
        return video, edit_button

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
                return editor.play_part(project, *editor.check_range(project, number, max(int(last or 0), int(number))), context=12)
            return attempt(work)

        def fix(project, number, last, value, prompt, change, detail, lips, progress=WangpProgress()):
            def work():
                if not project:
                    raise ValueError("Choose a video first.")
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
                return updated, view(updated, number), editor.describe(updated), editor.play_part(updated, first, end, context=12)
            return self.guarded(work)

        def undo(project, number):
            return changed(project, number, lambda p: {**p, "changes": p["changes"][:-1]})

        def save(project, start, end, brightness, contrast, colour, sharpen, caption, position, volume, progress=WangpProgress()):
            def work():
                if not project:
                    raise ValueError("Choose a video first.")
                return str(editor.save(project, self.new_file("edited"), start or 0, end or 0, brightness / 100, 1 + contrast / 100, 1 + colour / 100, director.SHARPEN[sharpen],
                                       caption or "", position, volume / 100, progress))
            return attempt(work)

        project = gr.State(None)
        source = gr.Video(label="Video to edit", sources=["upload"], height=260)
        with gr.Column(visible=False) as tools:
            with gr.Row():
                with gr.Column():
                    with gr.Row():
                        back = gr.Button("◀ Previous frame")
                        forward = gr.Button("Next frame ▶")
                    number = gr.Slider(1, 2, value=1, step=1, label="Frame")
                    gr.Markdown("To draw or mark an area, choose the brush beside the frame first.")
                    canvas = gr.ImageEditor(label="Frame", type="pil", image_mode="RGBA", layers=False, height=620, sources=["upload"], transforms=[], brush=gr.Brush(default_size=12))
                    last = gr.Number(value=1, precision=0, label="Last frame of the part", info="The part starts at the frame you see. Leave this number to change one frame only. 24 frames are one second.")
                    play_button = gr.Button("Play this part")
                    part = gr.Video(label="This part, with half a second around it", height=320, interactive=False)
                    with gr.Group():
                        fix_prompt = gr.Textbox(label="Fix this part with AI: how should it look?", lines=2, info="Paint over the bad area to change only that. Paint nothing to redo the whole picture. Up to 5 seconds at a time.",
                                                placeholder="His right hand has five normal fingers and holds the glass firmly")
                        with gr.Row():
                            fix_change = gr.Radio(list(director.FIX_STRENGTH), value="Completely", label="How much to change")
                            fix_detail = gr.Radio(list(director.DETAIL), value="Best", label="Detail")
                        fix_lips = gr.Checkbox(value=False, label="Match lips to the voice")
                        with gr.Row():
                            fix_button = gr.Button("Fix this part", variant="primary")
                            stop_button = gr.Button("Stop")
                    fix_status = WangpProgress.component()
                    with gr.Row():
                        paint_button = gr.Button("Keep my drawing")
                        hold_button = gr.Button("Replace with the frame before")
                        delete_button = gr.Button("Delete")
                    changes = gr.Markdown()
                    undo_button = gr.Button("Undo last change")
                with gr.Column():
                    with gr.Row():
                        start = gr.Number(value=0, label="Start at second")
                        end = gr.Number(value=0, label="End at second")
                    with gr.Row():
                        brightness = gr.Slider(-30, 30, value=0, step=1, label="Brightness")
                        contrast = gr.Slider(-50, 50, value=0, step=1, label="Contrast")
                        colour = gr.Slider(-100, 100, value=0, step=1, label="Colour")
                    sharpen = gr.Radio(list(director.SHARPEN), value="Off", label="Sharpening")
                    caption = gr.Textbox(label="Text on the video", lines=2)
                    position = gr.Radio(list(editor.POSITIONS), value="Bottom", label="Text position")
                    volume = gr.Slider(0, 150, value=100, step=5, label="Volume")
                    save_button = gr.Button("Save edited video", variant="primary")
                    status = WangpProgress.component()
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
        WangpProgress.bind(save_button.click, save, inputs=[project, start, end, brightness, contrast, colour, sharpen, caption, position, volume], outputs=[saved], component=status)
        return source, saved, extend_button, (open_video, opened)
