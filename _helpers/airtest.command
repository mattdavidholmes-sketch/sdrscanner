#!/bin/bash
cd "$HOME/SDRScanner" || exit 1
U=http://127.0.0.1:8765
date '+%H:%M:%S monitor start' > diag/airtest.txt
curl -s --max-time 200 "$U/stream?raw=1&mhz=1&mode=monitor&sq=auto&voice=1&name=Monitor%3A%20Airport&cat=Airport&t=$(date +%s)" -o diag/air_mon.pcm
date '+%H:%M:%S monitor end' >> diag/airtest.txt
curl -s -m 10 $U/stop >/dev/null; sleep 4
date '+%H:%M:%S single start' >> diag/airtest.txt
curl -s --max-time 150 "$U/stream?raw=1&mhz=118.7&mode=am&sq=auto&voice=1&name=YYZ%20TWR%20E&t=$(date +%s)" -o diag/air_single.pcm
date '+%H:%M:%S single end' >> diag/airtest.txt
curl -s -m 10 $U/stop >/dev/null
echo DONE >> diag/airtest.txt
