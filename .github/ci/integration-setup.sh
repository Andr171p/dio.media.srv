set -eu

# Existing pytest fixtures own container cleanup on the disposable CI runner.
printf 'TESTCONTAINERS_RYUK_DISABLED=true\n' >> "$GITHUB_ENV"

# tests/integration/video and tests/integration/ffmpeg decode real media through ffmpeg/ffprobe and pyvips.
sudo apt-get update
sudo apt-get install -y ffmpeg libvips42t64
