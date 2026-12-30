# Faster screenshot preparation

Sightline can start a model request while a local worker makes the history copy of the screenshot. This works with existing vision providers and needs no new settings. The worker receives the same JPEG as the model, including any pointer ring. Only the agent updates the chat. It waits for an older image if a later prompt needs it, and finishes pending work when the task ends. History stays in RAM and a new chat clears it.

## Adaptive vision

Set `SIGHTLINE_ADAPTIVE_FPS=1` in `.env` and restart Sightline to try this mode. It can send more pictures than the default controls-first mode. It sends the initial window image during a task and checks subsequent observations for changes, up to three images per second. It clears screenshot history and sends no past images. `SIGHTLINE_VISION=never` disables model screenshots.

Sightline samples the fresh window pixels after masking its own bar. It compares the sample with the last accepted one before resizing or encoding. A change across 0.4% of the samples qualifies. So do nine changed samples within one 8 × 8 tile, which can catch a small target on a large screen. Sampling can miss fine changes, and animated controls can cause extra uploads. A different window, crop, pointer ring, explicit `look`, post-input check or verification request triggers a fresh image. The model always gets a complete image when one is sent, so click coordinates keep the same meaning.

### How decisions work

The adaptive model loop stops reading a plan after one desktop command. It rejects clicks with several targets in one command. Built-in operations such as typing into a field, dragging and local game controllers still manage their own input sequences. A start click can hand control directly to a local player. Existing permission checks still apply.

After Sightline sends mouse or keyboard input, the next observation waits at least 100 ms to give the app time to respond. The model gets the elapsed time since input and a current image even if the window looks unchanged. If it tries the same command again from an unchanged image taken less than one second after input, Sightline holds the retry for a newer observation. The model must decide again. These intervals describe local timing. The provider, network and application add their own delays, and extra calls can increase cost.

A plain `wait` watches the window locally for up to one second and ends early on a visible change. The same applies to longer numeric waits when the request gives no delay. Explicit user delays and waits for text, downloads or progress keep their existing handlers. A failed `expect` stays open across unrelated successes. Unless a matching check succeeds, the first attempt to finish prompts a fresh look. The model still judges the final evidence and can make mistakes.

## Measure the local cost

Run `python -m bench.vision_latency` from the repository root in the project environment. It generates 1920 × 1080 windows, prepares 1600 × 900 JPEGs and reports median times over 30 trials after two warmups. It uses no live desktop pixels, model calls or input events.

- The history comparison times the same resize and compression inline and in a background worker. Timing stops when the image is ready to send. The benchmark verifies that both paths produce identical current and history JPEGs and lets the worker finish before the next trial.
- The adaptive comparison times an unchanged image with the change check after encoding and before encoding.

These numbers exclude desktop capture, provider latency, model inference, screen validation and physical clicks. They measure the cost of two implementation choices. They cannot predict whole-task speed.

## What transfers from FlashCUA

FlashCUA's [DeepSeek session](https://github.com/Pranjal2041/FlashCUA/blob/main/deepseek/live_session.py) and [action policy](https://github.com/Pranjal2041/FlashCUA/blob/main/deepseek/mac_policy.py) inspired the observation timing, single-command decisions and retry guidance. Sightline uses its own command parser and the configured provider, including OpenRouter. It does not require FlashCUA's inference service.

[CMU's engineering walkthrough](https://cmu-l3.github.io/blog/2026/flashcua/) describes overlapping work between turns, compact action streams, image deltas, and a specialized inference server. Its roughly 100 ms capture-to-click result used Qwen4 on a B300 in Click Grid. [FlashCUA's client and server](https://github.com/Pranjal2041/FlashCUA#how-it-works) share state so the client can send changed regions. Sightline uses tile comparisons locally and keeps its existing model APIs. It already dispatches short commands line by line. Waiting for a complete command lets it check text and permissions before typing.

Sightline implements these ideas independently. No FlashCUA source files or model weights are bundled. FlashCUA uses [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0#redistribution). Anyone distributing its code should check the license and [NOTICE](https://github.com/Pranjal2041/FlashCUA/blob/main/NOTICE), including the separate terms for third-party components.
