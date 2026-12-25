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

        def write(idea, realism, seconds, engine, look, line, language, music):
            try:
                script = director.write_script(MEMORY, idea, realism, seconds, engine, look, line, language, music)
            except ValueError as error:
                raise gr.Error(str(error)) from None
            except OSError as error:
                raise gr.Error(f"Could not save the recent-looks file: {error}") from None
            if engine == director.H3 and (warning := director.speech_warning(line)):
                gr.Warning(warning)
            return script

        def run(script, seconds, engine, shape, quality, progress):
            if active["job"] is not None and not active["job"].done:
                raise gr.Error("Nowzuka Studio is already making a video.")
            try:
                task = director.build_settings(script, seconds, engine, shape, quality)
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

            job = active["job"] = api_session.submit_task(task, callbacks=Callbacks())
            try:
                result = job.result()
            finally:
                if active["job"] is job:
                    active["job"] = None
            errors = [str(error) for error in result.errors or [] if not error.cancelled]
            if result.generated_files:
                return result.generated_files[-1]
            if result.cancelled:
                return gr.update()
            raise gr.Error(errors[0] if errors else "WanGP finished without making a video.")

        def make(idea, realism, seconds, engine, look, line, language, music, shape, quality, progress=WangpProgress()):
            return run(write(idea, realism, seconds, engine, look, line, language, music), seconds, engine, shape, quality, progress)

        def make_from_script(script, seconds, engine, shape, quality, progress=WangpProgress()):
            return run(script, seconds, engine, shape, quality, progress)

        def show_choices(engine):
            h3 = engine == director.H3
            return gr.update(visible=h3, value=5), gr.update(visible=h3), gr.update(visible=h3), gr.update(visible=h3), gr.update(visible=h3)

        def stop():
            if active["job"] is not None and not active["job"].done:
                active["job"].cancel()

        with gr.Row():
            with gr.Column():
                idea = gr.Textbox(label="Your idea", lines=3, placeholder="An old tea seller in Fort Kochi pours chai from high up as rain begins")
                realism = gr.Radio(director.LOOKS, value="Documentary", label="Real-life look")
                engine = gr.Radio(director.ENGINES, value=director.H3, label="Model")
                with gr.Row():
                    seconds = gr.Radio([(f"{value} seconds", value) for value in director.FRAMES], value=5, label="Length")
                    shape = gr.Radio(list(director.SHAPES), value="Vertical 9:16", label="Shape")
                quality = gr.Radio(director.QUALITIES, value=director.BEST, label="Quality")
                with gr.Accordion("Voice, music and series look", open=False):
                    line = gr.Textbox(label="Spoken line (optional)", placeholder="Some journeys start in a cup.")
                    language = gr.Dropdown(["English", "Hindi"], value="English", label="Language of the line", allow_custom_value=True)
                    music = gr.Dropdown(list(director.MUSIC), value="No music", label="Music")
                    look = gr.Textbox(label="Series look (used in every video)", value=lambda: MEMORY.load()["look"], placeholder="A small teal cloth somewhere in the scene")
                make_button = gr.Button("Make video", variant="primary")
                with gr.Row():
                    write_button = gr.Button("Write script only")
                    stop_button = gr.Button("Stop")
            with gr.Column():
                video = gr.Video(label="Video", height=480)
                status = WangpProgress.component()
                script = gr.Textbox(label="Script", lines=10, info="Write a script, edit it, then make the video from it. Write it again after changing the model or length.")
                script_button = gr.Button("Make video from this script")

        choices = [idea, realism, seconds, engine, look, line, language, music]
        engine.change(show_choices, inputs=[engine], outputs=[seconds, quality, line, language, music], show_progress="hidden")
        write_button.click(write, inputs=choices, outputs=[script])
        WangpProgress.bind(make_button.click, make, inputs=choices + [shape, quality], outputs=[video], component=status)
        WangpProgress.bind(script_button.click, make_from_script, inputs=[script, seconds, engine, shape, quality], outputs=[video], component=status)
        stop_button.click(stop, queue=False)
