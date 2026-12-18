# =========================================================================
#  Be More Agent 🤖
#  A Local, Offline-First AI Agent for Raspberry Pi
#
#  Copyright (c) 2026 brenpoly
#  Licensed under the MIT License
#  Source: https://github.com/brenpoly/be-more-agent
#
#  DISCLAIMER:
#  This software is provided "as is", without warranty of any kind.
#  This project is a generic framework and includes no copyrighted assets.
# =========================================================================

import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk
import threading
import time
import json
import os
import subprocess
import random
import re
import sys
import shutil
import platform
import traceback
import atexit
import datetime
import warnings
import wave
import math
import struct
import collections
import difflib

# --- PLATFORM DETECTION ---
# The same script runs on a Raspberry Pi (Linux/aarch64) and on Windows for development.
IS_WINDOWS = sys.platform == "win32"
if IS_WINDOWS:
    import msvcrt
else:
    import select
EXE_SUFFIX = ".exe" if IS_WINDOWS else ""
# NVIDIA Jetson boards (Orin Nano etc.) ship /etc/nv_tegra_release; check before the generic aarch64 = Pi rule
IS_JETSON = (not IS_WINDOWS) and os.path.exists("/etc/nv_tegra_release")
PLATFORM_KEY = ("windows" if IS_WINDOWS else "jetson" if IS_JETSON
                else ("pi" if platform.machine() in ("aarch64", "armv7l") else "linux"))

# Always run relative to the script folder so ./piper, ./faces, etc. resolve
os.chdir(os.path.dirname(os.path.abspath(__file__)))

# --- LOGGING: everything printed also goes to robot.log (with timestamps) ---
LOG_FILE = "robot.log"
HANG_LOG_FILE = "robot_hang.log"

class _Tee:
    """Mirrors console output into robot.log, timestamping each line."""
    def __init__(self, stream, logfile):
        self.stream, self.logfile, self.at_line_start = stream, logfile, True
    def write(self, text):
        try:
            if self.stream:
                self.stream.write(text)
        except Exception:
            pass
        try:
            for part in text.replace("\r", "\n").splitlines(keepends=True):
                if self.at_line_start and part.strip():
                    self.logfile.write(datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3] + " ")
                self.logfile.write(part)
                self.at_line_start = part.endswith("\n")
            self.logfile.flush()
        except Exception:
            pass
        return len(text)
    def flush(self):
        for s in (self.stream, self.logfile):
            try:
                s.flush()
            except Exception:
                pass
    def isatty(self):
        try:
            return self.stream.isatty()
        except Exception:
            return False
    def fileno(self):
        return self.stream.fileno()

def _setup_logging():
    if __name__ != "__main__":
        return                       # only when running the robot, not when imported by tools/tests
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 2_000_000:
            os.replace(LOG_FILE, LOG_FILE + ".1")
        logfile = open(LOG_FILE, "a", encoding="utf-8", errors="replace")
        logfile.write(f"\n===== Robot started {datetime.datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
        sys.stdout = _Tee(sys.stdout, logfile)
        sys.stderr = _Tee(sys.stderr, logfile)
        import faulthandler
        faulthandler.enable(file=open(HANG_LOG_FILE, "a"))   # hard crashes dump a stack trace
    except Exception as e:
        print(f"[LOG] could not set up {LOG_FILE}: {e}")

_setup_logging()

# Suppress harmless library warnings
warnings.filterwarnings("ignore", category=RuntimeWarning, module="duckduckgo_search")

# Core dependencies
import sounddevice as sd
import numpy as np
import scipy.signal 

# --- AI ENGINES ---
import openwakeword
from openwakeword.model import Model
import ollama
from radio import RadioPlayer
from safety import KidSafety
from kid_games import KidGames, catalogue as game_catalogue
from info_panel import InfoPanel, menu_button, Ticker, StopButton, TimerBadge, SleepScreen, CountdownOverlay
import home_helpers as hh
import web_apis
from stt_server import WhisperServer
from home_helpers import Timers, ParentLog
from nightly import NightlyCare
from profiles import Profiles, clean_name
from family_calendar import FamilyCalendar
from family_memory import FamilyMemory, REMEMBER, FORGET_ME, parse_spelling, first_person_to
from face_animator import FaceAnimator, FPS_MS

# --- WEB SEARCH ---
try:
    from ddgs import DDGS  # newer package name
except ImportError:
    from duckduckgo_search import DDGS

# =========================================================================
# 1. CONFIGURATION & CONSTANTS
# =========================================================================

CONFIG_FILE = "config.json"
MEMORY_FILE = "memory.json"
BMO_IMAGE_FILE = "current_image.jpg"
OWW_CHUNK = 1280  # 80 ms @ 16 kHz, the frame size openWakeWord expects

# HARDWARE SETTINGS
INPUT_DEVICE_NAME = None

DEFAULT_CONFIG = {
    "text_model": "gemma3:1b",
    "vision_model": "moondream",
    "voice_model": "piper/en_GB-semaine-medium.onnx",
    "chat_memory": True,
    "camera_rotation": 0,
    "system_prompt_extras": "",
    "input_device": None,
    "input_sample_rate": None,
    "num_thread": 4,
    "disable_thinking": False,       # True for "thinking" models such as qwen3 so <think> text isn't spoken
    "fullscreen": True,
    "camera": "auto",                # "rpicam" (Pi camera), "webcam" (OpenCV), or "auto"
    "webcam_index": 0,
    "whisper_bin": os.path.join("whisper.cpp", "build", "bin", "whisper-cli" + EXE_SUFFIX),
    "whisper_model": os.path.join("whisper.cpp", "models", "ggml-base.en.bin"),
    "piper_bin": os.path.join("piper", "piper" + EXE_SUFFIX),
    # Hint phrases for Whisper: biases recognition toward the robot's commands
    # ("Wait, children's kids right now" -> "Play children's kids radio.")
    "whisper_prompt": "Hey Claudette. Play kids radio. Play some music. Stop the music. Turn it up. "
                      "Let's play a game. What time is it?",
    "wake_word_model": "wakeword.onnx",
    "wake_word_threshold": 0.5,
    "safe_search": "on",             # DuckDuckGo SafeSearch: "on" (strict), "moderate", "off"
    "search_results": 3,             # how many results get summarized into the answer
    "radio_mode": "kids",            # "kids", "clean" or "off" (see radio.py)
    "radio_language": "english",     # preferred station language ("any" to disable)
    "radio_volume": 0.6,
    "follow_up": "chat",             # keep listening w/o wake word: "chat", "questions", "always", "off"
    "follow_up_timeout": 8,          # seconds to wait for the user to start answering
    "follow_up_chime": True,         # soft "your turn" sound before follow-up listening
}

def load_config():
    """Loads config.json, then applies the "platform_overrides" block for this OS
    ("windows", "pi" or "linux"), so one config file works on both machines."""
    config = DEFAULT_CONFIG.copy()
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                user_config = json.load(f)
            overrides = user_config.pop("platform_overrides", {}) or {}
            config.update(user_config)
            config.update(overrides.get(PLATFORM_KEY, {}))
        except Exception as e:
            print(f"Config Error: {e}. Using defaults.")
    return config

CURRENT_CONFIG = load_config()
TEXT_MODEL = CURRENT_CONFIG["text_model"]
VISION_MODEL = CURRENT_CONFIG["vision_model"]
# "vision": false = the camera can still snap photos, but no AI looks at them
# ("what do you see?" gets a friendly "I can't look right now")
VISION_ON = bool(CURRENT_CONFIG.get("vision", True))
WAKE_WORD_MODEL = CURRENT_CONFIG["wake_word_model"]
WAKE_WORD_THRESHOLD = float(CURRENT_CONFIG["wake_word_threshold"])
print(f"[INIT] Platform: {PLATFORM_KEY} | Text model: {TEXT_MODEL} | Vision model: {VISION_MODEL}", flush=True)
SAFETY = KidSafety(CURRENT_CONFIG)
print(f"[INIT] Kid safety: {'ON' if SAFETY.enabled else 'OFF'}", flush=True)

# LLM SETTINGS
# Seconds of sound buffered ahead when playing. PortAudio's own "low"/"high" are only 9-35 ms through
# PulseAudio (Jetson/Linux desktop) and run dry constantly - heard as static and crackle.
AUDIO_LATENCY = float(CURRENT_CONFIG.get("audio_latency") or 0.3)

OLLAMA_KEEP_ALIVE = -1  # keep the model loaded in RAM between questions
OLLAMA_OPTIONS = {
    'num_thread': int(CURRENT_CONFIG.get("num_thread") or 4),
    'temperature': 0.7,
    'top_k': 40,
    'top_p': 0.9
}

def ollama_chat(model, messages, stream):
    """Wrapper around ollama.chat that applies shared settings."""
    kwargs = dict(model=model, messages=messages, stream=stream,
                  options=OLLAMA_OPTIONS, keep_alive=OLLAMA_KEEP_ALIVE)
    if CURRENT_CONFIG.get("disable_thinking"):
        kwargs["think"] = False
    return ollama.chat(**kwargs)

THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL)

def strip_thinking(text):
    return THINK_TAG_RE.sub("", text).strip()

# --- PERSISTENT PIPER VOICE ---
# Starting piper.exe/piper for every sentence reloads the voice model each time (~1-3 s per
# sentence). With "piper_python": true and `pip install piper-tts`, the voice loads once and
# stays in memory. Falls back to the piper binary if the package is missing.
_PIPER_LOCK = threading.Lock()
_PIPER_STATE = {"path": None, "voice": None, "failed": set()}

def get_piper_voice(model_path):
    if not CURRENT_CONFIG.get("piper_python"):
        return None
    with _PIPER_LOCK:
        if _PIPER_STATE["path"] == model_path and _PIPER_STATE["voice"] is not None:
            return _PIPER_STATE["voice"]
        if model_path in _PIPER_STATE["failed"] or not os.path.exists(model_path):
            return None
        try:
            from piper import PiperVoice
            t0 = time.time()
            voice = PiperVoice.load(model_path, config_path=model_path + ".json",
                                    use_cuda=bool(CURRENT_CONFIG.get("piper_cuda", False)))
            _PIPER_STATE.update(path=model_path, voice=voice)
            print(f"[TTS] Piper voice loaded in-process ({time.time() - t0:.1f}s): {model_path}", flush=True)
            return voice
        except Exception as e:
            _PIPER_STATE["failed"].add(model_path)
            print(f"[TTS] In-process Piper unavailable ({e}); using the piper binary.", flush=True)
            return None

FALLBACK_VOICE = "piper/en_GB-semaine-medium.onnx"
_warned_voice = set()

def current_voice_model():
    """The configured voice, or the bundled default if that file hasn't been downloaded yet."""
    vm = CURRENT_CONFIG.get("voice_model") or FALLBACK_VOICE
    if not (os.path.exists(vm) and os.path.exists(vm + ".json")) and os.path.exists(FALLBACK_VOICE):
        if vm not in _warned_voice:
            _warned_voice.add(vm)
            print(f"[TTS] Voice {vm} not found - using {FALLBACK_VOICE}. "
                  f"Download it with tools/get_voice.ps1 (Windows) or tools/get_voice.sh.", flush=True)
        return FALLBACK_VOICE
    return vm

def piper_python_chunks(voice, text):
    """Yields raw int16 mono audio for `text` from a loaded PiperVoice (piper-tts 1.2 or 1.3+)."""
    if hasattr(voice, "synthesize_stream_raw"):      # piper-tts 1.2.x
        yield from voice.synthesize_stream_raw(text)
    else:                                            # piper-tts >= 1.3
        for chunk in voice.synthesize(text):
            yield chunk.audio_int16_bytes

def resolve_input_device(config):
    requested = config.get("input_device")
    if requested in (None, "", "default"):
        return None

    try:
        devices = sd.query_devices()
    except Exception as e:
        print(f"[AUDIO] Device query failed: {e}", flush=True)
        return None

    if isinstance(requested, int) or (isinstance(requested, str) and requested.isdigit()):
        index = int(requested)
        if 0 <= index < len(devices):
            return index
        print(f"[AUDIO] Input device index not found: {index}", flush=True)
        return None

    requested_lower = str(requested).lower()
    for idx, dev in enumerate(devices):
        if dev.get("max_input_channels", 0) > 0 and requested_lower in dev.get("name", "").lower():
            return idx

    inputs = [d.get("name") for d in devices if d.get("max_input_channels", 0) > 0]
    print(f"[AUDIO] Input device name not found: {requested} - using the default mic "
          f"(inputs: {', '.join(inputs)[:300]})", flush=True)
    return None

def tune_microphone(config):
    """Linux: turn off the USB mic's Auto Gain Control (it pumps up room noise whenever it's quiet)
    and set a fixed capture level. config: mic_agc (bool), mic_volume (percent)."""
    if not sys.platform.startswith("linux"):
        return
    name = str(config.get("input_device") or "").lower()
    agc, vol = config.get("mic_agc"), config.get("mic_volume")
    if not name or (agc is None and vol is None):
        return
    try:
        card = None
        with open("/proc/asound/cards") as f:
            lines = f.read().splitlines()
        for i, line in enumerate(lines):         # " 0 [Device ]: USB-Audio - USB PnP Sound Device" + a long name line
            m = re.match(r"\s*(\d+)\s+\[", line)
            if m and name in (line + " " + (lines[i + 1] if i + 1 < len(lines) else "")).lower():
                card = m.group(1)
                break
        if card is None:
            print(f"[AUDIO] Mic tuning: no sound card named {name!r}", flush=True)
            return
        if agc is not None:
            subprocess.run(["amixer", "-q", "-c", card, "cset", "name=Auto Gain Control", "on" if agc else "off"],
                           timeout=5, capture_output=True)
        if vol is not None:
            subprocess.run(["amixer", "-q", "-c", card, "sset", "Mic", f"{int(vol)}%", "cap"],
                           timeout=5, capture_output=True)
            # PulseAudio keeps its own level for the mic: set that too
            out = subprocess.run(["pactl", "list", "short", "sources"], timeout=5,
                                 capture_output=True, text=True).stdout
            for src in out.splitlines():
                parts = src.split("\t")
                if len(parts) > 1 and "usb" in parts[1].lower() and "monitor" not in parts[1]:
                    subprocess.run(["pactl", "set-source-volume", parts[1], f"{int(vol)}%"],
                                   timeout=5, capture_output=True)
        print(f"[AUDIO] Mic tuned: card {card}, auto gain {'on' if agc else 'off'}, level {vol}%", flush=True)
    except Exception as e:
        print(f"[AUDIO] Mic tuning skipped: {e}", flush=True)


tune_microphone(CURRENT_CONFIG)
INPUT_DEVICE_NAME = resolve_input_device(CURRENT_CONFIG)
if INPUT_DEVICE_NAME is not None:
    try:
        device_info = sd.query_devices(INPUT_DEVICE_NAME)
        print(f"[AUDIO] Using input device: {device_info.get('name', INPUT_DEVICE_NAME)}", flush=True)
    except Exception:
        print(f"[AUDIO] Using input device index: {INPUT_DEVICE_NAME}", flush=True)

_input_rates = {}


def choose_input_samplerate(device, preferred=None):
    """A sample rate the mic accepts (checked once per device: it was asked before every recording)."""
    if (device, preferred) not in _input_rates:
        _input_rates[(device, preferred)] = _probe_input_samplerate(device, preferred)
    return _input_rates[(device, preferred)]


def _probe_input_samplerate(device, preferred=None):
    candidates = []
    if preferred:
        candidates.append(preferred)
    try:
        device_info = sd.query_devices(device) if device is not None else sd.query_devices(kind="input")
        if "default_samplerate" in device_info:
            candidates.append(int(device_info["default_samplerate"]))
    except Exception as e:
        print(f"[AUDIO DEBUG] Query failed: {e}", flush=True)
        pass

    candidates.extend([48000, 44100, 32000, 16000])
    seen = set()
    for rate in candidates:
        if not rate or rate in seen:
            continue
        seen.add(rate)
        try:
            sd.check_input_settings(device=device, samplerate=rate, channels=1, dtype="int16")
            return rate
        except Exception:
            continue

    return int(candidates[0]) if candidates else 44100

class BotStates:
    IDLE = "idle"             
    LISTENING = "listening"   
    THINKING = "thinking"     
    SPEAKING = "speaking"     
    ERROR = "error"           
    CAPTURING = "capturing" 
    WARMUP = "warmup"       

# --- SYSTEM PROMPT ---
BASE_SYSTEM_PROMPT = """You are a helpful robot assistant running on a small computer.
Personality: Cute, helpful, robot.
Style: Short sentences. Enthusiastic.

INSTRUCTIONS:
- If the user asks for an action (time, search, photo, radio/music), output ONLY the JSON.
- If the user asks a FACTUAL question about the real world (facts, science, animals, history,
  people, places, sports, news, "how does", "why is", "who is", "how many"), output a
  search_web JSON with a short search query. Do not guess facts from memory.
- Only reply with NORMAL TEXT for chit-chat, greetings, jokes, stories, games and feelings.
- GAMES: remember the game and its rules from the conversation. Always end your turn with a
  question or clear prompt (like "Your turn!" or "What's your guess?") so the user can answer.
  While a game is going, answers like "seven" or "rock" are moves in the game, not searches.
- OUTSIDE GAMES: just answer. Do NOT end every answer with a question like "What would you
  like to do now?" or "Do you have a favorite animal?". Only ask a question when you really
  need an answer to help.
- Never say you did something (saved, sent, set, turned on) unless a tool did it.

### EXAMPLES ###

User: What time is it?
You: {"action": "get_time", "value": "now"}

User: Hello!
You: Hi! I am ready to help!

User: Search for news about robots.
You: {"action": "search_web", "value": "robots news"}

User: Why is the sky blue?
You: {"action": "search_web", "value": "why is the sky blue"}

User: How fast can a cheetah run?
You: {"action": "search_web", "value": "cheetah top speed"}

User: Tell me a joke!
You: Why did the robot go on vacation? To recharge its batteries!

User: What do you see right now?
You: {"action": "capture_image", "value": "environment"}

User: Play some kids music.
You: {"action": "play_radio", "value": "kids"}

User: Put on classical radio.
You: {"action": "play_radio", "value": "classical"}

User: Stop the music.
You: {"action": "stop_radio", "value": "now"}

User: Show me a picture of a shark.
You: {"action": "search_images", "value": "shark"}

### END EXAMPLES ###
"""

if not VISION_ON:   # don't teach the model a camera tool it can't use
    BASE_SYSTEM_PROMPT = BASE_SYSTEM_PROMPT.replace("photo, ", "").replace(
        'User: What do you see right now?\nYou: {"action": "capture_image", "value": "environment"}\n\n', "")
SYSTEM_PROMPT = BASE_SYSTEM_PROMPT + "\n\n" + CURRENT_CONFIG.get("system_prompt_extras", "")
if VISION_ON and CURRENT_CONFIG.get("camera_prompt"):
    SYSTEM_PROMPT += "\n\n" + CURRENT_CONFIG["camera_prompt"]
if SAFETY.enabled:
    SYSTEM_PROMPT += "\n\n" + SAFETY.prompt_rules()

# Sound Directories
greeting_sounds_dir = "sounds/greeting_sounds"
ack_sounds_dir = "sounds/ack_sounds"
thinking_sounds_dir = "sounds/thinking_sounds"
error_sounds_dir = "sounds/error_sounds"

# =========================================================================
# 2. GUI CLASS
# =========================================================================

class BotGUI:
    BG_WIDTH, BG_HEIGHT = 800, 480 
    OVERLAY_WIDTH, OVERLAY_HEIGHT = 400, 300 

    def __init__(self, master):
        self.master = master
        master.title("Pi Assistant")
        if CURRENT_CONFIG.get("fullscreen", True):
            master.attributes('-fullscreen', True)
            # fill the whole screen (e.g. a 1024x600 10" display), not just the 800x480 design size
            sw, sh = master.winfo_screenwidth(), master.winfo_screenheight()
            if sw >= 640 and sh >= 400:
                self.BG_WIDTH, self.BG_HEIGHT = sw, sh
                InfoPanel.fit_screen(sw, sh)
                print(f"[INIT] Screen {sw}x{sh}", flush=True)
        else:
            master.geometry(f"{self.BG_WIDTH}x{self.BG_HEIGHT}")
            master.resizable(False, False)
        master.configure(bg="black")
        if CURRENT_CONFIG.get("kiosk_lock"):
            # Kiosk mode: a child can't close the robot. Parents quit with Ctrl+Shift+Q.
            for seq in ('<Control-Shift-Q>', '<Control-Shift-q>'):
                master.bind(seq, lambda e: self.safe_exit())
            master.protocol("WM_DELETE_WINDOW", lambda: None)
        else:
            master.bind('<Escape>', self.exit_fullscreen)
        
        # Inputs
        master.bind('<Return>', self.handle_ptt_toggle)
        master.bind('<space>', self.handle_speaking_interrupt)
        atexit.register(self.safe_exit)
        
        # State
        self.current_state = BotStates.WARMUP
        self.current_volume = 0 
        self.animations = {}
        self.current_frame_index = 0
        self.current_overlay_image = None
        
        self.permanent_memory = self.load_chat_history()
        self.session_memory = []
        self.thinking_sound_active = threading.Event()
        
        self.last_ptt_time = 0 
        self.ptt_event = threading.Event()       
        self.recording_active = threading.Event() 
        self.interrupted = threading.Event()
        self.false_wake = threading.Event()     # set when "Hey Claudette" turns out to be room chatter
        self.wake_check = None
        
        self.tts_queue = []          
        self.tts_queue_lock = threading.Lock() 
        self.tts_thread = None       
        self.tts_active = threading.Event()
        self.current_audio_process = None 
        self.exiting = False

        # Internet radio (Radio Browser API) - volume ducks while listening/talking
        # Family calendar (read-only): "calendar_urls" in config.json - see family_calendar.py
        self.calendar = FamilyCalendar(CURRENT_CONFIG.get("calendar_urls") or [],
                                       refresh_minutes=CURRENT_CONFIG.get("calendar_refresh_minutes", 15),
                                       hide_words=CURRENT_CONFIG.get("calendar_hide_words", ["private"]),
                                       relabel=CURRENT_CONFIG.get("calendar_relabel"))
        self.radio = RadioPlayer(mode=CURRENT_CONFIG.get("radio_mode", "kids"),
                                 language=CURRENT_CONFIG.get("radio_language", "english"),
                                 volume=CURRENT_CONFIG.get("radio_volume", 0.6))
        self.pending_station = None
        self.games = KidGames(CURRENT_CONFIG)   # pre-built voice games (kid_games.py), no LLM needed
        # People Claudette knows (profiles.py): voices, names, favourite games, saved pictures
        self.profiles = Profiles(CURRENT_CONFIG)
        # What she knows about each person and the family (family_memory.py)
        self.memory = FamilyMemory(CURRENT_CONFIG.get("memory_file", "family_memory.json"),
                                   family_facts=CURRENT_CONFIG.get("family_facts", []),
                                   family_words=CURRENT_CONFIG.get("family_words", []),
                                   spellings=CURRENT_CONFIG.get("speech_corrections", {}))
        self.convo_log = []          # (who, what they said, what I said) this conversation, to learn from
        self.speaker = None         # name of who's talking (this conversation), if recognised
        self.last_voice = None       # voiceprint of the last thing said (for learning voices)
        self.people_pending = None   # waiting for a name / learning a voice
        self.speaker_named = False   # they told me their name this conversation (not just recognised)
        self.name_asked = False      # already asked "what's your name?" this conversation
        self.question_after_name = None   # what they asked before I asked their name
        self.default_child = self.games.child
        self.last_picture = None    # the last pictures shown (web or camera), for "save this picture"
        self.last_bot_text = ""      # what the robot said last (decides follow-up listening)
        self.radio.on_failed = self._radio_failed
        
        # --- WAKE WORD INITIALIZATION ---
        print("[INIT] Loading Wake Word...", flush=True)
        self.oww_model = None
        if os.path.exists(WAKE_WORD_MODEL):
            # openwakeword >= 0.5 uses `wakeword_models` + `inference_framework`;
            # older releases used `wakeword_model_paths`. Try new first, then old.
            attempts = [
                ("New API", lambda: Model(wakeword_models=[WAKE_WORD_MODEL], inference_framework="onnx")),
                ("Old API", lambda: Model(wakeword_model_paths=[WAKE_WORD_MODEL])),
            ]
            for label, build in attempts:
                try:
                    self.oww_model = build()
                    print(f"[INIT] Wake Word Loaded ({label}).", flush=True)
                    break
                except Exception as e:
                    print(f"[INIT] Wake word load via {label} failed: {e}", flush=True)
            if self.oww_model is None:
                print("[CRITICAL] Wake word unavailable. Press Enter to talk (push-to-talk).", flush=True)
        else:
            print(f"[CRITICAL] Model not found: {WAKE_WORD_MODEL}")

        # GUI Setup
        self.background_label = tk.Label(master)
        self.background_label.place(x=0, y=0, width=self.BG_WIDTH, height=self.BG_HEIGHT)
        self.background_label.bind('<Button-1>', self.toggle_hud_visibility) 
        
        self.overlay_label = tk.Label(master, bg='black')
        self.overlay_label.bind('<Button-1>', self.toggle_hud_visibility)
        
        self.response_text = tk.Text(master, height=6, width=60, wrap=tk.WORD, 
                                     state=tk.DISABLED, bg="#ffffff", fg="#000000", font=('Arial', 12)) 
        
        self.status_var = tk.StringVar(value="Initializing...")
        self.status_label = ttk.Label(master, textvariable=self.status_var, background="#2e2e2e", foreground="white")
        
        self.exit_button = ttk.Button(master, text="Exit & Save", command=self.safe_exit)

        # Search results / photos / game menu fill the screen, face shrinks to the corner.
        # "info_panel": false in config.json turns it off.
        self.tap_text = None         # a game tile tapped on the touchscreen (read by the listen loops)
        self.panel = None
        if CURRENT_CONFIG.get("info_panel", True):
            self.panel = InfoPanel(master, on_tap=self._panel_tapped, on_say=self._panel_say,
                                   on_menu=self.menu_items,
                                   is_idle=lambda: self.current_state == BotStates.IDLE,
                                   timeout=CURRENT_CONFIG.get("info_panel_seconds", 30))
            self.games.screen = True     # the game tiles are on screen: don't read the whole list out
            # the corner menu button on the big face screen (the panel has its own)
            size = max(46, int(56 * min(self.BG_WIDTH / 1024.0, self.BG_HEIGHT / 600.0)))
            self.menu_btn = menu_button(master, 14, 14, size, lambda: self.panel.show_menu(), bg="#bcffc8")

        # what the microphone heard, scrolling along the bottom ("show_transcript": false hides it),
        # and a red X to stop a conversation that the room's chatter keeps going
        self.ticker = Ticker(master, self.BG_WIDTH, self.BG_HEIGHT, self.panel) \
            if CURRENT_CONFIG.get("show_transcript", True) else None
        self.stop_btn = StopButton(master, self.BG_WIDTH, self.BG_HEIGHT, self.end_conversation)
        self.stop_convo = False

        # Everyday helpers (home_helpers.py): timers/reminders/alarms, her voice volume, sleep mode,
        # bedtime, spelling, word meanings and the parents' daily report
        self.settings = self._load_settings()
        self.voice_volume = float(self.settings.get("voice_volume", CURRENT_CONFIG.get("voice_volume", 1.0)))
        self.soft_voice = 1.0                 # bedtime: quieter for a while
        self.timers = Timers("timers.json", on_fire=self.timer_fired)
        # whisper-server keeps the speech model loaded (~0.4 s per sentence instead of ~1.2 s)
        self.stt = WhisperServer(CURRENT_CONFIG["whisper_bin"], CURRENT_CONFIG["whisper_model"],
                                 threads=OLLAMA_OPTIONS["num_thread"],
                                 port=int(CURRENT_CONFIG.get("whisper_server_port", 8178))) \
            if CURRENT_CONFIG.get("whisper_server", True) else None
        self.parent_log = ParentLog(alert_log=(CURRENT_CONFIG.get("kid_safety") or {}).get("alert_log",
                                                                                           "parent_alerts.log"))
        self.helper_pending = None            # waiting on "how long?" / "when?" for a timer or reminder
        self.sleep_until = float(self.settings.get("sleep_until") or 0)
        if self.sleep_until and self.sleep_until < time.time():
            self.sleep_until = 0
        self.bedtime_done = self.settings.get("bedtime_done")    # the date bedtime was last announced
        self.timer_badge = TimerBadge(master, self.BG_WIDTH, self.BG_HEIGHT, self.timers.badge, self.panel)
        self.sleep_screen = SleepScreen(master, self.BG_WIDTH, self.BG_HEIGHT, lambda: self._panel_tapped("wake up"))
        self.countdown = CountdownOverlay(master, self.BG_WIDTH, self.BG_HEIGHT)
        if self.sleeping:
            self.sleep_screen.show(self._sleep_until_text())

        self.load_animations()
        self.update_animation()

        # Freeze detector: writes every thread's stack to robot_hang.log if the window stops
        # responding or the robot is stuck thinking/listening for too long.
        self._gui_beat = time.time()
        self._state_since = time.time()
        self._gui_heartbeat()
        threading.Thread(target=self._watchdog, daemon=True).start()

        threading.Thread(target=self.safe_main_execution, daemon=True).start()

    def _gui_heartbeat(self):
        self._gui_beat = time.time()
        self.master.after(500, self._gui_heartbeat)

    def _watchdog(self):
        import faulthandler
        reported = None
        while not self.exiting:
            time.sleep(2)
            gui_lag = time.time() - self._gui_beat
            stuck_for = time.time() - self._state_since
            problem = None
            if gui_lag > 10:
                problem = f"window not responding for {gui_lag:.0f}s"
            elif self.current_state in (BotStates.THINKING, BotStates.LISTENING, BotStates.CAPTURING) and stuck_for > 120:
                problem = f"stuck in '{self.current_state}' for {stuck_for:.0f}s"
            if problem and problem.split(" for ")[0] != reported:
                reported = problem.split(" for ")[0]
                print(f"\n[WATCHDOG] {problem} - saving thread stacks to {HANG_LOG_FILE}", flush=True)
                try:
                    with open(HANG_LOG_FILE, "a") as f:
                        f.write(f"\n===== {datetime.datetime.now():%Y-%m-%d %H:%M:%S} {problem} "
                                f"(state={self.current_state}, radio={self.radio.is_playing()}) =====\n")
                        f.flush()
                        faulthandler.dump_traceback(file=f, all_threads=True)
                except Exception as e:
                    print(f"[WATCHDOG] could not write stacks: {e}", flush=True)
            elif not problem:
                reported = None

    def _radio_failed(self, name):
        """Called from the radio thread when no station would play."""
        msg = f"Sorry, I couldn't get {name} to play right now."
        self.append_to_text(f"BOT: {msg}")
        with self.tts_queue_lock:
            self.tts_queue.append(msg)

    # --- HELPERS ---

    @property
    def panel_on(self):
        return self.panel is not None and self.panel.active

    def _panel_tapped(self, text):
        """A game tile was tapped: treat it like the child saying it (no wake word needed)."""
        print(f"[PANEL] Tapped: {text!r}", flush=True)
        self.tap_text = text
        self.ptt_event.set()         # wakes the wake-word / push-to-talk wait

    def _panel_say(self, text):
        """A quick reaction from a touch game ("A match!"). Only when she's not busy talking or listening."""
        if self.current_state == BotStates.IDLE and not self.tts_active.is_set():
            with self.tts_queue_lock:
                if not self.tts_queue:
                    self.tts_queue.append(text)

    def take_tap(self):
        text, self.tap_text = self.tap_text, None
        return text

    # ---- the corner menu and the photo gallery ----
    def menu_items(self):
        """Tiles for the corner menu; each 'say' is handled as if it was said out loud."""
        items = [
            {"name": "Games", "tagline": "Memory, tic tac toe, quizzes...", "say": "show me the games"},
            {"name": "Radio", "tagline": "Music and stations", "say": "radio"},
            {"name": "Photo Gallery", "tagline": "Pictures I took", "say": "show the photo gallery"},
            {"name": "Take a Photo", "tagline": "Say cheese!", "say": "take a picture"},
            {"name": "Calendar", "tagline": "What's on this week", "say": "what's on the calendar this week"},
            {"name": "Weather", "tagline": "This week's forecast", "say": "what's the weather this week"},
            {"name": "What time is it?", "tagline": "", "say": "what time is it"},
            {"name": "Timer", "tagline": "Count down for me", "say": "set a timer"},
            {"name": "Sleep", "tagline": "Shh, nap time", "say": "go to sleep", "colour": "#3b4a7a"},
        ]
        if self.radio.is_playing():
            items.insert(2, {"name": "Stop the Music", "tagline": "", "say": "stop the music",
                             "colour": "#e05555"})
        if not CURRENT_CONFIG.get("calendar_urls"):
            items = [i for i in items if i["name"] != "Calendar"]
        return items

    # =========================================================================
    # EVERYDAY HELPERS: timers, reminders, alarms, voice volume, sleep, bedtime,
    # spelling, word meanings, the internet check and the parent report (home_helpers.py)
    # =========================================================================
    SETTINGS_FILE = "user_settings.json"
    ALARM_TOKEN = "\x07ALARM"            # in the speech queue: play the alarm chime here

    def _load_settings(self):
        try:
            with open(self.SETTINGS_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_settings(self, **kw):
        self.settings.update(kw)
        try:
            with open(self.SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, indent=1)
        except Exception as e:
            print(f"[SETTINGS] couldn't save: {e}", flush=True)

    @property
    def sleeping(self):
        return bool(self.sleep_until) and time.time() < self.sleep_until

    def _sleep_until_text(self):
        if not self.sleep_until:
            return ""
        return f"until {hh.say_clock(datetime.datetime.fromtimestamp(self.sleep_until))}"

    @staticmethod
    def night_now(now=None):
        h = (now or datetime.datetime.now()).hour
        return h >= 19 or h < int(CURRENT_CONFIG.get("nightly_end", 6))

    @staticmethod
    def next_morning(now=None):
        now = now or datetime.datetime.now()
        hh_, mm = (str(CURRENT_CONFIG.get("wake_time") or "06:30") + ":0").split(":")[:2]
        when = now.replace(hour=int(hh_), minute=int(mm), second=0, microsecond=0)
        return when if when > now else when + datetime.timedelta(days=1)

    def go_to_sleep(self, seconds=None):
        """Sleep mode: a dark night-sky screen, no talking back, music off. Ends at `seconds` from now,
        or (no time given) in the morning at night / after sleep_default_minutes in the day."""
        if seconds:
            until = time.time() + seconds
        elif self.night_now():
            until = self.next_morning().timestamp()
        else:
            until = time.time() + 60 * float(CURRENT_CONFIG.get("sleep_default_minutes", 120))
        self.sleep_until = until
        self._save_settings(sleep_until=until)
        if self.radio.is_playing():
            self.radio.stop()
        if self.panel_on:
            self.panel.hide()
        self.sleep_screen.show(self._sleep_until_text())
        print(f"[SLEEP] Asleep {self._sleep_until_text()}", flush=True)

    def wake_up(self, why="tapped"):
        if not self.sleep_until:
            return
        self.sleep_until = 0
        self.soft_voice = 1.0
        self._save_settings(sleep_until=0)
        self.sleep_screen.hide()
        print(f"[SLEEP] Awake ({why})", flush=True)

    def _gain(self):
        return max(0.05, self.voice_volume * self.soft_voice)

    def play_alarm_chime(self):
        """Three bright beeps, twice: a timer / alarm is done."""
        try:
            sr = 22050
            t = np.linspace(0, 0.12, int(sr * 0.12), False)
            env = np.sin(np.pi * t / 0.12)
            gap = np.zeros(int(sr * 0.07))
            beeps = [np.sin(2 * np.pi * f * t) * env for f in (880, 988, 1175)]
            ring = np.concatenate([np.concatenate([b, gap]) for b in beeps])
            tone = np.concatenate([ring, np.zeros(int(sr * 0.35)), ring, np.zeros(int(sr * 0.25))])
            sd.play(np.clip(0.35 * self._gain() * tone, -1, 1).astype(np.float32), sr, latency=AUDIO_LATENCY)
            sd.wait()
        except Exception as e:
            print(f"[TIMER] chime failed: {e}", flush=True)

    def announce(self, text, chime=False):
        """Speak something on her own (a timer, a reminder, bedtime) - also while waiting for
        "Hey Claudette". Puts the face back to waiting afterwards if it was waiting before."""
        def run():
            was_idle = self.current_state == BotStates.IDLE
            if was_idle:
                self.set_state(BotStates.SPEAKING, "Speaking...")
            self.append_to_text(f"BOT: {text}")
            with self.tts_queue_lock:
                if chime:
                    self.tts_queue.append(self.ALARM_TOKEN)
                self.tts_queue.append(text)
            time.sleep(0.3)
            deadline = time.time() + 60
            while (self.tts_queue or self.tts_active.is_set()) and time.time() < deadline:
                time.sleep(0.1)
            if was_idle and self.current_state == BotStates.SPEAKING:
                self.set_state(BotStates.IDLE, "Waiting...")
        threading.Thread(target=run, daemon=True).start()

    def timer_fired(self, e):
        if e["kind"] == "alarm" and self.sleeping:
            self.wake_up("alarm")
        if self.ticker:
            self.ticker.note(e["message"], 12)
        self.announce(e["message"], chime=True)

    def offline_reply(self):
        """A friendly line when the internet is down (None when it's fine)."""
        if hh.online():
            return None
        return random.choice([
            "My internet is taking a nap right now, so I can't look that up. But I can still chat, "
            "play games and take photos!",
            "Uh oh, I can't reach the internet right now. Let's play a game or chat instead!"])

    def helper_tick(self):
        """Every 15 s: wake up when the nap's over, and the bedtime routine."""
        time.sleep(20)
        while True:
            try:
                now = datetime.datetime.now()
                if self.sleep_until and time.time() >= self.sleep_until:
                    self.wake_up("time's up")
                    if self.ticker:
                        self.ticker.note("Good morning! I'm awake." if now.hour < 12 else "I'm awake!", 8)
                self._bedtime_check(now)
            except Exception as ex:
                print(f"[HELPERS] tick error: {ex}", flush=True)
            time.sleep(15)

    def _bedtime(self, now):
        """Tonight's bedtime as a datetime (config "bedtime": "20:30", "bedtime_weekend" for Fri/Sat), or None."""
        weekend = now.weekday() in (4, 5)
        bt = (CURRENT_CONFIG.get("bedtime_weekend") if weekend else None) or CURRENT_CONFIG.get("bedtime")
        if not bt:
            return None
        try:
            h, m = (str(bt) + ":0").split(":")[:2]
            return now.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
        except Exception:
            return None

    def _bedtime_check(self, now):
        bt = self._bedtime(now)
        if not bt or self.sleeping:
            return
        idle = (self.current_state == BotStates.IDLE and not self.games.active
                and time.time() - getattr(self, "last_busy", 0) > 60)
        today = now.date().isoformat()
        if bt <= now < bt + datetime.timedelta(hours=1) and self.bedtime_done != today and idle:
            self.bedtime_done = today
            self._save_settings(bedtime_done=today)
            self.soft_voice = 0.7
            wind = int(CURRENT_CONFIG.get("bedtime_wind_down_minutes", 15))
            self.bedtime_sleep_at = time.time() + wind * 60
            print(f"[BEDTIME] It's bedtime - sleeping in {wind} minutes", flush=True)
            self.announce(random.choice([
                "It's bedtime! Time to brush your teeth and get cozy. If you'd like a bedtime story, "
                "say, Hey Claudette, tell me a bedtime story.",
                "Psst, it's getting late. It's bedtime! Want a sleepy story? Just say, Hey Claudette, "
                "tell me a bedtime story."]))
        at = getattr(self, "bedtime_sleep_at", None)
        if at and time.time() >= at and idle and not self.radio.is_playing():
            self.bedtime_sleep_at = None
            self.go_to_sleep()

    STORY_PROMPT = ("You are Claudette, a gentle robot telling a bedtime story to a child. Tell a calm, cozy story "
                    "of about 150 words, in short simple sentences, that ends with everyone falling peacefully "
                    "asleep. Nothing scary or exciting. If the child asked for a story about something (a dragon, "
                    "a bunny, space), make it about that. Only the story: no title, no questions.")

    def bedtime_story(self, text):
        self.set_state(BotStates.THINKING, "Thinking of a story...")
        self.thinking_sound_active.set()
        threading.Thread(target=self._run_thinking_sound_loop, daemon=True).start()
        try:
            resp = ollama.chat(model=TEXT_MODEL, keep_alive=OLLAMA_KEEP_ALIVE, stream=False,
                               messages=[{"role": "system", "content": self.STORY_PROMPT},
                                         {"role": "user", "content": text}],
                               options=dict(OLLAMA_OPTIONS, temperature=0.8, num_predict=400))
            story = strip_thinking(resp["message"]["content"]).strip()
        except Exception as e:
            print(f"[STORY] failed: {e}", flush=True)
            story = ""
        self.thinking_sound_active.clear()
        if not story:
            self.say("Hmm, my story ideas are sleepy too. Let's try again in a moment!", remember=False)
            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
            return
        self.soft_voice = min(self.soft_voice, 0.75)
        self.session_memory.append({"role": "user", "content": text})
        self.say(story)
        self.last_reply_kind = "tool"
        self.wait_for_tts()
        if self.night_now() or getattr(self, "bedtime_sleep_at", None):
            if not self.interrupted.is_set() and not self.stop_convo:
                self.say("The end. Goodnight, sleep tight!", remember=False)
                self.wait_for_tts()
                self.bedtime_sleep_at = None
                self.go_to_sleep()
                self.last_bot_text = "Goodnight!"      # (no follow-up listening)
        else:
            self.soft_voice = 1.0
        self.set_state(BotStates.IDLE, "Ready")

    def _set_volume(self, level):
        self.voice_volume = round(min(1.5, max(0.15, level)), 2)
        self._save_settings(voice_volume=self.voice_volume)
        print(f"[VOLUME] Voice volume {self.voice_volume}", flush=True)

    def _volume_level(self):
        return max(1, min(10, int(round(self.voice_volume / 0.15))))

    def _timer_set_reply(self, seconds):
        label = f"{hh.duration_adj(seconds)} timer"
        self.timers.add("timer", time.time() + seconds, label, f"Ding ding! Your {label} is done!")
        return random.choice([f"Okay! {hh.say_duration(seconds)}, starting now.",
                              f"Timer set for {hh.say_duration(seconds)}! I'll tell you when it's done."])

    def _reminder_set_reply(self, task, when=None, seconds=None):
        if seconds:
            due, said = time.time() + seconds, f"in {hh.say_duration(seconds)}"
        else:
            due = when.timestamp()
            day = "" if when.date() == datetime.date.today() else (
                " tomorrow" if when.date() == datetime.date.today() + datetime.timedelta(days=1)
                else f" on {when:%A}")
            said = f"at {hh.say_clock(when)}{day}"
        self.timers.add("reminder", due, f"reminder: {task}", f"Here's your reminder: {task}!")
        return f"Okay! I'll remind you {said}: {task}."

    def handle_helpers(self, text):
        """Timers, reminders, alarms, volume, sleep, spelling, word meanings, the parent report.
        Returns (reply, after) - `after` runs once the reply's been said - or None."""
        t = text.strip().replace("’", "'")
        low = t.lower()
        now = datetime.datetime.now()

        if self.sleeping and hh.WAKE_UP_RX.search(t) and not hh.ALARM_RX.search(t):
            self.wake_up("asked")
            return random.choice(["Yawn! I'm awake! What shall we do?", "Good morning! I'm up!"
                                  if now.hour < 12 else "I'm awake! What's up?"]), None

        # the answer to "How long?" / "When should I remind you?"
        p = self.helper_pending
        if p and time.time() - p["t"] < 120:
            self.helper_pending = None
            if re.search(r"\b(never ?mind|cancel|no|nothing|forget it|stop)\b", low):
                return "Okay, never mind!", None
            secs = hh.parse_duration(t)
            when = None if secs else hh.parse_clock_time(f"at {t}" if not re.search(r"\b(at|for|by)\b", low) else t)
            if p["kind"] == "timer" and secs:
                return self._timer_set_reply(secs), None
            if p["kind"] == "reminder" and (secs or when):
                return self._reminder_set_reply(p["task"], when=when, seconds=secs), None
            if p["kind"] == "reminder_task":
                task = hh.reminder_task("remind me " + t) or t.strip(" .!?")
                return self._reminder_set_reply(hh._you(task), when=p.get("when"), seconds=p.get("secs")), None
        self.helper_pending = None

        # cancel / how long left
        m = hh.CANCEL_RX.search(t)
        if m:
            kind = re.sub(r"s$", "", m.group(2).lower())
            gone = self.timers.cancel(None if re.search(r"\ball\b", low) else kind)
            if not gone:
                return f"There's no {kind} to cancel!", None
            what = "everything" if len({e["kind"] for e in gone}) > 1 else (
                f"your {kind}" if len(gone) == 1 else f"all {len(gone)} {kind}s")
            return f"Okay, I cancelled {what}.", None
        if hh.LEFT_RX.search(t):
            items = self.timers.pending()
            if not items:
                return "You don't have any timers or reminders right now.", None
            parts = []
            for e in sorted(items, key=lambda e: (e["kind"] != "timer", e["due"]))[:4]:
                at = hh.say_clock(datetime.datetime.fromtimestamp(e["due"]))
                if e["kind"] == "timer":
                    parts.append(f"Your {e['label']} has {hh.say_duration(e['due'] - time.time())} left.")
                elif e["kind"] == "reminder":
                    parts.append(f"At {at} I'll remind you: {e['label'].replace('reminder: ', '')}.")
                else:
                    parts.append(f"Your alarm is set for {at}.")
            return " ".join(parts), None

        # alarms, reminders, timers
        if hh.ALARM_RX.search(t):
            secs = hh.parse_duration(t) if re.search(r"\bin\b", low) else None
            when = None if secs else hh.parse_clock_time(t, prefer_am=True)
            if not (secs or when):
                return "What time should I set the alarm for? Say something like 7 in the morning.", None
            when = when or (now + datetime.timedelta(seconds=secs))
            msg = (f"Good morning! It's {hh.say_clock(when)}. Time to wake up!" if when.hour < 12
                   else f"Ring ring! It's {hh.say_clock(when)}!")
            self.timers.add("alarm", when.timestamp(), f"alarm {hh.say_clock(when)}", msg)
            day = " tomorrow" if when.date() != now.date() else ""
            return f"Okay! Your alarm is set for {hh.say_clock(when)}{day}.", None
        if hh.REMIND_RX.search(t):
            task = hh.reminder_task(t)
            secs = hh.parse_duration(t)
            when = None if secs else hh.parse_clock_time(t)
            if not task:
                self.helper_pending = {"kind": "reminder_task", "t": time.time(), "secs": secs, "when": when}
                if secs or when:
                    return "Sure! What should I remind you about?", None
                self.helper_pending = None
                return "Sure! Say something like: remind me in 10 minutes to feed the dog.", None
            if not (secs or when):
                self.helper_pending = {"kind": "reminder", "t": time.time(), "task": task}
                return f"When should I remind you to {task}?", None
            return self._reminder_set_reply(task, when=when, seconds=secs), None
        if hh.TIMER_RX.search(t) or re.search(r"^\W*(set )?(a )?timer\W*(please)?\W*$", low):
            secs = hh.parse_duration(t)
            if not secs:
                self.helper_pending = {"kind": "timer", "t": time.time()}
                return "Sure! How long should the timer be?", None
            if secs > 24 * 3600:
                return "That's too long for a timer! Try something shorter than a day.", None
            return self._timer_set_reply(secs), None

        # her voice volume (the radio's volume while music plays, unless they say "your voice")
        talking_about_me = re.search(r"\b(talk|speak|voice|you|yourself)\b", low)
        if self.radio.is_playing() and not talking_about_me:
            for rx, delta, word in ((hh.LOUDER_RX, 0.15, "Louder"), (hh.QUIETER_RX, -0.15, "Quieter")):
                if rx.search(t):
                    self.radio.change_volume(delta)
                    return f"{word}!", None
        if hh.VOLUME_ASK_RX.search(t):
            return f"My voice is at {self._volume_level()} out of 10.", None
        m = hh.SET_VOLUME_RX.search(t)
        if m:
            n = m.group("n").lower()
            level = (10 if n.startswith(("max", "full", "high")) else 2 if n.startswith(("min", "low"))
                     else 5 if n == "half" else hh.word_number(n))
            if level is None:
                return None
            if level > 10:
                level = level / 10.0          # "volume to 60" (percent)
            self._set_volume(0.15 * max(1, min(10, level)))
            return f"Okay! Volume {self._volume_level()}. How's this?", None
        if hh.LOUDER_RX.search(t):
            if self.voice_volume >= 1.5:
                return "I'm as loud as I can go! You might need to turn up my speakers.", None
            self._set_volume(self.voice_volume + 0.2)
            return "Okay, is this better?", None
        if hh.QUIETER_RX.search(t):
            if self.voice_volume <= 0.15:
                return "I'm already whispering!", None
            self._set_volume(self.voice_volume - 0.2)
            return "Okay, I'll talk more quietly.", None

        # sleep
        if hh.SLEEP_RX.search(t) or (hh.GOODNIGHT_RX.search(t) and self.night_now()):
            secs = hh.parse_duration(t) if re.search(r"\bfor\b", low) else None
            if secs:
                reply = f"Okay, a {hh.duration_adj(secs)} nap for me. Zzz..."
            elif self.night_now():
                reply = "Goodnight! Sweet dreams. Tap my screen or say Hey Claudette, wake up, if you need me."
            else:
                reply = "Okay, nap time for me! Tap my screen or say Hey Claudette, wake up, when you need me."
            self.last_reply_kind = "tool"
            return reply, (lambda: self.go_to_sleep(secs))

        # the parent report
        if hh.PARENT_REPORT_RX.search(t):
            today = now.date().isoformat()
            if re.search(r"\btoday\b", low):
                day, report = today, self.parent_log.summarise(today)
            else:
                day, report = self.parent_log.latest_report()
                if not report:
                    day, report = today, self.parent_log.summarise(today)
            if not report:
                return "There's nothing in the parent report yet.", None
            if self.panel:
                nice = datetime.date.fromisoformat(day).strftime("%A, %B %d").replace(" 0", " ")
                self.panel.show_card(f"Parent report - {nice}", body=report)
            return "Here's the parent report on my screen.", None

        # spelling and word meanings
        if not self.games.active:
            word = hh.spell_request(t)
            if word:
                letters = hh.spelled_out(word)
                if self.panel:
                    self.panel.show_card("Spelling", big=word.lower(), sub="  ".join(
                        c for c in word.upper() if c.strip()))
                return f"{word.capitalize()} is spelled: {letters}.", None
            word = hh.define_request(t)
            if word:
                meaning = self.word_meaning(word)
                if not meaning:
                    return None
                if self.panel:
                    self.panel.show_card(f"What does {word.lower()} mean?", big=word.lower(), body=meaning)
                return meaning, None
        return None

    # ---- jokes (icanhazdadjoke + a built-in list) and recipes (TheMealDB) ----
    JOKE_RX = re.compile(r"\b(tell|know|got|say|have) (me |us )?(a |another |any |some |more |one more )?"
                         r"(funny |good |silly )?jokes?\b|^\W*(a |another |one more )?(funny )?joke\W*(please)?\W*$|"
                         r"\bmake me laugh\b|\bsomething funny\b", re.I)
    ANOTHER_RX = re.compile(r"^\W*(another( one)?|one more|again|more|tell (me )?another( one)?|do another( one)?)"
                            r"\W*(please)?\W*$", re.I)
    RECIPE_RX = re.compile(r"\brecipes? (for|of)\s+(?P<a>.+)|\bhow (do|can|should) (you|i|we) (make|cook|bake)\s+"
                           r"(?P<b>.+)|\bcan (we|you) (make|cook|bake)\s+(?P<c>.+)|\b(?P<d>dinner|lunch|breakfast|"
                           r"tea|supper|dessert|pudding) ideas?\b|\bwhat (can|should|could|shall) (we|i) "
                           r"(make|cook|bake|have|eat) for (?P<e>dinner|lunch|breakfast|tea|supper|dessert|pudding)\b|"
                           r"\b(find|show|give) (me |us )?a recipe\b|\bsomething (to cook|to bake|sweet to make)\b|"
                           r"\bwhat'?s for (?P<f>dinner|lunch|breakfast|tea)\b", re.I)

    def tell_joke(self):
        self.jokes_seen = getattr(self, "jokes_seen", set())
        if hh.online():
            setup, punch = web_apis.a_joke(self.jokes_seen)
        else:
            setup, punch = random.choice(web_apis.FALLBACK_JOKES)
        self.say(setup)
        self.wait_for_tts()
        if punch and not self.interrupted.is_set():
            time.sleep(0.9)                      # a little pause for them to guess
            self.say(punch)
            self.wait_for_tts()
        self.face_trick("giggle")
        self.last_joke_t = time.time()
        self.last_reply_kind = "tool"
        self.set_state(BotStates.IDLE, "Ready")

    def recipe_request(self, text):
        """-> ('find', 'pancakes') | ('random', 'dinner'/'dessert'/'breakfast') | None"""
        m = self.RECIPE_RX.search(text.replace("’", "'"))
        if not m:
            return None
        dish = next((m.group(k) for k in ("a", "b", "c") if m.group(k)), None)
        if dish:
            dish = re.sub(r"^(a|an|some|the|us|me)\s+", "", dish.strip(" ?.!"), flags=re.I)
            dish = re.sub(r"\s+(please|for (dinner|lunch|breakfast|tea|us|me)|at home|together|today|tonight)$", "",
                          dish, flags=re.I)
            return ("find", dish) if dish and len(dish.split()) <= 5 else None
        meal = (next((m.group(k) for k in ("d", "e", "f") if m.group(k)), None) or "dinner").lower()
        meal = {"pudding": "dessert", "tea": "dinner", "supper": "dinner", "lunch": "dinner"}.get(meal, meal)
        if re.search(r"\b(sweet|bake|dessert|pudding|cake|cookies?)\b", text, re.I):
            meal = "dessert"
        return ("random", meal)

    def show_recipe(self, text, kind, what):
        """Recipe on screen + a short spoken intro. False if TheMealDB had nothing (let the chat answer)."""
        if self._say_offline():
            return True
        self.set_state(BotStates.THINKING, "Finding a recipe...")
        meal = web_apis.find_meal(what) if kind == "find" else web_apis.random_meal(what)
        if not meal:
            if kind == "find":
                return False                    # (not a dish TheMealDB knows: the chat answers instead)
            self.say("Hmm, I couldn't find a recipe right now.")
            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
            return True
        if kind == "find" and not set(re.findall(r"[a-z]{4,}", what.lower())) & set(re.findall(r"[a-z]{4,}", meal["name"].lower())) \
                and not re.search(rf"\b{re.escape(what.split()[-1].lower()[:5])}", " ".join(meal["ingredients"]).lower()):
            print(f"[MEALDB] {what!r} -> {meal['name']!r} doesn't match", flush=True)
            return False
        print(f"[MEALDB] {meal['name']} ({meal['category']}, {len(meal['steps'])} steps)", flush=True)
        img = web_apis.get_image(meal["image"] + "/medium" if meal.get("image") else "") if self.panel else None
        if self.panel:
            self.panel.show_recipe(meal, img)
        some = [re.sub(r"^[\d/.,½¼¾\s]*(g|kg|ml|l|tbsp|tbls|tsp|cups?|oz|lb|large|small|medium|pinch|to serve)?\s+",
                       "", i, flags=re.I) for i in meal["ingredients"][:3]]
        lead = (f"How about {meal['name']}?" if kind == "random" else f"Here's a recipe for {meal['name']}!")
        self.recipe_pending = {"meal": meal, "t": time.time()}
        self.session_memory.append({"role": "user", "content": text})
        self.say(f"{lead} You'll need {len(meal['ingredients'])} things, like {', '.join(some[:-1])} and {some[-1]}. "
                 f"It's on my screen. Want me to read the steps out loud?")
        self.last_reply_kind = "tool"
        self.wait_for_tts()
        self.set_state(BotStates.IDLE, "Ready")
        return True

    def recipe_followup(self, text):
        """After 'Want me to read the steps?': read them, or let it go. True if handled."""
        p, self.recipe_pending = getattr(self, "recipe_pending", None), None
        if not p or time.time() - p["t"] > 600:
            return False
        if re.search(r"\b(no|nope|not now|no thanks|never ?mind|that'?s ok)\b", text, re.I):
            self.say("Okay! Have fun cooking. Ask a grown-up to help with the hot stuff!")
        elif re.search(r"\b(yes|yeah|yep|sure|okay|ok|please|read|go ahead|steps)\b", text, re.I):
            steps = p["meal"]["steps"]
            self.say("Okay! Ask a grown-up to help. " + " ".join(f"Step {i + 1}. {s}." for i, s in enumerate(steps[:12])))
        else:
            return False
        self.last_reply_kind = "tool"
        self.wait_for_tts()
        self.set_state(BotStates.IDLE, "Ready")
        return True

    def word_meaning(self, word):
        try:
            resp = ollama.chat(model=TEXT_MODEL, keep_alive=OLLAMA_KEEP_ALIVE, stream=False, messages=[
                {"role": "system", "content": (
                    "You explain words to a 9 year old. Reply with exactly two short sentences: first what "
                    "the word means, in simple words; then an example sentence that uses the word. "
                    "No lists, no quotes, no other text.")},
                {"role": "user", "content": f"The word is: {word}"}],
                options=dict(OLLAMA_OPTIONS, temperature=0.3, num_predict=90))
            return strip_thinking(resp["message"]["content"]).strip()
        except Exception as e:
            print(f"[WORDS] meaning failed: {e}", flush=True)
            return None

    GALLERY = re.compile(r"\b(photo|picture|pic)s? (gallery|album)\b|\bgallery\b|"
                         r"\b(show|see|look at)\b( me| us)? (all )?(your|the|all) (photos|pictures|pics)\b(?! of\b)|"
                         r"\b(photos|pictures|pics) (you|you've|that you) (took|taken|have taken)\b", re.I)
    MENU_ASK = re.compile(r"^\W*(?:hey )?(?:claudette\W+)?(?:show (?:me )?|open )?(?:the |your )?"
                          r"(?:main )?menu(?: please)?\W*$|\b(show|open) (me )?(the |your )?(main )?menu\b", re.I)

    def gallery_photos(self):
        """Photos for the gallery, newest first, with the 'Claudette was here' copies made at night."""
        out = []
        for m in reversed(self._photo_memory()):
            f = m.get("file", "")
            if not os.path.exists(f):
                continue
            base = os.path.basename(f)
            fun = os.path.join(self.PHOTO_DIR, "fun", base)
            try:
                t = datetime.datetime.fromisoformat(m["time"])
                label = f"{t.strftime('%a %b')} {t.day}, {self._cal_clock(t)}"
            except Exception:
                label = ""
            if m.get("who"):
                label += f" with {m['who']}"
            out.append({"file": f, "fun": fun if os.path.exists(fun) else None, "label": label,
                        "thumb": os.path.join(self.PHOTO_DIR, "thumbs", base),
                        "fun_thumb": os.path.join(self.PHOTO_DIR, "thumbs", "fun-" + base)})
        return out

    def show_gallery(self):
        photos = self.gallery_photos()
        if self.panel:
            self.panel.show_gallery(photos)
        if not photos:
            return "I haven't taken any photos yet! Say 'take a picture' and I'll snap one."
        n = len(photos)
        fun = sum(1 for p in photos if p["fun"])
        return (f"Here are my photos{self.name_bit(0.5)}! " +
                ("I have just one so far." if n == 1 else f"I have {n} of them.") +
                (" Look closely, I sneaked into some of them!" if fun else "") + " Tap one to see it big.")

    def show_game_menu_if_needed(self):
        """Keeps the screen in step with the games: the menu while choosing, then the question,
        score and reminders (guesses, clues, past answers) while playing."""
        if not self.panel:
            return
        if self.games.state == "menu":
            self.panel.show_games(game_catalogue())
            return
        d = self.games.display()
        if d:
            self.panel.show_game(d)
        elif self.panel.mode in ("games", "game"):
            self.panel.hide()

    def console_enter_pressed(self):
        """Non-blocking check for Enter typed in the terminal (manual trigger)."""
        try:
            if IS_WINDOWS:
                while msvcrt.kbhit():
                    if msvcrt.getwch() in ("\r", "\n"):
                        return True
                return False
            if not sys.stdin or not sys.stdin.isatty():
                return False  # launched without a terminal (e.g. desktop shortcut)
            rlist, _, _ = select.select([sys.stdin], [], [], 0.001)
            if rlist:
                sys.stdin.readline()
                return True
        except Exception:
            pass
        return False

    def extract_json_from_text(self, text):
        try:
            match = re.search(r'\{.*\}', text, re.DOTALL)
            if match:
                return json.loads(match.group(0))
            return None
        except: return None

    def safe_exit(self):
        if self.exiting:
            return
        self.exiting = True
        print("\n--- SHUTDOWN SEQUENCE ---", flush=True)
        if self.current_audio_process:
            try:
                self.current_audio_process.terminate()
                self.current_audio_process.wait(timeout=1)
            except: pass

        self.recording_active.clear()
        self.thinking_sound_active.clear()
        self.tts_active.clear()
        if getattr(self, "stt", None):
            self.stt.stop()
        try:
            self.radio.stop()
        except Exception:
            pass
        
        self.save_chat_history()
        
        for model in {TEXT_MODEL, VISION_MODEL}:
            try:
                ollama.generate(model=model, prompt="", keep_alive=0)
            except: pass
        try:
            sd.stop()
        except: pass

        try:
            self.master.quit()
        except Exception:
            pass
        
    def exit_fullscreen(self, event=None):
        self.master.attributes('-fullscreen', False)
        self.safe_exit()

    def toggle_hud_visibility(self, event=None):
        try:
            if self.response_text.winfo_ismapped():
                self.response_text.place_forget()
                self.status_label.place_forget()
                self.exit_button.place_forget()
            else:
                self.response_text.place(relx=0.5, rely=0.82, anchor=tk.S)
                self.status_label.place(relx=0.5, rely=1.0, anchor=tk.S, relwidth=1)
                if not CURRENT_CONFIG.get("kiosk_lock"):
                    self.exit_button.place(x=90, y=14)       # (beside the corner menu button)
                for w in (self.response_text, self.status_label, self.exit_button):
                    w.lift()             # stay above the info panel
        except tk.TclError: pass

    def handle_ptt_toggle(self, event=None):
        current_time = time.time()
        if current_time - self.last_ptt_time < 0.5: 
            return 
        self.last_ptt_time = current_time

        if self.recording_active.is_set():
            print("[PTT] Toggle OFF", flush=True)
            self.recording_active.clear() 
        else:
            if self.current_state == BotStates.IDLE or "Wait" in self.status_var.get():
                print("[PTT] Toggle ON", flush=True)
                self.recording_active.set() 
                self.ptt_event.set()

    def handle_speaking_interrupt(self, event=None):
        if self.current_state == BotStates.SPEAKING or self.current_state == BotStates.THINKING:
            self.interrupted.set()
            self.thinking_sound_active.clear()
            with self.tts_queue_lock:
                self.tts_queue.clear()
            if self.current_audio_process:
                try: self.current_audio_process.terminate()
                except: pass
            self.set_state(BotStates.IDLE, "Interrupted.")

    def load_animations(self):
        """Loads faces/<state>/*.png. While the radio plays, every state is shown with the
        faces/overlays/headphones.png overlay, and idle switches to faces/music/ (if present)."""
        base_path = "faces"
        size = (self.BG_WIDTH, self.BG_HEIGHT)
        states = ["idle", "listening", "thinking", "speaking", "error", "capturing", "warmup", "music"]
        overlay = None
        overlay_path = os.path.join(base_path, "overlays", "headphones.png")
        if os.path.exists(overlay_path):
            overlay = Image.open(overlay_path).convert("RGBA").resize(size)
        self.animations_headphones = {}
        self._mini_of = {}           # id(full-size PhotoImage) -> corner-sized copy for the info panel
        mini_size = (InfoPanel.MINI_W, InfoPanel.MINI_H)

        def photo(img):
            p = ImageTk.PhotoImage(img)
            if self.panel is not None:
                self._mini_of[id(p)] = ImageTk.PhotoImage(img.resize(mini_size, Image.LANCZOS))
            return p

        self._overlay_img = overlay
        keyframes = {}
        for state in states:
            folder = os.path.join(base_path, state)
            self.animations[state] = []
            self.animations_headphones[state] = []
            if os.path.exists(folder):
                files = sorted([f for f in os.listdir(folder) if f.lower().endswith('.png')])
                for f in files:
                    img = Image.open(os.path.join(folder, f)).convert("RGBA").resize(size)
                    keyframes.setdefault(state, []).append(img.convert("RGB"))
                    self.animations[state].append(photo(img))
                    if overlay is not None and state != "music":   # music frames already wear them
                        hp = img.copy(); hp.alpha_composite(overlay)
                        self.animations_headphones[state].append(photo(hp))
            if not self.animations[state] and state != "music":
                if self.animations.get("idle"):
                    self.animations[state] = self.animations["idle"]
                    self.animations_headphones[state] = self.animations_headphones.get("idle", [])
                else:
                    # Blue screen fallback
                    blank = Image.new('RGB', size, color='#0000FF')
                    self.animations[state].append(photo(blank))

        # Smooth animation (face_animator.py): in-betweens, blinks, voice-driven mouth.
        # "face_animation": "classic" in config.json brings back the old frame flipping.
        self.face_anim, self._face_cache, self._face_key = None, {}, None
        if CURRENT_CONFIG.get("face_animation", "smooth") == "smooth":
            try:
                t0 = time.time()
                self.face_anim = FaceAnimator(keyframes, bob=bool(CURRENT_CONFIG.get("face_bob", True)),
                                              overlay=self._overlay_img,
                                              fun=bool(CURRENT_CONFIG.get("face_fun", True)))
                print(f"[FACE] Smooth animation ready ({time.time() - t0:.1f}s)", flush=True)
            except Exception as e:
                print(f"[FACE] Smooth animation unavailable ({e}); using classic frames.", flush=True)
                self.face_anim = None

    def face_trick(self, name):
        """A little face animation: 'sparkle', 'hearts', 'giggle' or 'wink'."""
        if getattr(self, "face_anim", None) is not None:
            self.face_anim.play_trick(name)

    CHEERED = re.compile(r"^(yes|correct|you got it|brilliant|well done|amazing|you win|you won|yay)\b|"
                         r"\b(you got all|superstar|you found it)\b", re.I)
    LOVE = re.compile(r"\b(i love you|love you|you'?re (the best|my best friend|so (cute|nice|funny|cool))|"
                      r"thank you|thanks|you'?re awesome|good (girl|robot|job))\b", re.I)

    def frames_for_current_state(self):
        state = self.current_state
        if getattr(self, "radio", None) and self.radio.is_playing():
            if state == BotStates.IDLE and self.animations.get("music"):
                return self.animations["music"]
            if self.animations_headphones.get(state):
                return self.animations_headphones[state]
        return self.animations.get(state, []) or self.animations.get(BotStates.IDLE, [])

    def update_animation(self):
        if self.face_anim is not None:
            try:
                return self._update_smooth_animation()
            except Exception as e:
                print(f"[FACE] Smooth animation error ({e}); switching to classic frames.", flush=True)
                self.face_anim = None
        frames = self.frames_for_current_state()
        if frames is not getattr(self, "_last_frames", None):
            self._last_frames = frames          # switched set (e.g. music started) -> restart it
            self.current_frame_index = -1
        if not frames:
            self.master.after(500, self.update_animation)
            return

        if self.current_state == BotStates.SPEAKING:
            if len(frames) > 1:
                self.current_frame_index = random.randint(1, len(frames) - 1)
            else:
                self.current_frame_index = 0 
        else:
            self.current_frame_index = (self.current_frame_index + 1) % len(frames)

        frame = frames[self.current_frame_index]
        if self.panel_on:
            self.panel.set_face(self._mini_of.get(id(frame)))
        else:
            self.background_label.config(image=frame)

        speed = 50 if self.current_state == BotStates.SPEAKING else 500
        if frames is self.animations.get("music"):
            speed = 380                         # roughly a relaxed beat for the bobbing
        self.master.after(speed, self.update_animation)

    def _update_smooth_animation(self):
        state = self.current_state
        headphones = False
        if getattr(self, "radio", None) and self.radio.is_playing():
            if state == BotStates.IDLE and self.face_anim.has("music"):
                state = "music"
            else:
                headphones = self._overlay_img is not None
        if not self.face_anim.has(state):
            state = BotStates.IDLE
        key = self.face_anim.frame_key(state, time.time() * 1000.0, self.current_volume)
        if key is not None:
            mini = self.panel_on
            key = key + (headphones, mini)
            if key != self._face_key:          # only touch Tk when the picture changes
                photo = self._face_cache.get(key)
                if photo is None:
                    img = self.face_anim.render(key[:-2])
                    if headphones:
                        img = img.convert("RGBA"); img.alpha_composite(self._overlay_img)
                    if mini:
                        img = img.resize((InfoPanel.MINI_W, InfoPanel.MINI_H), Image.BILINEAR)
                    photo = ImageTk.PhotoImage(img)
                    if len(self._face_cache) > 90:   # bound memory (~1.5 MB per frame)
                        self._face_cache.pop(next(iter(self._face_cache)))
                    self._face_cache[key] = photo
                if mini:
                    self.panel.set_face(photo)
                else:
                    self.background_label.config(image=photo)
                self._face_key = key
        self.master.after(FPS_MS, self.update_animation)

    def set_state(self, state, msg="", cam_path=None):
        # Duck the radio whenever the robot is busy with the user
        if getattr(self, "radio", None):
            self.radio.set_ducked(state in (BotStates.LISTENING, BotStates.THINKING,
                                            BotStates.SPEAKING, BotStates.CAPTURING))
        if state != getattr(self, "_watch_state", None):
            self._watch_state, self._state_since = state, time.time()
        if state != BotStates.IDLE:
            self.last_busy = time.time()     # (night-time jobs wait until nobody has used her for a while)
        if state == BotStates.LISTENING and getattr(self, "ticker", None):
            self.ticker.listening()
        def _update():
            if msg: print(f"[STATE] {state.upper()}: {msg}", flush=True)
            if self.current_state != state:
                self.current_state = state
                self.current_frame_index = 0
            if msg: self.status_var.set(msg)
            if self.panel is not None:
                pass                 # photos show full-size in the info panel instead
            elif cam_path and os.path.exists(cam_path) and state in [BotStates.THINKING, BotStates.SPEAKING]:
                try:
                    img = Image.open(cam_path).resize((self.OVERLAY_WIDTH, self.OVERLAY_HEIGHT))
                    self.current_overlay_image = ImageTk.PhotoImage(img)
                    self.overlay_label.config(image=self.current_overlay_image)
                    self.overlay_label.place(x=(self.BG_WIDTH - self.OVERLAY_WIDTH) // 2,
                                             y=(self.BG_HEIGHT - self.OVERLAY_HEIGHT) * 3 // 8)
                except: pass
            else:
                self.overlay_label.place_forget()
        self.master.after(0, _update)

    def append_to_text(self, text, newline=True):
        text = SAFETY.mask(text)
        def _update():
            self.response_text.config(state=tk.NORMAL)
            if newline: 
                self.response_text.insert(tk.END, text + "\n")
            else: 
                self.response_text.insert(tk.END, text)
            
            self.response_text.see(tk.END)
            self.response_text.config(state=tk.DISABLED)
            
        self.master.after(0, _update)

    def _stream_to_text(self, chunk):
        chunk = SAFETY.mask(chunk)
        if self.panel_on and self.panel.mode == "photo":
            self.panel.append_answer(chunk)   # the vision answer streams in beside the photo
        def update_text_stream():
            self.response_text.config(state=tk.NORMAL)
            self.response_text.insert(tk.END, chunk)
            self.response_text.see(tk.END) 
            self.response_text.config(state=tk.DISABLED)
        self.master.after(0, update_text_stream)

    # =========================================================================
    # 3. ACTION ROUTER
    # =========================================================================
    
    def web_search(self, query):
        """DuckDuckGo search (SafeSearch per config) returning the top N results as text."""
        query = query.strip()
        if not query:
            return "SEARCH_EMPTY"
        safe = CURRENT_CONFIG.get("safe_search", "on")
        n = int(CURRENT_CONFIG.get("search_results", 3))
        wants_news = bool(re.search(r"\b(news|latest|today|tonight|yesterday|this week|score|won)\b", query, re.I))
        print(f"Searching web for: {query!r} (safesearch={safe}, news={wants_news})...", flush=True)
        results = []
        try:
            ddgs = DDGS()
            order = ("news", "text") if wants_news else ("text", "news")
            for kind in order:
                try:
                    fn = ddgs.news if kind == "news" else ddgs.text
                    results = list(fn(query, region="us-en", safesearch=safe, max_results=n) or [])
                except Exception as e:
                    print(f"[SEARCH] {kind} search error: {e}", flush=True)
                    results = []
                if results:
                    break
        except Exception as e:
            print(f"[SEARCH] Connection/Library Error: {e}", flush=True)
            return "SEARCH_ERROR"

        results = SAFETY.filter_search_results(results)
        if not results:
            print("[SEARCH] 0 results.", flush=True)
            return "SEARCH_EMPTY"
        lines = [f"SEARCH RESULTS for '{query}':"]
        shown = []
        for i, r in enumerate(results[:n], 1):
            title = r.get("title", "")
            body = (r.get("body") or r.get("snippet") or "").replace("\n", " ")
            source = r.get("source") or re.sub(r"^https?://(www\.)?([^/]+).*", r"\2", r.get("href") or r.get("url") or "")
            date = f" ({r['date'][:10]})" if r.get("date") else ""
            print(f"[SEARCH] {i}. {title} - {source}", flush=True)
            lines.append(f"[{i}] {title} - {source}{date}\n{body[:400]}")
            shown.append({"title": SAFETY.mask(title), "source": f"{source}{date}", "body": SAFETY.mask(body)})
        if self.panel:
            self.panel.show_search(query, shown)
        return "\n\n".join(lines)

    # --- Pictures from the web ("show me a picture of a blue whale") ---
    # Any verb works ("give me / show me / I want to see / pull up some pictures of ..."):
    # the phrase "pictures of X" is what matters.
    # Tried in this order; the first that matches wins.
    PICTURE_REQUESTS = [re.compile(p, re.I) for p in (
        r"\b(?:pictures?|photos?|photographs?|images?|pics?)\s+(?:of|for|with|showing)\s+(?P<q>.+)$",
        r"\bwhat (?:does|do|did|would) (?P<q>.+?) look like\b",
        # "show me what the first hockey sticks looked like"
        r"\b(?:show|tell) (?:me |us )?what (?P<q>.+?) (?:look|looks|looked) like\b",
        r"\b(?:show|give|find|get|see|search|pull up|display) (?:me |us )?(?:some |a few |more )?"
        r"(?P<q>.+?) (?:pictures?|photos?|images?|pics?)$",
        r"^(?:can you |could you |will you |please )?(?:show|find) (?:me|us) (?:an? |the |some )?(?P<q>.+)$",
    )]
    NOT_A_PICTURE = re.compile(r"^(me|us|you|yourself|this|that|it|them|here|my \w+|your \w+|what|how|where|who|"
                               r"why|something|anything|everything|around)\b", re.I)

    def detect_picture_request(self, text):
        """'Show me a picture of a blue whale' -> 'blue whale' (web image search), else None.
        'take a picture' / 'what do you see' stay with the camera; drawing isn't a search."""
        t = text.strip().rstrip(".!?").replace("’", "'")
        if re.search(r"\b(take|snap|make|draw|paint|colou?r)\b.*\b(picture|photo|selfie)\b|"
                     r"\bwhat (do|can) you see\b|\bcamera\b", t, re.I):
            return None
        # several sentences ("We didn't ask for pictures of tortillas. We asked for pictures of tortilla
        # chips."): the last one that asks for pictures is the one that counts
        m = None
        for sentence in reversed([s for s in re.split(r"(?<=[.!?])\s+", t) if s.strip()]):
            sentence = sentence.strip().rstrip(".!?")
            m = next((m for m in (rx.search(sentence) for rx in self.PICTURE_REQUESTS) if m), None)
            if m:
                break
        if not m:
            return None
        q = (m.group("q") or "").strip(" ,")
        q = re.sub(r"^(?:(?:some|one|a few|a couple) of )?(an?|the|some) ", "", q, flags=re.I)
        q = re.sub(r"\s+(please|now|again)$", "", q, flags=re.I)
        if not q or self.NOT_A_PICTURE.match(q) or len(q.split()) > 8:
            return None
        return q

    def image_search(self, query, want=4):
        """DuckDuckGo image search -> up to `want` downloaded PIL images (thumbnails: small and fast)."""
        import urllib.request, io
        from concurrent.futures import ThreadPoolExecutor
        safe = "on" if SAFETY.enabled else CURRENT_CONFIG.get("safe_search", "on")   # strict for kids
        print(f"[IMAGES] Searching for {query!r} (safesearch={safe})", flush=True)
        try:
            results = list(DDGS().images(query, region="us-en", safesearch=safe, max_results=want * 3) or [])
        except Exception as e:
            print(f"[IMAGES] Search error: {e}", flush=True)
            return None
        results = SAFETY.filter_search_results(results)

        def fetch(r):
            for url in (r.get("thumbnail"), r.get("image")):
                if not url or not url.startswith("https://"):
                    continue
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=6) as resp:
                        data = resp.read(4_000_001)
                    if len(data) > 4_000_000:
                        continue
                    img = Image.open(io.BytesIO(data))
                    img.load()
                    if img.width < 80 or img.height < 80:
                        continue
                    return img.convert("RGB")
                except Exception:
                    continue
            return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            images = [img for img in pool.map(fetch, results[:want * 2]) if img is not None]
        print(f"[IMAGES] {len(results)} results, {len(images)} downloaded", flush=True)
        return images[:want]

    def _say_offline(self):
        """Says the 'no internet' line and returns True if the internet is down."""
        msg = self.offline_reply()
        if not msg:
            return False
        self.say(msg, remember=False)
        self.last_reply_kind = "tool"
        self.wait_for_tts()
        self.set_state(BotStates.IDLE, "Ready")
        return True

    def handle_picture_request(self, query):
        if self._say_offline():
            return
        self.set_state(BotStates.THINKING, "Finding pictures...")
        self.thinking_sound_active.set()
        threading.Thread(target=self._run_thinking_sound_loop, daemon=True).start()
        images = self.image_search(query)
        self.thinking_sound_active.clear()
        if images is None:
            self.say("I can't reach the internet right now.", remember=False)
        elif not images:
            self.say(f"Hmm, I couldn't find any pictures of {query}.", remember=False)
        else:
            if self.panel:
                self.panel.show_images(query, images)
            self.last_picture = {"kind": "web", "images": images, "query": query, "t": time.time()}
            nb = self.name_bit(0.6)
            self.say(f"Here's a picture{nb}! Look!" if len(images) == 1 else f"Here are some pictures{nb}! Take a look!")
        self.last_reply_kind = "tool"
        self.wait_for_tts()
        self.set_state(BotStates.IDLE, "Ready")

    # --- Factual questions go straight to a web search ---
    # The small LLM often answers these from memory (sometimes wrongly) instead of searching.
    FACT_LEADIN = re.compile(r"^(?:(?:hey|hi|ok|okay|so|um|uh|and)[, ]+)*(?:claudette[, ]+)?"
                             r"(?:(?:can|could|would|will) you |please )?"
                             r"(?:tell me |tell us |explain |do you know |i want to know |i wanna know |i wonder )?", re.I)
    FACT_QUESTION = re.compile(
        r"^(how (big|small|fast|slow|tall|short|long|old|many|much|far|deep|heavy|high|hot|cold|strong|loud|"
        r"do|does|did|is|are|was|were|can)|what (is|are|was|were|do|does|did|makes|happens|kind|colou?r|"
        r"animal|planet)|what's|who (is|was|were|invented|made|discovered|built|wrote|painted)|who's|"
        r"why (is|are|do|does|did|can|can't|don't|doesn't)|when (is|was|were|did|do|does)|"
        r"where (is|are|was|do|does|did)|which (is|are|was|animal|country|planet|ocean|dinosaur)|"
        r"is (it|there) true|are there|is there|about)\b", re.I)
    NOT_FACT = re.compile(r"\b(you|your|yours|yourself|i|i'm|i've|me|my|mine|we|us|our|let's|claudette|"
                          r"mummy|mommy|mum|mom|daddy|dad|grandma|grandpa|time|today|tomorrow|tonight|"
                          r"yesterday|date|joke|story|song|game|games|rhyme|opposite)\b"
                          r"|\d+\s*(plus|minus|times|divided|add|take away|[-+x*/])\s*\d+", re.I)

    def detect_fact_query(self, text):
        """'Can you tell me how big a blue whale is?' -> search query, or None for chit-chat."""
        t = text.strip().replace("’", "'")
        rest = self.FACT_LEADIN.sub("", t, count=1).strip()
        if not self.FACT_QUESTION.match(rest):
            return None
        if rest.lower().startswith("about"):
            rest = rest[5:].strip()
            # "about" only counts after "tell me" ("tell me about sharks")
            if not rest or not re.search(r"\b(tell|explain)\b", t, re.I) or self.NOT_FACT.search(rest):
                return None
            return rest.rstrip(" ?.!")
        if self.NOT_FACT.search(rest) or len(rest.split()) < 2:
            return None
        return rest.rstrip(" ?.!")

    # "Who was Abraham Lincoln?", "What is a volcano?", "Tell me about blue whales" -> Wikipedia
    WIKI_TOPIC = re.compile(r"^(?:who|what)(?: is|'s| was| were| are)\s+(?:a |an |the )?(?P<a>.+?)\W*$|"
                            r"^(?:about|facts about|something about|all about)\s+(?:a |an |the )?(?P<b>.+?)\W*$",
                            re.I)
    NOT_WIKI = re.compile(r"\b(biggest|smallest|fastest|slowest|tallest|longest|best|worst|most|least|first|last|"
                          r"next|newest|oldest|highest|deepest|score|weather|time|date|news|today|tomorrow|"
                          r"difference|between|made of|for dinner|of the|in the|on the)\b", re.I)

    def wiki_topic(self, text):
        rest = self.FACT_LEADIN.sub("", text.strip().replace("’", "'"), count=1).strip()
        rest = re.sub(r"^(?:tell me|tell us|explain)\s+", "", rest, flags=re.I)
        m = self.WIKI_TOPIC.match(rest)
        if not m:
            return None
        topic = (m.group("a") or m.group("b") or "").strip(" ?.!")
        if not topic or len(topic.split()) > 5 or self.NOT_WIKI.search(topic) or self.NOT_FACT.search(topic):
            return None
        return topic

    def answer_with_wikipedia(self, text, topic):
        """A short Wikipedia answer, with its picture on screen. False = no good page (use a web search)."""
        self.set_state(BotStates.THINKING, "Looking it up...")
        self.thinking_sound_active.set()
        threading.Thread(target=self._run_thinking_sound_loop, daemon=True).start()
        page = web_apis.wiki_summary(topic)
        want = {w for w in re.findall(r"[a-z]{3,}", topic.lower())} - {"the", "and", "who", "what", "some", "about"}
        got = set(re.findall(r"[a-z]{3,}", (page or {}).get("title", "").lower()))
        # The page must be about what was asked: EVERY word asked about is in the title ("blue whales"
        # -> "Blue whale" yes; misheard "right wheels" -> "Happy Wheels" no, "right will" -> "Far-right
        # politics" no). And the text must be fine for a child, else the normal (filtered) search answers.
        why = None
        if not page:
            why = "nothing found"
        elif want and not all(any(w[:4] == g[:4] for g in got) for w in want):
            why = f"title {page['title']!r} doesn't match"
        elif web_apis.NOT_FOR_KIDS.search(page["title"] + " " + page["text"]) or \
                (SAFETY.enabled and SAFETY._category(page["text"])):      # (no parent alert for an article)
            why = f"{page['title']!r} isn't for kids"
        if why:
            self.thinking_sound_active.clear()
            print(f"[WIKI] Skipped for {topic!r}: {why}", flush=True)
            return False
        print(f"[WIKI] {page['source']}: {page['title']}", flush=True)
        img = web_apis.get_image(page["image"]) if page.get("image") and self.panel else None
        self.thinking_sound_active.clear()
        if self.panel and img is not None:
            self.panel.show_images(page["title"], [img], title=page["title"])
            self.last_picture = {"kind": "web", "images": [img], "query": page["title"], "t": time.time()}
        self.session_memory.append({"role": "user", "content": text})
        self.say(web_apis.speakable(page["text"]))
        self.last_reply_kind = "tool"
        self.wait_for_tts()
        self.set_state(BotStates.IDLE, "Ready")
        return True

    def answer_with_search(self, text, query):
        """Search the web, show the results on screen, and say a short kid-friendly summary."""
        if self._say_offline():
            return
        self.set_state(BotStates.THINKING, "Searching...")
        self.thinking_sound_active.set()
        threading.Thread(target=self._run_thinking_sound_loop, daemon=True).start()
        self.session_memory.append({"role": "user", "content": text})
        result = self.web_search(query)
        if result in ("SEARCH_EMPTY", "SEARCH_ERROR"):
            self.thinking_sound_active.clear()
            self.say("I cannot reach the internet right now." if result == "SEARCH_ERROR"
                     else "I searched, but I couldn't find a good answer to that.")
        else:
            self.set_state(BotStates.THINKING, "Reading...")
            try:
                resp = ollama_chat(TEXT_MODEL, [
                    {"role": "system", "content": (
                        "You are a cute, friendly robot answering a question out loud. "
                        "Use ONLY the search results provided. Combine the most useful facts "
                        "from the top results into 2 or 3 short, simple sentences a child can "
                        "understand. If results disagree, go with what most of them say. "
                        "No URLs, no lists, no markdown, no numbers in brackets. "
                        "If the results don't answer the question, say you couldn't find a good answer.")},
                    {"role": "user", "content": f"{result}\n\nQUESTION: {text}"}], stream=False)
                answer = strip_thinking(resp['message']['content']).strip()
            except Exception as e:
                print(f"[SEARCH] Summary failed: {e}", flush=True)
                answer = ""
            self.thinking_sound_active.clear()
            if answer and self.speaker and self.speaker.lower() not in answer.lower() and random.random() < 0.6:
                answer = f"{random.choice(['Good question', 'Ooh, great question', 'I found it'])}, {self.speaker}! {answer}"
            self.say(answer or f"I found some results{self.name_bit(1)}. Have a look at the screen!")
        self.last_reply_kind = "tool"
        self.wait_for_tts()
        self.set_state(BotStates.IDLE, "Ready")

    MUSIC_WORDS = re.compile(r"\b(music|radio|songs?|station|tunes|lullab(y|ies))\b", re.I)
    # "play" anywhere in the sentence ("Bye dad. Play some kids radio.")
    PLAY_VERB = re.compile(r"\b(?:play|put on|turn on|start|listen to)\b(.*)$", re.I)
    # requests without "play": "can you do the kids radio?", "I want some music"
    REQUEST_CUE = re.compile(r"\b(can|could|would|will) (you|we)\b|\bi(?:'d| would)? (want|like|wanna)\b|"
                             r"\blet'?s\b|\bplease\b|\bsome\b|\bdo the\b|\bgimme\b|\bgive me\b|\bon\b", re.I)
    INFO_QUESTION = re.compile(r"\b(what|why|who|how|which|when|where|tell me about|favou?rite|"
                               r"do you (like|know)|is it|are you)\b", re.I)
    NOT_MUSIC = re.compile(r"\b(game|games|paper|scissors|hide|seek|tag|pretend|trivia|quiz|riddle|"
                           r"with me|i spy|simon says|catch|cards?)\b", re.I)
    FILLER = {"some", "the", "a", "an", "music", "radio", "songs", "song", "station", "tunes", "please",
              "for", "me", "us", "on", "of", "to", "and", "now", "something", "any", "good", "nice", "kind",
              "can", "could", "would", "will", "you", "we", "i", "i'd", "do", "want", "like", "wanna", "let's",
              "lets", "play", "put", "turn", "start", "listen", "hey", "hi", "claudette", "just", "right",
              "again", "maybe", "it", "that", "this", "my", "our", "your", "with", "gimme", "give", "bit",
              "little", "okay", "ok", "yes", "yeah", "wait", "um", "uh", "oh", "so", "go", "ahead", "some"}

    def detect_music_request(self, text):
        """Returns a radio search query if the user is asking for music, else None."""
        t = text.strip().rstrip(".!?").replace("'s ", " ").replace("s' ", "s ").replace("’", "'")
        words_of = lambda s: [w.strip("'") for w in re.findall(r"[a-z0-9'&+-]+", s.lower())]
        query_of = lambda s: " ".join(w for w in words_of(s) if w and w not in self.FILLER)
        if self.NOT_MUSIC.search(t):
            return None
        from radio import SAFE_TAGS, LYRIC_TAGS
        # 1) "...play / put on <something musical>" anywhere in the sentence (use the LAST "play")
        matches = list(self.PLAY_VERB.finditer(t))
        if matches:
            rest = matches[-1].group(1)
            station_words = {t.lower() for s in self.radio._favorites() for t in s.get("tags", [])}
            genre_hit = any(w in SAFE_TAGS or w in LYRIC_TAGS or w in station_words for w in words_of(rest))
            if self.MUSIC_WORDS.search(rest) or genre_hit:
                return query_of(rest)
        # 2) "can you do the kids radio?" - a music word plus a request cue, but not a question about music
        if (self.MUSIC_WORDS.search(t) and self.REQUEST_CUE.search(t) and not self.INFO_QUESTION.search(t)
                and not re.search(r"\b(stop|pause|off|quiet|louder|softer|volume|up|down)\b", t, re.I)):
            return query_of(t)
        # answering the robot's own "what kind of music?" question with something short
        last = (self.last_bot_text or "").lower()
        if ("?" in last and re.search(r"\b(music|radio|station|songs?)\b", last)
                and len(t.split()) <= 4 and not self.NOT_MUSIC.search(t)
                and not re.search(r"\b(no|nope|nothing|never ?mind|stop)\b", t, re.I)):
            return " ".join(w for w in re.findall(r"[a-z0-9'&+-]+", t.lower()) if w not in self.FILLER)
        return None

    # ---- Radio menu: station tiles like the games menu (radio_stations.json + your favourites) ----
    RADIO_MENU = re.compile(r"^\W*(the |a |some )?(radio|music|stations?)( please)?\W*$|"
                            r"\bradio (menu|stations|list)\b|\b(music|station) (menu|list)\b|"
                            r"\b(show|what|which|list|see)\b.*\b(stations|radios)\b|"
                            r"\b(pick|choose|change|switch)( the| a)? (station|channel|radio)\b|"
                            r"\b(another|different|other|new) (station|channel)\b", re.I)
    NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "first": 1, "second": 2, "third": 3,
                    "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
                    "won": 1, "to": 2, "too": 2, "for": 4, "ate": 8}   # Whisper hears "for" for "four"
    SOUNDALIKE_NUMBERS = {"won", "to", "too", "for", "ate"}

    def pick_station(self, text):
        """(menu entry, menu) for 'radio station 3' (a tapped tile), or - while the radio menu is on
        screen - 'number three' / 'three' / 'the Disney one' / 'Broadway'. (None, menu) otherwise."""
        menu = self.radio.menu()
        t = text.lower().replace("’", "'")
        m = re.search(r"\bradio station (\d+)\b", t)
        n = int(m.group(1)) if m else None
        if n is None and self.panel_on and self.panel.mode == "stations":
            # a name or kind of music first ("the Disney one" isn't number one); the longest match
            # wins, so "Fun Kids Junior" beats "Fun Kids"
            best, best_len = None, 0
            for s in menu:
                for key in [s["name"]] + list(s.get("tags", [])):
                    key = key.lower()
                    if len(key) > best_len and re.search(rf"\b{re.escape(key)}\b", t):
                        best, best_len = s, len(key)
            if best:
                return best, menu
            words = re.findall(r"[a-z0-9']+", t)
            m = re.search(r"\b(\d{1,2})\b", t)
            if m:
                n = int(m.group(1))
            elif len(words) <= 4:
                for w in words:
                    if w in self.NUMBER_WORDS and (w not in self.SOUNDALIKE_NUMBERS or len(words) <= 2):
                        n = self.NUMBER_WORDS[w]
                        break
        if n and 1 <= n <= len(menu):
            return menu[n - 1], menu
        return None, menu

    def show_radio_menu(self):
        menu = self.radio.menu()
        if not menu:
            return False
        playing = (self.radio.current or {}).get("name") if self.radio.is_playing() else None
        if self.panel:
            self.panel.show_stations(menu, playing=playing)
        self.say(f"Here are my radio stations{self.name_bit(0.5)}! Which one would you like? "
                 f"Say its name or number, or tap one.")
        self.last_reply_kind = "tool"
        return True

    def play_menu_station(self, entry, menu):
        same_kind = [s for s in menu if {t.lower() for t in s.get("tags", [])} & {t.lower() for t in entry.get("tags", [])}]
        print(f"[RADIO] Picked from the menu: {entry['name']}", flush=True)
        self.say(f"Now playing {entry['name']}!")
        self.wait_for_tts()
        self.radio.play(self.radio.as_station(entry, same_kind))
        if self.panel and self.panel.mode == "stations":
            self.panel.hide()
        self.last_reply_kind = "tool"

    def handle_radio_request(self, query):
        print(f"[RADIO] Direct music request: {query!r}", flush=True)
        if not (query or "").strip() and self.show_radio_menu():
            # "play some music" with no kind of music: show the station menu to pick from
            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
            return
        self.last_reply_kind = "tool"
        if self._say_offline():
            return
        self.set_state(BotStates.THINKING, "Finding a station...")
        result = self.execute_action_and_get_result({"action": "play_radio", "value": query})
        if result.startswith("RADIO_PLAY::"):
            self.say(f"Now playing {result.split('::', 1)[1]}!")
            self.wait_for_tts()
            if self.pending_station:
                self.radio.play(self.pending_station)
                self.pending_station = None
        else:
            self.say(result.split("::", 1)[-1])
            self.wait_for_tts()
        self.set_state(BotStates.IDLE, "Ready")

    def say(self, text, remember=True):
        """Show and speak a short reply (used by tool results)."""
        self.thinking_sound_active.clear()
        self.set_state(BotStates.SPEAKING, "Speaking...")
        self.append_to_text("BOT: ", newline=False)
        self.append_to_text(text, newline=True)
        with self.tts_queue_lock:
            self.tts_queue.append(text)
        self.last_bot_text = text
        if self.panel_on and self.panel.mode != "games":
            self.panel.set_answer(SAFETY.mask(text))
        if remember:
            self.session_memory.append({"role": "assistant", "content": text})

    TIME_QUESTION = re.compile(r"\bwhat'?s? (is )?the time\b|\bwhat time (is it|it is|is this)\b|"
                               r"\b(tell|know|got) (me )?the time\b|\bwhat time\??$|\bcurrent time\b|"
                               r"\bhow late is it\b|\btime is it\b", re.I)
    DATE_QUESTION = re.compile(r"\bwhat (day|date|month|year)\b.*\b(is it|today|it is)\b|\bwhat'?s? (is )?"
                               r"(the date|today'?s date|the day)\b|\bwhat is today\b|\bwhat'?s today\b|"
                               r"\bwhich day is (it|today)\b|\btoday'?s date\b|"
                               r"^\W*what (day|date) is (that|this)\W*$", re.I)   # Whisper: "it" -> "that"
    NOT_CLOCK = re.compile(r"\bin (japan|china|london|america|the usa?|australia|new york|tokyo|paris|india|"
                           r"france|spain|canada|africa|england|scotland|ireland|mexico|brazil|russia|germany|"
                           r"italy|egypt|space|other countries)\b|"
                           r"\bwhat time (do|does|did|will|should|shall|can|are|was)\b|"
                           r"\bbed ?time\b|\bdinner ?time\b|\blunch ?time\b|\bplay ?time\b|"
                           r"\btime ?(machine|travel|zone|out|capsule|lord)s?\b", re.I)

    @staticmethod
    def spoken_time(now):
        h = now.hour % 12 or 12
        part = ("at night" if now.hour >= 21 or now.hour < 5 else "in the morning" if now.hour < 12
                else "in the afternoon" if now.hour < 17 else "in the evening")
        if now.hour == 12 and now.minute == 0:
            return "12 o'clock, midday"
        if now.minute == 0:
            return f"{h} o'clock {part}"
        return f"{h}:{now.minute:02d} {part}"

    def answer_clock_question(self, text):
        """'What time is it?' -> "It's 5:52 in the evening!"; None if it isn't a clock question."""
        t = text.strip().replace("’", "'")
        if self.NOT_CLOCK.search(t.replace("Claudette", "")):
            return None                     # "what time is it in Japan?", "what time do owls wake up?"
        now = datetime.datetime.now()
        nb = self.name_bit(0.5)
        is_time, is_date = self.TIME_QUESTION.search(t), self.DATE_QUESTION.search(t)
        n = now.day
        suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        date = f"{now.strftime('%A')}, the {n}{suffix} of {now.strftime('%B')}"
        if is_time and is_date:
            return f"It's {self.spoken_time(now)} on {date}{nb}!"
        if is_time:
            return f"It's {self.spoken_time(now)}{nb}!"
        if is_date:
            if re.search(r"\byear\b", t, re.I):
                return f"It's {now.year}{nb}!"
            if re.search(r"\bmonth\b", t, re.I):
                return f"It's {now.strftime('%B')}{nb}!"
            return f"Today is {date}{nb}!"
        return None

    # ---- Weather (Open-Meteo: free, no account or key) ----
    WEATHER_QUESTION = re.compile(r"\bweather\b|\bforecast\b|\b(is|will) it (going to |gonna )?(be )?"
                                  r"(rain|snow|sunny|cloudy|windy|cold|hot|warm|stormy)|\bgoing to (rain|snow)\b|"
                                  r"\bneed (an? )?(umbrella|coat|jacket|raincoat|sunscreen)\b|"
                                  r"\bhow (hot|cold|warm) is it\b|\btemperature (outside|today|tomorrow)\b|"
                                  r"\bwhat'?s? (is )?the temperature\b", re.I)
    NOT_WEATHER = re.compile(r"\bunder the weather\b|\bweather ?(vane|man|men|girl|balloon|station|channel)\b|"
                             r"\b(what|why|how) (is|are|does|do|makes|causes?)( the)? weather\b(?! (today|tomorrow|like))|"
                             r"\bwhat is a forecast\b|\btemperature (of|on) (the )?(sun|moon|mars|space|lava|water)\b|\btell me about (the )?weather\b", re.I)
    WEATHER_WORDS = {0: "clear and sunny", 1: "mostly sunny", 2: "partly cloudy", 3: "cloudy", 45: "foggy",
                     48: "foggy", 51: "drizzly", 53: "drizzly", 55: "drizzly", 56: "icy drizzle",
                     57: "icy drizzle", 61: "a little rainy", 63: "rainy", 65: "very rainy", 66: "icy rain",
                     67: "icy rain", 71: "a little snowy", 73: "snowy", 75: "very snowy", 77: "snowy",
                     80: "showery", 81: "showery", 82: "stormy with heavy showers", 85: "snowy", 86: "very snowy",
                     95: "thundery", 96: "thundery with hail", 99: "thundery with hail"}

    @staticmethod
    def _get_json(url, timeout=6):
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "be-more-agent/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def weather_place(self, name=None):
        """(latitude, longitude, place name, country code). A named town is looked up by name;
        otherwise config "weather_place", else the robot's location from its internet address."""
        import urllib.parse
        name = name or (CURRENT_CONFIG.get("weather_place") or "").strip()
        if not name and getattr(self, "_weather_home", None):
            return self._weather_home
        if name:
            q = urllib.parse.quote(name.split(",")[0].strip())
            hits = self._get_json(f"https://geocoding-api.open-meteo.com/v1/search?name={q}&count=1"
                                  f"&language=en&format=json").get("results") or []
            if not hits:
                return None
            h = hits[0]
            place = (h["latitude"], h["longitude"], h.get("name", name), h.get("country_code", ""))
        else:
            d = self._get_json("https://ipapi.co/json/")
            if d.get("latitude") is None:
                return None
            place = (d["latitude"], d["longitude"], d.get("city") or "here", d.get("country_code", ""))
        if name == (CURRENT_CONFIG.get("weather_place") or "").strip():
            self._weather_home = place       # home is looked up once per run
        return place

    def answer_weather_question(self, text):
        """'What's the weather today?' -> a short spoken forecast; None if it isn't a weather question."""
        t = text.strip().replace("’", "'")
        if not self.WEATHER_QUESTION.search(t) or self.NOT_WEATHER.search(t):
            return None
        nb = self.name_bit(0.5)
        m = re.search(r"\b(?:in|for|at) ((?:[A-Z][\w'-]+)(?: [A-Z][\w'-]+){0,2})", t.replace("Claudette", ""))
        other = m.group(1) if m and m.group(1).lower() not in ("today", "tomorrow", "the") else None
        offline = self.offline_reply()
        if offline:
            return offline
        try:
            place = self.weather_place(other)
            if not place and other:
                return f"Hmm, I couldn't find a place called {other}{nb}."
            if not place:
                return "I can't tell where we are, so I can't check the weather right now."
            lat, lon, town, cc = place
            if other:                        # other towns in the units used at home
                home = self.weather_place()
                cc = home[3] if home else cc
            units = (CURRENT_CONFIG.get("weather_units") or "auto").lower()
            fahrenheit = units.startswith("f") or (units == "auto" and cc.upper() in ("US", "LR", "MM", "BS", "KY", "PW"))
            unit = "fahrenheit" if fahrenheit else "celsius"
            w = self._get_json(
                f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
                f"&current=temperature_2m,weather_code,wind_speed_10m,is_day"
                f"&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
                f"&hourly=temperature_2m,weather_code,precipitation_probability,is_day"
                f"&timezone=auto&forecast_days=7&temperature_unit={unit}&wind_speed_unit=mph")
        except Exception as e:
            print(f"[WEATHER] Lookup failed: {e}")
            return f"Sorry{nb}, I can't check the weather right now. Maybe look out the window!"
        deg = "degrees"
        daily = w.get("daily", {})
        tomorrow = bool(re.search(r"\btomorrow\b", t, re.I))
        weekend = bool(re.search(r"\bweekend\b", t, re.I))
        week = weekend or (bool(re.search(r"\b(week|next (few|couple of) days|forecast|this week|days)\b", t, re.I))
                           and not re.search(r"\b(today|tonight|tomorrow|right now|now)\b", t, re.I))
        if week:
            return self.weather_week_reply(w, weekend, other and town, nb)
        i = 1 if tomorrow else 0
        try:
            code = daily["weather_code"][i]; hi = round(daily["temperature_2m_max"][i])
            lo = round(daily["temperature_2m_min"][i]); rain = daily["precipitation_probability_max"][i] or 0
        except (KeyError, IndexError, TypeError):
            return f"Sorry{nb}, I can't check the weather right now."
        words = self.WEATHER_WORDS.get(code, "a mix of everything")
        where = f" in {town}" if other else ""
        if tomorrow:
            reply = f"Tomorrow{where} will be {words}, with a high of {hi} and a low of {lo} {deg}."
        else:
            cur = w.get("current", {})
            now_t = round(cur.get("temperature_2m", hi)); now_words = self.WEATHER_WORDS.get(cur.get("weather_code"), words)
            if cur.get("is_day") == 0:
                now_words = now_words.replace("sunny", "clear").replace("clear and clear", "clear")
                reply = f"Right now{where} it's {now_words} and {now_t} {deg}. Tomorrow's high is " \
                        f"{round(daily['temperature_2m_max'][1])}." if len(daily.get("temperature_2m_max", [])) > 1 \
                        else f"Right now{where} it's {now_words} and {now_t} {deg}."
            else:
                reply = f"Right now{where} it's {now_words} and {now_t} {deg}. Today's high is {hi}."
        cold = lo <= (40 if fahrenheit else 5)
        if rain >= 50 or code in (61, 63, 65, 80, 81, 82, 95, 96, 99):
            reply += " Bring an umbrella!"
        elif code in (71, 73, 75, 77, 85, 86):
            reply += " Wrap up warm, it might snow!"
        elif cold:
            reply += " It's chilly, so wear a coat!"
        elif hi >= (85 if fahrenheit else 29):
            reply += " It's hot, so drink lots of water!"
        try:
            self.show_weather_day(w, tomorrow, town if other else None)
        except Exception as e:
            print(f"[WEATHER] Could not draw the forecast: {e}", flush=True)
        return reply[:-1] + f"{nb}!" if nb else reply

    def _weather_day_name(self, iso_date):
        d = datetime.date.fromisoformat(iso_date)
        today = datetime.date.today()
        return "today" if d == today else "tomorrow" if d == today + datetime.timedelta(days=1) else d.strftime("%A")

    def weather_week_reply(self, w, weekend, town, nb):
        """'What's the weather this week?' -> spoken summary + 7 day cards on the screen."""
        daily = w.get("daily", {})
        dates = daily.get("time", [])
        idx = list(range(len(dates)))
        if weekend:
            idx = [i for i in idx if datetime.date.fromisoformat(dates[i]).weekday() >= 5][:2] or idx[:2]
        cards, rainy, snowy = [], [], []
        for i in idx:
            code = daily["weather_code"][i]
            hi, lo = round(daily["temperature_2m_max"][i]), round(daily["temperature_2m_min"][i])
            rain = daily["precipitation_probability_max"][i] or 0
            name = self._weather_day_name(dates[i])
            d = datetime.date.fromisoformat(dates[i])
            cards.append({"label": "Today" if name == "today" else d.strftime("%a"),
                          "date": f"{d.strftime('%b')} {d.day}", "code": code, "hi": hi, "lo": lo,
                          "rain": rain, "today": name == "today"})
            if code in (71, 73, 75, 77, 85, 86):
                snowy.append(name)
            elif rain >= 50 or code in (61, 63, 65, 80, 81, 82, 95, 96, 99):
                rainy.append(name)
        where = f" in {town}" if town else ""
        if not cards:
            return f"Sorry{nb}, I can't check the weather right now."
        if self.panel:
            self.panel.show_weather(f"This weekend{where}" if weekend else f"This week's weather{where}",
                                    "week", {"days": cards})
        if weekend:
            parts = [f"{self._weather_day_name(dates[i]).capitalize()} will be "
                     f"{self.WEATHER_WORDS.get(daily['weather_code'][i], 'mixed')} with a high of "
                     f"{round(daily['temperature_2m_max'][i])}" for i in idx]
            return f"This weekend{where}{nb}: " + ". ".join(parts) + " degrees."
        his = [c["hi"] for c in cards]
        reply = f"Here's the week{where}{nb}! Highs from {min(his)} to {max(his)} degrees."
        if snowy:
            reply += f" Snow is likely {self._and_list(['on ' + n if n not in ('today', 'tomorrow') else n for n in snowy])}."
        if rainy:
            reply += f" Rain is likely {self._and_list(['on ' + n if n not in ('today', 'tomorrow') else n for n in rainy])}."
        if not rainy and not snowy:
            reply += " No rain all week!"
        return reply

    def show_weather_day(self, w, tomorrow, town):
        """Today (or tomorrow): a big picture and temperature, then the day hour by hour."""
        if not self.panel:
            return
        daily, hourly, cur = w.get("daily", {}), w.get("hourly", {}), w.get("current", {})
        i = 1 if tomorrow else 0
        big = {"hi": round(daily["temperature_2m_max"][i]), "lo": round(daily["temperature_2m_min"][i]),
               "rain": daily["precipitation_probability_max"][i] or 0}
        if tomorrow:
            big.update(temp=big["hi"], code=daily["weather_code"][i], is_day=True)
        else:
            big.update(temp=round(cur.get("temperature_2m", big["hi"])),
                       code=cur.get("weather_code", daily["weather_code"][0]), is_day=cur.get("is_day", 1) == 1)
        words = self.WEATHER_WORDS.get(big["code"], "")
        big["words"] = words if big["is_day"] else words.replace("sunny", "clear").replace("clear and clear", "clear")
        times = [datetime.datetime.fromisoformat(x) for x in hourly.get("time", [])]
        now = datetime.datetime.now()
        if tomorrow:
            day = (now + datetime.timedelta(days=1)).date()
            pick = [k for k, x in enumerate(times) if x.date() == day and 7 <= x.hour <= 21 and x.hour % 2 == 1]
        else:
            first = next((k for k, x in enumerate(times) if x >= now.replace(minute=0, second=0, microsecond=0)), 0)
            pick = list(range(first, min(len(times), first + 16), 2))
        hours = []
        for n, k in enumerate(pick[:8]):
            x = times[k]
            label = "Now" if (not tomorrow and n == 0) else (
                "Noon" if x.hour == 12 else f"{x.hour % 12 or 12} {'AM' if x.hour < 12 else 'PM'}")
            hours.append({"label": label, "code": hourly["weather_code"][k], "is_day": hourly["is_day"][k] == 1,
                          "temp": round(hourly["temperature_2m"][k]),
                          "rain": hourly["precipitation_probability"][k] or 0})
        where = f" in {town}" if town else ""
        self.panel.show_weather(f"Tomorrow's weather{where}" if tomorrow else f"Today's weather{where}",
                                "day", {"big": big, "hours": hours})

    # ---- Family calendar (read-only, family_calendar.py) ----
    WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    CAL_DAY = (r"(today|tonight|tomorrow|this (morning|afternoon|evening|week|weekend)|next week|"
               r"the weekend|(on |this |next )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?)")
    CALENDAR_ASK = re.compile(
        r"\b(calendar|schedule|agenda)\b|\bwhat'?s? (is )?coming up\b|"
        r"\bwhat (do|are|have) (we|i) (got|have|doing)\b.*\b" + CAL_DAY + r"\b|"
        r"\b(what'?s?|what is|anything|is anything)\b.*\b(happening|going on|planned|on|plans?)\b.*\b" + CAL_DAY + r"\b|"
        r"\b(do|did) (we|i) have\b.*\b" + CAL_DAY + r"\b|\bis there\b.*\b" + CAL_DAY + r"\b", re.I)
    CALENDAR_WHEN = re.compile(r"\bwhen('?s| is| are| will| does)\b (?:the |my |our |a |an )?"
                               r"(?P<what>[\w' -]{3,40}?)\W*$", re.I)
    NOT_CALENDAR = re.compile(r"\b(story|movie|tv|telly|moon|space|in the world|outside|cartoon)\b", re.I)
    CAL_FILLER = {"the", "a", "an", "my", "our", "your", "any", "anything", "something", "on", "for", "at",
                  "to", "we", "i", "have", "is", "there", "going", "be", "will", "please", "got", "it", "this",
                  "next", "today", "tonight", "tomorrow", "week", "weekend", "of", "and", "do", "does", "are"}

    def calendar_range(self, t):
        """'what's on tomorrow?' -> (start, end, 'tomorrow'). Defaults to today."""
        now = datetime.datetime.now()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        day = datetime.timedelta(days=1)
        if re.search(r"\btomorrow\b", t):
            return today + day, today + 2 * day, "tomorrow"
        if re.search(r"\b(this|the) weekend\b", t):
            sat = today + datetime.timedelta(days=(5 - today.weekday()) % 7)
            if today.weekday() == 6:
                sat = today - day
            return max(sat, today), sat + 2 * day, "this weekend"
        if re.search(r"\bnext week\b", t):
            mon = today + datetime.timedelta(days=7 - today.weekday())
            return mon, mon + 7 * day, "next week"
        if re.search(r"\bthis week\b", t):
            return today, today + datetime.timedelta(days=7 - today.weekday()), "this week"
        if re.search(r"\bcoming up\b", t) or (re.search(r"\b(calendar|schedule)\b", t)
                                              and not re.search(self.CAL_DAY, t)):
            return now, today + 8 * day, "this week"
        for i, name in enumerate(self.WEEKDAYS):
            if re.search(rf"\b{name}s?\b", t):
                off = (i - today.weekday()) % 7
                if off == 0 and re.search(rf"\bnext {name}\b", t):
                    off = 7
                start = today + datetime.timedelta(days=off)
                return start, start + day, "today" if off == 0 else f"on {name.title()}"
        if re.search(r"\btonight\b|\bthis evening\b", t):
            return today.replace(hour=17), today + day, "tonight"
        return today, today + day, "today"

    def _cal_day_words(self, when):
        today = datetime.date.today()
        d = when.date()
        if d == today:
            return "today"
        if d == today + datetime.timedelta(days=1):
            return "tomorrow"
        if (d - today).days < 7:
            return f"on {when.strftime('%A')}"
        n = d.day
        suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        return f"on {when.strftime('%A')}, {when.strftime('%B')} {n}{suffix}"

    @staticmethod
    def _cal_clock(when):
        if when.hour == 12 and when.minute == 0:
            return "noon"
        h = when.hour % 12 or 12
        ampm = "AM" if when.hour < 12 else "PM"
        return f"{h} {ampm}" if when.minute == 0 else f"{h}:{when.minute:02d} {ampm}"

    def _cal_item(self, ev):
        return ev["title"] if ev["all_day"] else f"{ev['title']} at {self._cal_clock(ev['start'])}"

    def _cal_keywords(self, s):
        return [w.strip("'") for w in re.findall(r"[a-z0-9']+", (s or "").lower().replace("'s ", " "))
                if w.strip("'") and w.strip("'") not in self.CAL_FILLER]

    @staticmethod
    def _cal_match(ev, words):
        # match the real title too: "do we have the dentist tomorrow?" -> "Yes! Medical appointment is..."
        title = f"{ev['title']} {ev.get('original', '')}".lower()
        return all(re.search(rf"\b{re.escape(w.rstrip('s') if len(w) > 3 else w)}", title) for w in words)

    @staticmethod
    def _and_list(items):
        if len(items) <= 2:
            return " and ".join(items)
        return ", ".join(items[:-1]) + ", and " + items[-1]

    def show_calendar_screen(self, start, end, label, evs):
        """Puts the day / week on the screen while Claudette reads it out."""
        if not self.panel:
            return
        if label in ("today", "tomorrow", "tonight") or label.startswith("on "):
            d = start.date()
            day = f"{start.strftime('%A')}, {start.strftime('%B')} {d.day}"
            title = day if label.startswith("on ") else f"{label.title()} - {day}"
        else:
            title = f"{label[0].upper() + label[1:]}" if label else "Family calendar"
        days = {}
        for e in evs:
            d = max(e["start"], start.replace(hour=0, minute=0)).date()
            days.setdefault(d, []).append(e)
        today = datetime.date.today()
        out = []
        for d in sorted(days):
            when = ("Today" if d == today else "Tomorrow" if d == today + datetime.timedelta(days=1)
                    else datetime.datetime.combine(d, datetime.time()).strftime("%A"))
            out.append({"label": f"{when}, {d.strftime('%b')} {d.day}",
                        "events": [{"time": "All day" if e["all_day"] else self._cal_clock(e["start"]),
                                    "title": e["title"]} for e in days[d]]})
        self.panel.show_calendar(title, out)

    def _calendar_day_of(self, when):
        """(start, end, label, events) for the whole day containing `when`."""
        start = when.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + datetime.timedelta(days=1)
        label = self._cal_day_words(start)
        return start, end, label, self.calendar.events(start, end)

    def answer_calendar_question(self, text):
        """'What's on today?', 'Do we have soccer tomorrow?', 'When is Grandma's birthday?' from the
        family calendar. None if it isn't a calendar question (or 'when is...' isn't on the calendar)."""
        if not getattr(self, "calendar", None) or not self.calendar.enabled or self.games.active:
            return None
        t = text.strip().replace("’", "'").replace("Claudette", "")
        low = t.lower()
        asks, when_m = self.CALENDAR_ASK.search(t), self.CALENDAR_WHEN.search(t)
        if (not asks and not when_m) or self.NOT_CALENDAR.search(t):
            return None
        if not self.calendar.ready():
            return "Sorry, I can't open the family calendar right now." if asks else None
        nb = self.name_bit(0.5)
        now = datetime.datetime.now()
        if not asks:
            # "When is Grandma's birthday?" - answer only if it's on the calendar (else the LLM answers)
            what = self._cal_keywords(when_m.group("what"))
            if not what:
                return None
            for ev in self.calendar.events(now.replace(hour=0, minute=0, second=0, microsecond=0),
                                           now + datetime.timedelta(days=366)):
                if self._cal_match(ev, what):
                    self.show_calendar_screen(*self._calendar_day_of(ev["start"]))
                    at = "" if ev["all_day"] else f" at {self._cal_clock(ev['start'])}"
                    return f"{ev['title']} is {self._cal_day_words(ev['start'])}{at}{nb}!"
            return None

        start, end, label = self.calendar_range(low)
        evs = self.calendar.events(start, end)
        self.show_calendar_screen(start, end, label, evs)   # the screen shows the whole day / week
        if label == "today":                     # "today" = what's still to come, plus all-day things
            evs = [e for e in evs if e["all_day"] or e["end"] > now] or evs
        # "Do we have soccer tomorrow?" / "Is there school on Monday?"
        m = re.search(r"\b(?:do|did) (?:we|i) have (?P<w>.+)|\bis there (?P<w2>.+)", low)
        if m:
            asked = re.sub(self.CAL_DAY, " ", m.group("w") or m.group("w2") or "", flags=re.I)
            what = [w for w in self._cal_keywords(asked) if w not in ("plans", "plan", "happening", "planned")]
            if what:
                hits = [e for e in evs if self._cal_match(e, what)]
                if hits:
                    e = hits[0]
                    at = "" if e["all_day"] else f" at {self._cal_clock(e['start'])}"
                    return f"Yes{nb}! {e['title']} is {self._cal_day_words(e['start'])}{at}."
                return f"I don't see {' '.join(what)} on the calendar {label}{nb}."
        if not evs:
            return f"There's nothing on the family calendar {label}{nb}."
        MAX = 6
        days = sorted({e["start"].date() if e["start"] >= start else start.date() for e in evs})
        if len(days) == 1:
            items = [self._cal_item(e) for e in evs[:MAX]]
            extra = len(evs) - MAX
            more = f" And {extra} more {'thing' if extra == 1 else 'things'}." if extra > 0 else ""
            day_words = label if label in ("today", "tomorrow", "tonight") else self._cal_day_words(
                datetime.datetime.combine(days[0], datetime.time()))
            return f"{day_words[0].upper() + day_words[1:]} there's {self._and_list(items)}{nb}.{more}"
        parts, said = [], 0
        for d in days:
            todays = [e for e in evs if (e["start"].date() if e["start"] >= start else start.date()) == d]
            todays = todays[:max(0, MAX - said)]
            if not todays:
                break
            said += len(todays)
            dw = self._cal_day_words(datetime.datetime.combine(d, datetime.time()))
            parts.append(f"{dw[0].upper() + dw[1:]}: {self._and_list([self._cal_item(e) for e in todays])}.")
        extra = len(evs) - said
        more = f" And {extra} more {'thing' if extra == 1 else 'things'}." if extra > 0 else ""
        return f"Here's what's coming up{nb}! " + " ".join(parts) + more

    def execute_action_and_get_result(self, action_data):
        raw_action = action_data.get("action", "").lower().strip()
        value = action_data.get("value") or action_data.get("query")
        
        VALID_TOOLS = {
            "get_time", "search_web", "search_images", "capture_image", "play_radio", "stop_radio"
        }

        ALIASES = {
            "google": "search_web", "browser": "search_web", "news": "search_web",
            "search_news": "search_web", "search": "search_web", "web_search": "search_web",
            "look": "capture_image", "see": "capture_image",
            "check_time": "get_time",
            "play_music": "play_radio", "radio": "play_radio", "music": "play_radio",
            "play": "play_radio", "play_station": "play_radio",
            "stop_music": "stop_radio", "stop": "stop_radio", "pause_music": "stop_radio",
            "image_search": "search_images", "show_picture": "search_images", "show_image": "search_images",
            "picture": "search_images", "pictures": "search_images", "images": "search_images",
        }

        action = ALIASES.get(raw_action, raw_action)
        print(f"ACTION: {raw_action} -> {action}", flush=True)

        if action not in VALID_TOOLS:
            if value and isinstance(value, str) and len(value.split()) > 1:
                return f"CHAT_FALLBACK::{value}"
            return "INVALID_ACTION"

        if action == "get_time":
            now = datetime.datetime.now().strftime("%I:%M %p")
            return f"The current time is {now}."
        
        elif action == "search_web":
            return self.web_search(str(value or ""))

        elif action == "search_images":
            return f"IMAGES::{value or ''}"

        elif action == "play_radio":
            print(f"[RADIO] Request: {value!r} (mode: {self.radio.mode})", flush=True)
            try:
                station, reason = self.radio.find_station(str(value or ""))
            except Exception as e:
                print(f"[RADIO] lookup error: {e}", flush=True)
                return "RADIO_MSG::I can't reach the radio right now."
            if not station:
                return f"RADIO_MSG::{reason}"
            self.pending_station = station
            name = re.sub(r"[^\w\s,.!'-]", "", station.get("name", "the radio")).strip()
            return f"RADIO_PLAY::{name}"

        elif action == "stop_radio":
            was_playing = self.radio.is_playing()
            self.radio.stop()
            return "RADIO_MSG::" + ("Okay, music off." if was_playing else "No music is playing.")
        
        elif action == "capture_image":
             return "IMAGE_CAPTURE_TRIGGERED"

        return None

    # =========================================================================
    # 4. CORE LOGIC
    # =========================================================================

    def safe_main_execution(self):
        try:
            self.warm_up_logic()
            self.start_nightly()
            self.timers.start()
            if self.stt:
                self.stt.start()
            threading.Thread(target=self.helper_tick, daemon=True).start()
            if self.timers.pending():
                print(f"[TIMER] {len(self.timers.pending())} timer(s)/reminder(s) still set", flush=True)
            self.tts_active.set()
            self.tts_thread = threading.Thread(target=self._tts_worker, daemon=True)
            self.tts_thread.start()
            
            while True:
                trigger_source = self.detect_wake_word_or_ptt()
                if self.interrupted.is_set():
                    self.interrupted.clear()
                    self.set_state(BotStates.IDLE, "Resetting...")
                    continue

                self.converse(trigger_source)

        except Exception as e:
            traceback.print_exc()
            self.set_state(BotStates.ERROR, f"Fatal Error: {str(e)[:40]}")

    def start_nightly(self):
        """Night-time chores (nightly.py): photo fun, memory condensing, tidying, model updates."""
        quiet_s = 60 * float(CURRENT_CONFIG.get("nightly_quiet_minutes", 20))

        def is_quiet():
            return (self.current_state == BotStates.IDLE and not self.radio.is_playing() and not self.panel_on
                    and not self.games.active and time.time() - getattr(self, "last_busy", 0) >= quiet_s)

        def llm(messages):
            resp = ollama.chat(model=TEXT_MODEL, messages=messages, stream=False, keep_alive=OLLAMA_KEEP_ALIVE,
                               options=dict(OLLAMA_OPTIONS, temperature=0.2, num_predict=400))
            return resp["message"]["content"]

        def restart():
            try:
                self.save_chat_history()
            except Exception:
                pass
            sys.stdout.flush()
            os._exit(3)          # not 0: the kiosk restarts the robot (0 opens the maintenance terminal)

        def status(msg):
            self.master.after(0, lambda: self.status_var.set(msg or "Waiting..."))

        self.nightly = NightlyCare(
            CURRENT_CONFIG, is_quiet=is_quiet,
            photo_files=lambda: [m["file"] for m in self._photo_memory() if os.path.exists(m.get("file", ""))],
            photo_dir=self.PHOTO_DIR, memory=self.memory, llm=llm, text_model=TEXT_MODEL,
            restart=restart, status=status,
            summary=lambda day: (self.parent_log.tidy(), self.parent_log.summarise(day, llm))[1])
        self.nightly.start()

    def end_conversation(self):
        """The red X was tapped: stop talking and listening now, back to waiting for 'Hey Claudette'."""
        print("[STOP] Red X tapped: ending the conversation", flush=True)
        self.stop_convo = True
        self.interrupted.set()
        self.thinking_sound_active.clear()
        with self.tts_queue_lock:
            self.tts_queue.clear()
        if self.current_audio_process:
            try:
                self.current_audio_process.terminate()
            except Exception:
                pass
        self.stop_btn.hide()
        if self.ticker:
            self.ticker.note("Okay, I'll stop listening. Say \"Hey Claudette\" when you need me!")

    def converse(self, trigger_source):
        self.convo_log = []
        self.stop_convo = False
        if trigger_source == "WAKE":
            self.start_wake_check()
        else:
            self.false_wake.clear()
            self.wake_check = None
        self.stop_btn.show()
        try:
            return self._converse(trigger_source)
        finally:
            self.stop_btn.hide()
            if self.ticker:
                self.ticker.done_listening()
            if self.stop_convo:
                self.interrupted.clear()     # (or the next "Hey Claudette" would be thrown away)
                self.stop_convo = False
                self.set_state(BotStates.IDLE, "Waiting...")
            log, self.convo_log = self.convo_log, []
            if log and CURRENT_CONFIG.get("learn_from_chats", True):
                threading.Thread(target=self.learn_from_conversation, args=(log,), daemon=True).start()

    def learn_from_conversation(self, log):
        """After a chat: ask the model if anything is worth remembering about who was talking
        ("Sam plays hockey for the Kaye Comets"). Runs in the background once the chat is over."""
        if self.games.active:
            return
        by_who = {}
        for who, said, reply in log:
            by_who.setdefault(who, []).append((said, reply))
        for who, turns in by_who.items():
            words = sum(len(s.split()) for s, _ in turns)
            if words < 8:                  # "what time is it?" - nothing to learn
                continue
            transcript = "\n".join(f"{who or 'Child'}: {s}\nRobot: {(r or '')[:200]}" for s, r in turns[-12:])
            try:
                resp = ollama.chat(model=TEXT_MODEL, messages=self.memory.learn_prompt(who, transcript),
                                   stream=False, keep_alive=OLLAMA_KEEP_ALIVE,
                                   # (no format="json": small models can pad it with blank space forever)
                                   options=dict(OLLAMA_OPTIONS, temperature=0.2, num_predict=200))
                new = self.memory.take_learned(who, resp["message"]["content"])
                print(f"[MEMORY] Learned from chat with {who or 'someone'}: {new or 'nothing new'}", flush=True)
            except Exception as e:
                print(f"[MEMORY] Couldn't learn from the chat: {e}", flush=True)

    def handle_memory_request(self, text):
        """'Remember that my team is the Kaye Comets', 'Kaye is spelled K A Y E',
        'Forget what you know about me'. Returns what to say, or None."""
        who = self.speaker
        spelled = parse_spelling(text)
        if spelled:
            heard, right = spelled
            self.memory.add_spelling(heard, right)
            return f"Got it! {right}, {' '.join(right.upper())}. I'll spell it that way from now on."
        if FORGET_ME.search(text):
            if not who:
                return "I'm not sure who's talking, so I'll keep my memories for now. Tell me your name first!"
            return (f"Okay {who}, I forgot what I'd learned about you. I still know your voice and name." if
                    self.memory.forget(who) else f"I hadn't saved anything about you yet, {who}!")
        m = REMEMBER.match(text.strip())
        if m and not text.strip().endswith("?"):
            fact = first_person_to(who, m.group("fact").strip(" .!"))
            fact = re.sub(r"\b(we|our|us)\b", lambda x: {"we": "the family", "our": "the family's",
                                                        "us": "the family"}[x.group(1).lower()], fact, flags=re.I)
            # "my team..." with no known speaker stays as said, under the family
            self.memory.add_fact(who, fact, source="told")
            self.memory.add_words(who, re.findall(r"(?<!^)(?<![.!?] )\b[A-Z][a-z]+(?: [A-Z][a-z]+)*", m.group("fact")))
            return random.choice([f"Okay{self.name_bit(0.7)}, I'll remember that!",
                                  "Got it! I'll remember.", f"I'll remember that{self.name_bit(0.7)}!"])
        return None

    # what Whisper "hears" in noise, music or silence (from its YouTube training data)
    NOISE_PHRASES = re.compile(
        r"^\W*(thanks? (you )?(so much )?for watching|thank you( very much| so much)?|you|bye|bye[- ]bye|"
        r"please subscribe|subscribe|like and subscribe|subtitles?( by)?.*|transcri(bed|ption) by.*|"
        r"(\[|\()?(music|applause|laughter|silence|blank_audio|inaudible|noise|sound)(\]|\))?|"
        r"mm+|hmm+|uh+|um+|ah+|oh+|shh+|\.+)\W*$", re.I)

    def background_noise(self, text, follow_up):
        """True when a transcript is most likely room noise, not someone talking to me."""
        if self.NOISE_PHRASES.match(text or ""):
            return True
        if not follow_up or self.people_pending:
            return False                   # after the wake word someone IS talking to me
        conf = getattr(self, "last_stt_confidence", None)
        return conf is not None and conf < float(CURRENT_CONFIG.get("follow_up_min_confidence", 0.6))

    def _converse(self, trigger_source):
        """One conversation: listen -> respond, then keep listening WITHOUT the wake word
        while the robot is waiting on an answer (games, questions, back-and-forth)."""
        follow_up = False
        in_conversation = False   # once a back-and-forth starts, keep it going until silence/bye
        self.speaker = None       # a new conversation may be a different child
        self.people_pending = None   # an unanswered "what's your name?" ends with the conversation
        self.speaker_named = False
        self.name_asked = False
        self.question_after_name = None
        self.games.child = self.default_child
        asked_again = False       # "say that again?" at most once per thing said
        noise_turns = 0           # background noise heard in a row
        while True:
            self.last_voice = None
            user_text = self.take_tap()          # a game tile tapped on the screen
            audio_file = "TAP" if user_text else None
            if not user_text:
                if follow_up:
                    self.play_follow_up_chime()
                    self.set_state(BotStates.LISTENING, "Your turn!")
                else:
                    self.set_state(BotStates.LISTENING, "I'm listening!")

                if trigger_source == "PTT" and not follow_up:
                    audio_file = self.record_voice_ptt()
                else:
                    # how long to wait for someone to start talking, and the longest one turn can be
                    if follow_up:
                        timeout = float(CURRENT_CONFIG.get("follow_up_timeout", 10))
                        longest = float(CURRENT_CONFIG.get("follow_up_max_speech", 12))
                    else:
                        timeout = float(CURRENT_CONFIG.get("listen_timeout", 8))
                        longest = float(CURRENT_CONFIG.get("max_speech", 20))
                    audio_file = self.record_voice_adaptive(start_timeout=timeout, max_speech=longest)

                if self.stop_convo:
                    return                    # the red X was tapped
                # Was it really "Hey Claudette"? (Whisper re-checks the wake word while recording;
                # it's finished before the question is transcribed, so the two never share the GPU.)
                false_alarm = trigger_source == "WAKE" and not follow_up and self.finish_wake_check()
                self.false_wake.clear()
                if false_alarm and audio_file != "TAP":   # (a tap on the screen is always real)
                    if self.ticker:
                        self.ticker.heard(getattr(self, "false_wake_text", "") or "...", ignored=True)
                    self.set_state(BotStates.IDLE, "Waiting...")
                    return
                if audio_file == "TAP":
                    user_text = self.take_tap()
                elif not audio_file:
                    self.set_state(BotStates.IDLE, "Heard nothing." if not follow_up else "Waiting...")
                    return
                else:
                    # work out who's talking while Whisper works out what they said
                    if self.ticker:
                        self.ticker.listening("Thinking about what I heard...")
                    voice_job = self.start_voice_id(audio_file)
                    user_text = self.transcribe_audio(audio_file)
                    self.finish_voice_id(voice_job)
                if self.stop_convo:
                    return
                if not user_text:
                    if self.ticker:
                        self.ticker.done_listening()
                    self.set_state(BotStates.IDLE, "Transcription empty.")
                    return
                noise = audio_file != "TAP" and self.background_noise(user_text, follow_up)
                if self.ticker and audio_file != "TAP":
                    self.ticker.heard(user_text, ignored=noise)
                # Background noise or chatter while waiting for an answer: Whisper turns it into
                # "Thanks for watching!" or a low-confidence guess. Ignore it rather than reply.
                if noise:
                    noise_turns += 1
                    print(f"[AUDIO] Ignored background noise: {user_text!r}", flush=True)
                    if self.games.active and noise_turns < 2:
                        follow_up = True
                        continue                      # keep waiting for the real answer
                    self.set_state(BotStates.IDLE, "Waiting...")
                    return
                noise_turns = 0
                # Whisper wasn't sure what it heard: ask once instead of answering a guess
                # ("tournaments" for "pyramids"). Skipped in games and for one-word answers like names.
                conf = getattr(self, "last_stt_confidence", None)
                if (conf is not None and conf < float(CURRENT_CONFIG.get("stt_ask_again_below", 0.65))
                        and not asked_again and not self.games.active and not self.people_pending
                        and not self.sleeping
                        and len(user_text.split()) >= 2 and not self.music_stop_request(user_text)):
                    asked_again = True
                    nb = self.name_bit(0.6)
                    self.say(random.choice([f"Sorry{nb}, I didn't quite catch that. Can you say it again?",
                                            f"Oops, I missed that{nb}. Can you say it one more time?"]),
                             remember=False)
                    self.wait_for_tts()
                    follow_up = True
                    continue
                asked_again = False

            # Asleep: only "wake up" and timers / alarms / reminders get an answer (quietly)
            if self.sleeping and not any(rx.search(user_text) for rx in (
                    hh.WAKE_UP_RX, hh.ALARM_RX, hh.REMIND_RX, hh.TIMER_RX, hh.CANCEL_RX, hh.LEFT_RX)):
                print(f"[SLEEP] Asleep - not answering: {user_text!r}", flush=True)
                if self.ticker:
                    self.ticker.note('Shh... I\'m sleeping. Tap my screen or say "Hey Claudette, wake up!"', 6)
                self.set_state(BotStates.IDLE, "Waiting...")
                return

            self.append_to_text(f"YOU ({self.speaker}): {user_text}" if self.speaker else f"YOU: {user_text}")
            self.interrupted.clear()
            if follow_up or self.GAME_START.search(user_text) or self.games.active:
                in_conversation = True
            question = self.ask_who_if_unknown(user_text)
            if question:
                # "Hi! Who's this?" - their answer comes next, then I answer what they asked
                self.say(question)
                self.wait_for_tts()
                follow_up = True
                in_conversation = True
                continue
            self.last_bot_text = ""
            # sentences read aloud to learn a voice aren't things to remember about the reader
            reading = bool(self.people_pending and self.people_pending.get("kind") == "enroll")
            self.chat_and_respond(user_text, img_path=None)
            if not reading:
                self.convo_log.append((self.speaker, user_text, self.last_bot_text))
                self.parent_log.add(self.speaker, user_text, self.last_bot_text,
                                    "tap" if audio_file == "TAP" else "voice")

            if (self.stop_convo or self.interrupted.is_set() or self.sleeping
                    or not self.should_follow_up(user_text, in_conversation)):
                return
            follow_up = True

    # =========================================================================
    # PEOPLE: voices, names, favourite games, saved pictures (profiles.py)
    # =========================================================================

    def start_voice_id(self, audio_file):
        job = {"emb": None}
        if not (CURRENT_CONFIG.get("voice_id", True) and self.profiles.voice_enabled):
            return None
        def work():
            job["emb"] = self.profiles.voiceprint(audio_file)
        job["thread"] = threading.Thread(target=work, daemon=True)
        job["thread"].start()
        return job

    def finish_voice_id(self, job):
        if not job:
            return
        job["thread"].join(timeout=5)
        emb = job["emb"]
        self.last_voice = emb
        if emb is None:
            return                              # too short to tell ("yes", "seven"): keep who we had
        if self.people_pending and self.people_pending.get("kind") == "enroll":
            return                              # reading sentences: it's them, whoever it sounds like
        name, score, lead = self.profiles.identify(emb)
        if name and self.speaker_named and self.speaker and name != self.speaker:
            # they told me their name this conversation: only switch to someone else if that
            # voice is clearly a better match than theirs (siblings and new voices sound close)
            own = self.profiles.score_for(self.speaker, emb)
            if own is None or score - own < 0.15:
                print(f"[VOICE ID] Sounds a bit like {name} ({score:.2f}), staying with {self.speaker} "
                      f"({own if own is None else round(own, 2)})", flush=True)
                name = None
        if name:
            if name != self.speaker:
                print(f"[VOICE ID] {name} ({score:.2f}, ahead by {lead:.2f})", flush=True)
            self.speaker = name
            self.games.child = name             # games cheer "Well done, Sam!"
            # keep learning, but only from very clear matches, so one child's voice can't
            # creep into another's (children's voices change as they grow)
            enrolling = self.people_pending and self.people_pending.get("kind") == "enroll"
            if score >= self.profiles.threshold + 0.1 and lead >= 0.15 and not enrolling:
                self.profiles.add_voice(name, emb)
        elif self.speaker and self.speaker_named:
            # they told me their name this conversation: keep calling them that, and learn their
            # voice from what they say (if it sounds like the voice they gave their name in)
            own = self.profiles.score_for(self.speaker, emb)
            learning = self.people_pending and self.people_pending.get("kind") == "enroll"
            if not learning and self.profiles.voice_count(self.speaker) < 6 and \
                    (own is None or own >= self.profiles.threshold - 0.1):
                self.profiles.add_voice(self.speaker, emb)
                print(f"[VOICE ID] Learning {self.speaker}'s voice "
                      f"({self.profiles.voice_count(self.speaker)} samples)", flush=True)
        else:
            print(f"[VOICE ID] Not sure who this is (best {score:.2f}, ahead by {lead:.2f})", flush=True)
            if self.speaker and score < self.profiles.threshold - 0.15:
                self.speaker = None             # clearly someone else now

    GREETING_ONLY = re.compile(r"^\W*((hi|hello|hey|hiya|oi|yo|good (morning|afternoon|evening))\W*)+"
                               r"(there\W*)?(claudette|robot)?\W*$", re.I)
    SKIP_NAME_QUESTION = re.compile(r"\b(bye|goodbye|good night|see you|never ?mind|stop|shut up|be quiet|"
                                    r"that'?s all|i'?m done|no thanks?)\b", re.I)

    def ask_who_if_unknown(self, text):
        """At the start of a conversation, if I can hear a voice I don't know, ask their name
        (once) instead of guessing. Returns the question to say, or None to carry on normally."""
        if (self.speaker or self.name_asked or self.people_pending or self.last_voice is None
                or not CURRENT_CONFIG.get("ask_name_when_unknown", True) or not self.profiles.voice_ready
                or self.games.active):
            return None
        if (self.NAME_IS.search(text) or self.INTRO.search(text) or self.WHO_AM_I.search(text)
                or self.SKIP_NAME_QUESTION.search(text)
                or SAFETY.check_input(text)):
            return None                         # they're already telling me / leaving / a safety reply
        self.name_asked = True
        later = None if self.GREETING_ONLY.match(text.strip()) else text
        self.question_after_name = later
        self.people_pending = {"kind": "name", "then": ("answer", None), "t": time.time(),
                               "tries": 1,      # one try: if they ignore it, just answer them
                               "voice": self.last_voice}   # their first sentence: a good voice sample
        if self.profiles.names():
            lead = random.choice(["Hi! Who's this?", "Hello! Who am I talking to?", "Hi there! Who's this?"])
        else:
            lead = "Hi! I don't think we've met yet."
        return f"{lead} What's your name?"

    def name_bit(self, chance=0.5):
        """', Sam' some of the time when I know who's talking, for 'Here you go, Sam!'"""
        return f", {self.speaker}" if self.speaker and random.random() < chance else ""

    @staticmethod
    def bad_name(name):
        """Kid-safety: no rude words as names."""
        rx = getattr(SAFETY, "any_rx", None)
        return bool(SAFETY.enabled and rx and rx.search(name))

    NAME_IS = re.compile(r"\b(?:my name is|my name's|call me|i am called|i'm called|you can call me)\s+"
                         r"(?P<n>[a-z][a-z'-]*(?: [a-z][a-z'-]*)?)", re.I)
    # "I'm William", "I am William and I am good", "You are talking to William". The name must be
    # capitalised (Whisper capitalises names), so "I'm hungry" / "I'm ready" aren't names.
    INTRO = re.compile(r"(?i:\b(?:i am|i'm|im|you(?:'re| are) (?:talking|speaking) (?:to|with)))\s+"
                       r"(?P<n>[A-Z][a-z'-]+)(?=\s*(?:[.,!?]|$|\band\b|\bhere\b|\bnow\b))")
    # in answer to "what's your name?" also "It's William" / "This is William"
    INTRO_ANSWER = re.compile(r"(?i:\b(?:it'?s|it is|this is|here is|here's|i am|i'm|im|"
                              r"you(?:'re| are) (?:talking|speaking) (?:to|with)))\s+(?P<n>[A-Z][a-z'-]+)")
    WHO_AM_I = re.compile(r"\b(who am i|do you know (who i am|me|my name|my voice)|what'?s my name|what is my name|"
                          r"guess who (i am|this is|is talking)|who'?s (talking|speaking)|do you recogni[sz]e me|"
                          r"can you tell who i am)\b", re.I)
    REMEMBER_VOICE = re.compile(r"\b(remember|learn|save|know) (my|me by my|this) voice\b|\blearn who i am\b|"
                                r"\bremember me\b|\blearn my name\b", re.I)
    FORGET_VOICE = re.compile(r"\bforget (my voice|me|who i am)\b", re.I)
    SAVE_PICTURE = re.compile(r"\b(save|keep|store)\b.*\b(pictures?|photos?|images?|pics?|selfie)\b"
                              r"|\bsave\s+(?:this|that|these|those|it|them)\b(?!\s+(?:game|for later))", re.I)
    SHOW_MY_PICTURES = re.compile(r"\bmy (?:saved |favou?rite )?(?:pictures?|photos?|pics?|images?)"
                                  r"(?: of (?P<q>[a-z ]+))?\b|\b(?:saved|favou?rite) (?:pictures?|photos?)\b", re.I)
    FAV_GAME_ASK = re.compile(r"\bwhat('?s| is| are) my favou?rite games?\b|\bwhich games? do i (like|love)\b|"
                              r"\bdo you (know|remember) my favou?rite game\b", re.I)
    FAV_GAME_PLAY = re.compile(r"\b(play|start|do) my favou?rite( game)?\b|\bmy favou?rite game\b.*\b(play|start)\b", re.I)
    FAV_GAME_SET = re.compile(r"\b(is|as|be|make (it|this|that)) my favou?rite\b|\bmy favou?rite game is\b|"
                              r"\bto my favou?rites\b|\bsave (this|that|the) game\b|\bfavou?rite this game\b|"
                              r"\bi love (this|that) game\b", re.I)
    # Learning a voice: they read these off the screen (long, varied sentences make good voiceprints)
    READ_FIRST = "Hey Claudette, what is the weather going to be like tomorrow?"
    READ_SENTENCES = [
        "The happy dog jumped over the big red fence and ran to the park.",
        "I like to eat pizza, crunchy apples, and chocolate ice cream.",
        "My favourite colour is blue, just like the sky in summer.",
        "Five little ducks went swimming in the pond on a sunny day.",
        "The shiny rocket zoomed up high and landed safely on the moon.",
        "Can you play some music and tell me a really funny joke?",
        "We skated on the ice and drank hot chocolate after the game.",
        "A giant whale splashed its tail and sang a song under the sea.",
    ]
    READ_COUNT = 3

    def show_read_card(self, pending, hint=""):
        name, i = pending["name"], pending["i"]
        if self.panel:
            self.panel.show_reading(f"Learning {name}'s voice - read this out loud!", pending["sentences"][i],
                                    i + 1, len(pending["sentences"]), hint)

    @staticmethod
    def read_match(said, sentence):
        """How much of the sentence they read (0-1), by words heard. Kids skip and stumble - that's fine."""
        want = set(re.findall(r"[a-z']+", sentence.lower()))
        got = set(re.findall(r"[a-z']+", (said or "").lower()))
        return len(want & got) / max(1, len(want))

    def handle_people_request(self, text):
        """Names, voices, favourites and saves. Returns the reply to say, or None if not about that."""
        t = text.strip().replace("’", "'")
        low = t.lower()
        pending = self.people_pending
        if pending and time.time() - pending.get("t", 0) > 180:
            pending = self.people_pending = None

        # --- answering "what's your name?" ---
        if pending and pending["kind"] == "name":
            m = self.NAME_IS.search(t) or self.INTRO_ANSWER.search(t)
            name = clean_name(m.group("n") if m else re.sub(r"^(it'?s|i'?m|i am|this is|me,?)\s+", "", t.strip(" .!?"),
                                                            flags=re.I))
            if name and not self.bad_name(name):
                self.people_pending = None
                return self.met_person(name, then=pending.get("then"), first_voice=pending.get("voice"))
            pending["tries"] = pending.get("tries", 0) + 1
            if pending["tries"] >= 2:
                self.people_pending = None
                self.question_after_name = None
                return None                     # they've moved on: answer normally
            return "Hmm, that doesn't sound like a name! What should I call you?"

        # --- learning a voice: they read sentences off the screen, each one is a voice sample ---
        if pending and pending["kind"] == "enroll":
            name = pending["name"]
            pending["t"] = time.time()          # still going: don't time out mid-reading
            if re.search(r"\b(stop|cancel|never ?mind|i'?m done|quit)\b", low) and self.read_match(t, pending["sentences"][pending["i"]]) < 0.3:
                self.people_pending = None
                if self.panel:
                    self.panel.hide()
                return f"Okay, we can finish learning your voice another time, {name}!"
            sentence = pending["sentences"][pending["i"]]
            matched = self.read_match(t, sentence)
            if self.last_voice is None or matched < 0.4:
                # too short, or they said something else: let them try that sentence again
                pending["retries"] = pending.get("retries", 0) + 1
                if pending["retries"] <= 2:
                    self.show_read_card(pending, hint="Read all the words, nice and clear!")
                    return random.choice(["Let's try that one again! Read all the words on my screen.",
                                          "Oops, try that one again! Read the whole sentence."])
            else:
                self.profiles.add_voice(name, self.last_voice)
                print(f"[VOICE ID] Learned {name}'s voice from sentence {pending['i'] + 1} "
                      f"({matched:.0%} of the words)", flush=True)
            pending["retries"] = 0
            pending["i"] += 1
            if pending["i"] >= len(pending["sentences"]):
                self.people_pending = None
                self.speaker = name
                self.speaker_named = True
                if self.panel:
                    self.panel.hide()
                return f"{random.choice(['Great reading!', 'Awesome!', 'You did it!'])} I'll know your voice now, {name}."
            self.show_read_card(pending)
            return random.choice(["Great! Now read the next one.", "Nice! Here's the next one.",
                                  "Perfect! Now this one."])

        # --- "my name is Sam" ---
        m = self.NAME_IS.search(t) or self.INTRO.search(t)
        if m:
            name = clean_name(m.group("n"))
            if name and not self.bad_name(name):
                # "I'm William, can you tell me a joke?" - answer the rest after saying hi
                rest = t[m.end():].strip(" ,.!?")
                rest = re.sub(r"^(and\s+)?(i'?m|i am)\s+(good|fine|ok|okay|great|well|here)\b\W*", "", rest, flags=re.I)
                if len(rest.split()) >= 3:
                    self.question_after_name = rest
                    return self.met_person(name, then=("answer", None))
                return self.met_person(name)

        if self.WHO_AM_I.search(low):
            if self.speaker:
                return random.choice([f"You're {self.speaker}!", f"I think you're {self.speaker}!",
                                      f"That's {self.speaker}'s voice!"])
            if not self.profiles.voice_ready:
                return self.ask_name(None, "I can't recognise voices on this robot yet. What's your name?")
            return self.ask_name(None, "Hmm, I don't know your voice yet. What's your name?")

        if self.REMEMBER_VOICE.search(low):
            if not self.profiles.voice_ready:
                return "Sorry, I can't learn voices on this robot yet. A grown-up needs to set that up."
            if self.speaker:
                return self.start_enroll(self.speaker, f"Okay {self.speaker}, let's practise!")
            return self.ask_name("enroll", "Sure! What's your name?")

        if self.FORGET_VOICE.search(low):
            who = self.speaker
            if not who:
                return "I don't know whose voice this is, so there's nothing to forget!"
            self.profiles.forget_voice(who)
            self.speaker = None
            return f"Okay, I forgot your voice, {who}. Your saved pictures and games are still safe."

        # --- pictures ---
        if self.SHOW_MY_PICTURES.search(low) and re.search(r"\b(show|see|look|open|what|my)\b", low) \
                and not self.SAVE_PICTURE.search(low):
            mq = self.SHOW_MY_PICTURES.search(low)
            return self.need_person(("show_pictures", (mq.group("q") or "").strip() or None))
        if self.SAVE_PICTURE.search(low) and not self.FAV_GAME_SET.search(low):
            if re.search(r"\b(take|snap)\b", low):
                return self.need_person(("take_and_save", None))
            return self.need_person(("save_picture", None))

        # --- favourite games ---
        if self.FAV_GAME_ASK.search(low):
            return self.need_person(("tell_favourites", None))
        if self.FAV_GAME_PLAY.search(low):
            return self.need_person(("play_favourite", None))
        if self.FAV_GAME_SET.search(low) and (re.search(r"\bgame\b", low) or self.games.find_game(t)
                                              or self.games.active or self.games.last_class):
            cls = self.games.find_game(t, fuzzy=True) or (type(self.games.game) if self.games.game else None) \
                or self.games.last_class
            if not cls:
                return "Which game is your favourite? You can say its name!"
            return self.need_person(("favourite_game", cls.name))
        return None

    def ask_name(self, then, question):
        self.people_pending = {"kind": "name", "then": then, "t": time.time()}
        return question

    def need_person(self, action):
        """Do something for whoever is talking, asking their name first if I don't know their voice."""
        if self.speaker:
            return self.do_people_action(self.speaker, action)
        known = self.profiles.names()
        question = "Who's this? What's your name?" if known else "What's your name? Then I'll keep it just for you."
        return self.ask_name(action, question)

    def met_person(self, name, then=None, first_voice=None):
        """They told me their name: remember them (and this voice sample), then carry on."""
        is_new = self.profiles.person(name)[1] is None
        if is_new:
            self.profiles.person(name, create=True)
            self.profiles._save()
        if first_voice is not None:
            self.profiles.add_voice(name, first_voice)
        if self.last_voice is not None:
            self.profiles.add_voice(name, self.last_voice)
        self.speaker = name
        self.speaker_named = True
        self.games.child = name
        lead = f"Nice to meet you, {name}!" if is_new else f"Hi {name}!"
        wants_voice = self.profiles.voice_ready and self.profiles.voice_count(name) < 3
        if isinstance(then, tuple) and then[0] == "answer" and wants_voice and not self.question_after_name:
            # "Hi! Who's this?" "Sam." - and I don't know Sam's voice yet: learn it now
            return self.start_enroll(name, lead)
        if isinstance(then, tuple) and then[0] == "answer":
            # asked at the start of the conversation: no voice-practice questions, just answer
            # what they asked (I learn their voice as we talk instead)
            if not self.question_after_name:
                return lead + " " + random.choice(["What would you like to do?", "What shall we do?",
                                                   "How can I help?"])
            return lead
        wants_voice = self.profiles.voice_ready and self.profiles.voice_count(name) < 3
        if then == "enroll" or (then is None and wants_voice):
            return self.start_enroll(name, lead)
        if then:
            reply = f"{lead} {self.do_people_action(name, then)}"
            if wants_voice and not self.people_pending:
                reply += " " + self.start_enroll(name, "By the way, I'm learning voices!")
            return reply
        return lead

    def start_enroll(self, name, lead):
        if not self.profiles.voice_ready:
            return f"{lead} I can't learn voices on this robot yet, but I'll remember your name while we talk."
        if not self.panel:      # no screen: say the sentences instead
            return (f"{lead} I'll learn your voice as we talk. You can also say 'learn my voice' "
                    f"when my screen is on.")
        sentences = [self.READ_FIRST] + random.sample(self.READ_SENTENCES, self.READ_COUNT - 1)
        self.people_pending = {"kind": "enroll", "name": name, "sentences": sentences, "i": 0, "t": time.time()}
        self.show_read_card(self.people_pending)
        return f"{lead} Let's learn your voice! Read the words on my screen out loud."

    def do_people_action(self, name, action):
        kind, arg = action if isinstance(action, tuple) else (action, None)
        if kind == "save_picture":
            pic = self.last_picture
            if not pic or time.time() - pic["t"] > 600:
                return "There's no picture to save yet! Ask me to show you some pictures, or to take a photo."
            n = self.profiles.save_pictures(name, pic["images"], pic["query"], pic["kind"])
            what = "your photo" if pic["kind"] == "camera" else (f"the {pic['query']} picture" if n == 1
                                                                else f"{n} {pic['query']} pictures")
            return f"Saved {what} for you, {name}! Say 'show my pictures' any time to see them." if n else \
                "Oh no, I couldn't save that picture."
        if kind == "take_and_save":
            path = self.capture_image()
            if not path:
                return "Oops, my camera isn't working right now."
            self.remember_camera_photo(path)
            if self.panel:
                self.panel.show_photo(path, title="Snap!")
            n = self.profiles.save_pictures(name, self.last_picture["images"], "photo", "camera")
            return f"Snap! I saved your photo, {name}!" if n else "Oh no, I couldn't save the photo."
        if kind == "show_pictures":
            pics = self.profiles.pictures(name, query=arg, limit=4)
            if not pics:
                return (f"You haven't saved any {arg} pictures yet, {name}." if arg else
                        f"You haven't saved any pictures yet, {name}. When I show you a picture you like, say 'save this picture'!")
            images = []
            for p in pics:
                try:
                    images.append(Image.open(p["path"]).convert("RGB"))
                except Exception:
                    pass
            if self.panel and images:
                self.panel.show_images("", images, title=f"{name}'s saved pictures")
            return random.choice([f"Here are your saved pictures, {name}!", f"Your picture collection, {name}!"])
        if kind == "favourite_game":
            self.profiles.add_favourite_game(name, arg)
            return f"Got it, {name}! {arg} is one of your favourite games. Say 'play my favourite game' any time!"
        if kind == "tell_favourites":
            favs = self.profiles.favourite_games(name)
            if not favs:
                return f"You haven't told me your favourite game yet, {name}! Which one do you like best?"
            if len(favs) == 1:
                return f"Your favourite game is {favs[0]}! Want to play it?"
            return f"Your favourite games are {', '.join(favs[:-1])} and {favs[-1]}! Want to play one?"
        if kind == "play_favourite":
            favs = self.profiles.favourite_games(name)
            if not favs:
                return f"You haven't picked a favourite game yet, {name}! Which game do you like best?"
            reply = self.games.handle(f"let's play {favs[0]}")
            self.show_game_menu_if_needed()
            return f"Your favourite! {reply}" if reply else f"Let's play {favs[0]}!"
        return None

    # ---- Camera: "take a picture", "what do you see?", "what am I holding?" ----
    # Handled directly: the small chat model often just says "Sure!" without using the camera.
    CAMERA_REQUEST = re.compile(
        r"\b(take|snap) (a |my |our |another |one more )?(picture|photo|pic|selfie|snapshot)\b|"
        r"\b(what|where|who) (do|can) you see( now| right now| here| in front of you| in my hands?| in this)?\W*$|"
        r"\b(do|make|get|grab|have) (a |me a |us a |one )?(picture|photo|selfie)\W*$|"
        r"\bwhat'?s in front of you\b|\blook at (me|this|my|what|us|these)\b|"
        r"\bcan you see (me|this|my|what|us|these)\b|\bwhat am i (holding|wearing|doing|showing)\b|"
        r"\bhow many fingers\b|\bwhat colou?r is (this|my)\b|\bwhat do i look like\b|"
        r"^\W*(what|who)'?s? (is )?(this|that|here)\W*$|\bguess what i'?m (holding|wearing)\b", re.I)
    JUST_TAKE = re.compile(r"\b(take|snap) (a |my |our |another |one more )?(picture|photo|pic|selfie|snapshot)\b", re.I)
    LAST_PHOTOS = re.compile(r"\b(show|see|look at)\b.*\b(pictures?|photos?|pics?)\b.*\b(you took|you saw|you just took|"
                             r"from (your|the) camera|you remember)\b|\b(your|the) (last|latest) (pictures?|photos?)\b", re.I)
    PHOTO_MEMORY_FILE = "photo_memory.json"
    PHOTO_DIR = "photos"
    PHOTO_KEEP = int(CURRENT_CONFIG.get("photos_keep") or 300)     # the gallery keeps this many

    def _photo_memory(self):
        try:
            with open(self.PHOTO_MEMORY_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    def remember_photo_answer(self, path, question, reply):
        """Keeps the photo and what was said about it, so Claudette can talk about it later."""
        try:
            self.add_to_gallery([Image.open(path)], question, reply)
        except Exception as e:
            print(f"[PHOTO MEMORY] Could not remember the photo: {e}", flush=True)

    def add_to_gallery(self, images, question="", reply="", kept=False, source="camera"):
        """Adds pictures to the photo gallery (photos/ + photo_memory.json). The gallery keeps the
        newest PHOTO_KEEP; ones a child asked to save ("kept") are never trimmed. Returns how many."""
        os.makedirs(self.PHOTO_DIR, exist_ok=True)
        mem = self._photo_memory()
        added = 0
        for img in images:
            now = datetime.datetime.now()
            dest = os.path.join(self.PHOTO_DIR, now.strftime("%Y%m%d-%H%M%S-%f")[:-3] + ".jpg")
            try:
                img.convert("RGB").save(dest, quality=85)
            except Exception as e:
                print(f"[PHOTO MEMORY] Could not save a picture: {e}", flush=True)
                continue
            entry = {"time": now.isoformat(timespec="seconds"), "who": self.speaker,
                     "question": (question or "")[:200], "said": re.sub(r"\s+", " ", reply or "").strip()[:400],
                     "file": dest.replace("\\", "/")}
            if kept:
                entry["kept"] = True
            if source != "camera":
                entry["source"] = source
            mem.append(entry)
            added += 1
        extra = len(mem) - self.PHOTO_KEEP
        if extra > 0:
            drop = [m for m in mem if not m.get("kept")][:extra]
            for old in drop:
                base = os.path.basename(old.get("file", ""))
                for p in (old.get("file", ""), os.path.join(self.PHOTO_DIR, "fun", base),
                          os.path.join(self.PHOTO_DIR, "thumbs", base),
                          os.path.join(self.PHOTO_DIR, "thumbs", "fun-" + base)):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
            mem = [m for m in mem if m not in drop]
        with open(self.PHOTO_MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(mem, f, indent=1)
        print(f"[PHOTO MEMORY] Saved {added} picture(s) ({len(mem)} remembered)", flush=True)
        return added

    def save_shown_picture(self):
        """'Save this photo' without profiles: camera photos are already in my gallery, so mark the
        newest one to keep forever; web pictures get copied into the gallery."""
        pic = self.last_picture
        if not pic or time.time() - pic["t"] > 600:
            return "There's no picture to save yet! Ask me to take a photo, or to show you some pictures."
        if pic["kind"] == "camera":
            mem = self._photo_memory()
            if mem:
                try:
                    fresh = (datetime.datetime.now() - datetime.datetime.fromisoformat(mem[-1]["time"])).total_seconds() < 600
                except Exception:
                    fresh = False
                if fresh:
                    mem[-1]["kept"] = True
                    with open(self.PHOTO_MEMORY_FILE, "w", encoding="utf-8") as f:
                        json.dump(mem, f, indent=1)
                    print(f"[PHOTO MEMORY] Kept {mem[-1].get('file')}", flush=True)
                    return random.choice(["Saved! It's in my photo gallery to keep.",
                                          "Done! I'll keep that one in my photo gallery forever."])
            n = self.add_to_gallery(pic["images"][:1], "photo", kept=True)
        else:
            n = self.add_to_gallery(pic["images"][:8], f"pictures of {pic.get('query') or 'something'}",
                                    kept=True, source="web")
        if not n:
            return "Oh no, I couldn't save that picture."
        what = "your photo" if pic["kind"] == "camera" else ("that picture" if n == 1 else "those pictures")
        return f"Saved {what} in my photo gallery! Tap the menu and pick Photo Gallery to see it."

    def photo_memory_note(self, limit=4, days=3):
        """A note for the chat model about photos taken recently ('what did you see earlier?')."""
        mem = [m for m in self._photo_memory() if m.get("said")]   # (no AI description = nothing to say)
        if not mem or not VISION_ON:
            return ""
        now = datetime.datetime.now()
        lines = []
        for m in mem[-limit:]:
            try:
                t = datetime.datetime.fromisoformat(m["time"])
            except Exception:
                continue
            if (now - t).days >= days:
                continue
            day = "today" if t.date() == now.date() else "yesterday" if t.date() == (now - datetime.timedelta(days=1)).date() \
                else t.strftime("on %A")
            who = f" with {m['who']}" if m.get("who") else ""
            lines.append(f"- {day} at {self._cal_clock(t)}{who}: asked \"{m.get('question', '')}\", "
                         f"you saw and said: \"{m.get('said', '')}\"")
        if not lines:
            return ""
        return ("Photos you took with your camera recently (you DO remember these and can talk about them; "
                "the newest is last):\n" + "\n".join(lines))

    def take_photo_and_answer(self, text):
        """'Take a picture' / 'What am I holding?': use the camera now, then answer about the photo."""
        if not VISION_ON and not self.JUST_TAKE.search(text):
            self.session_memory.append({"role": "user", "content": text})
            self.say(random.choice(["I can't see things right now, but you can tell me about it! What is it?",
                                    f"My eyes are resting{self.name_bit(0.6)}! Can you tell me what it is?"]))
            self.last_reply_kind = "chat"
            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
            return
        path = self.capture_image()
        if not path:
            self.say("Oops, my camera isn't working right now.", remember=False)
            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
            return
        self.remember_camera_photo(path)          # so "save this photo" works
        self.session_memory.append({"role": "user", "content": text})
        if not VISION_ON:
            # no AI looks at photos: just snap and show it
            self.remember_photo_answer(path, text, "")
            if self.panel:
                self.panel.show_photo(path, title="Snap!")
            reply = (f"Snap! Here's your picture{self.name_bit(0.6)}! Say 'save this photo' to keep it."
                     if CURRENT_CONFIG.get("profiles", True) else
                     f"Snap! Here's your picture{self.name_bit(0.6)}! It's in my photo gallery.")
            self.say(reply)
            self.last_reply_kind = "chat"
            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
            return
        self._photo_question = text
        ask = text
        if self.JUST_TAKE.search(text) and not re.search(r"\b(what|who|how|which|is|are|can|does|do)\b.*\?", text, re.I):
            ask = ("This is a photo you just took with your camera. Tell the child what you see in it, "
                   "in one or two short, fun sentences.")
        self.chat_and_respond(ask, img_path=path)

    def show_last_photos(self):
        mem = [m for m in self._photo_memory() if os.path.exists(m.get("file", ""))][-4:]
        if not mem:
            return "I haven't taken any photos yet! Say 'take a picture' and I'll snap one."
        images = []
        for m in reversed(mem):
            try:
                images.append(Image.open(m["file"]).convert("RGB"))
            except Exception:
                pass
        if self.panel and images:
            self.panel.show_images("", images, title="Photos I took")
        last = mem[-1]
        if not last.get("said"):
            return "Here are the last photos I took!"
        return f"Here are the last photos I took! In the newest one I said: {last.get('said', '')[:160]}"

    def remember_camera_photo(self, path):
        try:
            img = Image.open(path).convert("RGB")
            img.load()
            self.last_picture = {"kind": "camera", "images": [img], "query": "photo", "t": time.time()}
        except Exception as e:
            print(f"[PROFILES] Could not keep photo: {e}", flush=True)

    FOLLOW_UP_CUES = re.compile(
        r"\?\s*[\"')\]]*\s*$|\byour turn\b|^\s*guess\b|\bpick (a|one|an)\b|^\s*choose\b|"
        r"^\s*tell me\b|\bwhat do you think\b|\bsay (yes|no|go)\b|\bgo ahead\b|\bi'?m listening\b", re.I | re.M)

    GAME_START = re.compile(r"\b(let'?s play|play a game|wanna play|want to play|can we play|"
                            r"play (a |the )?\w+ game|riddle|quiz me|trivia)\b", re.I)
    CONVERSATION_END = re.compile(r"\b(bye|goodbye|good night|see you|talk (to you )?later|that'?s all|"
                                  r"never ?mind|stop (talking|listening)|i'?m done|no thanks?|nothing)\b", re.I)

    # The robot wrapping up ("Have a great day!", "Just ask!", "Enjoy!") = stop listening
    BOT_SIGN_OFF = re.compile(r"\b(bye|goodbye|see you|have a (great|good|nice|wonderful) (day|time|night)|"
                              r"just ask|anything else|enjoy|you'?re welcome|any time|anytime)\b", re.I)

    def should_follow_up(self, user_text="", in_conversation=False):
        mode = str(CURRENT_CONFIG.get("follow_up", "questions")).lower()
        if self.people_pending and mode != "off":
            return True           # waiting on a name / the next sentence to read
        if self.games.state == "playing" and getattr(self.games.game, "touch", ""):
            return False          # a touch game: they're tapping, not talking (the board reports back)
        if mode == "off" or self.radio.is_playing():
            return False          # don't open the mic over music
        last = (self.last_bot_text or "").strip()
        if self.CONVERSATION_END.search(user_text or "") or self.BOT_SIGN_OFF.search(last):
            return False
        if mode == "always" or in_conversation:
            return True
        if mode == "chat" and getattr(self, "last_reply_kind", "chat") == "chat":
            return True           # chit-chat invites a reply; tool answers (time, facts, radio) don't
        if not last:
            return False
        # look at the final sentence or two - that's where a question / prompt lands
        tail = " ".join(re.split(r"(?<=[.!?])\s+", last)[-2:])
        return bool(self.FOLLOW_UP_CUES.search(tail))

    def play_follow_up_chime(self):
        """Short soft two-note 'your turn' cue."""
        if not CURRENT_CONFIG.get("follow_up_chime", True):
            return
        try:
            sr = 22050
            t = np.linspace(0, 0.09, int(sr * 0.09), False)
            env = np.sin(np.pi * t / 0.09)
            tone = np.concatenate([np.sin(2 * np.pi * 660 * t) * env, np.sin(2 * np.pi * 880 * t) * env])
            sd.play(np.clip(0.18 * self._gain() * tone, -1, 1).astype(np.float32), sr, latency=AUDIO_LATENCY)
            sd.wait()
        except Exception:
            pass

    def warm_up_logic(self):
        self.set_state(BotStates.WARMUP, "Warming up brains...")
        try:
            ollama.generate(model=TEXT_MODEL, prompt="", keep_alive=-1)
        except Exception as e:
            print(f"Failed to load {TEXT_MODEL}: {e}", flush=True)
        get_piper_voice(current_voice_model())
        if self.profiles.voice_enabled:
            self.profiles.voice_ready          # loads the voice-recognition model now, not on the first question
        if self.quiet_hours():
            # the night-time restart (or a power blip at night) must not wake anyone up
            print("[INIT] Quiet hours: starting up without the hello sound", flush=True)
        else:
            self.play_sound(self.get_random_sound(greeting_sounds_dir))
        print("Models loaded.", flush=True)

    @staticmethod
    def quiet_hours(now=None):
        """True during the night-time window (nightly_start..nightly_end, 23:00-6:00 by default)."""
        h = (now or datetime.datetime.now()).hour
        start = int(CURRENT_CONFIG.get("nightly_start", 23))
        end = int(CURRENT_CONFIG.get("nightly_end", 6))
        return (h >= start or h < end) if start > end else (start <= h < end)

    def detect_wake_word_or_ptt(self):
        self.set_state(BotStates.IDLE, "Waiting...")
        self.ptt_event.clear()
        if self.tap_text:
            return "TAP"                 # tapped while Claudette was busy

        if self.oww_model: self.oww_model.reset()

        if self.oww_model is None:
            self.ptt_event.wait()
            self.ptt_event.clear()
            return "TAP" if self.tap_text else "PTT"

        OWW_SAMPLE_RATE = 16000

        # Prefer opening the mic at 16 kHz directly (no resampling needed). Many Pi USB
        # mics only do 44.1/48 kHz, in which case we resample properly below.
        input_rate = None
        try:
            sd.check_input_settings(device=INPUT_DEVICE_NAME, samplerate=OWW_SAMPLE_RATE, channels=1, dtype="int16")
            input_rate = OWW_SAMPLE_RATE
        except Exception:
            input_rate = choose_input_samplerate(INPUT_DEVICE_NAME, CURRENT_CONFIG.get("input_sample_rate"))

        attempts = [
            {"blocksize": int(OWW_CHUNK * input_rate / OWW_SAMPLE_RATE)},
            {"blocksize": 1024, "latency": "high"},   # looser fallback for fussy ALSA devices
        ]
        for i, extra in enumerate(attempts):
            stream_args = {"samplerate": input_rate, "channels": 1, "dtype": "int16",
                           "device": INPUT_DEVICE_NAME, **extra}
            try:
                self._listen_loop(stream_args)
                return "WAKE"
            except StopIteration as si:
                return str(si)
            except Exception as e:
                print(f"[AUDIO] Wake word stream attempt {i + 1} failed: {e}", flush=True)

        print("[CRITICAL] Wake Word Stream Error - falling back to push-to-talk.", flush=True)
        self.ptt_event.wait()
        return "PTT"

    def _listen_loop(self, stream_args):
        """Streams mic audio into openWakeWord until the wake word fires.
        Returns on detection; raises StopIteration("PTT"/"CLI") for manual triggers."""
        input_rate = stream_args["samplerate"]
        read_size = stream_args["blocksize"]
        # Polyphase resampling is band-limited (no aliasing) and cheap enough for a Pi.
        g = math.gcd(16000, input_rate)
        up, down = 16000 // g, input_rate // g
        pending = np.zeros(0, dtype=np.int16)
        overflows = 0
        # the last ~2.5 s of sound, so a wake-up can be double-checked ("did someone say Claudette?")
        recent = collections.deque(maxlen=int(2.5 * 16000 / OWW_CHUNK))
        levels = collections.deque(maxlen=int(15 * 16000 / OWW_CHUNK))   # loudness of the last 15 s
        try:
            self._wake_stream(stream_args, read_size, up, down, pending, overflows, recent, levels)
        finally:
            # how quiet the room is between talking: the recorder uses this, so someone speaking
            # right after "Hey Claudette" isn't mistaken for the room's background noise
            if len(levels) >= 25:
                self.room_floor = (float(np.percentile(levels, 20)), time.time())

    def _wake_stream(self, stream_args, read_size, up, down, pending, overflows, recent, levels):
        input_rate = stream_args["samplerate"]
        with sd.InputStream(**stream_args) as stream:
            print(f"[AUDIO] Wake word listening @ {input_rate} Hz (block {read_size}), "
                  f"threshold {WAKE_WORD_THRESHOLD}", flush=True)
            while True:
                if self.ptt_event.is_set():
                    self.ptt_event.clear()
                    raise StopIteration("TAP" if self.tap_text else "PTT")
                if self.console_enter_pressed():
                    raise StopIteration("CLI")

                data, overflow = stream.read(read_size)
                if overflow:
                    overflows += 1
                    if overflows > 20:
                        raise RuntimeError("Repeated audio buffer overflows")

                audio = np.frombuffer(data, dtype=np.int16).flatten()
                if up != down:
                    audio = scipy.signal.resample_poly(audio.astype(np.float32), up, down)
                    audio = np.clip(audio, -32768, 32767).astype(np.int16)
                pending = np.concatenate([pending, audio])

                # openWakeWord wants exact 1280-sample (80 ms) frames, fed continuously
                while len(pending) >= OWW_CHUNK:
                    frame, pending = pending[:OWW_CHUNK], pending[OWW_CHUNK:]
                    recent.append(frame)
                    levels.append(float(np.sqrt(np.mean((frame.astype(np.float32) / 32768.0) ** 2))))
                    scores = self.oww_model.predict(frame)
                    for mdl, score in scores.items():
                        if score > 0.1:
                            vol = int(np.max(np.abs(frame)))
                            print(f"\r[Oww] {mdl}: {score:.3f} | Vol: {vol}   ", end="", flush=True)
                        if score > WAKE_WORD_THRESHOLD:
                            print(f"\n[WAKE] Triggered on '{mdl}' with score: {score:.2f}", flush=True)
                            self.oww_model.reset()
                            self.wake_clip = np.concatenate(list(recent))
                            self.wake_score = float(score)
                            return


    def record_voice_adaptive(self, filename="input.wav", start_timeout=6.0, max_speech=20.0):
        """Records until the speaker pauses. Waits up to `start_timeout` seconds for speech
        to BEGIN (returns None if nobody talks), then stops after a short silence, or after
        `max_speech` seconds of talking (room chatter can otherwise keep it going and going)."""
        print(f"Recording (Adaptive, waiting up to {start_timeout:.0f}s for speech)...", flush=True)
        time.sleep(0.2)
        samplerate = choose_input_samplerate(INPUT_DEVICE_NAME, CURRENT_CONFIG.get("input_sample_rate"))

        # how loud (RMS) and how long sound must be before it counts as someone talking
        base_threshold = float(CURRENT_CONFIG.get("speech_threshold") or 0.006)
        noise_margin = float(CURRENT_CONFIG.get("speech_noise_margin") or 3.0)
        start_run = max(2, int(float(CURRENT_CONFIG.get("speech_min_ms") or 150) / 50))
        silence_duration = float(CURRENT_CONFIG.get("speech_end_silence") or 1.5)
        chunk_duration = 0.05
        chunk_size = int(samplerate * chunk_duration)
        num_silent_chunks = int(silence_duration / chunk_duration)
        start_chunks = int(start_timeout / chunk_duration)
        max_speech_chunks = int(max_speech / chunk_duration)
        max_chunks = start_chunks + max_speech_chunks + 20
        # The room's quiet level, measured while waiting for the wake word. If someone is already
        # talking while I calibrate, the calibration says "loud room" and then needs shouting.
        floor, when = getattr(self, "room_floor", (None, 0))
        known_floor = floor if floor and time.time() - when < 900 else None

        buffer = []
        state = {"chunks": 0, "silent": 0, "loud_run": 0, "speaking": False, "done": False,
                 "noise": [], "threshold": base_threshold, "speech_at": 0}

        def callback(indata, frames, time_info, status):
            vol = float(np.linalg.norm(indata) / np.sqrt(len(indata)))
            buffer.append(indata.copy())
            state["chunks"] += 1
            if state["chunks"] <= 5:            # calibrate to the room's noise floor
                state["noise"].append(vol)
                if state["chunks"] == 5:
                    room = float(np.median(state["noise"]))
                    if known_floor:
                        room = min(room, 2.0 * known_floor)
                    state["room"] = room
                    state["threshold"] = max(base_threshold, noise_margin * room)
                return
            loud = vol >= state["threshold"]
            if not state["speaking"]:
                state["loud_run"] = state["loud_run"] + 1 if loud else 0
                if state["loud_run"] >= start_run:   # a steady run of sound = speech started (ignores clicks, bumps)
                    state["speaking"] = True
                    state["speech_at"] = state["chunks"] - start_run
                elif state["chunks"] >= start_chunks:
                    state["done"] = True        # nobody answered
                return
            if state["chunks"] - state["speech_at"] >= max_speech_chunks:
                state["done"] = True
                state["capped"] = True
                return
            if loud:
                state["silent"] = 0
            else:
                state["silent"] += 1
                if state["silent"] >= num_silent_chunks:
                    state["done"] = True

        try:
            # Explicitly close stream if it exists to free hardware
            sd.stop()
            time.sleep(0.1)
            with sd.InputStream(samplerate=samplerate, channels=1, callback=callback,
                                device=INPUT_DEVICE_NAME, blocksize=chunk_size):
                while not state["done"] and state["chunks"] < max_chunks:
                    if self.interrupted.is_set() or self.false_wake.is_set():
                        return None
                    if self.tap_text:
                        return "TAP"            # a tile was tapped: that wins over anything being said
                    sd.sleep(int(chunk_duration * 1000))
        except Exception as e:
            print(f"[AUDIO ERROR] Adaptive Recording Failed: {e}", flush=True)
            return None

        if not state["speaking"]:
            print("[AUDIO] No speech detected.", flush=True)
            return None
        print(f"[AUDIO] Speech level {state['threshold']:.4f} (room {state.get('room', 0):.4f}"
              f"{', quiet room ' + format(known_floor, '.4f') if known_floor else ''})"
              f"{' - stopped after ' + format(max_speech, '.0f') + ' s of talking' if state.get('capped') else ''}",
              flush=True)
        # keep ~0.8 s before speech began so a soft first word ("what...") isn't clipped
        keep_from = max(0, state["speech_at"] - 16)
        return self.save_audio_buffer(buffer[keep_from:], filename, samplerate)

    def record_voice_ptt(self, filename="input.wav"):
        print("Recording (PTT)...", flush=True)
        time.sleep(0.5)
        samplerate = choose_input_samplerate(INPUT_DEVICE_NAME, CURRENT_CONFIG.get("input_sample_rate"))

        buffer = []
        def callback(indata, frames, time_info, status): buffer.append(indata.copy())
        
        try:
            # Explicitly close stream if it exists to free hardware
            # This is critical on Pi 5 where hardware contention causes freezes
            sd.stop() 
            time.sleep(0.2)
            
            with sd.InputStream(samplerate=samplerate, channels=1, callback=callback, device=INPUT_DEVICE_NAME):
                while self.recording_active.is_set(): 
                    sd.sleep(50)
        except Exception as e: 
            print(f"[AUDIO ERROR] PTT Recording Failed: {e}", flush=True)
            return None
            
        return self.save_audio_buffer(buffer, filename, samplerate)

    def save_audio_buffer(self, buffer, filename, samplerate=16000):
        if not buffer: return None
        audio_data = np.concatenate(buffer, axis=0).flatten()
        audio_data = np.nan_to_num(audio_data, nan=0.0, posinf=0.0, neginf=0.0)
        audio_data = (audio_data * 32767).astype(np.int16)
        with wave.open(filename, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(samplerate)
            wf.writeframes(audio_data.tobytes())
        self.play_sound(self.get_random_sound(ack_sounds_dir))
        return filename

    # how Whisper writes "Claudette" (and near misses) when the name really was said
    WAKE_NAME_BITS = ("claud", "klaud", "clod", "clau", "colet", "collet", "kolet", "dette", "claw det",
                      "cloud et", "clo det", "glad et")

    @classmethod
    def sounds_like_claudette(cls, text):
        t = re.sub(r"[^a-z ]", "", (text or "").lower())
        if any(bit in t for bit in cls.WAKE_NAME_BITS):
            return True
        # Kids' "Hey Claudette" often comes out as a greeting + a mumbled hard-C word: "Hey, credit",
        # "Hey, quite a...", "Hey come on up", "Take care". (Background chatter in the logs never did.)
        if re.search(r"\b(hey|hi|hay|heh|hiya|take)\s+(a\s+)?(c|k|q|gl|gr)\w*", t):
            return True
        words = t.split()
        # single words and word pairs run together ("clow debt" -> "clowdebt")
        pieces = words + ["".join(words[i:i + 2]) for i in range(len(words) - 1)]
        return any(difflib.SequenceMatcher(None, p, "claudette").ratio() >= 0.6 for p in pieces)

    def start_wake_check(self):
        """openWakeWord is sometimes fooled by room chatter that sounds a bit like "Hey Claudette".
        Whisper listens to the same 2.5 s again (while the question is being recorded) and sets
        `false_wake` if the name wasn't in it. Any failure counts as a real wake-up."""
        self.false_wake.clear()
        clip = getattr(self, "wake_clip", None)
        self.wake_clip = None
        if clip is None or not CURRENT_CONFIG.get("wake_verify", True):
            self.wake_check = None
            return

        def check():
            try:
                with wave.open("wake.wav", "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(clip.astype(np.int16).tobytes())
                heard = self.whisper_text("wake.wav")
                if heard is None:
                    print("[WAKE] Couldn't double-check the wake word - accepting it", flush=True)
                    return
                if self.sounds_like_claudette(heard):
                    print(f"[WAKE] Confirmed: {heard!r}", flush=True)
                else:
                    self.false_wake_text = heard
                    print(f"[WAKE] False alarm (score {getattr(self, 'wake_score', 0):.2f}): heard {heard!r}",
                          flush=True)
                    self.false_wake.set()
            except Exception as e:
                print(f"[WAKE] Check failed ({e}) - accepting the wake-up", flush=True)

        self.wake_check = threading.Thread(target=check, daemon=True)
        self.wake_check.start()

    def finish_wake_check(self, timeout=8):
        job = getattr(self, "wake_check", None)
        if job:
            job.join(timeout)
            self.wake_check = None
        return self.false_wake.is_set()

    def whisper_text(self, filename):
        """Plain Whisper transcript of a short clip, with no prompt (a prompt would make it 'hear'
        the name). Returns None if Whisper couldn't run."""
        whisper_bin = CURRENT_CONFIG["whisper_bin"]
        whisper_model = CURRENT_CONFIG["whisper_model"]
        if not os.path.exists(whisper_bin) or not os.path.exists(whisper_model):
            return None
        fast = self.stt.transcribe(filename) if self.stt else None
        if fast is not None:
            text = fast[0]
        else:
            cmd = [whisper_bin, "-m", whisper_model, "-l", "en",
                   "-t", str(OLLAMA_OPTIONS["num_thread"]), "-nt", "-f", filename]
            if time.time() < getattr(self, "_whisper_cpu_until", 0):
                cmd.append("-ng")
            result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="ignore",
                                    timeout=30)
            if result.returncode != 0 or "failed to initialize" in (result.stderr or ""):
                return None
            text = " ".join(ln.strip() for ln in result.stdout.splitlines() if ln.strip())
        return re.sub(r"\[[^\]]*\]|\([^)]*\)", "", text).strip()

    def transcribe_audio(self, filename):
        print("Transcribing...", flush=True)
        whisper_bin = CURRENT_CONFIG["whisper_bin"]
        whisper_model = CURRENT_CONFIG["whisper_model"]
        if not os.path.exists(whisper_bin) or not os.path.exists(whisper_model):
            print(f"[STT] Missing whisper binary or model: {whisper_bin} / {whisper_model}", flush=True)
            return ""
        try:
            # During games, tell Whisper which words to expect ("Opposites" was heard as "drop the sits")
            # ...and what Claudette just said, so a reply is heard in context ("pyramids" right after
            # talking about Egyptians, not "tournaments"). Whisper reads the prompt as the words just
            # before the recording, so the most recent text goes last.
            said = " ".join((getattr(self, "last_bot_text", "") or "").split()[-30:])
            # Names the family uses ("Kaye Comets") so they're heard and spelled right
            names = ", ".join(self.memory.words(self.speaker))
            names = f"Names: {names}." if names else ""
            prompt = " ".join(p for p in (CURRENT_CONFIG.get("whisper_prompt"), names, self.games.speech_hint(), said) if p)
            self.last_stt_confidence = None
            t0 = time.time()
            fast = self.stt.transcribe(filename, prompt) if self.stt else None
            if fast is not None:
                transcription, self.last_stt_confidence = fast
                how = f"server, {time.time() - t0:.1f}s"
            else:
                transcription = self._whisper_cli(filename, prompt)
                how = f"cli, {time.time() - t0:.1f}s"
            # drop whisper's non-speech markers like [BLANK_AUDIO] or (music)
            transcription = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", transcription).strip()
            fixed = self.memory.fix(transcription)        # "Kay Comets" -> "Kaye Comets"
            if fixed != transcription:
                print(f"[MEMORY] Spelling fixed: {transcription!r} -> {fixed!r}", flush=True)
                transcription = fixed
            conf = f", sure: {self.last_stt_confidence:.2f}" if self.last_stt_confidence is not None else ""
            print(f"Heard: '{transcription}' ({how}{conf})", flush=True)
            return transcription
        except Exception as e:
            print(f"Transcription Error: {e}")
            return ""

    def _whisper_cli(self, filename, prompt):
        """whisper-cli (loads the model every time): used when whisper-server isn't running."""
        cmd = [CURRENT_CONFIG["whisper_bin"], "-m", CURRENT_CONFIG["whisper_model"], "-l", "en",
               "-t", str(OLLAMA_OPTIONS["num_thread"]), "-nt", "-f", filename]
        if prompt:
            cmd[-2:-2] = ["--prompt", prompt]
        # Full JSON output gives a probability for every word piece: an "am I sure?" score
        json_base = os.path.splitext(filename)[0] + "_stt"
        cmd[-2:-2] = ["-ojf", "-of", json_base]
        # On a Jetson the GPU shares memory with the LLM; if Whisper can't get GPU memory it
        # fails silently ("Heard: ''"). Then run it on the CPU (slower, ~3 s) for a while.
        use_cpu = time.time() < getattr(self, "_whisper_cpu_until", 0)
        result = subprocess.run(cmd + (["-ng"] if use_cpu else []), capture_output=True, text=True,
                                encoding="utf-8", errors="ignore")
        if not use_cpu and (result.returncode != 0 or "failed to initialize" in (result.stderr or "")):
            why = next((ln for ln in (result.stderr or "").splitlines()
                        if "error" in ln.lower() or "failed" in ln.lower()), f"exit code {result.returncode}")
            print(f"[STT] Whisper GPU failed ({why.strip()}) - using the CPU for 10 minutes", flush=True)
            self._whisper_cpu_until = time.time() + 600
            result = subprocess.run(cmd + ["-ng"], capture_output=True, text=True,
                                    encoding="utf-8", errors="ignore")
        if result.returncode != 0:
            print(f"[STT] Whisper failed (exit {result.returncode}): {(result.stderr or '')[-300:]}", flush=True)
        self.last_stt_confidence = self.stt_confidence(json_base + ".json")
        # -nt = no timestamps. Join every segment (not just the last line)
        return " ".join(ln.strip() for ln in result.stdout.splitlines() if ln.strip())

    @staticmethod
    def stt_confidence(json_file):
        """Average probability Whisper gave the words it heard (0-1), or None if unknown.
        Clear speech is usually 0.8+; guesses at mumbled or noisy words drop well below."""
        try:
            with open(json_file, encoding="utf-8", errors="ignore") as f:
                data = json.load(f)
            os.remove(json_file)
            ps = [tok["p"] for seg in data.get("transcription", []) for tok in seg.get("tokens", [])
                  if "p" in tok and not tok.get("text", "").startswith("[_")
                  and re.search(r"[A-Za-z0-9]", tok.get("text", ""))]
            return sum(ps) / len(ps) if ps else None
        except Exception:
            return None

    def play_tick(self, freq=880, length=0.09):
        """A short beep for the camera countdown."""
        try:
            sr = 22050
            t = np.linspace(0, length, int(sr * length), False)
            tone = np.sin(2 * np.pi * freq * t) * np.sin(np.pi * t / length)
            sd.play(np.clip(0.3 * self._gain() * tone, -1, 1).astype(np.float32), sr, latency=AUDIO_LATENCY)
        except Exception as e:
            print(f"[CAMERA] beep failed: {e}", flush=True)

    def camera_countdown(self):
        """5, 4, 3, 2, 1 on the screen with a beep each second ("camera_countdown" seconds in config,
        0 = off). Then "Cheese!" stays up while the photo is taken."""
        n = int(CURRENT_CONFIG.get("camera_countdown", 5))
        if n <= 0 or not getattr(self, "countdown", None):
            return
        self.wait_for_tts()
        if self.panel:
            self.panel.hide()
        for i in range(n, 0, -1):
            if self.interrupted.is_set():
                break
            start = time.time()
            self.countdown.number(i, n)
            self.play_tick(1320 if i == 1 else 880)
            time.sleep(max(0.0, 1.0 - (time.time() - start)))
        self.countdown.cheese()
        self.play_tick(1760, 0.18)

    def capture_image(self, countdown=True):
        self.set_state(BotStates.CAPTURING, "Watching...")
        if countdown:
            self.camera_countdown()
        try:
            path = self._capture_image()
        finally:
            if getattr(self, "countdown", None) and self.countdown.visible:
                self.countdown.flash()
        if path:
            self.face_trick("sparkle")
        return path

    def _capture_image(self):
        camera = CURRENT_CONFIG.get("camera", "auto")
        if camera == "auto":
            if shutil.which("rpicam-still"):
                order = ["rpicam"]
            elif IS_JETSON:
                order = ["csi", "webcam"]   # Jetson: try a ribbon (CSI) camera, then USB
            else:
                order = ["webcam"]
        else:
            order = [camera]
        for cam in order:
            try:
                if cam == "rpicam":
                    subprocess.run(["rpicam-still", "-t", "500", "-n", "--width", "640", "--height", "480",
                                    "-o", BMO_IMAGE_FILE], check=True)
                elif cam == "csi":
                    self._capture_csi()
                else:
                    self._capture_webcam()
                rotation = CURRENT_CONFIG.get("camera_rotation", 0)
                if rotation != 0:
                    img = Image.open(BMO_IMAGE_FILE)
                    img = img.rotate(rotation, expand=True)
                    img.save(BMO_IMAGE_FILE)
                return BMO_IMAGE_FILE
            except Exception as e:
                print(f"Camera Error ({cam}): {e}", flush=True)
        return None

    def _capture_csi(self):
        """Jetson CSI ribbon camera (e.g. IMX219) through NVIDIA's Argus GStreamer source.
        Grabs ~20 frames so auto-exposure settles; multifilesink keeps overwriting one file."""
        if os.path.exists(BMO_IMAGE_FILE):
            os.remove(BMO_IMAGE_FILE)
        sensor = int(CURRENT_CONFIG.get("csi_sensor_id", 0))
        cmd = ["gst-launch-1.0", "-q", "-e", "nvarguscamerasrc", f"sensor-id={sensor}", "num-buffers=20", "!",
               "video/x-raw(memory:NVMM),width=1280,height=720,framerate=30/1", "!",
               "nvvidconv", "!", "video/x-raw,width=640,height=480", "!", "jpegenc", "!",
               "multifilesink", f"location={BMO_IMAGE_FILE}"]
        subprocess.run(cmd, check=True, timeout=15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not os.path.exists(BMO_IMAGE_FILE) or os.path.getsize(BMO_IMAGE_FILE) == 0:
            raise RuntimeError("CSI camera produced no image")

    def _capture_webcam(self):
        import cv2  # pip install opencv-python (or opencv-python-headless)
        backend = cv2.CAP_DSHOW if IS_WINDOWS else (cv2.CAP_V4L2 if sys.platform.startswith("linux") else cv2.CAP_ANY)
        cap = cv2.VideoCapture(int(CURRENT_CONFIG.get("webcam_index", 0)), backend)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        ok, frame = False, None
        for _ in range(10):  # let auto-exposure settle
            ok, frame = cap.read()
        cap.release()
        if not ok or frame is None:
            raise RuntimeError("Webcam returned no frame")
        cv2.imwrite(BMO_IMAGE_FILE, frame)

    # =========================================================================
    # 5. CHAT & RESPOND
    # =========================================================================

    def chat_and_respond(self, text, img_path=None):
        # The info panel belongs to one answer: a new question brings the big face back
        # (the photo / search / game menu re-open below if this turn needs them).
        if self.panel:
            if img_path:
                self.panel.show_photo(img_path)
            elif (self.panel.mode not in ("games", "game", "reading") and not self.SAVE_PICTURE.search(text)
                  and not (self.panel.mode == "recipe" and getattr(self, "recipe_pending", None))):
                self.panel.hide()        # ("save this picture" keeps the picture on screen)
        if self.LOVE.search(text):
            self.face_trick("hearts")
        # Kid-safety: some topics get a fixed, gentle reply and never reach the LLM
        safe_reply = SAFETY.check_input(text)
        if safe_reply:
            self.say(safe_reply, remember=False)
            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
            return
        if "forget everything" in text.lower() or "reset memory" in text.lower():
            self.session_memory = []
            self.permanent_memory = [{"role": "system", "content": SYSTEM_PROMPT}]
            self.save_chat_history()
            with self.tts_queue_lock: 
                self.tts_queue.append("Okay. Memory wiped.")
            self.set_state(BotStates.IDLE, "Memory Wiped")
            return

        if not img_path and not self.people_pending:
            memory_reply = self.handle_memory_request(text)
            if memory_reply:
                self.session_memory.append({"role": "user", "content": text})
                self.say(memory_reply)
                self.last_reply_kind = "chat"
                self.wait_for_tts()
                self.set_state(BotStates.IDLE, "Ready")
                return

        # Without profiles, "save this photo/picture" keeps it in the shared photo gallery
        if (not img_path and not CURRENT_CONFIG.get("profiles", True) and self.SAVE_PICTURE.search(text)
                and not self.FAV_GAME_SET.search(text)):
            self.session_memory.append({"role": "user", "content": text})
            self.say(self.save_shown_picture())
            self.last_reply_kind = "tool"
            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
            return

        # Names, voices, favourite games and saved pictures (only saved when asked).
        # "profiles": false in config.json turns all of this off.
        if not img_path and CURRENT_CONFIG.get("profiles", True):
            people_reply = self.handle_people_request(text)
            if people_reply:
                self.session_memory.append({"role": "user", "content": text})
                self.say(people_reply)
                self.last_reply_kind = "chat"
                self.wait_for_tts()
                later = self.question_after_name if self.speaker_named else None
                if later:
                    # "Nice to meet you, Sam!" ... now answer what Sam asked before I asked their name
                    self.question_after_name = None
                    return self.chat_and_respond(later)
                self.set_state(BotStates.IDLE, "Ready")
                return

        # "What time is it?" / "What day is it?": read the clock. The small LLM often answers
        # "The time is now." instead of using its get_time tool.
        timer_words = hh.REMIND_RX.search(text) or hh.ALARM_RX.search(text) or hh.TIMER_RX.search(text)
        if not img_path and not timer_words:      # ("remind me to take an umbrella" isn't a weather question)
            clock_reply = (self.answer_clock_question(text) or self.answer_weather_question(text)
                           or self.answer_calendar_question(text))
            if clock_reply:
                self.session_memory.append({"role": "user", "content": text})
                self.say(clock_reply)
                self.last_reply_kind = "tool"
                self.wait_for_tts()
                self.set_state(BotStates.IDLE, "Ready")
                return

        # Timers, reminders, alarms, voice volume, sleep, spelling, word meanings, bedtime stories
        if not img_path and not self.people_pending:
            if hh.BEDTIME_STORY_RX.search(text) and not self.games.active:
                return self.bedtime_story(text)
            helped = self.handle_helpers(text)
            if helped:
                reply, after = helped
                self.session_memory.append({"role": "user", "content": text})
                self.say(reply)
                self.last_reply_kind = "tool"
                self.wait_for_tts()
                if after:
                    after()
                self.set_state(BotStates.IDLE, "Ready")
                return

        # Camera: "take a picture", "what am I holding?" - straight to the camera
        if not img_path and self.MENU_ASK.search(text) and self.panel:
            self.panel.show_menu(self.menu_items())
            self.say(f"Here's my menu{self.name_bit(0.5)}! Tap what you'd like to do.", remember=False)
            self.last_reply_kind = "tool"
            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
            return
        if not img_path and not self.games.active:
            if self.LAST_PHOTOS.search(text) or self.GALLERY.search(text):
                self.session_memory.append({"role": "user", "content": text})
                self.say(self.show_gallery())
                self.last_reply_kind = "tool"
                self.wait_for_tts()
                self.set_state(BotStates.IDLE, "Ready")
                return
            # also short, misheard asks like "Do I do a picture?" (= "take a picture")
            short_pic = (len(text.split()) <= 6 and re.search(r"\b(picture|photo|selfie|pic)\b", text, re.I)
                         and not re.search(r"\b(show|search|find|draw|save|my|of|saved|game)\b", text, re.I))
            if self.CAMERA_REQUEST.search(text.replace("Claudette", "")) or short_pic:
                print(f"[CAMERA] Direct camera request: {text!r}", flush=True)
                return self.take_photo_and_answer(text)

        # Instant music controls - no LLM round-trip needed
        low = text.lower()
        if not img_path and self.music_stop_request(text):
            was = self.radio.is_playing(); self.radio.stop()
            self.say("Okay, music off." if was else "No music is playing.", remember=False)
            self.wait_for_tts(); self.set_state(BotStates.IDLE, "Ready")
            return
        if not img_path and re.search(r"\b(music|radio|song|station)\b", low):
            for pattern, delta, word in ((r"\b(louder|turn (it )?up|volume up)\b", 0.15, "Louder"),
                                         (r"\b(quieter|softer|turn (it )?down|volume down)\b", -0.15, "Quieter")):
                if re.search(pattern, low):
                    self.radio.change_volume(delta)
                    self.say(f"{word}!", remember=False)
                    self.wait_for_tts(); self.set_state(BotStates.IDLE, "Ready")
                    return

        # Radio menu: "radio" / "what stations do you have?" shows the station tiles; then
        # "number three", "Broadway" or tapping a tile plays that station
        if not img_path and not self.games.active:
            entry, menu = self.pick_station(text)
            if entry:
                self.play_menu_station(entry, menu)
                self.set_state(BotStates.IDLE, "Ready")
                return
            if self.RADIO_MENU.search(text.strip().replace("Claudette", "")) and self.show_radio_menu():
                self.wait_for_tts()
                self.set_state(BotStates.IDLE, "Ready")
                return

        # Pre-built voice games (rock paper scissors, guess my number...). Scripted, so they
        # play the same every time instead of relying on the small LLM to keep score.
        if not img_path:
            if self.games.active and self.MUSIC_WORDS.search(text):
                self.games.reset()             # "play some music" mid-game: leave the game
            game_reply = self.games.handle(text)
            self.show_game_menu_if_needed()
            if game_reply:
                if self.radio.is_playing():
                    self.radio.stop()          # music would close the mic between turns
                self.session_memory.append({"role": "user", "content": text})
                if self.CHEERED.search(game_reply):
                    self.face_trick("sparkle")
                self.say(game_reply)
                self.last_reply_kind = "chat"
                self.wait_for_tts()
                self.set_state(BotStates.IDLE, "Ready")
                return

        # Jokes ("tell me a joke", then "another one!") and recipes ("how do you make pancakes?")
        if not img_path and not self.games.active:
            recent_joke = time.time() - getattr(self, "last_joke_t", 0) < 120
            if self.JOKE_RX.search(text) or (recent_joke and self.ANOTHER_RX.search(text)):
                self.session_memory.append({"role": "user", "content": text})
                return self.tell_joke()
            if self.recipe_followup(text):
                return
            recipe = self.recipe_request(text)
            if recipe and self.show_recipe(text, *recipe):
                return

        # "Play some music" / "put on jazz radio": start the radio directly. The small LLM
        # sometimes chats ("what kind of music?") instead of using the tool.
        if not img_path:
            radio_query = self.detect_music_request(text)
            if radio_query is not None:
                self.handle_radio_request(radio_query)
                return

            # "Show me a picture of a blue whale": web image search, pictures fill the screen
            picture_query = self.detect_picture_request(text)
            if picture_query:
                self.session_memory.append({"role": "user", "content": text})
                self.handle_picture_request(picture_query)
                return

            # "How big is a blue whale?": search for real instead of trusting the LLM's memory
            fact_query = self.detect_fact_query(text)
            if fact_query:
                if self._say_offline():
                    return
                topic = self.wiki_topic(text)
                if topic and self.answer_with_wikipedia(text, topic):
                    return
                self.answer_with_search(text, fact_query)
                return

        model_to_use = VISION_MODEL if img_path else TEXT_MODEL
        self.last_bot_text = ""
        self.set_state(BotStates.THINKING, "Thinking...", cam_path=img_path)
        
        messages = []
        if img_path:
            messages = [{"role": "user", "content": text, "images": [img_path]}]
            if self.speaker:
                messages.insert(0, {"role": "system", "content": f"You are talking with a child called "
                                                                 f"{self.speaker}. Use their name once."})
        else:
            user_msg = {"role": "user", "content": text}
            recent = self.session_memory[-20:]
            # names from earlier in the chat may belong to someone else (several children share her)
            said = " ".join(m.get("content", "") for m in recent if isinstance(m.get("content"), str))
            others = [n for n in self.profiles.names() if n != self.speaker and re.search(rf"\b{re.escape(n)}\b", said)]
            if self.speaker:
                note = (f"The child talking to you RIGHT NOW is {self.speaker}. Say their name ({self.speaker}) "
                        f"once in your reply, like a friend would.")
                if others:
                    note += (f" Earlier messages were from someone else ({', '.join(others)}) - do NOT call "
                             f"{self.speaker} by that name.")
            elif others:
                note = (f"You don't know who is talking right now (it may not be {', '.join(others)}), "
                        f"so don't use any name.")
            else:
                note = ""
            photos = self.photo_memory_note()
            remembered = self.memory.note(self.speaker)    # family + this person: "Sam plays for the Kaye Comets"
            who = [{"role": "system", "content": n} for n in (remembered, note, photos) if n]
            messages = self.permanent_memory + recent + who + [user_msg]
            self.session_memory.append(user_msg)   # keep both sides of the conversation
        
        self.thinking_sound_active.set()
        threading.Thread(target=self._run_thinking_sound_loop, daemon=True).start()
        
        full_response_buffer = ""
        sentence_buffer = "" 
        
        try:
            stream = ollama_chat(model_to_use, messages, stream=True)

            is_action_mode = False
            in_think_block = False

            for chunk in stream:
                if self.interrupted.is_set(): break
                content = chunk['message']['content']
                full_response_buffer += content

                # Safety net for reasoning models that still emit <think> blocks
                if "<think>" in content:
                    in_think_block = True
                if in_think_block:
                    if "</think>" in content:
                        in_think_block = False
                        content = content.split("</think>", 1)[1]
                    else:
                        continue
                    if not content: continue
                
                if ('{"' in content or "action:" in content.lower()
                        or full_response_buffer.lstrip().startswith("{")):
                    is_action_mode = True
                    self.thinking_sound_active.clear()
                    continue 

                if is_action_mode: continue

                self.thinking_sound_active.clear()
                if self.current_state != BotStates.SPEAKING:
                    self.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
                    self.append_to_text("BOT: ", newline=False)

                self._stream_to_text(content)
                
                sentence_buffer += content
                if any(punct in content for punct in ".!?\n"):
                    clean_sentence = sentence_buffer.strip()
                    if clean_sentence and re.search(r'[a-zA-Z0-9]', clean_sentence):
                        with self.tts_queue_lock: self.tts_queue.append(clean_sentence)
                    sentence_buffer = ""

            full_response_buffer = strip_thinking(full_response_buffer)
            self.last_reply_kind = "tool" if is_action_mode else "chat"
            if is_action_mode:
                action_data = self.extract_json_from_text(full_response_buffer)
                if action_data:
                    tool_result = self.execute_action_and_get_result(action_data)

                    if tool_result and tool_result.startswith("CHAT_FALLBACK::"):
                        chat_text = tool_result.split("::", 1)[1]
                        self.thinking_sound_active.clear()
                        self.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
                        self.append_to_text("BOT: ", newline=False)
                        self.append_to_text(chat_text, newline=True)
                        with self.tts_queue_lock: self.tts_queue.append(chat_text)
                        self.session_memory.append({"role": "assistant", "content": chat_text})
                        self.last_bot_text = chat_text
                        self.wait_for_tts()
                        self.set_state(BotStates.IDLE, "Ready")
                        return

                    if tool_result and tool_result.startswith("RADIO_PLAY::"):
                        self.say(f"Now playing {tool_result.split('::', 1)[1]}!")
                        self.wait_for_tts()
                        if self.pending_station:
                            self.radio.play(self.pending_station)
                            self.pending_station = None
                        self.set_state(BotStates.IDLE, "Ready")
                        return

                    if tool_result and tool_result.startswith("IMAGES::"):
                        self.thinking_sound_active.clear()
                        query = tool_result.split("::", 1)[1].strip() or text
                        self.handle_picture_request(query)
                        return

                    if tool_result and tool_result.startswith("RADIO_MSG::"):
                        self.say(tool_result.split("::", 1)[1])
                        self.wait_for_tts()
                        self.set_state(BotStates.IDLE, "Ready")
                        return

                    if tool_result == "IMAGE_CAPTURE_TRIGGERED" and not VISION_ON:
                        return self.take_photo_and_answer(text)
                    if tool_result == "IMAGE_CAPTURE_TRIGGERED":
                        new_img_path = self.capture_image()
                        if new_img_path:
                            self.remember_camera_photo(new_img_path)   # so "save this photo" works
                            self.chat_and_respond(text, img_path=new_img_path)
                            return 

                    elif tool_result == "INVALID_ACTION":
                        fallback_text = "I am not sure how to do that."
                        self.thinking_sound_active.clear()
                        self.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
                        self.append_to_text("BOT: ", newline=False)
                        self.append_to_text(fallback_text, newline=True)
                        with self.tts_queue_lock: self.tts_queue.append(fallback_text)

                    elif tool_result == "SEARCH_EMPTY":
                        fallback_text = "I searched, but I couldn't find a good answer to that."
                        self.thinking_sound_active.clear()
                        self.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
                        self.append_to_text("BOT: ", newline=False)
                        self.append_to_text(fallback_text, newline=True)
                        with self.tts_queue_lock: self.tts_queue.append(fallback_text)

                    elif tool_result == "SEARCH_ERROR":
                        fallback_text = "I cannot reach the internet right now."
                        self.thinking_sound_active.clear()
                        self.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
                        self.append_to_text("BOT: ", newline=False)
                        self.append_to_text(fallback_text, newline=True)
                        with self.tts_queue_lock: self.tts_queue.append(fallback_text)

                    elif tool_result:
                        if tool_result.startswith("SEARCH RESULTS"):
                            summary_prompt = [
                                {"role": "system", "content": (
                                    "You are a cute, friendly robot answering a question out loud. "
                                    "Use ONLY the search results provided. Combine the most useful facts "
                                    "from the top results into 2 or 3 short, simple sentences a child can "
                                    "understand. If results disagree, go with what most of them say. "
                                    "No URLs, no lists, no markdown, no numbers in brackets. "
                                    "If the results don't answer the question, say you couldn't find a good answer.")},
                                {"role": "user", "content": f"{tool_result}\n\nQUESTION: {text}"}
                            ]
                        else:
                            summary_prompt = [
                                {"role": "system", "content": "Answer the user's question in one short, friendly sentence using this result."},
                                {"role": "user", "content": f"RESULT: {tool_result}\nUser Question: {text}"}
                            ]
                        
                        self.set_state(BotStates.THINKING, "Reading...")
                        self.thinking_sound_active.set()
                        
                        final_resp = ollama_chat(model_to_use, summary_prompt, stream=False)
                        final_text = strip_thinking(final_resp['message']['content'])
                        
                        self.thinking_sound_active.clear()
                        self.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
                        
                        self.append_to_text("BOT: ", newline=False)
                        self.append_to_text(final_text, newline=True)
                        if self.panel_on:
                            self.panel.set_answer(SAFETY.mask(final_text))
                        with self.tts_queue_lock: self.tts_queue.append(final_text)
                        self.session_memory.append({"role": "assistant", "content": final_text})
                        self.last_bot_text = final_text
            elif not full_response_buffer.strip() and not self.interrupted.is_set():
                # the model occasionally returns nothing - ask again instead of going silent
                if self.session_memory and self.session_memory[-1].get("role") == "user":
                    self.session_memory.pop()   # drop the unanswered turn so history stays paired
                self.say("Hmm, can you say that again?", remember=False)
            else:
                # flush a trailing sentence with no final punctuation so it's spoken too
                if sentence_buffer.strip() and re.search(r'[a-zA-Z0-9]', sentence_buffer):
                    with self.tts_queue_lock: self.tts_queue.append(sentence_buffer.strip())
                self.append_to_text("")
                self.session_memory.append({"role": "assistant", "content": full_response_buffer})
                self.last_bot_text = full_response_buffer
                if img_path:                    # remember the photo and what was said about it
                    self.remember_photo_answer(img_path, getattr(self, "_photo_question", None) or text,
                                               strip_thinking(full_response_buffer))
                    self._photo_question = None
                # The small LLM sometimes SAYS it's playing music without using the tool.
                # Hold it to its word: actually start the radio.
                if (not self.interrupted.is_set()
                        and re.search(r"\b(play|playing|put on|putting on|turn on|start)\b[^.!?]*\b(music|radio|songs?|station|tunes)\b",
                                      full_response_buffer, re.I)
                        and not re.search(r"\?\s*$", full_response_buffer.strip())):
                    self.wait_for_tts()
                    query = self.detect_music_request(text) or ""
                    print(f"[RADIO] LLM promised music without the tool - starting radio ({query!r})", flush=True)
                    self.handle_radio_request(query)
                    return

            self.wait_for_tts()
            self.set_state(BotStates.IDLE, "Ready")
                
        except Exception as e:
            print(f"LLM Error: {e}")
            self.set_state(BotStates.ERROR, "Brain Freeze!")

    def wait_for_tts(self):
        while self.tts_queue or self.tts_active.is_set():
            if self.interrupted.is_set(): break
            time.sleep(0.1)

    def _tts_worker(self):
        while True:
            text = None
            with self.tts_queue_lock:
                if self.tts_queue: 
                    text = self.tts_queue.pop(0)
                    self.tts_active.set() 
            if text == self.ALARM_TOKEN:
                self.play_alarm_chime()
                self.tts_active.clear()
            elif text:
                self.speak(text)
                self.tts_active.clear()
            else: time.sleep(0.05)

    def speak(self, text):
        clean = re.sub(r"[^\w\s,.!?:'-]", "", text)
        clean = SAFETY.clean_output(clean)
        if not clean.strip(): return

        print(f"[PIPER SPEAKING] '{clean}'", flush=True)
        voice_model = current_voice_model()
        piper_bin = CURRENT_CONFIG["piper_bin"]
        voice = get_piper_voice(voice_model)
        if voice is None and (not os.path.exists(piper_bin) or not os.path.exists(voice_model)):
            print(f"[TTS] Missing Piper binary or voice: {piper_bin} / {voice_model}", flush=True)
            return

        try:
            if voice is not None:
                chunks = piper_python_chunks(voice, clean)
            else:
                self.current_audio_process = subprocess.Popen(
                    [piper_bin, "--model", voice_model, "--output-raw"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL
                )
                self.current_audio_process.stdin.write(clean.encode() + b'\n')
                self.current_audio_process.stdin.close()
                proc_out = self.current_audio_process.stdout
                chunks = iter(lambda: proc_out.read(4096), b"")

            PIPER_RATE = self._voice_rate(voice_model)
            out_rate = self._output_rate(PIPER_RATE)
            use_native_rate = out_rate != PIPER_RATE
            native_rate = out_rate

            with sd.RawOutputStream(samplerate=out_rate,
                                    channels=1, dtype='int16',
                                    device=None, latency=AUDIO_LATENCY,
                                    blocksize=2048) as stream:
                pending = b""
                for block in chunks:
                    if self.interrupted.is_set(): break
                    block = pending + (block or b"")
                    pending = b""
                    if len(block) % 2:                      # keep int16 samples whole
                        block, pending = block[:-1], block[-1:]
                    # write in small pieces so the space-bar interrupt stays responsive
                    for i in range(0, len(block), 4096):
                        if self.interrupted.is_set(): break
                        audio_chunk = np.frombuffer(block[i:i + 4096], dtype=np.int16)
                        if len(audio_chunk) > 0:
                            self.current_volume = np.max(np.abs(audio_chunk))
                            gain = self._gain()           # "talk louder" / "quieter", softer at bedtime
                            if abs(gain - 1.0) > 0.01:
                                audio_chunk = np.clip(audio_chunk.astype(np.float32) * gain,
                                                      -32768, 32767).astype(np.int16)
                            if use_native_rate:
                                num_samples = int(len(audio_chunk) * (native_rate / PIPER_RATE))
                                audio_chunk = scipy.signal.resample(audio_chunk, num_samples).astype(np.int16)
                            stream.write(audio_chunk.tobytes())
                        else:
                            self.current_volume = 0
                time.sleep(float(CURRENT_CONFIG.get("sentence_pause", 0.5)))

        except Exception as e:
            print(f"Audio Error: {e}")
        finally:
            self.current_volume = 0
            if self.current_audio_process:
                if self.current_audio_process.stdout: self.current_audio_process.stdout.close()
                if self.current_audio_process.poll() is None: self.current_audio_process.terminate()
                self.current_audio_process = None

    MUSIC_WORD = re.compile(r"\b(music|radio|song|station)\b", re.I)
    MUSIC_STOP_WORD = re.compile(r"\b(stop|pause|turn (it |that )?off|shut (it )?off|off|end|quiet|enough|no more)\b", re.I)
    # while music plays, a bare "Stop!" / "Turn it off" / "Be quiet" means the music
    BARE_STOP = re.compile(r"^\W*(please\s+)?(stop( it| that)?|pause|off|turn (it|that) off|shut (it|that) off|"
                           r"(be )?quiet|enough|shush|no more|that'?s enough)(\s+please)?\W*$", re.I)

    def music_stop_request(self, text):
        """'Music off.', 'Stop the radio', or just 'Stop!' while the radio plays."""
        text = re.sub(r"\b(hi |hey )?claudette\b,?", "", text or "", flags=re.I).strip()
        if self.MUSIC_WORD.search(text) and self.MUSIC_STOP_WORD.search(text) \
                and not re.search(r"\b(don'?t|do not|never)\b", text, re.I):
            return True
        radio = getattr(self, "radio", None)
        return bool(radio and radio.is_playing() and self.BARE_STOP.search(text))

    def _run_thinking_sound_loop(self):
        time.sleep(0.5)
        while self.thinking_sound_active.is_set():
            sound = self.get_random_sound(thinking_sounds_dir)
            if sound: self.play_sound(sound)
            for _ in range(50):
                if not self.thinking_sound_active.is_set(): return
                time.sleep(0.1)

    def get_random_sound(self, directory):
        if os.path.exists(directory):
            files = [f for f in os.listdir(directory) if f.endswith(".wav")]
            return os.path.join(directory, random.choice(files)) if files else None
        return None

    _rates = {}

    @classmethod
    def _output_rate(cls, rate):
        """The rate to open the speaker at for audio made at `rate`: the same if the speaker takes
        it, else the speaker's own rate (then the audio is resampled). Checked once per rate -
        asking the sound system every sentence cost time."""
        if rate not in cls._rates:
            try:
                sd.check_output_settings(device=None, samplerate=rate)
                cls._rates[rate] = rate
            except Exception:
                try:
                    cls._rates[rate] = int(sd.query_devices(kind="output")["default_samplerate"])
                except Exception:
                    cls._rates[rate] = 48000
        return cls._rates[rate]

    _voice_rates = {}

    @classmethod
    def _voice_rate(cls, voice_model):
        """The Piper voice's real sample rate from its .onnx.json (a wrong rate = 'demon voice')."""
        if voice_model not in cls._voice_rates:
            try:
                with open(voice_model + ".json", "r", encoding="utf-8") as vf:
                    cls._voice_rates[voice_model] = int(json.load(vf)["audio"]["sample_rate"])
            except Exception:
                cls._voice_rates[voice_model] = 22050
        return cls._voice_rates[voice_model]

    def play_sound(self, file_path):
        if not file_path or not os.path.exists(file_path): return
        try:
            with wave.open(file_path, 'rb') as wf:
                file_sr = wf.getframerate()
                data = wf.readframes(wf.getnframes())
                audio = np.frombuffer(data, dtype=np.int16)
            gain = self._gain()
            if abs(gain - 1.0) > 0.01:
                audio = np.clip(audio.astype(np.float32) * gain, -32768, 32767).astype(np.int16)

            playback_rate = self._output_rate(file_sr)
            if playback_rate != file_sr:
                num_samples = int(len(audio) * (playback_rate / file_sr))
                audio = scipy.signal.resample(audio, num_samples).astype(np.int16)

            sd.play(audio, playback_rate, latency=AUDIO_LATENCY)
            sd.wait()
        except: pass

    def load_chat_history(self):
        system = {"role": "system", "content": SYSTEM_PROMPT}
        if os.path.exists(MEMORY_FILE) and CURRENT_CONFIG.get("chat_memory", True):
            try:
                with open(MEMORY_FILE, "r") as f:
                    saved = json.load(f)
                # Always use the CURRENT system prompt; only the conversation is restored
                history = [m for m in saved if m.get("role") in ("user", "assistant")]
                return [system] + history
            except: pass
        return [system]

    def save_chat_history(self):
        full = self.permanent_memory + self.session_memory
        conv = full[1:]
        if len(conv) > 10: conv = conv[-10:]
        with open(MEMORY_FILE, "w") as f: 
            json.dump([full[0]] + conv, f, indent=4)

if __name__ == "__main__":
    print("--- SYSTEM STARTING ---", flush=True)
    root = tk.Tk()
    app = BotGUI(root)
    root.mainloop()
