#!/usr/bin/python3
"""Runs in a box: a web page that uses the microphone and the camera, in the browser $1. Prints what it heard and saw."""
import http.server
import json
import os
import subprocess
import sys
import tempfile

PAGE = b"""<!doctype html><body><script>
const say = o => fetch('/', {method: 'POST', body: JSON.stringify(o)});
const step = t => say({step: t});
setTimeout(() => say({error: 'too slow'}), 50000);
(async () => { try {
  await step('asking');
  const s = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: false, noiseSuppression: false, autoGainControl: false}, video: true});
  await step('got them');
  const v = document.createElement('video'); v.muted = true; v.srcObject = s; document.body.append(v); await v.play();
  await step('playing');
  const a = new AudioContext(), n = a.createAnalyser(); a.createMediaStreamSource(s).connect(n); await a.resume();
  let peak = 0; const b = new Float32Array(n.fftSize), c = document.createElement('canvas'), names = s.getTracks().map(t => t.label);
  await new Promise(r => setTimeout(r, 1500));
  for (let i = 0; i < 30; i++) { await new Promise(r => setTimeout(r, 100)); n.getFloatTimeDomainData(b); for (const x of b) peak = Math.max(peak, x); }
  c.width = v.videoWidth; c.height = v.videoHeight; const g = c.getContext('2d'); g.drawImage(v, 0, 0);
  say({peak, px: [...g.getImageData(c.width / 2, c.height / 2, 1, 1).data], size: [c.width, c.height], names});
} catch (e) { say({error: '' + e}); } })();
</script>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def do_POST(self):
        text = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.send_response(204)
        self.end_headers()
        if "step" in json.loads(text):
            print(text, file=sys.stderr, flush=True)
        else:
            print(text, flush=True)
            os._exit(0)


d = tempfile.mkdtemp()
with open(f"{d}/user.js", "w") as f:
    f.write('user_pref("media.navigator.permission.disabled", true);\nuser_pref("media.autoplay.default", 0);\n'
            # MC-Browser gives web pages a made up picture when they look at it, and hides the camera's name
            'user_pref("privacy.resistFingerprinting", false);\nuser_pref("privacy.fingerprintingProtection", false);\n')
subprocess.Popen([sys.argv[1], "--headless", "--no-remote", "--profile", d, "http://localhost:8123/"],
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
http.server.ThreadingHTTPServer(("127.0.0.1", 8123), Handler).serve_forever()
