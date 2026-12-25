from pathlib import Path

import gradio as gr

from shared.gradio.progress import WangpProgress
from shared.utils.plugins import WAN2GPPlugin

from . import director

MEMORY = director.Memory(Path(__file__).resolve().parents[2] / "settings" / "nowzuka_studio.json")


class NowzukaStudioPlugin(WAN2GPPlugin):
    def setup_ui(self):
        self.add_tab(tab_id="NowzukaStudio", label="Nowzuka Studio", component_constructor=self.create_ui)

    def create_ui(self, api_session):
        active = {"job": None}

        def write(idea, level, seconds, method, look, line, language, music, takes):
            try:
                scripts = director.write_scripts(MEMORY, idea, level, seconds, method, look, line, language, music, takes)
            except ValueError as error:
                raise gr.Error(str(error)) from None
            except OSError as error:
                raise gr.Error(f"Could not save the recent-looks file: {error}") from None
            if warning := director.speech_warning(line):
                gr.Warning(warning)
            return scripts

        def run(scripts, seconds, method, shape, model, progress):
            if active["job"] is not None and not active["job"].done:
                raise gr.Error("Nowzuka Studio is already making a video.")
            try:
                tasks = [director.build_settings(script, seconds, method, shape, model) for script in scripts]
            except ValueError as error:
                raise gr.Error(str(error)) from None

            class Callbacks:
                ratio = 0.0

                def on_status(self, status):
                    if status := str(status or "").strip():
                        progress(self.ratio, desc=status)

                def on_progress(self, update):
                    self.ratio = max(0.0, min(1.0, float(getattr(update, "progress", 0) or 0) / 100))
                    progress(self.ratio, desc=str(getattr(update, "status", "") or "Generating"))

            job = active["job"] = api_session.submit_manifest(tasks, callbacks=Callbacks())
            try:
                result = job.result()
            finally:
                if active["job"] is job:
                    active["job"] = None
            errors = [str(error) for error in result.errors or [] if not error.cancelled]
            if result.generated_files:
                if errors:
                    gr.Warning(f"Some takes failed: {errors[0]}")
                return list(result.generated_files)
            if result.cancelled:
                return gr.update()
            raise gr.Error(errors[0] if errors else "WanGP finished without making a video.")

        def preview(*values):
            return write(*values, 1)[0]

        def make(idea, level, seconds, method, look, line, language, music, takes, shape, model, progress=WangpProgress()):
            scripts = write(idea, level, seconds, method, look, line, language, music, takes)
            return run(scripts, seconds, method, shape, model, progress)

        def make_from_script(script, seconds, method, shape, model, progress=WangpProgress()):
            return run([script], seconds, method, shape, model, progress)

        def stop():
            if active["job"] is not None and not active["job"].done:
                active["job"].cancel()

        with gr.Row():
            with gr.Column():
                idea = gr.Textbox(label="Your idea", lines=3, placeholder="A tea seller in Kochi whose steam turns into tiny boats")
                level = gr.Radio(director.LEVELS, value="Creative", label="Originality")
                with gr.Row():
                    seconds = gr.Radio([(f"{value} seconds", value) for value in director.FRAMES], value=15, label="Length")
                    shape = gr.Radio(list(director.SHAPES), value="Vertical 9:16", label="Shape")
                method = gr.Radio(director.METHODS, value=director.LINKED, label="How to make 10 and 15 seconds",
                                  info="Linked parts need less video memory. One generation usually holds together better.")
                model = gr.Dropdown(list(director.MODELS), value=next(iter(director.MODELS)), label="Model", info="Downloads the first time you use it.")
                takes = gr.Slider(1, 4, value=1, step=1, label="Different takes", info="Each take gets its own style, camera and story turn.")
                with gr.Accordion("Voice, music and series look", open=False):
                    line = gr.Textbox(label="Spoken line (optional)", placeholder="Some journeys start in a cup.")
                    language = gr.Dropdown(["English", "Hindi"], value="English", label="Language of the line", allow_custom_value=True)
                    music = gr.Dropdown(list(director.MUSIC), value="No music", label="Music")
                    look = gr.Textbox(label="Series look (used in every video)", value=lambda: MEMORY.load()["look"], placeholder="Teal and orange accents, a small paper boat somewhere in the scene")
                make_button = gr.Button("Make video", variant="primary")
                with gr.Row():
                    preview_button = gr.Button("Write script only")
                    stop_button = gr.Button("Stop")
            with gr.Column():
                videos = gr.Gallery(label="Videos", columns=2, object_fit="contain")
                status = WangpProgress.component()
                script = gr.Textbox(label="Script", lines=12, info="Write a script, edit it, then make the video from it. Write it again after changing the length or method.")
                script_button = gr.Button("Make video from this script")

        choices = [idea, level, seconds, method, look, line, language, music]
        preview_button.click(preview, inputs=choices, outputs=[script])
        WangpProgress.bind(make_button.click, make, inputs=choices + [takes, shape, model], outputs=[videos], component=status)
        WangpProgress.bind(script_button.click, make_from_script, inputs=[script, seconds, method, shape, model], outputs=[videos], component=status)
        stop_button.click(stop, queue=False)
