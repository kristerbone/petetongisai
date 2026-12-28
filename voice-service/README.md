# voice-service

Pete's voice on Modal: the fine-tuned VoxCPM2 chosen in the listening test (ADR 0002), served from a Modal GPU that scales to zero (ADR 0004). See the docstring in `app.py` for commands.

- **API:** `https://krister-bone--pete-voice-v2-api.us-east.modal.run` (Modal app `pete-voice-v2`), served from a CPU container so it answers within a second or two while the GPU cold-starts:
  - `POST /renders` with JSON `{"text": "...", "ref": "ref4"}` (`ref` is optional) returns `202 {"id": "fc-..."}`.
  - `GET /renders/{id}` returns `202` while rendering, then `200 audio/wav`. The headers `X-Voice-Checked` (`pass`/`fail`), `X-Voice-Coverage`, `X-Voice-Ref` and `X-Voice-Render-Seconds` describe the render.
  - Either call returns `402 {"error": "budget"}` when Modal refuses work because of the spending cap. Modal doesn't document what callers see then, so `is_budget_error()` is a best guess: `ResourceExhaustedError`, or any error that mentions budget, spend limit or billing.
  - The site calls it from `site/src/lib/server/modal-voice.ts`, because a cold start (~60s) outlasts CloudFront's request timeout.
- **Auth:** a Modal proxy auth token, sent as the `Modal-Key` and `Modal-Secret` headers. Create it in the Modal dashboard (Settings → Proxy Auth Tokens). Only the site's server holds it.
- **Dropped words:** each line is transcribed with Whisper and scored by `check.py`. A line over 200 characters is rendered in pieces (`chunks()`). A piece below 80% coverage, or one that loses most of its last quarter, is re-rendered with a new seed (up to 3 tries), then the whole line is retried with the next Reference Clip (ref4 → ref3 → ref2). If nothing passes, the best take is returned with `X-Voice-Checked: fail`.
- **Watermark:** every render carries Resemble's Perth watermark.
- **Volume `pete-voice-voxcpm`:** base weights in `VoxCPM2/`, the pinned adapter in `voice/voxcpm2-ft/`, and Reference Clips in `refs/`. Retraining with `voice-bakeoff/modal_voxcpm.py --finetune` writes to `lora/` and leaves the service alone. Re-run `modal run app.py::setup` to promote a new adapter.
- **Timings (L40S):** a warm two-sentence Intro takes about 3.2s, a cold start about 43s. On L4 these were 9.5s and 83s. The model is not compiled (`optimize=False`): compiling adds about two minutes to a cold start.
- **The site's side:** `MODAL_VOICE_URL` is set in `site/sst.config.ts` (deployed stages) and the repo-root `.env` (local). When the voice changes, also change `VOICE` in `site/src/lib/server/track-ids.ts` so stored Track ID lines are rendered again.
- **Tests:** run `python3 -c "import test_check as t; [getattr(t, n)() for n in dir(t) if n.startswith('test_')]"`, or use pytest.
