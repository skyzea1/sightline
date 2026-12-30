# Sightline UI Design Guidelines

Every new UI element, popup, tooltip, badge, or overlay added to Sightline **must** follow this unified design language—never invent a separate boxy or mismatched visual style.

## 1. Unified Dark Surface & Color Tokens

| Role | Color | Usage |
|---|---|---|
| **Main Card Surface** | `#585858` (`BG`) | Primary floating bar, settings menu, chat card |
| **Elevated Popup / Tooltip / Badge Surface** | `#242426` (`SURFACE`) | Telemetry popovers, `ⓘ` info tooltips, ghost cursor `"Sightline"` pill badge |
| **Subtle Border** | `#404044` / `#525258` | 1px elevated popup border (`0x404044` via `desktop.round_popup`) and pill outlines |
| **Internal Divider** | `#36363a` | 1px horizontal divider under card/tooltip headers |
| **Primary Text** | `#f3f4f6` / `#ffffff` | Titles, values, active labels |
| **Secondary / Muted Text** | `#d4d6dc` / `#9ca3af` | Descriptions, row subtitles |
| **Accent** | `#92c7f9` (`BLUE`) / `#a78bfa` | Active highlights, tooltip option labels, click/type accents |

## 2. Rounded Corners Everywhere (No Sharp 90° Rectangles)

- **Floating Prompt Bar:** Full pill (`height / 2`).
- **Settings & Chat Card:** Rounded corners (`14px`).
- **Popovers & `ⓘ` Tooltips:** Rounded `12px` dark-charcoal cards (`#242426`) using `desktop.round_popup(desktop.handle(win), 0x404044, px(12))` — **never** use square `highlightthickness=1` borders on `overrideredirect(True)` popups!
- **Footer Pills & Ghost Cursor Name Tag:** Full pill (`height / 2`) using GDI+ `Canvas.fill(..., radius=bh / 2)` + `Canvas.stroke_round(..., radius=bh / 2)` — never draw rectangular `ink()` lines around a rounded pill!
- **Target Element Highlights:** Always use `Canvas.stroke_round(...)` with clamped corner radius instead of sharp right-angle boxes.

## 3. Settings Tooltip Content Standard

Every `ⓘ` tooltip in `sightline/panel.py` must be written in plain, everyday English using the structured format:

```text
Title:
Option A: Short, clear explanation anyone can understand.
Option B: Short, clear explanation anyone can understand.
```

- Avoid raw internal jargon (no unexplained protocol names, error codes, or internal variable names).
- Keep every option on its own `Label: description` line so `_show_tip()` renders a bold header, subtle divider, and highlighted blue option labels.

## 4. Virtual Ghost Cursor Standard

- Render **ONLY Sightline's stylized translucent glowing violet/cyan pointer** (never a plain white Windows arrow and never two overlapping arrows) anchored precisely at the target `(x, y)` tip so it is unmistakably distinct from the user's real white/black cursor.
- Pair arrival with concentric glowing cyan/blue ripple rings centered at `(x, y)` and a smooth rounded dark translucent (`rgba(20, 24, 34, 0.90)` / `#141822`) pill badge with a crisp cyan/blue accent border (`#38bdf8`), toggleable via **Settings → Advanced & API settings → Ghost cursor name tag**.

## 5. Controlled Window Glow Overlay
- Whenever Sightline opens or pins a target `HWND`, frame the window's visible edge (`DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS)`) with a click-through, pulsing cyan (`#38BDF8`) <-> violet (`#A78BFA`) rounded glow border on the existing `WDA_EXCLUDEFROMCAPTURE` overlay canvas.
- Automatically clear the glow when the window closes or the task ends (`ghost_done()`), and allow users to toggle it via **Settings -> Advanced & API settings -> Glow controlled window** (`SIGHTLINE_WINDOW_GLOW`).
