# Safety, privacy and limits

## Safety and privacy

- It asks before clicking things like Send, Delete, Pay, Install or Submit, before pressing Enter in chat and mail apps, and before typing into a command window. This works by recognising words and app names, in English and for the most common buttons in several other languages, so it can miss some.
- The names and contents of controls in the front window, titles of other open windows, and sometimes a screenshot of the front window, go to the model provider you choose. Fields marked as passwords are masked in the list, but not in screenshots. By default a screenshot is sent only when the list is insufficient, or when you repeat a request or say it went wrong. Set `SIGHTLINE_VISION=never` to send none, or `SIGHTLINE_VISION=always` to send one at every step.
- With [adaptive vision](vision-latency.md) enabled, the first window image and later changes can go to your provider even when the controls alone would suffice. Small changes can trigger a full screenshot. This mode clears screenshot history and sends only the current image. Input, explicit requests to look, and verification checks can resend an unchanged image.
- The bar and the card under it show in screen recordings, screenshots and screen sharing, so others can read the answers on it there. Sightline's own pictures of the screen grey them out, and its drawings stay out of captures.
- Screenshots are never saved on this PC. The last 8 of a chat stay in memory, so that it remembers what it saw. The latest 3 are sent along when a step needs them, and all 8 when it is stuck. A new chat (also in the middle of a task) or closing Sightline forgets them, on this PC; what the model provider keeps is up to the provider.
- The sound of what you say goes to the transcription service you chose, together with the names of your open apps and desktop shortcuts so it spells them right (names only through OpenRouter). Without a choice in the window, `SIGHTLINE_STT`, `SIGHTLINE_STT_BACKUP` and `SIGHTLINE_STT_FINAL` in `.env` decide. Only speech is sent, not the silence in between, but that includes anyone talking near the microphone while it is on. Sightline saves no sound.
- With no transcription service set up (or "This PC" chosen in the settings), Moonshine Tiny transcribes speech on this PC. Its files are downloaded once from Hugging Face into `speech_model/`. It also provides live drafts for transcription services that return text after a pause. This local check sends no additional audio off your PC.
- Sightline may send a draft and screen context to the chosen AI model while you are speaking. A changed transcript can cause an additional model call. Opening, clicking, searching, scrolling and minimizing can happen before the final words arrive. So can closing a window that you name, once you go on to the next step ("close Brave and open ..."); a program with unsaved work still asks first. Requests to send, write, delete or pay wait until you have finished. A correction can stop pending steps. It cannot undo input already delivered.
- The natural voice (Kokoro) speaks on this PC, and the text goes nowhere. Its files are downloaded once from GitHub, into `voice_model/`.
- While a mark is showing, Sightline keeps reading that window on this PC so the mark can follow the button. That is not sent anywhere.
- `logs/` keeps a record of every action on this PC as text, including what you said, typed text and its questions; `logs/speech.jsonl` also says which service wrote down each sentence. A new chat does not delete it.
- Only keys in `.env` are used, unless it says `SIGHTLINE_USE_SYSTEM_KEYS=1`.

- To be able to undo, Sightline remembers the last 200 steps of a chat in memory, with the old text of fields it typed into. This is not saved or sent, and a new chat forgets it.
- With the microphone set to never turn itself off, everything said near it goes on being written down until you turn it off.

## Limits

- **Barely measured yet:** how often a real model picks the right action. That decides whether it feels as good as Skydive.
- It reacts quickly only to moving things it has a built-in skill for, such as coloured shapes. For everything else, such as most games or video, each look and decision takes 1 to 2 seconds. It plays a guessing game such as Cam Guesser by itself, but how good the guesses are depends on the model.
- Apps that hide their controls fall back to screenshots, which are slower and depend on the model's eyesight.
- Tested only at 125% scaling on one screen.
- It cannot control programs running as administrator.
- Screen reader support has been checked with a test program that listens the way a screen reader does, not yet by a blind user or with Narrator, NVDA or JAWS themselves. The bar and settings are read out as you move through them, but cannot be explored with a screen reader's own navigation keys. On a Mac, VoiceOver has not been tried at all.
- Voice is English only and has not been tested with real people, accents or a noisy room. Anyone near the microphone can give it commands while it is on.
- While the microphone is on, everything it hears is written down by the transcription service and goes to the AI model, which decides whether it was meant for Sightline. That can go wrong now and then. Turn the microphone off for private conversations.
- It keeps listening while it speaks, and goes quiet when you talk over it. Loud speakers can still drown you out; headphones or the speaker button avoid that.

