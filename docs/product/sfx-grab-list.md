# Sound effects to grab by hand (about 1 hour)

The library has clean but game-like sounds. These 42 picks give it real, mastered recordings for reels. Download each one **by hand** from the site; the licences allow that for client videos, while bots and mass downloading are banned.

## Where to save them

Make this folder layout in Downloads. The first folder is the site, the second is the category:

```
~/Downloads/reel-sfx/
  pixabay/whoosh/…   pixabay/riser/…   mixkit/hit/…   mixkit/ding/…
```

Category folder names must be one of: `whoosh riser hit boom swipe pop click ding cash glitch camera typing whistle horn crowd drum`.

Keep the downloaded file name. It contains the site's item number, which records where each sound came from. Then tell Claude "sounds are in", or run:

```
reel add-picked ~/Downloads/reel-sfx
```

Each file is converted to WAV, recorded with its site's licence, and added to the library the editor picks from.

## Where to search

- **Pixabay:** https://pixabay.com/sound-effects/ (search box)
- **Mixkit:** https://mixkit.co/free-sound-effects/ (search box, or the Transition, Technology and Human categories)

## What to pick

| Category | How many | Search for | Pick one that… |
|---|---|---|---|
| whoosh | 6 | "whoosh transition", "swoosh", "air whoosh", "fast swish" | Has 2 fast, 2 soft and airy, 2 deep and heavy; under 1.5 s |
| riser | 3 | "riser", "cinematic riser", "reverse cymbal" | Is 2–4 s and ends clean, not fading into a long tail |
| hit | 4 | "impact", "cinematic hit", "punch", "thud" | Is punchy with the hit at the very start |
| boom | 2 | "sub drop", "boom", "bass drop" | Is deep, 1–2 s |
| swipe | 2 | "swipe", "ui swipe", "page turn" | Is short, under 0.6 s |
| pop | 3 | "pop", "bubble pop", "mouth pop" | Is tiny and crisp |
| click | 2 | "mouse click", "ui click", "tap" | Is a single click |
| ding | 3 | "notification", "success chime", "bell ding" | Is bright and short |
| cash | 2 | "cash register", "coins" | Is clear, under 1.5 s |
| glitch | 3 | "glitch", "digital glitch", "static" | Is short, under 1 s |
| camera | 1 | "camera shutter" | Is one shutter, no winding |
| typing | 2 | "keyboard typing", "typewriter" | Is 1–3 s of steady typing |
| whistle | 1 | "pressure cooker whistle" | Sounds like a real cooker |
| horn | 2 | "auto rickshaw horn", "bike horn", "car horn short" | Is a short honk |
| crowd | 3 | "crowd cheer", "applause short", "audience laugh" | Is 1–3 s |
| drum | 3 | "dhol", "tabla", "drum hit" | Is a single hit or short flourish |

**Skip any file that:**
- is longer than 6 seconds (or trim it first in QuickTime: Edit → Trim);
- has music under the sound effect;
- is marked as registered with Content ID or another rights service.

Don't stockpile: pick what you'd actually use. Around 40 is plenty.

## Rules the library enforces

- **Pixabay:** free for client videos, no credit needed. No political use. The raw file is never handed to a client on its own.
- **Mixkit:** free for client videos, no credit needed. Never registered on Content ID. The raw file is never handed over. Never used to train any AI (Envato's policy), so no AI features are computed on these files.
- The audio stays on this Mac. Only the index (name, timing, licence) is committed to git.
