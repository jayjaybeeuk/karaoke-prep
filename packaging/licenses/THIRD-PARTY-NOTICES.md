# Third-party software in the desktop app

## FFmpeg

The app includes an unmodified FFmpeg program, run as a separate process. It was built with
`--enable-gpl` (it includes libx264 and libx265), so it is covered by the GNU General Public
License. A copy of version 3 of that license is in `GPL-3.0.txt`.

- The program comes from the `imageio-ffmpeg` package: <https://github.com/imageio/imageio-binaries>
- FFmpeg source code: <https://ffmpeg.org/download.html>

Run `ffmpeg -version` with the bundled program to see its exact version and build options.

## Python packages

Karaoke Prep also includes Python and the packages listed in `requirements.txt` and
`requirements-app.txt`, with their dependencies, each under its own license.
