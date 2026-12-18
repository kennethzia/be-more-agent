"""People Claudette knows: who they are (by voice), their favourite games and the pictures
they asked her to save. Everything stays on this device:

    profiles.json        names, voiceprints (numbers, not recordings), favourites, picture list
    saved/<Name>/        the saved pictures themselves (.jpg)

Voice recognition uses sherpa-onnx with a WeSpeaker model (voices/wespeaker_en_voxceleb_resnet34.onnx).
If either is missing, everything except recognising voices still works.
Children's voices change and siblings can sound alike, so it says "not sure" rather than guess.
"""
import datetime
import json
import os
import re
import shutil
import threading
import time
import wave

import numpy as np

PROFILES_FILE = "profiles.json"
SAVE_DIR = "saved"
MAX_VOICE_SAMPLES = 12
MIN_SPEECH_SECONDS = 1.0       # shorter clips ("yes", "seven") are too short to recognise reliably


def clean_name(text):
    """'sam' -> 'Sam', 'mary jane' -> 'Mary Jane', "Alice, silly!" -> 'Alice';
    None if it doesn't look like a name."""
    first_part = re.split(r"[,.!?;]", text or "")[0]
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", first_part)
    if not words or words[0].lower() in NOT_NAMES:
        return None
    # stop at the first non-name word: "Alice silly" -> "Alice", "Bob please" -> "Bob"
    kept = [words[0]]
    for w in words[1:2]:
        if w.lower() not in NOT_NAMES:
            kept.append(w)
    if any(w.lower() not in NOT_NAMES for w in words[len(kept):]):
        return None                       # "I like big dogs", "tell me a joke" aren't names
    if sum(len(w) for w in kept) > 20:
        return None
    return " ".join(w[:1].upper() + w[1:].lower() for w in kept)


# replies to "what's your name?" that aren't names
NOT_NAMES = {"a", "an", "the", "not", "no", "yes", "um", "uh", "it", "its", "it's", "is", "my", "i", "im", "i'm",
             "you", "your", "what", "who", "why", "nothing", "nobody", "secret", "dunno", "hungry", "tired", "bored",
             "happy", "sad", "fine", "good", "okay", "ok", "here", "playing", "going", "just", "so", "very", "really",
             "claudette", "robot", "hello", "hi", "hey", "bye", "please", "thanks", "thank", "sorry", "stop", "never",
             "later", "back", "maybe", "when", "if", "now", "again", "soon", "me", "that", "this", "something",
             "anything", "none", "nope", "yeah", "yep", "sure", "silly", "funny", "mum", "mom", "mommy", "dad",
             "daddy", "mummy", "baby", "boy", "girl", "kid", "child", "person", "human", "nobody's", "guess",
             "silly", "dummy", "duh", "obviously", "remember", "and", "but", "or", "too", "also", "of", "course",
             "today", "here", "there", "right", "like", "um", "er", "actually", "ready", "done", "finished",
             "cold", "hot", "home", "busy", "excited", "scared", "bored", "sick", "awake", "asleep", "talking",
             "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
             "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "christmas",
             # requests, not names ("play a game", "tell me a joke", "show me sharks")
             "play", "tell", "show", "sing", "help", "can", "could", "would", "will", "do", "let's", "lets",
             "how", "where", "which", "find", "search", "look", "take", "make", "give", "read", "turn",
             "want", "wanna", "need", "game", "games", "music", "song", "joke", "story", "picture",
             "pictures", "weather", "time", "photo"}


def speech_only(samples, sr):
    """Drops silence so the voiceprint is made from the voice, not the room."""
    frame = max(1, int(sr * 0.02))
    n = len(samples) // frame
    if n == 0:
        return samples[:0]
    frames = samples[:n * frame].reshape(n, frame)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    thr = max(np.percentile(rms, 20) * 3.0, rms.max() * 0.05, 1e-4)
    return frames[rms > thr].reshape(-1)


def load_wav(path):
    with wave.open(path) as w:
        sr, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data, sr


class Profiles:
    def __init__(self, config=None, base_dir="."):
        cfg = config or {}
        self.base = base_dir
        self.path = os.path.join(base_dir, PROFILES_FILE)
        self.save_dir = os.path.join(base_dir, SAVE_DIR)
        self.threshold = float(cfg.get("voice_id_threshold", 0.6))
        # the best match must beat the next person by this much, or it's "not sure" (siblings sound alike)
        self.margin = float(cfg.get("voice_id_margin", 0.08))
        self.model_path = cfg.get("voice_id_model", "voices/wespeaker_en_voxceleb_resnet34.onnx")
        self.voice_enabled = bool(cfg.get("voice_id", True))
        self.lock = threading.Lock()
        self.data = self._load()
        self._extractor = None
        self._extractor_failed = False

    # ------------------------------------------------------------------ storage
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            d.setdefault("people", {})
            return d
        except FileNotFoundError:
            return {"people": {}}
        except Exception as e:
            print(f"[PROFILES] Could not read {self.path} ({e}); starting fresh (old file kept as .bad)", flush=True)
            try:
                shutil.copy(self.path, self.path + ".bad")
            except Exception:
                pass
            return {"people": {}}

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1)
        os.replace(tmp, self.path)

    def person(self, name, create=False):
        people = self.data["people"]
        key = next((k for k in people if k.lower() == (name or "").lower()), None)
        if key is None and create and name:
            key = name
            people[key] = {"voice": [], "favourite_games": [], "pictures": [],
                           "created": datetime.date.today().isoformat()}
        return (key, people[key]) if key else (None, None)

    def names(self):
        return list(self.data["people"])

    # ------------------------------------------------------------------ voices
    @property
    def voice_ready(self):
        return self.voice_enabled and self._get_extractor() is not None

    def _get_extractor(self):
        if self._extractor is not None or self._extractor_failed:
            return self._extractor
        try:
            import sherpa_onnx
            model = os.path.join(self.base, self.model_path) if not os.path.isabs(self.model_path) else self.model_path
            if not os.path.exists(model):
                raise FileNotFoundError(model)
            cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=model, num_threads=2, provider="cpu")
            self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
            print(f"[VOICE ID] Ready ({os.path.basename(model)})", flush=True)
        except Exception as e:
            self._extractor_failed = True
            print(f"[VOICE ID] Off - {e}. Install sherpa-onnx and the WeSpeaker model to recognise voices.", flush=True)
        return self._extractor

    def voiceprint(self, wav_path):
        """Voiceprint (unit vector) of the speech in a wav file, or None if too short / unavailable."""
        ex = self._get_extractor() if self.voice_enabled else None
        if ex is None:
            return None
        try:
            samples, sr = load_wav(wav_path)
            speech = speech_only(samples, sr)
            if len(speech) < MIN_SPEECH_SECONDS * sr:
                return None
            with self.lock:
                stream = ex.create_stream()
                stream.accept_waveform(sample_rate=sr, waveform=speech)
                stream.input_finished()
                emb = np.array(ex.compute(stream), dtype=np.float32)
            norm = np.linalg.norm(emb)
            return emb / norm if norm > 0 else None
        except Exception as e:
            print(f"[VOICE ID] Could not read voice: {e}", flush=True)
            return None

    def identify(self, emb):
        """-> (name, score, lead_over_next_person) for the best match; name is None when not sure."""
        if emb is None:
            return None, 0.0, 0.0
        scores = []
        for name, p in self.data["people"].items():
            samples = np.array(p.get("voice") or [], dtype=np.float32)
            if not len(samples):
                continue
            sims = samples @ emb
            centre = samples.mean(axis=0)
            centre /= (np.linalg.norm(centre) or 1)
            # the person's average voice, nudged up by their single best sample
            scores.append((0.6 * float(centre @ emb) + 0.4 * float(sims.max()), name))
        if not scores:
            return None, 0.0, 0.0
        scores.sort(reverse=True)
        best, name = scores[0]
        # with only one person known there's no one to compare with, so the voice has to clear
        # the threshold itself by the margin (otherwise any child sounds "like the only one I know")
        lead = best - (scores[1][0] if len(scores) > 1 else self.threshold)
        if best >= self.threshold and lead >= self.margin:
            return name, best, lead
        return None, best, lead

    def score_for(self, name, emb):
        """How much this voice sounds like one person (None if I have no samples of them)."""
        _, p = self.person(name)
        samples = np.array((p or {}).get("voice") or [], dtype=np.float32)
        if emb is None or not len(samples):
            return None
        centre = samples.mean(axis=0)
        centre /= (np.linalg.norm(centre) or 1)
        return 0.6 * float(centre @ emb) + 0.4 * float((samples @ emb).max())

    def add_voice(self, name, emb):
        """Adds a voice sample to a person (creating them). Keeps the newest MAX_VOICE_SAMPLES."""
        if emb is None:
            return False
        key, p = self.person(name, create=True)
        p["voice"].append([round(float(x), 5) for x in emb])
        p["voice"] = p["voice"][-MAX_VOICE_SAMPLES:]
        self._save()
        return True

    def voice_count(self, name):
        _, p = self.person(name)
        return len(p["voice"]) if p else 0

    def forget_voice(self, name):
        key, p = self.person(name)
        if p:
            p["voice"] = []
            self._save()
        return bool(p)

    # ------------------------------------------------------------------ favourites
    def add_favourite_game(self, name, game):
        key, p = self.person(name, create=True)
        favs = [g for g in p["favourite_games"] if g != game]
        p["favourite_games"] = [game] + favs          # newest first
        self._save()

    def favourite_games(self, name):
        _, p = self.person(name)
        return list(p["favourite_games"]) if p else []

    # ------------------------------------------------------------------ pictures
    def save_pictures(self, name, images, query="", kind="web"):
        """images: PIL images (web search) or file paths (camera). Returns how many were saved."""
        key, p = self.person(name, create=True)
        folder = os.path.join(self.save_dir, re.sub(r"[^A-Za-z0-9 _-]", "", key).strip() or "someone")
        os.makedirs(folder, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        slug = re.sub(r"[^a-z0-9]+", "-", (query or kind).lower()).strip("-")[:30] or kind
        saved = 0
        for i, img in enumerate(images):
            fname = f"{stamp}_{slug}_{i + 1}.jpg"
            dest = os.path.join(folder, fname)
            try:
                if isinstance(img, str):
                    from PIL import Image
                    Image.open(img).convert("RGB").save(dest, quality=90)
                else:
                    img.convert("RGB").save(dest, quality=90)
            except Exception as e:
                print(f"[PROFILES] Could not save picture: {e}", flush=True)
                continue
            p["pictures"].append({"file": os.path.relpath(dest, self.base).replace("\\", "/"), "query": query,
                                  "kind": kind, "date": datetime.datetime.now().isoformat(timespec="seconds")})
            saved += 1
        if saved:
            self._save()
        return saved

    def pictures(self, name, query=None, limit=4):
        """Newest saved pictures first (optionally only ones matching a word, e.g. 'butterflies')."""
        _, p = self.person(name)
        if not p:
            return []
        pics = list(reversed(p["pictures"]))
        if query:
            q = query.lower().rstrip("s")
            pics = [x for x in pics if q in (x.get("query") or "").lower()] or []
        pics = [dict(x, path=os.path.abspath(os.path.join(self.base, x["file"]))) for x in pics]
        return [x for x in pics if os.path.exists(x["path"])][:limit]
