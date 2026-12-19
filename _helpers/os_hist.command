#!/bin/bash
cd "$(dirname "$0")/.."
{ system_profiler SPInstallHistoryDataType 2>/dev/null | grep -A6 -E "^ {4}macOS" ; echo "== RTL device in USB tree"; system_profiler SPUSBHostDataType 2>/dev/null | grep -B14 -A10 -iE "0x2838|RTL2838|NESDR" ; } > _state/os_hist.txt 2>&1
exit 0
