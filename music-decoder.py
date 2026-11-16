#!/usr/bin/env python3

"""
This tool expect a stream/record, then splits all tracks into separate files & adds metadata

Author: Vladimir Yakovlev <i@vyakovlev.com>
"""

from __future__ import annotations
import mutagen
from mutagen.easyid3 import EasyID3
from mutagen.id3 import ID3, TPE1, TIT2, ID3NoHeaderError
from pathlib import Path
import acoustid
import argparse
import ffmpeg
import logging
import re
import os
import shutil
import subprocess
import sys
import time

# Get your own API key at the Acoustid Web for your application.
# http://acoustid.org/
API_KEY = os.environ.get("API_KEY", None)


class MusicExtractor:
    """
    Generic class to extract audio tracks and match metadata
    """

    __silence_start_re = re.compile(r" silence_start: (?P<start>[0-9]+(\.?[0-9]*))$")
    __silence_end_re = re.compile(r" silence_end: (?P<end>[0-9]+(\.?[0-9]*)) ")
    __total_duration_re = re.compile(
        r"size=[^ ]+ time=(?P<hours>[0-9]{2}):(?P<minutes>[0-9]{2}):(?P<seconds>[0-9\.]{5}) bitrate="
    )

    # public variables to set silence threshold or duration - OK for most cases
    silence_threshold: int = -60
    silence_duration: float = 0.3
    # set minimum duration of a track in seconds, 20 is OK in most cases
    min_track_duration: int = 20

    def __init__(
        self,
        input_file: str | None = None,
        input_dir: str | None = None,
        debug_mode: bool = False,
        output_dir: str = "out",
        output_format: str = "chunk_{:04d}.mp3",
        export_file: str | None = None,
        shell_mode: bool = False,
    ) -> None:
        self.input_file = input_file
        self.input_dir = input_dir
        self.debug_mode = debug_mode
        self.output_dir = output_dir
        self.output_format = output_format
        self.export_file = export_file
        self.shell_mode = shell_mode
        logging_level = logging.DEBUG if debug_mode else logging.INFO
        logging.basicConfig(level=logging_level, format="%(message)s")
        self.__logger = logging.getLogger(__file__)
        self.__logger.setLevel(logging_level)

    @property
    def input_file(self) -> str | None:
        return self.__input_file

    @input_file.setter
    def input_file(self, input_file: str | None):
        self.__input_file = input_file
        if input_file is not None:
            if self.__is_readable_file(input_file):
                self.__input_file = input_file
            else:
                raise FileNotFoundError(f'Input file "{input_file}" is not found!')

    @property
    def input_dir(self) -> str | None:
        return self.__input_dir

    @input_dir.setter
    def input_dir(self, input_dir: str | None):
        self.__input_dir = input_dir
        if input_dir is not None:
            if os.path.exists(input_dir) and os.path.isdir(input_dir) and os.access(input_dir, os.R_OK):
                self.__input_dir = input_dir
            else:
                raise FileNotFoundError(f'Input dir "{input_dir}" is not accessible!')

    @property
    def debug_mode(self) -> bool:
        return self.__debug_mode

    @debug_mode.setter
    def debug_mode(self, debug_mode: bool):
        if isinstance(debug_mode, bool):
            self.__debug_mode = debug_mode
        else:
            raise ValueError("Debug mode should be either True or False!")

    @property
    def output_dir(self) -> str:
        return self.__output_dir

    @output_dir.setter
    def output_dir(self, output_dir: str):
        def check_dir(d: str):
            return os.path.exists(d) and os.path.isdir(d) and os.access(d, os.W_OK)

        if output_dir == "":
            output_dir = "."

        if not check_dir(output_dir):
            # try to create a dir and always fail in case of permission errors or invalid paths
            os.makedirs(output_dir)

        self.__output_dir = output_dir

    @property
    def output_format(self) -> str:
        return self.__output_format

    @output_format.setter
    def output_format(self, pattern: str):
        """
        Any Python .format is accepted, e.g. chunk_{:04d}.mp3
        """
        self.__output_format = pattern

    @property
    def export_file(self) -> str | None:
        return self.__export_file

    @export_file.setter
    def export_file(self, export_file: str | None):
        if export_file:
            if self.__is_readable_file(export_file):
                self.__export_file = export_file
            else:
                raise FileNotFoundError(f'Export file "{export_file}" is not found!')
        else:
            self.__export_file = None

    def __is_readable_file(self, filepath: str) -> bool:
        if os.path.exists(filepath) and os.path.isfile(filepath) and os.access(filepath, os.R_OK):
            return True

        return False

    def __make_fullpath(self, filepath: str) -> str:
        if filepath.count(os.path.sep) == 0:
            filepath = os.path.join(self.output_dir, filepath)

        return filepath

    def __logged_subprocess(self, cmd_line, *args, **kwargs):
        self.__logger.debug("Running command: %s", subprocess.list2cmdline(cmd_line))
        return subprocess.Popen(cmd_line, *args, **kwargs)

    def _get_confirmation(self, msg: str, yes=True) -> bool:
        default_reply = "Y/n (Yes" if yes else "y/N (No"
        reply = input(f"{msg}\n{default_reply} if you just press enter)").strip()
        if reply == "":
            return True if yes else False
        if reply in ("y", "yes", "Y", "Yes"):
            return True
        return False

    def detect_tracks(self) -> list[tuple]:
        """
        Detects tracks: finds offsets between silence blocks
        Based on: https://github.com/kkroening/ffmpeg-python/blob/master/examples/split_silence.py
        """
        self.__logger.info("To parse a large input file it may take several minutes!")
        start_time = 0.0
        end_time = None
        p = self.__logged_subprocess(
            (
                ffmpeg.input(self.input_file)
                .filter(
                    "silencedetect",
                    n=f"{self.silence_threshold}dB",
                    d=self.silence_duration,
                )
                .output("-", format="null")
                .compile()
            )
            + ["-nostats"],
            stderr=subprocess.PIPE,
        )
        output = p.communicate()[1]
        if p.returncode != 0:
            sys.stderr.write(output)
            sys.exit(1)

        try:
            output = output.decode("utf-8")
        except AttributeError:
            pass

        # Chunks start when silence ends, and chunks end when silence starts.
        chunk_starts = []
        chunk_ends = []
        for line in output.splitlines():
            silence_start_match = self.__silence_start_re.search(line)
            silence_end_match = self.__silence_end_re.search(line)
            total_duration_match = self.__total_duration_re.search(line)
            if silence_start_match:
                chunk_ends.append(float(silence_start_match.group("start")))
                if len(chunk_starts) == 0:
                    # Started with non-silence.
                    chunk_starts.append(start_time or 0.0)
            elif silence_end_match:
                chunk_starts.append(float(silence_end_match.group("end")))
            elif total_duration_match:
                hours = int(total_duration_match.group("hours"))
                minutes = int(total_duration_match.group("minutes"))
                seconds = float(total_duration_match.group("seconds"))
                end_time = hours * 3600 + minutes * 60 + seconds

        if len(chunk_starts) == 0:
            # No silence found.
            chunk_starts.append(start_time)

        if len(chunk_starts) > len(chunk_ends):
            # Finished with non-silence.
            chunk_ends.append(end_time or 10000000.0)

        all_tracks = list(zip(chunk_starts, chunk_ends))
        # tracks = [t for t in all_tracks if (t[1] - t[0]) >= self.min_track_duration]

        return [t for t in all_tracks if (t[1] - t[0]) >= self.min_track_duration]

    def get_tracks_from_export(self, export_file: str | None = None) -> list[tuple]:
        """
        Detects tracks: uses export TSV file to find track start + end time
        """
        tracks = []

        if not export_file:
            export_file = self.export_file

        if not (export_file and self.__is_readable_file(export_file)):
            return tracks

        start_time = 0.0
        # find when first track starts (e.g. your stream is not when you clicked play)
        # examines 10 minutes which should be sufficient for most cases and does not take too much time
        p = self.__logged_subprocess(
            (
                ffmpeg.input(self.input_file, ss=start_time, t=600)
                .filter("silencedetect", n=f"{self.silence_threshold}dB", d=self.silence_duration)
                .output("-", format="null")
                .compile()
            )
            + ["-nostats"],
            stderr=subprocess.PIPE,
        )
        output = p.communicate()[1]
        if p.returncode != 0:
            self.__logger.error(output)
            return tracks

        try:
            output = output.decode("utf-8")
        except AttributeError:
            pass

        # Chunks start when silence ends, and chunks end when silence starts.
        for line in output.splitlines():
            silence_end_match = self.__silence_end_re.search(line)
            if silence_end_match:
                start_time = float(silence_end_match.group("end"))
                break

        with open(export_file, "rt", encoding="utf-8") as export_fd:
            while line := export_fd.readline():
                data = line.rstrip().split("\t")
                if len(data) < 3:
                    continue
                title, artist = data[0], data[2]
                track_start = start_time
                track_mins, track_secs = map(float, data[1].split(":"))
                track_end = track_start + 60 * track_mins + track_secs
                start_time = track_end
                tracks.append((track_start, track_end, artist, title))

        return tracks

    def create_files(self, tracks: list[tuple] | None = None):
        """
        Creates audio files based on found tracks in the input

        :param tracks: list of [start, end] values in the input file or will be generated
        """
        if tracks is None:
            if self.export_file:
                tracks = self.get_tracks_from_export()
            else:
                tracks = self.detect_tracks()

        if len(tracks) < 1:
            self.__logger.error("No tracks were found!")
            return False

        self.__logger.info("Processing files...")
        for indx, track_info in enumerate(tracks, start=1):
            start_time, end_time = track_info[0], track_info[1]
            duration = end_time - start_time
            out_filename = self.output_format.format(indx, i=indx)
            self.__logger.debug(
                "{}: start={:.02f}, end={:.02f}, duration={:.02f}".format(out_filename, start_time, end_time, duration)
            )
            duration_mins, duration_secs = int(duration / 60), int(duration % 60)
            self.__logger.info('Created "%s" (duration is %d:%02d)', out_filename, duration_mins, duration_secs)
            self.__logged_subprocess(
                (
                    ffmpeg.input(self.input_file, ss=start_time, t=duration)
                    .output(
                        os.path.join(self.output_dir, out_filename),
                        audio_bitrate="256k",
                    )
                    .overwrite_output()
                    .compile()
                ),
                stdout=subprocess.PIPE if not self.debug_mode else None,
                stderr=subprocess.PIPE if not self.debug_mode else None,
            ).communicate()

        return True

    def match_metadata(self, filepath: str) -> tuple[str, str] | None:
        """
        Gets metadata for a input file on https://acoustid.org/

        :param filepath: full or absolute path for a file
        :return: returns artist + title tuple or None in case of an error
        """
        filepath = self.__make_fullpath(filepath)
        if not self.__is_readable_file(filepath):
            self.__logger.error('Match metadata can not open file "%s" for reading', filepath)
            return None

        try:
            results = acoustid.match(API_KEY, filepath)
        except acoustid.NoBackendError:
            self.__logger.error(
                "Chromaprint library/tool not found, see https://acoustid.org/chromaprint for instructions"
            )
            return None
        except acoustid.FingerprintGenerationError:
            self.__logger.error("Chromaprint fingerprint could not be calculated")
            return None
        except acoustid.WebServiceError as exc:
            self.__logger.error("Acoustid web service request failed: %s", exc.message)
            return None

        track_data = [
            {
                "score": score,
                "title": title,
                "artist": artist,
                "link": f"http://musicbrainz.org/recording/{rid}",
            }
            for score, rid, title, artist in results
        ]

        matches = {}
        artist, title = None, None
        max_matches = 0
        for e in track_data:
            a = e["artist"]
            t = e["title"]
            if a is None or t is None:
                continue

            # there may be 3 cases: no entries for the artist, not title for the artist - set matches to 1, if exists - increase
            if a not in matches:
                matches[a] = {}
                matches[a][t] = 1
            elif t not in matches[a]:
                matches[a][t] = 1
            else:
                matches[a][t] += 1

            if matches[a][t] > max_matches:
                max_matches += 1
                artist = a
                title = t

        if artist is None or title is None:
            self.__logger.error("Nothing was found for %s", filepath)
            return None

        self.__logger.info('Best choice is artist "%s", title "%s"', artist, title)
        return artist, title

    def update_metadata(
        self,
        filepath: str,
        artist: str,
        title: str,
        new_name: bool = True,
        delete_file: bool = False,
        old_id3: bool = False,
    ) -> bool:
        """
        Update ID3 (MP3) metadata for the file, source file can be renamed and deleted

        :param filepath: full or absolute path for a file
        :param artist: artist for metadata / renamed file
        :param title: title for metadata / renamed file
        :param change_name: if set = source file will be renamed to new name
        :param delete_file: if set = source fill will be deleted
        """
        def create_blank_metadata():
            audio = mutagen.File(filepath, easy=True)
            try:
                tags = ID3(filepath)
                tags.delete()
            except ID3NoHeaderError:
                pass

            try:
                audio.add_tags()
            except ID3NoHeaderError:
                pass

            audio["artist"], audio["title"] = "UNKNOWN", "UNKNOWN"
            return

        is_ok = True  # if run in not-interactive

        filepath = self.__make_fullpath(filepath)
        if not self.__is_readable_file(filepath):
            self.__logger.error('Update metadata can not open file "%s" for reading', filepath)
            return False

        audio = mutagen.File(filepath)
        if audio.tags is None:
            audio.add_tags()
            audio.tags.add(TPE1(encoding=3, text=["Blank tag"]))
            audio.tags.add(TIT2(encoding=3, text=["Blank tag"]))
            audio.save()

        if audio.tags.get('TPE1') is None or audio.tags.get('TIT2') is None:
            tags = ID3(filepath)
            tags.delete()
            audio.tags.add(TPE1(encoding=3, text=["Unknown"]))
            audio.tags.add(TIT2(encoding=3, text=["Unknown"]))
            audio.save()

        # except ID3NoHeaderError:
        #     create_blank_metadata()
        #     audio = EasyID3(filepath)

        # if audio.get("artist") is None or audio.get("title") is None:
        #     create_blank_metadata()

        if self.shell_mode:
            # curr_artist, curr_title = audio["artist"], audio["title"]
            # if type(curr_artist) is list:
            #     curr_artist = curr_artist[0]
            # if type(curr_title) is list:
            #     curr_title = curr_title[0]
            artist_fields = audio.tags['TPE1'].text
            curr_artist = artist_fields[0] if type(artist_fields) is list else artist_fields
            title_fields = audio.tags['TIT2'].text
            curr_title = title_fields[0] if type(title_fields) is list else title_fields
            print(
                f"Getting ready to update metadata...\nFilename: {filepath}\nArtist: {curr_artist}\nTitle: {curr_title}"
            )
            is_ok = self._get_confirmation(
                f"--> Update metadata as following?\nArtist: {artist}\nTitle: {title}", yes=True
            )

        if is_ok:
            audio.tags['TPE1'].text = artist
            audio.tags['TIT2'].text = title
            audio.save()

            # curr_title = [audio.tags['TIT2'].text][0]
            # audio["artist"] = artist
            # audio["title"] = title
            # if old_id3:
            #     audio.save(v1=2)
            # else:
            #     audio.save()

        if new_name:
            final_name = artist + " -- " + title
            # remove possibly offensive chars in FAT32/VFAT FS: generally speaking, only 1-byte chars in non-Unicode codepage are safe
            # e.g. CP1251 will work in most cases, but UTF chars are only in VFAT
            # see https://en.wikipedia.org/wiki/File_Allocation_Table#VFAT_long_file_names
            final_name = re.sub(r"[:@\\/!]", "", final_name)
            # we don't want our file names be over 200 symbols
            # truly, only 8.3 names are fine in FAT, but non-Unicode 240 chars and Unicode in VFAT should be fine in most cases
            if len(final_name) > 200:
                final_name = final_name[:200]

            final_name += ".mp3"
            final_fullpath = os.path.join(self.output_dir, final_name)
            if self.shell_mode:
                print(f"Getting ready to update filename:\nOld name: {filepath}")
                is_ok = self._get_confirmation(
                    f"--> Update/rename file as following?\nNew name: {final_fullpath}", yes=True
                )

            if is_ok:
                try:
                    shutil.copy(src=filepath, dst=final_fullpath)
                except shutil.SameFileError:
                    return True
                except (OSError, FileNotFoundError) as file_exceptions:
                    self.__logger.error(
                        'Can not create a new file "%s", the following exception occurred: %s',
                        final_fullpath,
                        file_exceptions,
                    )
                    return False
                except Exception as other_exception:
                    self.__logger.error(
                        'Can not create a new file "%s", a generic exception occurred: %s',
                        final_fullpath,
                        other_exception,
                    )
                    return False

        if delete_file:
            if self.shell_mode:
                is_ok = self._get_confirmation(f"--> Delete old file {filepath}", yes=True)

            if is_ok:
                try:
                    os.remove(filepath)
                except OSError as file_exceptions:
                    self.__logger.error(
                        'Can not remove file "%s", the following exception occurred: %s', filepath, file_exceptions
                    )
                    return False
                except Exception as other_exception:
                    self.__logger.error(
                        'Can not remove file "%s", a generic exception occurred: %s', filepath, other_exception
                    )
                    return False

        return True

    def mass_update(self, new_name: bool = True, delete_file: bool = False, delay: float = 0.5) -> bool:
        """
        Updates all files in output_dir with requested delay (acoustid.org asks not to query >2 rps)

        :param change_name: if set = source file will be copied to artist + title.mp3
        :param delete_file: if set = source file will be deleted
        :param delay: query delay for acoustid.org - make sure to set <3 to avoid api token being blocked
        :return: returns True for success or False
        """
        if self.input_dir:
            self.__logger.info('Copying files from input dir "%s" to "%s"', self.input_dir, self.output_dir)
            # for input_file in Path(self.input_dir).iterdir():
            #     if input_file.is_file():
            #         shutil.copy2(input_file, Path(self.output_dir))

        filenames = os.listdir(self.output_dir)

        for file in filenames:
            metadata = self.match_metadata(filepath=file)
            if metadata is None:
                self.__logger.info("Can not proceed with updating due to no metadata for %s", file)
                continue
            self.update_metadata(
                filepath=file, artist=metadata[0], title=metadata[1], new_name=new_name, delete_file=delete_file
            )
            self.__logger.info("Graceful sleep for %s seconds...", delay)
            time.sleep(delay)

        return True


def main() -> bool:
    """
    Set of simple tasks to run the music extractor
    """
    parser = argparse.ArgumentParser(description="Music extractor")
    parser.add_argument(
        "--input-file",
        "-i",
        help="Specify an input recording in any format that ffmpeg can parse",
        default=None,
    )
    parser.add_argument(
        "--input-dir",
        help="Specify an recordings dir (for mass tagging/proper names)",
        default=None,
    )
    parser.add_argument(
        "--format",
        "-f",
        help="Naming format for output files (e.g. chunk_{:04d}.mp3)",
        default="chunk_{:04d}.mp3",
    )
    parser.add_argument(
        "--output-dir",
        "-o",
        help='Specify a directory for outputs, or "out" will be used',
        default="out",
    )
    parser.add_argument(
        "--debug",
        "--verbose",
        "-d",
        "-v",
        action="store_true",
        help="Enable verbose (debug) mode",
    )
    parser.add_argument(
        "--shell",
        "--interactive",
        "-s",
        action="store_true",
        help="Enable interactive (shell) mode: you will be asked before updating file data",
    )
    parser.add_argument(
        "--export-file",
        "-e",
        help="Specify an export file in TSV (title\tduration\tartist\t...)",
        default=None,
    )
    args = parser.parse_args()
    extractor = MusicExtractor(
        input_file=args.input_file,
        input_dir=args.input_dir,
        debug_mode=args.debug,
        output_dir=args.output_dir,
        output_format=args.format,
        export_file=args.export_file,
        shell_mode=args.shell,
    )

    if args.input_file is None and args.input_dir is None:
        print(
            "There are two common ways to run the script: specify a recording in mp4/mkv/etc, that will be parsed, or "
            "specify an directory with existing recordings for mass tagging or renaming of files to author - title.\n"
            "You can also debug the script or add your own logic as you like."
        )
        return False

    # examples
    # detect tracks and create files only (no metadata ops)
    # detection in in create_files, so you don't usually need to run it separately
    # extractor.detect_tracks()
    if args.input_file:
        print(f"Working on {args.input_file} recording file, output will go to {args.output_dir} dir...")
        extractor.create_files()
    else:
        print(f"Working on {args.input_dir} recordings dir, files will be updated there...")

    extractor.mass_update(new_name=True, delete_file=True)  # original files will be removed!

    # find metadata and update 1 file only
    # file1 = "./2m_1.mp3"
    # md1 = extractor.match_metadata(filepath=file1)
    # if md1 is not None:
    #     # updates a requested file, use ID3v1 (old players), do not create an artist + title.mp3
    #     extractor.update_metadata(filepath=file1, artist=md1[0], title=md1[1], new_name=False, old_id3=True)

    # just use your metadata, create a new file, use id3v2.4
    # file2 = "./jb_s.mp3"
    # md2 = ("Justin Bieber", "Sorry")
    # if md2 is not None:
    #     # updates a requested file, use ID3v1 (old players), do not create an artist + title.mp3
    #     extractor.update_metadata(filepath=file2, artist=md2[0], title=md2[1], new_name=True)
    print("Done")
    return True


if __name__ == "__main__":
    if API_KEY is None:
        print("API_KEY env variable should be set if you plan to use Acoustid!")
    sys.exit(not main())
