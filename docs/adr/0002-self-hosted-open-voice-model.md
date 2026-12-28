---
status: accepted
---

# Self-hosted open voice model for Pete's voice, not ElevenLabs

Pete's voice is synthesised with a self-hosted, openly available voice-cloning model rather than ElevenLabs. ElevenLabs Professional Voice Clones can only be made of the account holder's own voice (enforced by a live voice-captcha), so the pipeline's clips can't produce one, and an Instant Voice Clone of a well-known voice risks being blocked.

The model is chosen by ear in a listening test (`voice-bakeoff/`) on the pipeline's clean Pete speech. **The current choice is VoxCPM2 with a LoRA fine-tune** (1000 steps on 427 clips, cloning from a Reference Clip's audio without its transcript). VoxCPM2 weights and code are Apache-2.0 (OpenBMB), which does not restrict a donations-funded site.

It replaced standard Chatterbox with a 20-epoch LoRA fine-tune, the first winner (over Chatterbox Turbo, XTTS-v2 and F5-TTS). Pete's voice had started to sound Australian to the owner's ear, the fine-tune often dropped words (mean word error rate 0.38 in the test, against 0.13 for VoxCPM2 fine-tuned), and Resemble AI retired Chatterbox in August 2026.

## Consequences

- All Pete audio on the site (Jingles, Intros, Track IDs) is AI-generated. No broadcast audio is republished.
- VoxCPM2 adds no watermark of its own, so `voice-service` applies Resemble's inaudible Perth watermark (MIT) to every render, alongside the "AI voice, not Pete Tong" label.
- A render can still drop or garble words, names most of all. Intros carry visitors' names, so each render is checked with speech recognition and re-rendered, or falls back to a different Reference Clip, before it is used.
- Rendering runs on a GPU: about 3.2s for a warm two-sentence Intro on an L40S. The LoRA adapter took about 14 minutes to train and lives on the `pete-voice-voxcpm` Modal Volume.
- If Pete ever creates and shares an official clone, ElevenLabs becomes an option again.
