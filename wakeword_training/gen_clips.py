"""Generate synthetic wake-word training clips with Piper (local, offline).

Positive = "Hi Claudette" spoken by hundreds of different voices/speeds.
Negative = sound-alike phrases + everyday sentences (teaches it what NOT to fire on).

Usage:  .\\venv\\Scripts\\python.exe wakeword_training\\gen_clips.py [n_pos] [n_neg]
Other wake phrase:  $env:WAKE_WORD = "hey_claudette"  first (clips go to clips_hey_claudette/)
"""
import json, os, random, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PIPER = os.path.join(ROOT, "piper", "piper.exe" if os.name == "nt" else "piper")
VOICES = [  # (model path, number of speakers)
    (os.path.join(HERE, "data", "en_US-libritts_r-medium.onnx"), 904),
    (os.path.join(ROOT, "piper", "en_GB-semaine-medium.onnx"), 4),
]
N_POS = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
N_NEG = int(sys.argv[2]) if len(sys.argv) > 2 else 3000

# Two spellings cover both common pronunciations: "claw-DET" and French "kloh-DET"
POSITIVE = ["Hi Claudette.", "Hi, Claudette!", "Hi Claudette", "Hi, Claudette.", "Hi Claudette?",
            "Hi Clodette.", "Hi, Clodette!", "Hi Clawdette.", "Hi, Claudette, ", "hi claudette"]

ADVERSARIAL = [
    "Hi Claude.", "Hi Colette.", "Hi Paulette.", "Hi Claudia.", "Hi Claudine.", "Hi Odette.",
    "Hi Annette.", "Hi Bridget.", "Hi Juliette.", "Hi Nicolette.", "Hi Claire.", "Hi Clyde.",
    "Hey Cloud.", "Hi cloud.", "I clawed it.", "Hi, cloud debt.", "Hi Claus.", "Hi Clara.",
    "Hi there.", "Hi.", "Hello.", "Hey you.", "Hi, how are you?", "Hi Kate.", "Hi Dad.",
    "Claude it.", "A closet.", "Cassette.", "Corvette.", "Roulette.", "Omelette.", "Kitchenette.",
    "Hi Claudio.", "Hi Laurette.", "Hi Lynette.", "Hi Georgette.", "Hi Colin.", "My closet.",
    "Hi Claude, yes.", "Hey Claudia.", "Bye Claudette.", "Hi Paul, let's go.", "I'll call debt.",
]
SENTENCES = [
    "What's the weather like today?", "Can you turn the lights off?", "I need to buy some milk.",
    "Let's watch a movie tonight.", "The meeting starts at three o'clock.", "Where did I leave my keys?",
    "That was a really good dinner.", "Please close the door behind you.", "I think it's going to rain.",
    "Did you feed the cat this morning?", "My phone battery is almost dead.", "Turn up the music a little.",
    "How was your day at work?", "We should go for a walk later.", "The coffee is still too hot.",
    "I can't find the remote anywhere.", "Call me back when you get this.", "This song is stuck in my head.",
    "Let me check my calendar.", "The kids are playing outside.", "Are we out of bread again?",
    "Can you send me that file?", "It's freezing in here.", "I'll be home in twenty minutes.",
    "Grab a jacket, it's cold.", "The game starts at eight.", "Don't forget your lunch.",
    "Who wants pizza tonight?", "I'm going to take a shower.", "That's a great idea.",
    "Can you hear me okay?", "Hang on a second.", "Okay, sounds good.", "Thank you so much.",
    "I'll do it tomorrow.", "Look at that dog!", "What time is the train?", "Hey, what's up?",
    "Good morning everyone.", "See you later.", "Hold on, let me think.", "Pass me the salt please.",
    "The printer is jammed again.", "I love this weather.", "Let's get started.", "Is anyone home?",
    "Hi Mom, how are you?", "Hey there, buddy.", "Hello, nice to meet you.", "Hi, I'm back.",
]

WORD = os.environ.get("WAKE_WORD", "hi_claudette")
SUFFIX = "" if WORD == "hi_claudette" else "_" + WORD
if WORD == "hey_claudette":
    POSITIVE = ["Hey Claudette.", "Hey, Claudette!", "Hey Claudette", "Hey, Claudette.", "Hey Claudette?",
                "Hey Clodette.", "Hey, Clodette!", "Hey Clawdette.", "Hey, Claudette, ", "hey claudette",
                "Hay Claudette.", "Heyy Claudette!"]
    ADVERSARIAL = [a.replace("Hi ", "Hey ") for a in ADVERSARIAL if "Claudette" not in a] + [
        "Hey Claude.", "Hey Colette.", "Hey Paulette.", "Hey Claudia.", "Hey Odette.", "Hey Juliette.",
        "Hey Clyde.", "Hey there.", "Hey.", "Hey, cloud debt.", "Okay, Claude.", "Hey, Claude, yes.",
        "Bye Claudette.", "Hey, Kate.", "Hey Dad.", "Hey, let's go.", "Hey, it's a cassette.", "Okay, let's go."]
elif WORD != "hi_claudette":
    sys.exit(f"No phrases for WAKE_WORD={WORD}: add them in gen_clips.py")


def jobs(texts, n, outdir, prefix):
    os.makedirs(outdir, exist_ok=True)
    out = []
    for i in range(n):
        path = os.path.join(outdir, f"{prefix}_{i:05d}.wav")
        if os.path.exists(path):
            continue
        model, nspk = random.choice(VOICES) if random.random() < 0.15 else VOICES[0]
        out.append((model, {"text": random.choice(texts), "speaker_id": random.randrange(nspk),
                            "output_file": path}))
    return out

def run_batch(model, lines, length_scale, noise, noise_w):
    cmd = [PIPER, "--model", model, "--json-input", "--length_scale", str(length_scale),
           "--noise_scale", str(noise), "--noise_w", str(noise_w), "--quiet"]
    payload = "\n".join(json.dumps(l) for l in lines) + "\n"
    subprocess.run(cmd, input=payload.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def main():
    random.seed(1234)
    all_jobs = (jobs(POSITIVE, N_POS, os.path.join(HERE, "clips" + SUFFIX, "positive"), "pos")
                + jobs(ADVERSARIAL * 2 + SENTENCES, N_NEG, os.path.join(HERE, "clips" + SUFFIX, "negative"), "neg"))
    random.shuffle(all_jobs)
    # Group into batches per (model, speed/noise setting) so each Piper process loads once
    batches = {}
    for model, line in all_jobs:
        key = (model, random.choice([0.8, 0.9, 1.0, 1.1, 1.25]),
               random.choice([0.5, 0.667, 0.8]), random.choice([0.6, 0.8, 1.0]))
        batches.setdefault(key, []).append(line)
    work = []
    for key, lines in batches.items():
        for i in range(0, len(lines), 200):
            work.append((key, lines[i:i + 200]))
    print(f"Generating {len(all_jobs)} clips in {len(work)} Piper batches...", flush=True)
    done = 0
    with ThreadPoolExecutor(max_workers=max(2, (os.cpu_count() or 4) // 2)) as ex:
        for _ in ex.map(lambda w: run_batch(w[0][0], w[1], *w[0][1:]), work):
            done += 1
            if done % 5 == 0 or done == len(work):
                print(f"  {done}/{len(work)} batches", flush=True)
    for kind in ("positive", "negative"):
        d = os.path.join(HERE, "clips" + SUFFIX, kind)
        print(f"{kind}: {len(os.listdir(d))} clips")

if __name__ == "__main__":
    main()
