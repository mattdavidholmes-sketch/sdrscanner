#!/bin/zsh
# Silent check of the web audio path: records /stream to a file (nothing is played), then resets the SDR over USB and records again.
cd ~/SDRScanner; U=http://127.0.0.1:8765; O=_state/stream_check.txt
exec > $O 2>&1
date
if curl -s -m 5 $U/meter | grep -q '"playing": null'; then
  run(){ curl -s -m $3 "$U/stream?raw=1&voice=1&rec=0&mhz=$1&mode=$2&sq=$4&name=chk" -o _state/chk_$5.pcm -w "$5 http %{http_code} bytes %{size_download} secs %{time_total}\n"; sleep 3; }
  run 132.8 am 14 auto before
  python3 usb_replug.py
  sleep 2
  run 132.8 am 22 auto after
  run 132.8 am 14 0 open
else echo "in use - left alone"; fi
ioreg -p IOUSB -l -w0 | grep -A40 "+-o NESDR" | grep -i "speed\|bcdUSB" | head -4
date
