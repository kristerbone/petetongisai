"""VoxCPM2 in the bake-off, on Modal: zero-shot, then LoRA fine-tuned on Pete's dataset.

Usage (from voice-bakeoff/, after `modal setup`):
  .venv-chatterbox/bin/modal run modal_voxcpm.py             # zero-shot renders
  .venv-chatterbox/bin/modal run modal_voxcpm.py --finetune  # train the LoRA, then render with it

Each is rendered two ways: from the Reference Clip's audio alone (voxcpm2[-ft]), and from the audio
plus its transcript (voxcpm2[-ft]-transcript), which VoxCPM2 says copies the speaker more closely.
Unlike the Chatterbox renders, each line is rendered whole rather than sentence by sentence.
Weights and adapters persist on their own Volume, so the live voice's `pete-voice` is not touched.
Renders land in out/<variant>/ for score.py / build_page.py.
"""
import json
import time
from pathlib import Path

import modal

ROOT = Path(__file__).parent
TOOLKIT = "/toolkit"
TOOLKIT_COMMIT = "300e4260b509066151d623dc9c0aa922cf82232b"  # OpenBMB/VoxCPM, Apache-2.0
VOL = "/vol"
MODEL_DIR = f"{VOL}/VoxCPM2"
LORA_DIR = f"{VOL}/lora"

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "git", "libsndfile1")
    .run_commands(
        f"git clone https://github.com/OpenBMB/VoxCPM {TOOLKIT}",
        f"cd {TOOLKIT} && git checkout {TOOLKIT_COMMIT}",
    )
    # Versions from the toolkit's uv.lock
    .pip_install("torch==2.10.0", "torchaudio==2.10.0", "torchcodec==0.10.0", "transformers==5.3.0", "datasets==3.6.0")
    .run_commands(f"pip install -e {TOOLKIT} accelerate tensorboard pyyaml")
    .env({"TOKENIZERS_PARALLELISM": "false"})
    .add_local_dir(ROOT / "dataset", "/data/dataset")
    .add_local_dir(ROOT / "refs", "/data/refs")
    .add_local_file(ROOT / "lines.json", "/data/lines.json")
)
volume = modal.Volume.from_name("pete-voice-voxcpm", create_if_missing=True)
app = modal.App("pete-voice-voxcpm", image=image)


def download_model():
    from huggingface_hub import snapshot_download

    snapshot_download("openbmb/VoxCPM2", local_dir=MODEL_DIR)
    volume.commit()


def render_all(lora_path: str | None) -> dict:
    """Every bake-off line from every Reference Clip, with and without the clip's transcript."""
    import soundfile as sf
    from voxcpm.core import VoxCPM
    from voxcpm.model.voxcpm import LoRAConfig

    lora = {}
    if lora_path:
        config = json.loads(Path(lora_path, "lora_config.json").read_text())["lora_config"]
        lora = {"lora_config": LoRAConfig(**config), "lora_weights_path": lora_path}
    t0 = time.time()
    model = VoxCPM.from_pretrained(MODEL_DIR, load_denoiser=False, **lora)
    load_s = round(time.time() - t0, 1)

    refs = json.loads(Path("/data/refs/refs.json").read_text())
    lines = json.loads(Path("/data/lines.json").read_text())
    renders = {}
    for suffix in ("", "-transcript"):
        for ref in refs:
            path = f"/data/{ref['file']}"
            prompt = {"reference_wav_path": path}
            if suffix:
                prompt |= {"prompt_wav_path": path, "prompt_text": ref["text"]}
            # Untimed first render, so compilation doesn't count against the first line
            if not renders:
                model.generate(text=lines[0]["text"], seed=42, **prompt)
            for line in lines:
                t = time.time()
                audio = model.generate(text=line["text"], seed=42, **prompt)
                secs = round(time.time() - t, 1)
                out = Path(f"/tmp/{ref['id']}_{line['id']}.wav")
                sf.write(out, audio, model.tts_model.sample_rate)
                renders.setdefault(suffix, {})[out.name] = {"bytes": out.read_bytes(), "render_s": secs}
                print(f"rendered{suffix} {out.name} in {secs}s")
    return {"load_s": load_s, "renders": renders}


@app.function(gpu="L40S", volumes={VOL: volume}, timeout=3600)
def zero_shot() -> dict:
    download_model()
    return render_all(None)


@app.function(gpu="L40S", volumes={VOL: volume}, timeout=3 * 3600)
def finetune_and_render(steps: int) -> dict:
    import shutil
    import subprocess

    import yaml

    download_model()
    manifest = Path("/tmp/train.jsonl")
    rows = [line.split("|") for line in Path("/data/dataset/metadata.csv").read_text().splitlines()]
    manifest.write_text("".join(
        json.dumps({"audio": f"/data/dataset/wavs/{name}.wav", "text": text}) + "\n" for name, _, text in rows
    ))

    config = yaml.safe_load(Path(TOOLKIT, "conf/voxcpm_v2/voxcpm_finetune_lora.yaml").read_text())
    config |= {
        "pretrained_path": MODEL_DIR,
        "train_manifest": str(manifest),
        "val_manifest": "",
        "batch_size": 8,  # the toolkit's effective batch of 16, in fewer passes (the L40S has 48GB)
        "grad_accum_steps": 2,
        "num_iters": steps,
        "max_steps": steps,
        "save_interval": steps,
        "save_path": LORA_DIR,
        "tensorboard": "/tmp/tensorboard",
    }
    Path("/tmp/lora.yaml").write_text(yaml.safe_dump(config))
    shutil.rmtree(LORA_DIR, ignore_errors=True)  # otherwise training resumes from the last run
    t0 = time.time()
    subprocess.run(["python", "scripts/train_voxcpm_finetune.py", "--config_path", "/tmp/lora.yaml"],
                   cwd=TOOLKIT, check=True)
    train_s = round(time.time() - t0)
    volume.commit()
    checkpoint = sorted(Path(LORA_DIR).glob("step_*"))[-1]
    return {"train_s": train_s, **render_all(str(checkpoint))}


@app.local_entrypoint()
def main(finetune: bool = False, steps: int = 1000):
    result = finetune_and_render.remote(steps) if finetune else zero_shot.remote()
    for suffix, renders in result["renders"].items():
        name = f"voxcpm2{'-ft' if finetune else ''}{suffix}"
        out_dir = ROOT / "out" / name
        out_dir.mkdir(parents=True, exist_ok=True)
        rows = []
        for fname, r in renders.items():
            (out_dir / fname).write_bytes(r["bytes"])
            ref, line = fname[:-4].split("_", 1)
            rows.append({"ref": ref, "line": line, "file": f"out/{name}/{fname}", "render_s": r["render_s"]})
        (out_dir / "results.json").write_text(json.dumps(
            {"model": name, "load_s": result["load_s"], "train_s": result.get("train_s", 0),
             "gpu": "L40S (render times are GPU)", "renders": rows}, indent=1))
        print(f"{name}: {len(rows)} renders saved to {out_dir}")
