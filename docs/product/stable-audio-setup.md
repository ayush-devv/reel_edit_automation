# Stable Audio 3 Small-SFX: the steps only the owner can do

This is the sound-effects generator chosen in `research_notes/free-alternatives/audio-generation.md`. It's free for commercial use while revenue is under $1M a year, under the Stability AI Community License. Getting it needs three account steps in your name:

1. **Hugging Face.** Create or log in to an account at huggingface.co. Open the model page, `stabilityai/stable-audio-3-small-sfx`, and accept the licence terms shown there. The weights are gated until you do.
2. **Access token.** Hugging Face → Settings → Access Tokens → create a **read** token. Don't paste it into any chat. Run this in your own terminal instead:
   `~/.cache/reel/generators/chatterbox/.venv/bin/hf auth login`
   It asks for the token, and stores it on this Mac only.
3. **Stability registration.** Register commercial use under the Community License at **https://stability.ai/community-license** (the address the licence itself gives). Note the date. The licence also asks you to show **"Powered by Stability AI"** on your website or product.

Then tell Claude "Stable Audio is set up". It will:
- download the weights at a pinned commit and check their hashes;
- add the licence row to `assets/licenses/registry.yaml`, including the registration date and the attribution rule;
- run the sound-effects listening set, so you can vote in Reel Studio → Quality lab → Listening test.

**About 3.5 GB to download.** It should run on this Mac. The model card reports about 1 s per 10 s clip on Apple silicon (M1), but that's unverified here.
