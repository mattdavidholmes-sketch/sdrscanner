#!/bin/zsh
# Silent check: a web listen whose receiver is cut off must come back by itself. Leaves the radio alone when somebody is listening.
cd ~/SDRScanner; U=http://127.0.0.1:8765; exec > _state/web_recover.txt 2>&1
curl -s -m 5 $U/meter | grep -q '"playing": null' || { echo "in use - left alone"; exit 0; }
curl -s -m 45 "$U/stream?raw=1&voice=1&rec=0&mhz=128.8&mode=am&sq=0&name=check" -o _state/chk_rec.pcm -w "http %{http_code} bytes %{size_download} secs %{time_total}\n" &
sleep 14; curl -s -m 5 $U/meter | grep -q "\"playing\": 128.8" && pkill -x rtl_tcp; echo "receiver cut at 14 s"; wait; echo DONE
