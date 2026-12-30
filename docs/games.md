# Games and tests to improve Sightline with (draft)

What people use to try desktop AI agents, sorted by what each one would teach us. "Measured" means there is a result in [benchmarks.md](benchmarks.md) or in the logs. Everything else is untested, and the expected weak spot is a guess.

Play offline or as a guest. Do not use ranked modes, games with anti-cheat, or leaderboards: bots are banned there.

## Do these first

| # | Test | What it checks | State today | Pass when |
|---|---|---|---|---|
| 1 | osu!, five songs from easy to 7 stars | Seeing and hitting fast notes | Rift Walker (7 stars) hit 0% live on 26 December; fixed on recordings, not yet replayed live | 80% accuracy on songs under 5 stars, and it never stands still |
| 2 | "Keep playing and write on the screen how you do it" during test 1 | Two things at once | New, not yet tried live | No note is missed because of it |
| 3 | [Human Benchmark](https://humanbenchmark.com), all eight tests | Reaction, aim, sequence, number, verbal and visual memory, chimp, typing | Chimp test: 21 numbers. The others have no recorded score | Better than the site's median in all eight |
| 4 | [GeoGuessr](https://www.geoguessr.com) or a free copy, five rounds | Reading a picture, moving a map, guessing under a clock | No recorded score | Under 500 km on average, every round finished in time |
| 5 | [2048](https://play2048.co) | Many quick steps towards a goal | Untested | Reaches 1024 without being told to go on |

## Quick reactions

- **Chrome dino, Flappy Bird**: one key at the right moment. There is no built-in skill for this, and a look by the AI takes 1 to 2 seconds, so it should fail today. A general "press when something comes near" skill would cover both.
- **Aim trainers in the browser**: small targets that move. `catch` should do this.
- **Aim Lab, KovaaK's**: the mouse turns the view. `aim` finds the targets by itself, whatever their colour and shape, measures the sensitivity, then shoots or follows. In Aim Lab it begins with the target colour from the game's own settings; elsewhere it goes by edges and by what is new or moves. Balls of only a few pixels are found as a group on one wall. It learns where the targets come up and waits there; it does not turn more than about 43 degrees sideways or 29 up and down, unless the targets are said to come up behind or all around. Health bars over the targets tell it to stay on one until it is gone; otherwise it shoots each once and sees whether that is enough. Targets of exactly the colour of the wall, without an edge, can be missed. In Aim Lab: Gridshot Ultimate 191,351 (100%), Sixshot 616,019 (100%), Motionshot 617,320 (99.6%), Decisionshot Speed 346,025 (100%), Strafetrack Ultimate 121,351 (76% on target), Spidershot 180 Ultimate 174,347 (100%), Switchtrack Ultimate 186,483 (59% on target), Zombieshot 102,520 (57%, varies a lot). Pulseflick Elite S2 5,116 (99.5%), Microswitch Elite S2 2,730 (56%, where the best players have 52 to 61%). Lightningtrack failed with no hits. KovaaK's is untested. Play signed out: signed in, scores may go to public leaderboards.
- **Piano tiles, osu!mania**: falling notes. `rhythm lanes` passed our own practice game only.
- **Tetris**: pieces keep falling while it thinks. Probably needs a skill of its own.

## Thinking and planning

- **Minesweeper**: exact reading of a grid, and no guess where logic is enough.
- **Wordle, Sudoku**: rules, and typing into the right cell.
- **Chess against an easy computer** ([Lichess](https://lichess.org) without an account): reading the board from a picture.
- **Solitaire**: dragging cards, long games.
- **[The Password Game](https://neal.fun/password-game/)**: rules that pile up and change. Good for checking that it does not forget earlier ones.

## Tests with published scores

- **[GameWorld](https://gameworld-bench.github.io)**: 34 browser games, 170 tasks. The best fit, because it needs only a browser and mouse and keyboard.
- **[CUA-bench by Vals AI](https://vals.ai/benchmarks/cua_bench)**: commercial games from pixels only, up to three hours each. Long and costly.
- **[PlayerBench](https://openskydive.ai/benchmarks/)**: 50 live web games. That page says Skydive scores 59.2% and people 51.9%. It is not from OpenAI, so treat the numbers as unverified.
- **[OSWorld](https://os-world.github.io)**: everyday work in desktop apps, used by OpenAI for Skydive. Needs virtual machines.

## How to run one

Say the same sentence each time, record the screen, and do three runs. Write down the score, how often you had to repeat yourself, and the first moment it did something you did not ask for. **The second number matters most**: on 26 December the same request for one song had to be said over ten times.
