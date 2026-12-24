#!/bin/bash
cd "$(dirname "$0")/.."
{ date
echo "== full USB tree"; system_profiler SPUSBHostDataType 2>/dev/null | grep -E "^ {4,}[A-Za-z0-9].*:$|Product ID|Vendor ID|Location ID|Link Speed|Power Allocated|Current Required" 
echo; echo "== kernel USB events last 90 min (attach/detach/overcurrent/power)"
log show --last 90m --style compact --predicate '(sender CONTAINS[c] "IOUSBHost" OR sender CONTAINS[c] "AppleUSB" OR process == "kernel") AND (eventMessage CONTAINS[c] "2838" OR eventMessage CONTAINS[c] "RTL" OR eventMessage CONTAINS[c] "overcurrent" OR eventMessage CONTAINS[c] "over-current" OR eventMessage CONTAINS[c] "power" AND eventMessage CONTAINS[c] "usb" OR eventMessage CONTAINS[c] "detach" OR eventMessage CONTAINS[c] "terminat" OR eventMessage CONTAINS[c] "enumerat")' 2>/dev/null | grep -iv "wifi\|bluetooth" | tail -60
} > _state/usb_events.txt 2>&1
exit 0
