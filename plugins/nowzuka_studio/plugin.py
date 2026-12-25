import tempfile
from pathlib import Path

import gradio as gr

from shared.gradio.progress import WangpProgress
from shared.utils.plugins import WAN2GPPlugin

from . import director, finish

MEMORY = director.Memory(Path(__file__).resolve().parents[2] / "settings" / "nowzuka_studio.json")


class Stopped(Exception):
    pass


class NowzukaStudioPlugin(WAN2GPPlugin):
    def setup_ui(self):
        self.add_tab(tab_id="NowzukaStudio", label="Nowzuka Studio", component_constructor=self.create_ui)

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
                return None
            except (ValueError, RuntimeError, OSError) as error:
                raise gr.Error(str(error)) from None
            finally:
                active["busy"] = False

        def say(words, voice, language, progress, end):
            return generate(director.voice_settings(words, voice, language), progress, "Voice", 0.0, end)

        def write(idea, realism, seconds, speaker, look):
            try:
                return director.write_script(MEMORY, idea, realism, seconds, speaker, look)
            except (ValueError, OSError) as error:
                raise gr.Error(str(error)) from None

        def test_voice(words, voice, language, seconds, progress=WangpProgress()):
            def work():
                path = say(words, voice, language, progress, 1.0)
                try:
                    director.voice_speed(finish.probe(path)["seconds"], seconds)
                except ValueError as error:
                    gr.Warning(str(error))
                return path
            path = guarded(work)
            return gr.update() if path is None else path

        def produce(script, seconds, speaker, words, voice, language, shape, quality, progress):
            seconds = director.check_seconds(seconds)
            director.video_settings(script, seconds, shape, quality)  # refuse a bad script before any slow work
            with tempfile.TemporaryDirectory(prefix="nowzuka_") as folder:
                fitted, on_camera, start = None, speaker == director.ON_CAMERA, 0.0
                if speaker != director.NO_VOICE:
                    start = 0.05
                    spoken = say(words, voice, language, progress, start)
                    speed = director.voice_speed(finish.probe(spoken)["seconds"], seconds)
                    length = director.frame_count(director.part_count(seconds)) / director.FPS + 1
                    fitted = finish.fit_voice(spoken, Path(folder) / "voice.wav", speed, director.VOICE_LEAD, length)
                settings = director.video_settings(script, seconds, shape, quality, fitted if on_camera else None)
                raw = Path(generate(settings, progress, "Video", start, 0.97))
                progress(0.98, desc="Finishing the Instagram file")
                target = raw.with_name(raw.stem[:80] + "_instagram.mp4")
                return str(finish.finish_video(raw, target, director.FORMATS[shape][0], seconds, fitted, mix=not on_camera))

        def make(idea, realism, seconds, speaker, look, words, voice, language, shape, quality, progress=WangpProgress()):
            def work():
                if speaker != director.NO_VOICE:
                    director.voice_settings(words, voice, language)
                script = director.write_script(MEMORY, idea, realism, seconds, speaker, look)
                return produce(script, seconds, speaker, words, voice, language, shape, quality, progress), script
            return guarded(work) or (gr.update(), gr.update())

        def make_from_script(script, seconds, speaker, words, voice, language, shape, quality, progress=WangpProgress()):
            path = guarded(lambda: produce(script, seconds, speaker, words, voice, language, shape, quality, progress))
            return gr.update() if path is None else path

        def stop():
            active["stop"] = True
            job = active["job"]
            if job is not None and not job.done:
                job.cancel()

        with gr.Row():
            with gr.Column():
                idea = gr.Textbox(label="What the video shows", lines=3, info="One line for one scene. Add more lines for more scenes.",
                                  placeholder="An old tea seller in Fort Kochi pours chai from high up\nCustomers laugh and drink as rain begins")
                seconds = gr.Slider(director.MIN_SECONDS, director.MAX_SECONDS, value=15, step=1, label="Video length in seconds",
                                    info="Every 5 seconds is one more part to make, so longer videos take longer.")
                shape = gr.Radio(list(director.FORMATS), value=next(iter(director.FORMATS)), label="Instagram format")
                quality = gr.Radio(director.QUALITIES, value=director.HIGH, label="Quality")
                speaker = gr.Radio(director.SPEAKERS, value=director.NARRATOR, label="Voice")
                with gr.Group() as voice_group:
                    words = gr.Textbox(label="What the voice says", lines=3, placeholder="Some journeys start in a cup.")
                    with gr.Row():
                        voice = gr.Dropdown(list(director.VOICES), value=next(iter(director.VOICES)), label="Voice type")
                        language = gr.Dropdown(list(director.LANGUAGES), value=next(iter(director.LANGUAGES)), label="Language")
                    voice_button = gr.Button("Listen to the voice first")
                    voice_audio = gr.Audio(label="Voice", interactive=False)
                realism = gr.Radio(director.LOOKS, value="Cinematic", label="Real-life look")
                look = gr.Textbox(label="Page look (optional, used in every video)", value=lambda: MEMORY.load()["look"], placeholder="A small teal cloth somewhere in the scene")
                make_button = gr.Button("Make Instagram video", variant="primary")
                with gr.Row():
                    write_button = gr.Button("Write script only")
                    stop_button = gr.Button("Stop")
            with gr.Column():
                video = gr.Video(label="Finished video", height=560)
                status = WangpProgress.component()
                script = gr.Textbox(label="Script", lines=10, info="Write a script, edit it, then make the video from it. Write it again after changing the length or voice.")
                script_button = gr.Button("Make video from this script")

        speaker.change(lambda choice: gr.update(visible=choice != director.NO_VOICE), inputs=[speaker], outputs=[voice_group], show_progress="hidden")
        plan, delivery = [idea, realism, seconds, speaker, look], [words, voice, language, shape, quality]
        write_button.click(write, inputs=plan, outputs=[script])
        WangpProgress.bind(voice_button.click, test_voice, inputs=[words, voice, language, seconds], outputs=[voice_audio], component=status)
        WangpProgress.bind(make_button.click, make, inputs=plan + delivery, outputs=[video, script], component=status)
        WangpProgress.bind(script_button.click, make_from_script, inputs=[script, seconds, speaker] + delivery, outputs=[video], component=status)
        stop_button.click(stop, queue=False)
