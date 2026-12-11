#!/bin/bash
cd ~/resqbelt/v2x
for cfg in "s2_base:--relay 0 --rsu-fail 0" "s2_relay:--relay 1 --rsu-fail 0" "s2_fail:--relay 1 --rsu-fail 1"; do
  name=${cfg%%:*}; opts=${cfg#*:}
  sudo pkill sumo; sudo mn -c > /dev/null 2>&1
  sudo -E python3 topo.py --run-dir results/$name $opts > $name.log 2>&1
  echo "================ $name ($opts) ================"
  grep -E "ping|static ARP|switched OFF|died|Traceback|Error" $name.log
  python3 quick_report.py results/$name
done
