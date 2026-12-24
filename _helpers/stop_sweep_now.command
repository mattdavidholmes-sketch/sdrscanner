#!/bin/zsh
pkill -f "sdr_scan.py scan"; pkill -f fastscan.py; pkill -x rtl_power; sleep 1
{ echo "== $(date)"; pgrep -fl "sdr_scan|rtl_power|fastscan" || echo "no sweep processes"; } > ~/SDRScanner/_state/stop_sweep.txt 2>&1
