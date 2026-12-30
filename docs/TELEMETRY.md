# Telemetry Status Bar & Popovers

When enabled (**Settings → Advanced & API settings → Show session stats**, default `On`), a blended dark status bar appears at the bottom of the Sightline card with three interactive pill buttons:

| Pill | Summary Shown | Popover Breakdown |
|---|---|---|
| **Left (Session)** | `{turns} turns {steps} steps · {tps} tok/s` | **Session statistics:** LLM time, Avg time to first token (TTFT), Tokens per second (TPS). |
| **Center (Tokens)** | `{total} tok · Cache hit {pct}%` | **Token usage:** Cache hit %, Uncached input, Cached input (normalized across all providers), and Output tokens. |
| **Right (Context)** | `{pct}%` (with circular progress ring) | **Context used:** `~used / max` (dynamically following the active model's real context window), multi-segment progress bar, and token estimates for **System prompt** (gray), **Screen & controls** (purple), and **Chat & memory** (blue). |

## Interaction & Placement

- **Hover intent:** `135ms` hover-open delay prevents accidental flashing; `200ms` close grace period lets you move smoothly from a pill into its popover card; switching directly between pills updates immediately (`0ms`).
- **Click-to-pin:** Click any pill to pin its popover open (highlighted with an active blue border). Click again, click outside, or press `Esc` to close.
- **Below-panel placement:** Popovers float cleanly below the settings/chat card (with automatic edge clamping and upward flip only if the monitor bottom has insufficient space), never clipping menu rows above.
