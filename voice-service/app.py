"""Pete's voice on Modal: fine-tuned VoxCPM2 (ADR 0002) behind a token-protected web endpoint (ADR 0004).

Usage (from voice-service/, with any venv that has `modal`, e.g. ../voice-bakeoff/.venv-chatterbox):
  modal run app.py::setup                        # once: pin the adapter + upload Reference Clips to the Volume
                                                 # (train it first: ../voice-bakeoff/modal_voxcpm.py --finetune)
  modal run app.py::main --text "Pete Tong with you."  # render one line straight from the CLI -> out.wav
  modal deploy app.py                            # publish the web API

The web API is two calls, because a GPU cold start (~60s) outlasts the site's request timeout:
  POST /renders {"text": "...", "ref": "ref4"?}  -> 202 {"id": ...}
  GET  /renders/{id}                             -> 202 while rendering, then 200 audio/wav
Either returns 402 {"error": "budget"} when Modal refuses work because the spending cap is reached.
It requires a Modal proxy auth token (Modal-Key / Modal-Secret headers), which only the site's server
holds. Each render is checked with Whisper; dropped words trigger a re-render, then a retry with the
next Reference Clip. Every render carries Resemble's inaudible Perth watermark, marking it as AI-made.
"""
import io
import time
from pathlib import Path

import modal

HERE = Path(__file__).parent
VOL = "/vol"
TOOLKIT = "/toolkit"
TOOLKIT_COMMIT = "300e4260b509066151d623dc9c0aa922cf82232b"  # OpenBMB/VoxCPM, Apache-2.0
MODEL_DIR = f"{VOL}/VoxCPM2"
ADAPTER = f"{VOL}/voice/voxcpm2-ft"  # pinned copy; retraining writes to lora/, not here
TRAINED = f"{VOL}/lora/step_0001000"
REFS = ["ref4", "ref3", "ref2"]
ATTEMPTS_PER_PIECE = 3
MAX_WHOLE_CHARS = 200  # longer lines are rendered in pieces (check.chunks)

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "git", "libsndfile1")
    .run_commands(
        f"git clone https://github.com/OpenBMB/VoxCPM {TOOLKIT}",
        f"cd {TOOLKIT} && git checkout {TOOLKIT_COMMIT}",
    )
    # Versions from the toolkit's uv.lock
    .pip_install("torch==2.10.0", "torchaudio==2.10.0", "torchcodec==0.10.0", "transformers==5.3.0", "datasets==3.6.0")
    .run_commands(f"pip install -e {TOOLKIT}")
    # perth needs pkg_resources, which setuptools 81 dropped
    .pip_install("openai-whisper==20250625", "resemble-perth==1.0.1", "setuptools<81", "fastapi[standard]")
    .run_commands("python -c \"import whisper; whisper.load_model('small', device='cpu')\"")
    .env({"TOKENIZERS_PARALLELISM": "false"})
    .add_local_python_source("check")
)
volume = modal.Volume.from_name("pete-voice-voxcpm")
app = modal.App("pete-voice-v2", image=image)


# L40S: ~3.2s per warm two-sentence Intro and ~43s from cold. L4 took ~9.5s and ~83s. Compiling the
# model (optimize=True) saves under a second per warm Intro but adds two minutes to a cold start.
@app.cls(gpu="L40S", volumes={VOL: volume}, scaledown_window=300, max_containers=1, timeout=300)
class Voice:
    @modal.enter()
    def load(self):
        import json

        import perth
        import whisper
        from voxcpm.core import VoxCPM
        from voxcpm.model.voxcpm import LoRAConfig

        t0 = time.time()
        lora = json.loads(Path(ADAPTER, "lora_config.json").read_text())["lora_config"]
        self.model = VoxCPM.from_pretrained(
            MODEL_DIR, load_denoiser=False, optimize=False, lora_config=LoRAConfig(**lora), lora_weights_path=ADAPTER
        )
        self.sr = self.model.tts_model.sample_rate
        self.asr = whisper.load_model("small", device="cuda")
        self.marker = perth.PerthImplicitWatermarker()
        print(f"loaded in {time.time() - t0:.1f}s")

    def _piece(self, text: str, ref: str, seed: int):
        import librosa

        from check import coverage

        audio = self.model.generate(text=text, reference_wav_path=f"{VOL}/refs/{ref}.wav", seed=seed)
        if len(audio) == 0:
            return audio, 0.0, ""
        heard = self.asr.transcribe(librosa.resample(audio, orig_sr=self.sr, target_sr=16000), language="en", fp16=True)
        return audio, coverage(text, heard["text"]), heard["text"].strip()

    def _line(self, text: str, ref: str) -> dict:
        """Render a line (a long one in pieces), re-rendering any piece that drops words.
        Keeps the best take of each."""
        from check import MIN_COVERAGE, chunks

        takes = []
        for piece in [text] if len(text) <= MAX_WHOLE_CHARS else chunks(text):
            best = None
            for attempt in range(ATTEMPTS_PER_PIECE):
                audio, cov, heard = self._piece(piece, ref, seed=42 + attempt)
                print(f"[{ref} #{attempt}] {cov:.2f} {piece!r} -> {heard!r}")
                if best is None or cov > best["coverage"]:
                    best = {"audio": audio, "coverage": cov}
                if cov >= MIN_COVERAGE:
                    break
            takes.append(best)
        return {"ref": ref, "takes": takes, "coverage": min(t["coverage"] for t in takes)}

    def _watermark(self, audio):
        """Add Perth's mark. It works at a lower sample rate than the voice, so only the difference
        it makes is added to the original, which keeps the top end."""
        import librosa

        low_sr = self.marker.perth_net.hp.sample_rate
        low = librosa.resample(audio, orig_sr=self.sr, target_sr=low_sr)
        marked = self.marker.apply_watermark(low, sample_rate=low_sr)
        n = min(len(low), len(marked))
        mark = librosa.resample(marked[:n] - low[:n], orig_sr=low_sr, target_sr=self.sr)
        out = audio.copy()
        n = min(len(out), len(mark))
        out[:n] += mark[:n]
        return out

    @modal.method()
    def render(self, text: str, ref: str | None = None) -> dict:
        import numpy as np
        import soundfile as sf

        from check import MIN_COVERAGE

        t0 = time.time()
        best = None
        for r in [ref] if ref else REFS:
            line = self._line(text, r)
            if best is None or line["coverage"] > best["coverage"]:
                best = line
            if line["coverage"] >= MIN_COVERAGE:
                break
        gap = np.zeros(int(self.sr * 0.2), dtype=np.float32)
        audio = np.concatenate([x for t in best["takes"] for x in (t["audio"], gap)])
        buf = io.BytesIO()
        sf.write(buf, self._watermark(audio), self.sr, format="WAV", subtype="PCM_16")
        return {
            "wav": buf.getvalue(),
            "ref": best["ref"],
            "coverage": round(best["coverage"], 2),
            "checked": best["coverage"] >= MIN_COVERAGE,
            "render_s": round(time.time() - t0, 1),
        }


def is_budget_error(e: Exception) -> bool:
    """Modal doesn't document what a reached budget looks like to callers; this is a best guess."""
    msg = str(e).lower()
    return isinstance(e, modal.exception.ResourceExhaustedError) or any(
        w in msg for w in ("budget", "spend limit", "spending limit", "billing")
    )


# The API runs on a small CPU container, so it answers in a second or two while the GPU cold-starts.
@app.function(image=modal.Image.debian_slim(python_version="3.11").pip_install("fastapi[standard]"))
@modal.asgi_app(requires_proxy_auth=True)
def api():
    from fastapi import FastAPI, HTTPException, Response
    from fastapi.responses import JSONResponse
    from pydantic import BaseModel

    web = FastAPI()

    class RenderRequest(BaseModel):
        text: str
        ref: str | None = None

    @web.post("/renders", status_code=202)
    def start(req: RenderRequest):
        text = req.text.strip()
        if not text or len(text) > 600:
            raise HTTPException(400, "text must be 1-600 characters")
        if req.ref is not None and req.ref not in REFS:
            raise HTTPException(400, f"ref must be one of {REFS}")
        try:
            call = Voice().render.spawn(text, req.ref)
        except Exception as e:
            if is_budget_error(e):
                return JSONResponse({"error": "budget", "detail": str(e)[:300]}, 402)
            raise
        return {"id": call.object_id}

    @web.get("/renders/{call_id}")
    def result(call_id: str):
        try:
            out = modal.FunctionCall.from_id(call_id).get(timeout=0)
        except (TimeoutError, modal.exception.TimeoutError):
            return JSONResponse({"status": "rendering"}, 202)
        except modal.exception.NotFoundError:
            raise HTTPException(404, "no such render")
        except Exception as e:
            if is_budget_error(e):
                return JSONResponse({"error": "budget", "detail": str(e)[:300]}, 402)
            return JSONResponse({"error": "failed", "detail": str(e)[:300]}, 500)
        return Response(
            out["wav"],
            media_type="audio/wav",
            headers={
                "X-Voice-Ref": out["ref"],
                "X-Voice-Coverage": str(out["coverage"]),
                "X-Voice-Checked": "pass" if out["checked"] else "fail",
                "X-Voice-Render-Seconds": str(out["render_s"]),
            },
        )

    return web


@app.function(volumes={VOL: volume}, timeout=1800)
def pin_assets(refs: dict[str, bytes]):
    import shutil

    from huggingface_hub import snapshot_download

    snapshot_download("openbmb/VoxCPM2", local_dir=MODEL_DIR)
    shutil.copytree(TRAINED, ADAPTER, dirs_exist_ok=True, ignore=shutil.ignore_patterns("optimizer*", "scheduler*"))
    Path(f"{VOL}/refs").mkdir(exist_ok=True)
    for name, data in refs.items():
        Path(f"{VOL}/refs/{name}.wav").write_bytes(data)
    volume.commit()
    print(f"adapter pinned at {ADAPTER}: {sorted(p.name for p in Path(ADAPTER).iterdir())}; refs: {sorted(refs)}")


@app.local_entrypoint()
def setup():
    refs_dir = HERE.parent / "voice-bakeoff" / "refs"
    pin_assets.remote({r: (refs_dir / f"{r}.wav").read_bytes() for r in REFS})


@app.local_entrypoint()
def main(
    text: str = "Pete Tong with you. Nonstop, back to back, all night long. Let's go!",
    ref: str = "",
    out: str = "out.wav",
    gpu: str = "",
    repeat: int = 1,
):
    """--gpu tries another GPU type; --repeat > 1 renders again in the same (now warm) container."""
    voice = Voice.with_options(gpu=gpu)() if gpu else Voice()
    for i in range(repeat):
        t0 = time.time()
        result = voice.render.remote(text, ref or None)
        Path(out).write_bytes(result.pop("wav"))
        print(f"{out} #{i}: {result} wall={time.time() - t0:.1f}s")
