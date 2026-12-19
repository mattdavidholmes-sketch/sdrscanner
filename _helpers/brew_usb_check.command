#!/bin/bash
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:$PATH"
{ date; echo "== versions"; brew list --versions libusb librtlsdr rtl-sdr sox 2>&1
echo "== install dates (Cellar)"; ls -ld --time-style=+%F_%T /opt/homebrew/Cellar/libusb/* /opt/homebrew/Cellar/librtlsdr/* /opt/homebrew/Cellar/rtl-sdr/* 2>/dev/null || ls -lTd /opt/homebrew/Cellar/libusb/* /opt/homebrew/Cellar/librtlsdr/* /opt/homebrew/Cellar/rtl-sdr/* 2>&1
echo "== which"; which rtl_fm rtl_test; otool -L "$(which rtl_fm)" 2>&1 | head -6
echo "== brew history (Cellar mtimes, newest 15)"; ls -lTt /opt/homebrew/Cellar 2>/dev/null | head -16
echo "== macOS"; sw_vers 2>&1
} > _state/brew_usb.txt 2>&1
exit 0
