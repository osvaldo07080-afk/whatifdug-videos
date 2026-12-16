# What If Dug video generator

Makes new videos in the same style as the originals: 1080x1920, 30 fps, about
35–50 seconds long, with a voiceover, word-by-word captions (one keyword in
yellow), background music, and illustrated scenes starring Dug, the pixel
character in the yellow hard hat.

```
bash generator/setup.sh                                   # once per machine
python3 generator/render.py generator/scripts/day159.json day159.mp4
```

Each video is a JSON script in `generator/scripts/dayNNN.json`. The rendered
file goes in the repository root as `dayNNN.mp4`, and its captions go in
`captions.json` under key `"NNN"` (no leading zeros) as
`{"file": "dayNNN.mp4", "instagram": "...", "tiktok": "..."}`.

## Writing a script

```json
{
  "day": 221,
  "title": "What If You Drank Only Soda?",
  "music": "mystery",              // mystery | upbeat | epic
  "scenes": [ { ...scene... }, ... ]
}
```

7–10 scenes. Each scene is one or two short spoken sentences, so the video
lands between 35 and 50 seconds. The scene lasts as long as its voiceover.

| Scene key | What it does |
|---|---|
| `say` | Narration, read by the voice and shown as captions. Plain words: write numbers the way they are spoken ("five hundred", "fifty") so the voice reads them correctly. |
| `bg` | Background: `space`, `night`, `sky`, `city`, `sunset`, `fire`, `dust`, `desert`, `ice`, `ocean`, `deep` (deep sea), `jungle`, `volcano`, `underground`, `body` (inside the body), `studio` (plain, for quizzes and lists). Ground scenes have their horizon at y = 0.66. |
| `props` | List of illustrations, see below. |
| `badge` | `{"label": "Impact", "text": "66 million years ago", "color": "#ffd60a"}`: big title card at the top. Use numbers here ("~700x the Sun"). |
| `pill` | `{"text": "Wildfires everywhere", "color": "#e8452c", "y": 0.17}`: small labelled tag. |
| `bars` | `[["Species that survived", 25, "~25%", "#34c759"], ["Died out", 75, "~75%", "#e23c32"]]`: stat card, the number is the bar length (0–100). `bars_y` moves it. |
| `counter` | `{"from": 0, "to": 550, "suffix": " LY", "label": "light years away", "y": 0.08}`: big counting number. |
| `big` | One word from `say` (e.g. `"dinosaurs."`). The caption containing it becomes big red text for impact. Use 1–2 times per video. |
| `layout` | A full-screen format card, see below. |
| `no_captions` | `true` hides captions for that scene. |
| `zoom` | `false` turns off the slow camera push. |

Keep the top 8% and the area below y = 0.82 free of important text (Instagram's
buttons and caption cover them). Captions sit at y ≈ 0.735, so keep props
mostly between y = 0.15 and 0.68.

### Props

All positions are fractions of the screen (x 0–1 left→right, y 0–1 top→bottom).

* `{"type": "dug", "x": 0.5, "y": 0.69, "px": 12, "hop": true, "shiver": false, "walk": 0, "flip": false}`: Dug stands with his feet at y. `walk` slides him across the scene (e.g. 0.4). Put Dug in most scenes, as he's the show's host.
* `{"type": "planet", "kind": "earth", "x": 0.5, "y": 0.42, "r": 0.22, "grow": 0, "dx": 0, "dy": 0}`: kinds `earth mars moon venus mercury jupiter saturn neptune ice sun blackhole rogue lava phobos`. `grow` (-0.9…2) scales over the scene; `dx`/`dy` move it.
* `{"type": "asteroid", "from": [0.9, 0.05], "to": [0.5, 0.4], "r": 0.035, "arrive": 0.8}`
* `{"type": "shockwave", "x": 0.5, "y": 0.42, "r": 0.35, "start": 0.2}`
* `{"type": "flash", "color": "#ffffff", "start": 0.6}`: white-out at that point of the scene.
* `{"type": "tint", "color": "#000000", "alpha": 120}`: darken or color the scene.
* `{"type": "flames", "count": 7, "scale": 1.0}`: row of fire on the ground.
* `{"type": "particles", "kind": "snow"}`: kinds `snow rain bubbles embers dust stars`.
* `{"type": "beam", "x": 0.5, "y": 0.6, "color": "#9ef3ff"}`: light beam from the sky.
* Creatures: `{"type": "shark", "x": 0.5, "y": 0.45, "size": 0.25, "color": "#7f8fa6", "dx": 0.3}`, types `fish shark whale bird dino tree blob` (blob = germ, cell, alien or slime).

### Layouts (other formats)

* `{"kind": "title", "text": "Geography Quiz", "sub": "Can you get all 3?"}`: opening title card.
* `{"kind": "quiz", "num": 1, "q": "Which planet is hottest?", "options": ["Mercury", "Venus", "Mars"], "answer": 1, "reveal": 0.72}`: countdown bar, then the right answer turns green at `reveal` (fraction of the scene). Say the question, pause with "...", then say the answer at the end of the scene.
* `{"kind": "wyr", "a": "Meet aliens", "b": "Time travel"}`: Would You Rather. Do not add made-up vote percentages.
* `{"kind": "vs", "left": {"name": "Hippo", "stats": [["Weight", "1,500 kg"], ["Bite", "1,800 PSI"]]}, "right": {...}, "winner": "left", "reveal": 0.75}`
* `{"kind": "myth", "claim": "Goldfish have a 3 second memory", "verdict": "myth", "reveal": 0.55}`: verdict `myth` or `fact`.
* `{"kind": "rank", "rank": 5, "title": "Reticulated python", "sub": "Up to 10 m long"}`: for Top 5 lists.
* `{"kind": "fact", "num": 1, "text": "A day on Venus is longer than its year"}`

## Formats and their shape

* **What If** (the main format): hook question → setup → 4–6 escalating consequences with real numbers → twist or surprising ending → "Follow for more what ifs!".
* **Quiz** (3 questions): title → 3 quiz scenes → score/outro.
* **Would You Rather**: title → wyr scene → one scene arguing each side → "Comment your pick!".
* **Myth or Fact** (3 claims): title → 3 myth scenes, each explaining the truth → outro.
* **Versus**: title → vs scene with stats → 2–3 scenes on strengths → verdict (winner reveal) → outro.
* **Top 5**: title → rank 5…1 scenes → outro.
* **N Facts in 30 Seconds**: title → fact scenes → outro.

Every video ends with a "Follow for more" scene (pill + Dug hopping).

## Accuracy

Every number and claim must be real and checkable. When unsure, be vaguer
("hundreds of times wider") rather than invent a figure. For quizzes, myths
and versus results, only use answers that are well established.
