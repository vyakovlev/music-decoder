# Disclaimer
This project was created for educational purposes (for me to write some code) and **IS NOT** for any commercial or profit needs.

Whilst you can check my code and have some fun, you **SHALL NOT** earn/gain any profit from it.

# Idea
I was wondering if I can identify music tracks from a computer game stream or a DJ set. Imagine you are watching a video and it has some tracks you'd like to identify, you only have a computer with headphones, no shazam around. Can you?

# My thoughts
Ok, so you have a video file (actually it could be an audio file, whatever that `ffmpeg` can eat.)
- let's find where in the file you have audio tracks (just find some spots between silence blocks)
- let's make separate audio files from the file (chunks)
- let's find songs on MusicBrainz and add this metadata

# Implementation / usage instructions
To play around you need `MusicExtractor` from `music-decoder.py` or create a python venv from `requirements.txt` and run as these examples:
```shell
./music-decoder.py --input 2026-01-17_12-13-07.mkv --debug
./music-decoder.py --input '/tmp/2026-01-13 10-01-46.mp4' --output-dir out.3
```

You will get more help from `music-decoder.py` if you run it without args.

## Playlist-assisted extraction

```shell
./music-decoder.py --input recording.mkv --playlist playlist_example.tsv --duration-tolerance 3
```

`--playlist` (also `--export-file` or `-e`) accepts a UTF-8 TSV with rows in playback order:

```text
Always	5:54	Bon Jovi	Greatest Hits	Pop	2	2
```

The columns are title, duration (`M:SS`), artist, and optionally album, genre, disc number and track number. Only title, duration and artist are used; extra columns are accepted. A header with `Duration` in the second column is optional. See `playlist_example.tsv` for an example.

Silence detection still determines track boundaries. Detected durations are compared with remaining playlist entries, allowing a mismatch of up to 3 seconds by default. The closest match wins, with playlist order breaking ties; skipped rows are not reused. Matched tracks use the listed artist and title without an AcoustID lookup. Unmatched tracks fall back to AcoustID.

If a chunk matches the combined duration of two adjacent playlist songs, it is split at the first song's listed duration and both songs receive their TSV metadata. The final song ends at the detected chunk boundary. This assumes a gapless join, not an overlapping crossfade. Duration-only identification can be ambiguous for similarly timed songs; keeping the playlist in playback order helps resolve ties.
