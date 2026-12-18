# Be More Agent on NVIDIA Jetson Orin Nano Super

A full, self-contained install: the Jetson boots straight into the robot's face, listens for the
wake word through a USB mic, answers with a local LLM on the GPU, speaks through a USB speaker,
and can look through a camera. Everything runs on the device; the internet is only used for
web search and radio.

## What you need

| Item | Notes |
|---|---|
| Jetson Orin Nano **Super** Developer Kit 8GB | Comes with its power supply |
| **NVMe SSD** (M.2 2280, 256 GB+) | Strongly recommended. microSD works but model loading is slow and cards wear out |
| Display | The dev kit has a **DisplayPort** output, not HDMI - use a DP display or a DP-to-HDMI adapter |
| USB microphone + USB speaker | A USB speakerphone (one device for both) works well and has echo cancellation |
| Camera | CSI ribbon camera (e.g. IMX219 / Raspberry Pi Camera v2) or any USB webcam |
| USB keyboard | Only for setup and parent maintenance |

## 1. Flash JetPack (once the hardware arrives)

Use **JetPack 6.2.x** (Ubuntu 22.04). It is the version Ollama, whisper.cpp and Jetson AI Lab
tutorials are tested on. JetPack 7.2.1 now also supports Orin Nano; the installer accepts it,
but if anything fails there, go back to 6.2.x.

- **SD card:** download the Orin Nano SD card image for JetPack 6.2.x from NVIDIA's
  Jetson Orin Nano "Getting Started" page and write it with Balena Etcher.
- **NVMe (recommended):** use NVIDIA SDK Manager from an Ubuntu PC, or boot from SD and clone
  to NVMe. If the board's firmware is old it may need a firmware update before JetPack 6 boots;
  NVIDIA's getting-started guide covers this.

First boot: create a user, join Wi-Fi, finish the Ubuntu setup.

## 2. Copy the project from Windows

On your Windows PC, in this project folder:

```powershell
powershell -ExecutionPolicy Bypass -File jetson\pack_for_jetson.ps1
```

This makes `be-more-agent-jetson.tar.gz` on your Desktop, leaving out Windows-only and bulky
folders (venv, piper.exe, the Windows whisper build, the 3 GB wake-word
training data). Your faces, sounds, voice, wake word, config and memory come along.

Copy it to the Jetson (USB stick, or `scp be-more-agent-jetson.tar.gz <user>@<jetson-ip>:~`), then:

```bash
cd ~ && tar -xzf be-more-agent-jetson.tar.gz && cd be-more-agent-main
```

## 3. Install

Plug in the mic, speaker and camera first, then:

```bash
bash jetson/setup_jetson.sh
```

It takes 20-40 minutes (mostly the model download and the CUDA build) and is safe to re-run.
It will:

1. Check it's a Jetson on JetPack 6+ and has enough memory/disk
2. Switch to the MAXN_SUPER power mode
3. Install system packages (audio, camera, X/kiosk, CUDA compiler if missing)
4. Add an 8 GB swap file (protects against out-of-memory)
5. Install Ollama with GPU support and pull the model from `config.json`
6. Create `venv-jetson` with the Python packages (incl. `piper-tts` so the voice stays loaded)
7. Build whisper.cpp with CUDA (`whisper.cpp/build-jetson`)
8. Download the Linux Piper binary (fallback) and voice if missing
9. Point audio at your USB mic + speaker (`~/.asoundrc`)
10. Detect your camera (CSI or USB) and save it in `config.json`
11. Set up boot-straight-into-the-robot, then run the health check

Options: `--no-kiosk`, `--no-swap`, `--no-models`, `--no-power`.

Then `sudo reboot`. The robot's face appears and it says hello when it's ready.

## 4. Check everything

```bash
bash jetson/doctor.sh          # tests LLM speed, GPU use, speech-to-text, voice, audio, camera
bash jetson/audio_setup.sh --test   # plays a sound, records 3 s, plays it back
```

## Parent controls

| What | How |
|---|---|
| Quit the robot | **Ctrl+Shift+Q** on a keyboard opens a maintenance terminal; closing it restarts the robot. Escape and the on-screen Exit button are disabled for kids |
| Remote access | `ssh <user>@<jetson-ip>`; `sudo systemctl stop be-more-agent` / `start` / `restart` |
| Robot logs | `robot.log` in the project folder, or `journalctl -u be-more-agent -f` |
| Safety alerts | `parent_alerts.log` - one line per worrying thing the child said (see below) |
| Normal desktop | `bash jetson/kiosk_off.sh` then reboot. Back to kiosk: `bash jetson/kiosk_on.sh` |

### Kid-safety layer (`safety.py`)

Small local models aren't reliably child-safe on their own, so a fixed filter wraps them:

- **What the child says** is checked before the LLM sees it. Grown-up topics, unkind words and
  sharing private info (address, phone number, passwords) get a gentle canned reply.
- **If a child says they want to hurt themselves, or that someone is hurting them**, the robot
  tells them to talk to a trusted grown-up right away, and the moment is logged to
  `parent_alerts.log` with the time and what was said.
- **Web search results** that trip the filter are dropped before summarizing.
- **Every sentence** is checked again right before it's spoken; a bad one is replaced, and
  on-screen text is masked.
- The system prompt also gets child-safety rules and the child's age.

Settings in `config.json` -> `"kid_safety"`: `child_name`, `child_age`, `extra_blocked_words`,
`allowed_words` (to un-block a word that trips by mistake), `enabled`. It is a safety net, not a
guarantee: keep the robot in a shared room and read the alert log now and then.

## Models (8 GB is shared between CPU and GPU)

The Jetson block in `config.json` (`platform_overrides.jetson`) uses **qwen2.5vl:3b** for both
talking and seeing - the same model you've been testing on Windows, and one model in memory
instead of two. Alternatives:

| Model | Sees images | Notes |
|---|---|---|
| `qwen2.5vl:3b` (default) | yes | Matches your Windows setup |
| `gemma3:4b` | yes | Often chattier and warmer; a bit slower |
| `gemma3:1b` | no | Fastest; set `vision_model` to `moondream` for the camera |

Change `text_model` / `vision_model`, run `ollama pull <model>`, restart the robot.

## Things worth doing once it runs

- **Retrain the wake word with your child's voice.** "Hi Claudette" was trained on your voice;
  kids' voices are higher and it may miss them. Use `wakeword_training/record_samples.py` with
  your child, retrain, and lower `wake_word_threshold` a little if needed.
- If it mishears commands, add phrases your child actually says to `whisper_prompt`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Black screen after reboot | `ssh` in, `journalctl -u be-more-agent -b` |
| No sound / wrong mic | `bash jetson/audio_setup.sh` (pick cards by hand), then `--test` |
| Slow answers | `bash jetson/doctor.sh` - check "Running on GPU" and tokens/s; confirm MAXN_SUPER with `sudo nvpmodel -q` |
| Out of memory / freezes | Use a smaller model; make sure swap exists (`free -h`) |
| Ollama replies with garbage (e.g. "GGGG") | Known on some Jetson + Ollama versions: update Ollama (`curl -fsSL https://ollama.com/install.sh \| sh`) or use NVIDIA's `dustynv/ollama` container |
| Camera fails | `v4l2-ctl --list-devices`; set `"camera": "csi"` or `"webcam"` and `webcam_index` in the Jetson block |
| Voice sounds slow/deep | Sample-rate mismatch; see the main README |

## Files added for the Jetson

```
safety.py                    kid-safety layer (also active on Windows)
jetson/setup_jetson.sh       full installer
jetson/doctor.sh             health check
jetson/audio_setup.sh        USB mic/speaker selection
jetson/kiosk_on.sh / kiosk_off.sh, kiosk_session.sh, be-more-agent.service   boot-into-robot
jetson/pack_for_jetson.ps1   Windows -> Jetson packer
```
`agent.py` changes: Jetson detection (`platform_overrides.jetson`), CSI + USB camera with fallback,
in-process Piper voice (no reload per sentence), kiosk lock, safety hooks. Your originals are
saved as `agent.py.pre-jetson.bak` and `config.json.pre-jetson.bak`.
