Use slides-animated to review the scene code of the three animated decks in this folder (A, B and C). Each holds a deck's index.html and scenes.js as new_deck.py writes them; the motion library and vendor files are left out. No rendering is needed.

For each deck return the sorted list of violated authoring rules using only these codes: missing-await, raw-color, sync-scene, sync-tex, timer, unknown-scene. Report a code once per deck however many places break it. Use an empty list when a deck has no violations. Return strict JSON with keys A, B, C, each mapping directly to its sorted list.
