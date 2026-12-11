#!/bin/bash
# runs INSIDE the Mininet prompt via: sh bash prio_test.sh
timeout 12 tshark -i hwsim0 -T fields -e frame.time_relative -e wlan.fc.type_subtype -e wlan.qos.priority -e wlan.da -e frame.len -Y "wlan.fc.type == 2" > /home/azzahamdi/resqbelt/v2x/cap2.txt 2>&1 &
sleep 4
python3 /home/azzahamdi/resqbelt/v2x/tx.py
wait
