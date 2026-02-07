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
