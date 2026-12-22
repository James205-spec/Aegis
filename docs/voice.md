# Voice

Ægis listens, thinks and speaks. *Settings → Voice* sets the three parts separately:

| Part | Cloud | On your own device |
| --- | --- | --- |
| Listening | Voxtral (Mistral) or OpenAI | – |
| Thinking | any chat model | any local model |
| Speaking | Voxtral TTS with a built-in or your own voice, or OpenAI | **local voice** (Piper) |

The microphone works in the browser only over HTTPS or in the apps. Recordings are only sent for transcription and never
stored.

## The local voice

Reads answers aloud without a key, without cost and without the internet. It also works in local mode, where cloud voices
are off.

![Local voice in the settings](screenshots/1370-local-voice.png)

1. *Settings → Voice → Local voice* → **Download and use**. The first time this
   loads about 180 MB. An administrator can also ask for it in the chat or on Telegram: "Use the local voice, a bit faster."
2. From then on the speaker button below an answer, voice conversations and Telegram voice replies use it.

| Voice | Language | Licence |
| --- | --- | --- |
| Thorsten (default), also as a finer and slower version | German, male | CC0 |
| Kerstin | German, female | CC0 |
| Alba | English, female | CC BY 4.0 |

Once Alba is loaded, English answers are read by Alba and German ones by the chosen German voice. The speed goes from 60 to
160 %.

**Where the sound is made.** On the device that runs Ægis: the Mac or PC app speaks by itself, the iPhone and the browser get
the sound from the server they are connected to. The choice of voice is the same on all paired devices; a device that is
asked to speak and has no voice yet loads it first. The first sentence waits for the model to load, the next ones are quick;
after ten minutes of silence the program closes and frees its memory.

**When it does not work.** The [health page](health.md) shows whether the voice is there and can load it again. For the phone
and Telegram the server needs `ffmpeg` (part of the server installer and the Docker image); without it the sound is sent as
a larger WAV file, and Telegram gets a file instead of a voice message.

## How it is built

`aegis/stimme_lokal.py` puts [Piper](https://github.com/OHF-Voice/piper1-gpl) into its own Python environment under
`stimme/` in the data folder. Piper is GPL-3.0, so it is not part of Ægis: it is downloaded from PyPI on request and only
called as a separate program. It gets none of the keys or settings of Ægis, only the text to read. Voices come from
[rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices); size and checksum are compared with the list published
there before a file is used. *Remove* deletes program and voices again.

```bash
.venv/bin/python -m pytest tests/test_stimme_lokal.py      # with a stand-in for Piper
AEGIS_TEST_PIPER=/folder .venv/bin/python -m pytest tests/test_stimme_lokal.py -k real   # env/ and voices/ in the folder
node e2e/changed.mjs --flows stimme
```
