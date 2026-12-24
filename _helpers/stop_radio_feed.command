#!/bin/zsh
pkill -f radio_push.py; sleep 1; { date; pgrep -fl radio_push.py || echo "feed stopped"; } > ~/SDRScanner/_state/feed_stop.txt 2>&1
