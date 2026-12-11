#!/bin/bash
cd ~/resqbelt/v2x
python3 gen_scenario.py --density 10 --seed 1
python3 gen_scenario.py --density 60 --seed 1
BG="--bg-mbps 40 --wired-mbps 10 --bg-wired-mbps 15"
for cfg in "s4t_d10_c1:d10_s1:$BG --prio 0 --adapt 0 --relay 0 --rsu-fail 0" \
           "s4t_d60_c3:d60_s1:$BG --prio 1 --adapt 1 --relay 1 --rsu-fail 1"; do
  IFS=: read name scen opts <<< "$cfg"
  sudo pkill sumo; sudo mn -c > /dev/null 2>&1
  ( while true; do echo "$(free -m | awk '/Mem/{print $7}') $(vmstat 1 2 | tail -1 | awk '{print $15}')"; sleep 2; done ) > $name.res &
  MON=$!
  start=$(date +%s)
  sudo -E python3 topo.py --scenario scenario/gen/$scen.sumocfg --run-dir results/$name $opts > $name.log 2>&1
  end=$(date +%s); kill $MON
  echo "===== $name: $((end-start)) s wall | min available RAM $(sort -n $name.res | head -1 | cut -d' ' -f1) MB | min CPU idle $(awk '{print $2}' $name.res | sort -n | head -1) %"
  grep -E "Creating nodes|static ARP|apps ready|apps not ready|died|switched OFF|Traceback" $name.log
  python3 quick_report.py results/$name | grep -E "EGO|HAZARD|ECALL|POOLED|RSU |RELAY|BG|CTL|eCall"
done
