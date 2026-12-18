# Claudette 🤖 — a kid-friendly home robot

**A local, offline-first voice assistant for families, built on [Be More Agent](https://github.com/brenpoly/be-more-agent).**
Runs on Windows, Raspberry Pi and NVIDIA Jetson Orin Nano, with a touchscreen face.

![Python](https://img.shields.io/badge/Python-3.10%2B-blue) ![Platforms](https://img.shields.io/badge/Platforms-Windows%20%7C%20Pi%20%7C%20Jetson-red) ![License](https://img.shields.io/badge/License-MIT-green)

Say **"Hey Claudette"** and she listens. She answers questions, plays games, sets timers, reads the
family calendar, tells jokes, finds recipes, plays kids' radio and takes photos. Her animated face
reacts the whole time. The "thinking" (language model), hearing (speech-to-text) and voice
(text-to-speech) all run **on the device**. The internet is used only for things that need fresh
information, such as web search, weather and radio. Every one of those is listed in
[Internet resources](#-internet-resources-it-accesses).

Everything she says to a child passes through a **kid-safety layer**. It doesn't depend on the
language model behaving well.

---

## Contents
- [Features](#-features)
- [How it works](#-how-it-works)
- [Components built into this project](#-components-built-into-this-project)
- [Third-party software and models](#-third-party-software-and-models-runs-locally)
- [Internet resources it accesses](#-internet-resources-it-accesses)
- [Privacy: what stays on the device](#-privacy-what-stays-on-the-device)
- [Hardware](#-hardware)
- [Installation](#-installation)
- [Configuration](#-configuration-configjson)
- [Things to say](#-things-to-say)
- [Customizing](#-customizing)
- [Troubleshooting](#-troubleshooting)
- [Credits, license and disclaimers](#-credits-license-and-disclaimers)

---

## ✨ Features

**Talking**
- Custom **"Hey Claudette"** wake word (openWakeWord). A second check runs the wake clip through
  speech-to-text and ignores TV, audiobooks and chatter that only *sounds* like the wake word.
- Adaptive listening: it learns how loud the room is, waits for slow starters, stops when you
  pause, and caps rambling.
- Follow-up questions without saying the wake word again. A soft chime means "I'm still listening".
- A local language model (Ollama) for chat, with short, friendly, kid-level answers.
- A natural neural voice (Piper). Volume is adjustable by voice ("talk louder") and she speaks
  softly at bedtime.
- A red **X** on screen stops her mid-sentence.

**Knowing things**
- **Wikipedia answers** ("Who was Abraham Lincoln?", "Tell me about blue whales"). These come from
  Simple English Wikipedia first, with the article picture on screen. The article must match every
  word asked about and pass the safety filter; otherwise she falls back to a web search.
- **Web search** (DuckDuckGo, SafeSearch on) for other factual questions, summarised by the model.
- **Picture search** ("show me a picture of a red panda").
- **Weather**: today, hourly and the week ahead, with icons (Open-Meteo).
- **Family calendar**: read-only, from Google Calendar's secret iCal link. Medical appointments
  are relabelled so the details stay private.
- **Clock, date, spelling** ("how do you spell giraffe?") and **word meanings**.

**Playing**
- **Voice games** (scripted, so they behave the same every time):
  - Trivia Quiz (Open Trivia DB, with built-in questions when offline)
  - Maths Quiz (adjusted to age)
  - Guess My Number, Rock Paper Scissors, Guess the Animal
  - Animal Sounds, Rhyme Time, Opposites, Would You Rather
- **Touch games**: Memory Match and Tic Tac Toe.
- **Jokes** ("tell me a joke", then "another one!"). Kid-checked dad jokes with a pause before the
  punchline, and a built-in list for offline.
- **Kids' radio** from a curated station list plus the Radio Browser directory, filtered for kids.
  She wears headphones on screen while it plays.
- **Recipes** ("how do you make pancakes?", "what should we have for dinner?") from TheMealDB. The
  picture, ingredients and steps go on screen, and she can read the steps aloud.

**Camera and photos**
- "Take a picture" shows a full-screen **5-second countdown** with beeps, then "Cheese!" and a
  flash.
- A photo gallery on the touchscreen, plus a "photobomb" copy of each photo with Claudette's face
  peeking in.
- Optional vision model ("what am I holding?"). It's off by default on small machines.

**Everyday helpers**
- **Timers, reminders and alarms** ("remind me at 5 to feed the dog", "wake me up at 7"). They
  survive restarts, and a countdown badge shows on screen.
- **Bedtime routine**: a wind-down announcement, a softer voice, a bedtime story, then
  **sleep mode** (a night-sky screen) until morning. Tap or say "wake up" to wake her.
- A **"no internet" message**, so she says the internet is down instead of failing silently.
- A **parent summary**: what the kids asked about each day, summarised overnight. Ask her for
  "the parent report".
- **Night chores** (11 pm–6 am, only when idle): photo thumbnails, memory tidy-up, the parent
  report, log trimming, model updates, and on the Jetson a fresh restart.

**Screen**
- An animated face with blinks, a mouth that follows her voice, and in-between frames for smooth
  movement. It also has rosy cheeks, sound waves while listening, thought bubbles while thinking,
  winks, sparkles for right answers, hearts for "I love you", and a giggle for jokes.
- An **info panel**: the face shrinks to a corner while search results, pictures, games, the
  calendar, weather, recipes or the gallery fill the screen.
- A **menu button** with big tiles for games, radio, photos, the timer and sleep.

---

## 🧠 How it works

```text
 microphone
     │
     ▼
 openWakeWord  ──"Hey Claudette"?──►  Whisper re-checks the clip (ignores TV / chatter)
     │
     ▼
 adaptive recording (stops when you pause)
     │
     ▼
 Whisper speech-to-text  (whisper-server keeps the model loaded: ~0.4 s per sentence)
     │
     ▼
 kid-safety check of what was said ──► gentle fixed reply if needed
     │
     ▼
 router: helpers (timers, sleep, spelling...) → clock/weather/calendar → camera → games
         → jokes/recipes → radio → pictures → Wikipedia / web search → local LLM chat
     │
     ▼
 kid-safety check of every sentence ──► Piper text-to-speech ──► speaker
     │
     └──► face animation + info panel on the touchscreen
```

Most everyday requests (timers, games, weather, the clock) are handled **without the language
model**. That keeps them fast and predictable, even with a small model.

---

## 🧩 Components built into this project

| File | What it does |
|---|---|
| `agent.py` | The main program: the Tk window and face, wake word, recording, speech-to-text, routing, LLM chat, text-to-speech, camera, weather, search, pictures, sleep/bedtime and timers glue |
| `face_animator.py` | Smooth face animation from the keyframes in `faces/`: in-betweens, blinks, a voice-driven mouth, the music scene, and the fun extras (cheeks, waves, bubbles, sparkles, hearts, winks) |
| `info_panel.py` | The touchscreen panel: search results, pictures, cards, recipes, calendar, weather, gallery, game screens and tiles. Also the ticker, the stop button, the timer badge, the sleep screen and the camera countdown |
| `kid_games.py` | The scripted voice and touch games, including the Trivia Quiz |
| `home_helpers.py` | Timers, reminders and alarms; time parsing; spelling and word-meaning requests; volume and sleep phrases; the internet check; the parent log and daily summary |
| `web_apis.py` | Small clients for Wikipedia, Open Trivia DB, icanhazdadjoke and TheMealDB, with kid-safety word filtering, timeouts and offline fallbacks |
| `stt_server.py` | Keeps `whisper-server` running so speech-to-text is fast. Falls back to `whisper-cli` automatically |
| `safety.py` | The kid-safety layer: checks input, filters search results, cleans every spoken sentence, masks text on screen, and keeps a parent alert log |
| `radio.py` | Internet radio: Radio Browser lookup, kids/clean filtering, PyAV decoding, ducking while she talks |
| `family_calendar.py` | Read-only iCal reader (Google Calendar secret link) with recurring events and private relabelling |
| `family_memory.py` | Long-term memory of family facts, names and spelling fixes ("remember that…") |
| `profiles.py` | Optional per-person profiles: voice recognition, favourite games, saved pictures (off by default) |
| `photo_fun.py` | Gallery thumbnails and the "Claudette photobomb" copies |
| `nightly.py` | The night-time chores scheduler |
| `faces/` | Face keyframes (800×480 PNG, one folder per state) and the headphones overlay |
| `sounds/` | Greeting, thinking and acknowledgement sound effects (WAV) |
| `hey_claudette.onnx`, `hi_claudette.onnx` | Custom openWakeWord models trained for "Hey Claudette" and "Hi Claudette" (`wakeword.onnx` is the original project's default) |
| `wakeword_training/` | Scripts used to train the custom wake word (record samples, generate clips, train, live test) |
| `tools/` | Download extra Piper voices, regenerate the sound effects, make the headphone faces, preview the face animation |
| `jetson/` | The Jetson installer, kiosk mode (boots into the face), systemd service, audio setup, health check (`doctor.sh`) and the [Jetson guide](jetson/README_JETSON.md) |
| `setup.sh`, `setup_windows.ps1`, `start_agent.*` | Installers and launchers for the Pi/Linux and Windows |
| `config.json` | All settings (see [Configuration](#-configuration-configjson)) |
| `radio_stations.json` | The curated kid-friendly station list |

---

## 📦 Third-party software and models (runs locally)

| Component | Used for | Where it comes from |
|---|---|---|
| [Ollama](https://ollama.com) | Runs the language model | Installed separately |
| `qwen2.5:3b` (Jetson, Windows) / `gemma3:1b` (Pi) | Chat "brain" | `ollama pull …` (setup scripts do this) |
| `moondream` / `qwen2.5vl` *(optional)* | Looking at camera photos | `ollama pull …` |
| [whisper.cpp](https://github.com/ggml-org/whisper.cpp) + `ggml-base.en` | Speech-to-text (`whisper-cli` and `whisper-server`) | Built or downloaded by the setup scripts; model from Hugging Face |
| [Piper TTS](https://github.com/rhasspy/piper) | Text-to-speech | Setup scripts |
| Piper voice `en_GB-cori-medium` | Claudette's voice | `tools/get_voice.sh cori` / `tools\get_voice.ps1` ([piper-voices](https://huggingface.co/rhasspy/piper-voices)) |
| [openWakeWord](https://github.com/dscripka/openWakeWord) | Wake word detection | pip |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) + WeSpeaker ResNet34 *(optional)* | Recognising who is talking (profiles) | pip + setup scripts |
| Python libraries | `sounddevice`, `numpy`, `scipy`, `onnxruntime`, `ollama`, `ddgs`, `av` (PyAV/FFmpeg), `Pillow`, `icalendar`, `recurring-ical-events`, `opencv-python` (webcam), Tkinter | `requirements.txt` |

---

## 🌐 Internet resources it accesses

No accounts or API keys are needed. Nothing personal is sent: no names, no recordings, no chat
history. Every request has a short timeout, so if a service is down she says so or falls back.

**While running**

| Service | Used for | What is sent | When |
|---|---|---|---|
| **DuckDuckGo** (via `ddgs`) | Web, news and image search | The search words | Factual questions, "show me a picture of…" |
| **Wikipedia** — `simple.wikipedia.org`, `en.wikipedia.org` (REST + search API) | Short answers and article pictures | The topic | "Who was…", "What is a…", "Tell me about…" |
| **Wikimedia / search-result image hosts** | Downloading the pictures shown | Image URL | When pictures are shown |
| **Open Trivia DB** — `opentdb.com` | Trivia Quiz questions | Category, difficulty | Starting a Trivia Quiz |
| **icanhazdadjoke** — `icanhazdadjoke.com` | Jokes | Nothing | "Tell me a joke" |
| **TheMealDB** — `themealdb.com` (free test key `1`) | Recipes and food pictures | The dish or ingredient name | Recipe questions |
| **Open-Meteo** — `api.open-meteo.com`, `geocoding-api.open-meteo.com` | Weather forecasts; finding a town's location | Latitude/longitude, or a town name | Weather questions |
| **ipapi.co** | Approximate location for the weather, from the internet address | Your public IP (implicit in any request) | Only if `weather_place` is empty in `config.json`. Set a town there to skip this |
| **Google Calendar (iCal)** | Family calendar (read-only) | Your secret calendar link | Every ~15 min (`calendar_refresh_minutes`), only if `calendar_urls` is set |
| **Radio Browser** — `*.api.radio-browser.info` | Finding stations | Search words, tags | "Play some music", radio menu |
| **Radio stream hosts** | The music itself (see `radio_stations.json`) | Standard stream request | While radio plays |
| **Ollama model registry** — `ollama.com` | Nightly check for an updated build of the same model | Model name | Night chores (`nightly_model_update`) |
| **Internet check** — `1.1.1.1:53`, `8.8.8.8:53` | "Is the internet up?" (a TCP connect only, no data) | Nothing | Before internet features, cached 30 s |

**During installation only**

| Source | What |
|---|---|
| `ollama.com/install.sh` | Ollama installer (Linux) |
| GitHub — `ggml-org/whisper.cpp` | whisper.cpp source (Pi/Jetson) or Windows binaries |
| Hugging Face — `ggerganov/whisper.cpp` | `ggml-base.en.bin` speech model |
| GitHub — `rhasspy/piper` releases | Piper TTS binaries |
| Hugging Face — `rhasspy/piper-voices` | Voices (cori, semaine, jenny, alba) |
| GitHub — `brenpoly/be-more-agent` releases | The original project's BMO voice (optional) |
| GitHub — `dscripka/openWakeWord` | Default "Hey Jarvis" wake word (fallback) |
| GitHub — `k2-fsa/sherpa-onnx` releases | WeSpeaker speaker-recognition model (optional) |
| PyPI, apt | Python packages and system libraries |

---

## 🔒 Privacy: what stays on the device

- Voice recordings are transcribed locally and overwritten. They are never uploaded.
- Chat history (`memory.json`), family memory (`family_memory.json`), profiles and
  voiceprints (`profiles.json`), photos, the parent log and reports, and the kid-safety alert log
  are all local files. They're all in `.gitignore`, so they won't be committed by accident.
- The language model runs locally through Ollama.
- `config.json` can hold your **secret calendar link**. Treat it like a password and don't commit
  your real one.

---

## 🛠️ Hardware

| | Recommended |
|---|---|
| Computer | **Jetson Orin Nano Super 8 GB** (best: GPU speech-to-text and LLM), **Raspberry Pi 5** (8 GB) with a small model, or any Windows PC for development |
| Screen | Touchscreen. The layout scales from 800×480; 1024×600 works well |
| Audio | A USB microphone and speaker. A USB speakerphone with echo cancellation works best |
| Camera | USB webcam, Pi camera, or a Jetson CSI camera (e.g. IMX219) |

---

## 🚀 Installation

### Jetson Orin Nano (full kiosk robot)
Follow **[jetson/README_JETSON.md](jetson/README_JETSON.md)**. In short:
```bash
bash jetson/setup_jetson.sh      # Ollama, models, whisper.cpp (CUDA) + whisper-server, Piper, venv
bash tools/get_voice.sh cori     # Claudette's voice
bash jetson/kiosk_on.sh          # boot straight into the face
```

### Raspberry Pi / Linux
```bash
sudo apt update && sudo apt install -y git
curl -fsSL https://ollama.com/install.sh | sh
git clone <this repository> claudette && cd claudette
chmod +x setup.sh && ./setup.sh
bash tools/get_voice.sh cori
source venv/bin/activate && python agent.py
```
On a Pi, set `"text_model": "gemma3:1b"` (or another small model) in `config.json`.

### Windows
1. Install [Ollama](https://ollama.com) and Python 3.10+.
2. In PowerShell, in the project folder:
   ```powershell
   powershell -ExecutionPolicy Bypass -File setup_windows.ps1
   powershell -ExecutionPolicy Bypass -File tools\get_voice.ps1 cori
   powershell -ExecutionPolicy Bypass -File start_agent.ps1
   ```

---

## ⚙️ Configuration (`config.json`)

Settings are shared across machines. The `platform_overrides` block holds per-OS values
(`windows`, `pi`, `jetson`), so one file works everywhere. The most useful settings:

| Setting | Default | Meaning |
|---|---|---|
| `text_model`, `vision_model`, `vision` | per platform | Ollama models; `vision: false` turns off photo understanding |
| `voice_model` | `voices/en_GB-cori-medium.onnx` | Piper voice |
| `wake_word_model`, `wake_word_threshold` | `hey_claudette.onnx`, `0.9` | Wake word and its sensitivity |
| `wake_verify` | `true` | Re-check each wake-up with Whisper (ignores TV/chatter) |
| `listen_timeout`, `max_speech`, `speech_end_silence` | `8`, `20`, `1.5` | Seconds to wait for speech, longest recording, pause that ends a sentence |
| `follow_up`, `follow_up_timeout` | `"questions"`, `10` | Keep listening after she asks a question |
| `whisper_server` | `true` | Use the fast resident speech-to-text server |
| `kid_safety` | enabled, `child_age` | Safety layer, age for games, extra blocked/allowed words |
| `safe_search`, `radio_mode` | `"on"`, `"kids"` | Search SafeSearch and the radio filter (`kids` / `clean` / `off`) |
| `weather_place`, `weather_units` | `""`, `"auto"` | Your town (leave empty to guess from the internet address) |
| `calendar_urls`, `calendar_hide_words`, `calendar_relabel` | `[]` | Secret iCal links; words that hide events; private relabelling |
| `family_facts`, `family_words`, `speech_corrections` | | Facts she knows, names Whisper should expect, fixes for mishearings |
| `bedtime`, `bedtime_weekend`, `wake_time`, `bedtime_wind_down_minutes` | `20:30`, `21:00`, `06:30`, `15` | Bedtime routine and sleep mode |
| `voice_volume`, `sentence_pause` | `1.0`, `0.5` | Voice loudness and the gap between sentences |
| `camera`, `camera_rotation`, `camera_countdown` | `auto`, `0`, `5` | Camera type, rotation, countdown seconds (0 = off) |
| `face_animation`, `face_fun`, `face_bob` | `smooth`, `true`, `true` | Face style and the fun extras |
| `info_panel`, `info_panel_seconds` | `true`, `30` | The touchscreen panel and how long it stays |
| `profiles`, `voice_id` | `false` | Per-person profiles and voice recognition |
| `nightly`, `nightly_start`, `nightly_end`, `nightly_model_update`, `nightly_restart` | | Night chores |
| `kiosk_lock`, `fullscreen` | | Kiosk mode (no exit button) |

---

## 🗣️ Things to say

| Try… | She… |
|---|---|
| "Hey Claudette, who was Abraham Lincoln?" | Reads a short Wikipedia answer, with the picture |
| "Tell me a joke" … "another one!" | Tells dad jokes |
| "Let's play animal trivia" / "show me the games" | Starts a game / shows the game tiles |
| "How do you make pancakes?" | Shows the recipe and offers to read the steps |
| "Take a picture" | Counts down 5-4-3-2-1, then snaps |
| "Show me a picture of a narwhal" | Shows pictures from a search |
| "What's the weather this week?" | Shows the week's forecast |
| "What's on the calendar tomorrow?" | Reads the family calendar |
| "Set a timer for 10 minutes" / "remind me at 5 to feed the dog" / "wake me up at 7" | Sets timers, reminders and alarms |
| "How do you spell beautiful?" / "What does enormous mean?" | Spells it out / explains it |
| "Play some kids' music" / "music off" | Controls the radio |
| "Talk louder" / "set your volume to 6" | Changes her voice volume |
| "Tell me a bedtime story" / "go to sleep" / "wake up" | Bedtime and sleep mode |
| "Parent report" | Shows today's summary |

---

## 🎨 Customizing

- **Faces:** PNG keyframes in `faces/<state>/` (idle, listening, thinking, speaking, capturing,
  error, warmup, music). Draw them on a flat background colour; the animator finds eyes and mouths
  automatically. Preview with `python tools/preview_faces.py`.
- **Sounds:** WAV files in `sounds/<category>/`. She picks one at random. Regenerate them in her
  voice with `python tools/make_sounds.py`.
- **Voice:** `tools/get_voice.sh cori|jenny|alba`, then set `voice_model`.
- **Wake word:** train your own with the scripts in `wakeword_training/` (openWakeWord), then set
  `wake_word_model`.
- **Radio:** edit `radio_stations.json`.

---

## ⚠️ Troubleshooting

- **She wakes up by herself:** the log (`robot.log`) shows `[WAKE] False alarm: heard '…'` when
  the second check stops it. Raise `wake_word_threshold` if it happens too often.
- **She doesn't hear the end of sentences / cuts kids off:** raise `speech_end_silence` or
  `listen_timeout`.
- **Slow speech-to-text:** look for `[STT] whisper-server ready` in the log. Without it she falls
  back to `whisper-cli` (about 1 s slower). On the Jetson, re-run `jetson/setup_jetson.sh` to build
  the server.
- **Jetson health check:** `bash jetson/doctor.sh`.
- **Deep or slow "demon" voice:** a sample-rate mismatch. The voice's `.onnx.json` must sit next to
  the `.onnx` file (its `sample_rate` is read automatically).
- **`alsa_snd_pcm_mmap_begin` on exit:** harmless.

---

## 📄 Credits, license and disclaimers

- Built on **[Be More Agent](https://github.com/brenpoly/be-more-agent)** by brenpoly, MIT License.
  The Claudette additions are released under the same [MIT License](LICENSE).
- The original project's 3D case files (not included here) are licensed CC BY-NC-SA 4.0.
- Voices: [Piper](https://github.com/rhasspy/piper) and [piper-voices](https://huggingface.co/rhasspy/piper-voices)
  by the Rhasspy project. Each voice has its own dataset licence, listed on its model card.
- Speech-to-text: [whisper.cpp](https://github.com/ggml-org/whisper.cpp) (MIT) running OpenAI's
  Whisper models (MIT).
- Wake word: [openWakeWord](https://github.com/dscripka/openWakeWord) (Apache 2.0; its pre-trained
  models are CC BY-NC-SA 4.0).
- Data services: Wikipedia content is CC BY-SA. Also Open Trivia DB (CC BY-SA 4.0), icanhazdadjoke,
  TheMealDB, Open-Meteo (CC BY 4.0), Radio Browser and DuckDuckGo. Please respect their terms and
  keep request volumes low.
- **Kid safety is best-effort.** The filters reduce risk but can't guarantee every answer, picture
  or radio stream is appropriate. Grown-ups should supervise, and the red X stops her at any time.
- The original project is a non-commercial fan project. "BMO" and Adventure Time are trademarks of
  Cartoon Network / Warner Bros. Discovery. This project isn't affiliated with or endorsed by them.
