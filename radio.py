"""Internet radio for Be More Agent, using the free Radio Browser API (radio-browser.info).

- Cross-platform (Windows + Raspberry Pi): streams are decoded with PyAV, played with sounddevice.
- Safety modes (Radio Browser has NO content rating / "radio edit" flag, so we filter ourselves):
    "kids"  : only stations tagged for kids/children/family, instrumental genres
              (classical, jazz, lullaby, piano, ambient...) or family genres (Broadway, Disney,
              Christmas, big band, celtic, gospel, choirs) - no pop/rap/rock, nothing explicit.
    "clean" : any station, minus ones whose name/tags mention explicit/uncensored/adult content.
              Reduces risk but CANNOT guarantee clean lyrics.
    "off"   : no filtering.
- radio_favorites.json: your own hand-picked stations; always allowed in every mode.
- radio_stations.json: built-in hand-checked stations (also always allowed); the ones marked
  "menu": true (plus your favourites) are shown as tiles when a child says "radio" / "play music".
- Ducking: volume drops automatically while the robot listens or talks.
"""
import json, os, random, re, socket, threading, time, urllib.parse, urllib.request

import numpy as np
import sounddevice as sd

USER_AGENT = "BeMoreAgent/1.0"
FAVORITES_FILE = "radio_favorites.json"
STATIONS_FILE = "radio_stations.json"     # hand-checked stations; "menu": true ones are on the screen menu

KID_TAGS = {"kids", "children", "family", "disney", "lullaby", "lullabies", "nursery",
            "kinder", "kinderlieder", "cartoon", "cartoons", "kids music", "children's music"}
INSTRUMENTAL_TAGS = {"classical", "jazz", "smooth jazz", "piano", "ambient", "instrumental",
                     "lullaby", "baroque", "orchestra", "opera", "lounge", "chillout", "relaxation",
                     "meditation", "nature", "nature sounds", "study", "lofi", "lo-fi",
                     "soundtrack", "film music", "movie soundtracks", "christmas", "new age", "sleep"}
# Family music with words that are almost always fine for kids: musicals, Disney, Christmas, swing,
# folk/celtic, gospel and choirs. Allowed in kids mode like instrumental music (not when a station
# also carries one of the LYRIC_TAGS below).
FAMILY_TAGS = {"broadway", "musicals", "musical", "showtunes", "show tunes", "musical theater",
               "musical theatre", "disney", "christmas music", "big band", "1930",
               "1940", "1940s", "1950", "celtic", "irish folk", "irish traditional", "bluegrass",
               "bluegrass gospel", "gospel", "southern gospel", "hymns", "choral", "choir", "a cappella",
               "children's music", "childrens music", "sing along", "singalong", "nursery rhymes",
               "barbershop", "marching band", "polka", "world music"}
SAFE_TAGS = KID_TAGS | INSTRUMENTAL_TAGS | FAMILY_TAGS
# Genres with lyrics we can't vouch for. In kids mode a station carrying any of these is
# NOT treated as instrumental, even if it also tags itself "chillout"/"ambient" (tag spam).
LYRIC_TAGS = {"pop", "dance", "dance pop", "club", "club dance", "hip hop", "hiphop", "hip-hop", "rap",
              "rock", "r&b", "rnb", "charts", "top 40", "top40", "top 100", "hits", "urban", "metal",
              "punk", "dj", "dj sets", "edm", "house", "techno", "trap", "reggaeton", "drill", "grime",
              "dancehall", "electro", "mashup", "party", "rap hiphop rnb"}
ENGLISH_COUNTRIES = {"US", "GB", "CA", "AU", "IE", "NZ"}
MAX_TAGS_KIDS = 12   # stations stuffing dozens of tags are usually spam / DJ mix streams
BLOCK_RE = re.compile(r"explicit|uncensored|uncut|adult|xxx|porn|sex|erotic|nsfw|18\+|"
                      r"dirty|nude|strip|hentai|fetish|420|weed|cannabis|drugs", re.I)
GENERIC_WORDS = {"music", "radio", "station", "some", "something", "play", "song", "songs",
                 "please", "the", "a", "an", "me", "for", "of", "to", "on", "any", "good", "nice"}


FALLBACK_SERVERS = ["https://de1.api.radio-browser.info", "https://de2.api.radio-browser.info",
                    "https://fi1.api.radio-browser.info"]
API_TIMEOUT = 4          # seconds per HTTP request
SEARCH_BUDGET = 8        # max seconds for the whole station lookup
OPEN_TIMEOUT = 8         # seconds to connect to a stream
READ_TIMEOUT = 8         # seconds a stream may stall before we give up on it


def _api_servers():
    """Radio Browser asks clients to pick a mirror from the all.api DNS record.
    Reverse-DNS can be very slow on some networks, so the whole lookup is capped at 3 s."""
    result = []
    def resolve():
        try:
            ips = {ai[4][0] for ai in socket.getaddrinfo("all.api.radio-browser.info", 443, proto=socket.IPPROTO_TCP)}
            for ip in ips:
                try:
                    result.append(f"https://{socket.gethostbyaddr(ip)[0]}")
                except Exception:
                    pass
        except Exception:
            pass
    t = threading.Thread(target=resolve, daemon=True)
    t.start(); t.join(3)
    servers = [s for s in list(result) if s.endswith("radio-browser.info")]
    random.shuffle(servers)
    return servers + [s for s in FALLBACK_SERVERS if s not in servers]


class RadioPlayer:
    def __init__(self, mode="kids", language="english", volume=0.6, duck_volume=0.12, output_device=None):
        self.mode = mode if mode in ("kids", "clean", "off") else "kids"
        self.language = (language or "").lower()
        self.volume = float(volume)
        self.duck_volume = float(duck_volume)
        self.output_device = output_device
        self.ducked = False
        self.current = None              # station dict currently playing
        self._stop = threading.Event()
        self._thread = None
        self._servers = None
        self.on_failed = None            # callback(station_name) when nothing could be played
        self.audio_started = False       # True once sound is actually coming out

    # ------------------------------------------------------------------ API
    def _get(self, path, params=None, deadline=None):
        if self._servers is None:
            self._servers = _api_servers()
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        last = None
        for server in self._servers[:3]:
            remaining = API_TIMEOUT if deadline is None else min(API_TIMEOUT, deadline - time.time())
            if remaining <= 0.3:
                break
            try:
                req = urllib.request.Request(server + path + query, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=remaining) as r:
                    data = json.load(r)
                # remember the server that answered so later calls try it first
                self._servers.remove(server); self._servers.insert(0, server)
                return data
            except Exception as e:
                last = e
        raise RuntimeError(f"Radio Browser unreachable: {last}")

    def _search(self, deadline=None, **params):
        base = {"hidebroken": "true", "order": "clickcount", "reverse": "true", "limit": 60}
        base.update(params)
        try:
            return self._get("/json/stations/search", base, deadline=deadline)
        except Exception as e:
            print(f"[RADIO] search failed: {e}", flush=True)
            return None                      # None = service problem (vs [] = no matches)

    # ------------------------------------------------------------------ safety
    @staticmethod
    def _tags(st):
        return {t.strip().lower() for t in (st.get("tags") or "").split(",") if t.strip()}

    @staticmethod
    def _spammy(st):
        name = (st.get("name") or "").strip()
        return len(RadioPlayer._tags(st)) > MAX_TAGS_KIDS or not name[:1].isalnum()

    def _allowed(self, st):
        text = f"{st.get('name', '')} {st.get('tags', '')}"
        if self.mode in ("kids", "clean") and BLOCK_RE.search(text):
            return False
        if self.mode == "kids":
            tags = self._tags(st)
            if self._spammy(st):
                return False
            is_kids = bool(tags & KID_TAGS)
            is_instrumental = bool(tags & (INSTRUMENTAL_TAGS | FAMILY_TAGS)) and not (tags & LYRIC_TAGS)
            return is_kids or is_instrumental
        return True

    def _language_ok(self, st):
        if not self.language or self.language in ("any", "all"):
            return True
        lang = (st.get("language") or "").lower()
        codes = (st.get("languagecodes") or "").lower()
        return self.language in lang or self.language[:2] in codes.split(",")

    @staticmethod
    def _read_list(path):
        if not os.path.exists(path):
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                return [s for s in json.load(f) if s.get("url") and s.get("name")]
        except Exception as e:
            print(f"[RADIO] could not read {path}: {e}", flush=True)
            return []

    def _favorites(self):
        """Your own favourites first, then the built-in hand-checked stations. Always allowed."""
        return self._read_list(FAVORITES_FILE) + self._read_list(STATIONS_FILE)

    def menu(self):
        """Stations for the on-screen radio menu: [{'name', 'tagline', 'url', ...}]."""
        favs = self._read_list(FAVORITES_FILE)
        built_in = [s for s in self._read_list(STATIONS_FILE) if s.get("menu")]
        names = {s["name"].lower() for s in built_in}
        extra = [dict(f, tagline=f.get("tagline", "One of your favourites")) for f in favs
                 if f["name"].lower() not in names and f.get("menu", True)]
        return built_in + extra

    @staticmethod
    def as_station(entry, alternates=()):
        """A stations-list entry -> the dict play() takes."""
        return {"name": entry["name"], "url_resolved": entry["url"], "stationuuid": None,
                "_alternates": [{"name": a["name"], "url_resolved": a["url"], "stationuuid": None}
                                for a in alternates if a is not entry][:3]}

    # ------------------------------------------------------------------ choose
    def find_station(self, query):
        """Returns (station, None) or (None, spoken_reason)."""
        q = (query or "").lower().strip()
        words = [w for w in re.findall(r"[a-z0-9'+&-]+", q) if w not in GENERIC_WORDS]
        phrase = " ".join(words)

        # 1) your own favourites win when the request matches their name or one of their tags
        #    ("kids radio" -> Fun Kids, instead of whatever random station tags itself "children")
        favs = self._favorites()
        for fav in favs:
            fav_tags = {t.lower() for t in fav.get("tags", [])}
            if (phrase and (phrase in fav.get("name", "").lower() or phrase in fav_tags)) \
                    or (words and set(words) <= fav_tags):
                same_kind = [f for f in favs if fav_tags & {t.lower() for t in f.get("tags", [])}]
                return self.as_station(fav, same_kind), None

        # Refuse obviously unsafe requests before searching
        if self.mode in ("kids", "clean") and BLOCK_RE.search(q):
            return None, "Sorry, I can't play that one."
        if self.mode == "kids" and not (set(words) & KID_TAGS):
            asked = set(words) | {phrase} | {" ".join(words[i:i + 2]) for i in range(len(words) - 1)}
            if asked & LYRIC_TAGS:
                return None, ("That one isn't for kids. Try Disney songs, Broadway, movie music, "
                              "classical, or say radio to see all my stations!")

        if not phrase:   # "play some music"
            phrase = "kids" if self.mode == "kids" else "top 40"

        candidates, seen = [], set()
        def add(results):
            for st in results:
                if st.get("stationuuid") not in seen and st.get("lastcheckok") == 1 and st.get("url_resolved"):
                    seen.add(st["stationuuid"]); candidates.append(st)
        # run the searches in parallel under one overall time budget (never "hangs")
        from concurrent.futures import ThreadPoolExecutor, wait
        deadline = time.time() + SEARCH_BUDGET
        searches = [dict(tag=phrase)] + [dict(tag=w, limit=30) for w in words if w != phrase][:3] \
                   + [dict(name=phrase, limit=30)]
        pool_ex = ThreadPoolExecutor(max_workers=len(searches))
        futures = [pool_ex.submit(self._search, deadline=deadline, **p) for p in searches]
        done, _ = wait(futures, timeout=SEARCH_BUDGET + 0.5)
        pool_ex.shutdown(wait=False)
        answered = False
        for f in futures:
            if f in done and not f.exception() and f.result() is not None:
                answered = True
                add(f.result())
        if not answered:
            return None, "The radio service isn't answering right now. Try again in a bit."
        if self.mode == "kids" and not any(self._allowed(s) for s in candidates):
            # e.g. "play pop" in kids mode: offer kid-safe stations instead of refusing outright
            return None, ("I couldn't find a kids station for that. Say radio to see all my stations!")

        allowed = [s for s in candidates if self._allowed(s)]
        if not allowed:
            return None, f"I couldn't find a safe station for {query}."
        in_lang = [s for s in allowed if self._language_ok(s)]
        pool = in_lang or allowed

        english = self.language.startswith("en")
        def rank(st):
            score = 2 if phrase in st.get("name", "").lower() else 0
            score += 1 if phrase in self._tags(st) else 0
            score += 1 if english and st.get("countrycode") in ENGLISH_COUNTRIES else 0
            score -= 2 if self._spammy(st) else 0
            return (score, (st.get("bitrate") or 0) > 0, st.get("clickcount", 0) + st.get("votes", 0))
        pool.sort(key=rank, reverse=True)
        best = dict(pool[0])
        best["_alternates"] = pool[1:4]      # tried in order if the first stream won't play
        return best, None

    # ------------------------------------------------------------------ playback
    def play(self, station):
        self.stop()
        self.current = station
        self.audio_started = False
        self._stop = threading.Event()        # fresh event: an old stuck thread keeps its own
        stations = [station] + list(station.get("_alternates") or [])
        self._thread = threading.Thread(target=self._run, args=(stations, self._stop), daemon=True)
        self._thread.start()

    def _count_click(self, uuid):
        try:
            self._get(f"/json/url/{uuid}")   # API etiquette: counts the play for popularity ranking
        except Exception:
            pass

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            # never block the robot for long: a stream stuck in a network read exits on its own
            # once READ_TIMEOUT passes, and it checks its (now set) stop event before playing more
            self._thread.join(timeout=1.5)
        self._thread = None
        self.current = None

    def is_playing(self):
        return bool(self._thread and self._thread.is_alive())

    def set_ducked(self, ducked):
        self.ducked = bool(ducked)

    def change_volume(self, delta):
        self.volume = float(np.clip(self.volume + delta, 0.05, 1.0))
        return self.volume

    def _run(self, stations, stop):
        """Tries each station in turn until one actually produces sound."""
        try:
            out_rate = int(sd.query_devices(self.output_device, kind="output")["default_samplerate"])
        except Exception:
            out_rate = 48000
        played_any = False
        for i, station in enumerate(stations):
            if stop.is_set():
                break
            if i > 0:
                print(f"[RADIO] Trying another station...", flush=True)
            self.current = station
            if self._play_one(station, out_rate, stop):
                played_any = True
                break
        if not played_any and not stop.is_set():
            print("[RADIO] No station could be played.", flush=True)
            if self.on_failed:
                try:
                    self.on_failed(stations[0].get("name", "the radio"))
                except Exception:
                    pass
        print("[RADIO] Stopped.", flush=True)

    def _play_one(self, station, out_rate, stop):
        """Plays one station. Returns True if sound came out (even if it later dropped)."""
        import av
        url = station["url_resolved"]
        name = station.get("name", "").strip()
        print(f"[RADIO] Connecting to '{name}' -> {url}", flush=True)
        if station.get("stationuuid"):
            threading.Thread(target=self._count_click, args=(station["stationuuid"],), daemon=True).start()
        got_audio = False
        drops = 0
        current_gain = 0.0
        while not stop.is_set() and drops < 4:
            container = None
            try:
                t0 = time.time()
                container = av.open(url, timeout=(OPEN_TIMEOUT, READ_TIMEOUT),
                                    options={"user_agent": USER_AGENT})
                astream = container.streams.audio[0]
                resampler = av.AudioResampler(format="s16", layout="stereo", rate=out_rate)
                with sd.OutputStream(samplerate=out_rate, channels=2, dtype="int16",
                                     # seconds, not "high": that is only ~35 ms through PulseAudio
                                     # and crackles (agent.py AUDIO_LATENCY)
                                     device=self.output_device, latency=0.5) as out:
                    for frame in container.decode(astream):
                        if stop.is_set():
                            break
                        for f in resampler.resample(frame):
                            pcm = f.to_ndarray().reshape(-1, 2).astype(np.float32)
                            target = self.duck_volume if self.ducked else self.volume
                            # smooth gain changes over one chunk to avoid clicks
                            gains = np.linspace(current_gain, target, len(pcm), dtype=np.float32)[:, None]
                            current_gain = target
                            out.write(np.clip(pcm * gains, -32768, 32767).astype(np.int16))
                            if not got_audio:
                                got_audio = self.audio_started = True
                                print(f"[RADIO] Audio playing ({time.time() - t0:.1f}s to start)", flush=True)
                if not stop.is_set():
                    raise RuntimeError("stream ended")
            except Exception as e:
                if stop.is_set():
                    break
                if not got_audio:
                    print(f"[RADIO] '{name}' would not play: {e}", flush=True)
                    return False                 # move on to the next station
                drops += 1
                print(f"[RADIO] stream dropped ({drops}/4): {e} - reconnecting", flush=True)
                time.sleep(1.5)
            finally:
                if container is not None:
                    try:
                        container.close()
                    except Exception:
                        pass
        return got_audio
