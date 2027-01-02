# Part of e2e.sh: Alt+F4, microphone, camera, browsers and updates
# Alt+F4: the desktop signals the window's process
check "open a program to close with Alt+F4" $B launch bank org.xfce.mousepad; sleep 4
check "it runs" inside bank 'pgrep -x mousepad'
for p in $(pgrep -f 'wlfilter.py .*/bank bank'); do for c in $(pgrep -P "$p"); do kill -USR1 "$c"; done; done; sleep 1
refuse "Alt+F4 ends the program at once" inside bank 'pgrep -x mousepad'
check "the box goes on" $B launch bank org.xfce.mousepad

sound=/home/tester/.config/mcos-boxes-sound
inside work 'ls -l /dev/video0; runuser -u user -- env XDG_RUNTIME_DIR=/run/user/1000 pactl list short sources; dkms status; runuser -u user -- env XDG_RUNTIME_DIR=/run/user/1000 systemctl --user --no-pager status mcos-devices | tail -5' | sed 's/^/      /'
av() { inside "$1" "echo $(base64 -w0 /tests/av.py) | base64 -d >/tmp/av.py; timeout 70 runuser -u user -- env XDG_RUNTIME_DIR=/run/user/1000 python3 /tmp/av.py $2; pkill -f headles[s]" >/tmp/av.all; grep -E '"(peak|error)"' /tmp/av.all >/tmp/av; echo "      $1, $2: $(cat /tmp/av.all)"; }
good='import json; r = json.load(open("/tmp/av")); assert 0.1 < r["peak"] < 0.5 and r["px"][2] > 160 and r["px"][0] < 90'
none='import json; r = json.load(open("/tmp/av")); assert r["peak"] == 0 and max(r["px"][:3]) < 20'
av work mcbrowser; check "without a wire a box hears nothing and sees black" python3 -c "$none"
ffmpeg -v error -y -f lavfi -i color=c=0x3366cc:size=640x360:rate=30 -t 60 -pix_fmt yuv420p /home/tester/blue.mp4; chown tester /home/tester/blue.mp4
runuser -u tester -- mkdir -p $sound
printf 'node\t1\ttone\t0\t0\tFrequency=500\tLevel=-12\nnode\t2\tvideofile\t0\t180\tFile=/home/tester/blue.mp4\tLoop=1\nnode\t3\tbox\t620\t0\tBox=work\037Work\nlink\t1\t3\t0\t0\nlink\t2\t3\t2\t0\n' >$sound/graph.txt
chown -R tester $sound
user env DISPLAY=:9 mcos-boxes-sound >/out/sound.log 2>&1 & sleep 8; shot 9-sound
av work mcbrowser; check "with a wire, MC-Browser in the box hears and sees" python3 -c "$good"
av work firefox-esr; check "Firefox too" python3 -c "$good"
av bank mcbrowser; check "another box still doesn't" python3 -c "$none"
DISPLAY=:9 xdotool search --name 'Box sound and cameras' windowquit; sleep 2
check "it goes on when its window is closed" pgrep -f mcos-boxes-sound/AudioNodes
pkill -f mcos-boxes-sound/AudioNodes; sleep 2
av work mcbrowser; check "when it ends, the box hears and sees nothing again" python3 -c "$none"
check "MC-Browser opens links" inside work 'runuser -u user -- env XDG_CURRENT_DESKTOP=GTK xdg-mime query default x-scheme-handler/https | grep -x mcbrowser.desktop'

check "programming languages installed by hand are looked for" inside work 'runuser -l user -c "python3 /usr/lib/mcos-box/mcos-update-languages count" | grep -xE "[0-9]+"'
t=$SECONDS; check "a box updates itself" python3 -c '
import sys; sys.path.insert(0, "/usr/lib/mcos-boxes"); import service
service.with_packages("work", {"do": "update", "quiet": True}, print)'; echo "      took $((SECONDS - t)) s"
check "a newer MC-OS Boxes is downloaded and checked" python3 -c '
import subprocess, sys; sys.path.insert(0, "/usr/lib/mcos-boxes"); import selfupdate, service
selfupdate.version = lambda p: "" if p == "mcos-boxes" else "99999999"
files = selfupdate.check(service.dial, "/tmp/update"); print(files); assert files == ["/tmp/update/mcos-boxes.deb"]
subprocess.run(["dpkg-deb", "-I", files[0]], check=True)'
