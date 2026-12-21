#!/bin/sh
# On a computer with Docker: build and run the real-LinuxCNC integration test (about 5 minutes the
# first time: the image pulls linuxcnc-uspace from Debian). Exit code = the tests' exit code.
set -eu
cd "$(dirname "$0")/.."
docker build -t studio-bridge-lcnc -f integration/Dockerfile .
docker run --rm studio-bridge-lcnc
