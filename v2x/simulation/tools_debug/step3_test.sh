#!/bin/bash
cd ~/resqbelt/v2x
for cfg in "s3_flood200:--attack 1 --flood-pps 200" "s3_flood1000:--attack 1 --flood-pps 1000"; do
  name=${cfg%%:*}; opts=${cfg#*:}
  sudo pkill sumo; sudo mn -c > /dev/null 2>&1
  sudo -E python3 topo.py --run-dir results/$name $opts > $name.log 2>&1
  echo "================ $name ($opts) ================"
  grep -E "static ARP|died|Traceback" $name.log
  python3 quick_report.py results/$name | grep -v -E "first message heard"
done
