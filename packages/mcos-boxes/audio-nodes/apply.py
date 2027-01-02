#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns a checkout of Audio Nodes into the version for MC-OS Boxes: apply.py FOLDER
The normal Audio Nodes isn't changed by this, and the version it starts from is pinned in build.sh."""
import os
import shutil
import sys

LINUX = os.path.join(sys.argv[1], "linux")


def change(name, *pairs):
    path = os.path.join(LINUX, name)
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    for old, new in pairs:
        if text.count(old) != 1:
            sys.exit(f"{name} isn't what apply.py was made for: {old!r}")
        text = text.replace(old, new)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "Boxes.cs"), f"{LINUX}/Core/Boxes.cs")

change("Core/Nodes.cs",
       ('Categories = { "Inputs"', 'Categories = { "Boxes", "Inputs"'),
       ('"Routing", "Logic" };', '"Routing", "Logic", "Numbers" };'),
       ('"Output (speakers / virtual mic)"', '"Speakers or headphones"'),
       # a microphone is only opened while it's wired to something
       ('            try\n            {\n                string id = dev.Key == "" ? Audio.RealDefaultSource()',
        '            Info = null;\n            if (!Boxes.Used(this)) { Error = null; Info = Boxes.Idle; return; }\n'
        '            try\n            {\n                string id = dev.Key == "" ? Audio.RealDefaultSource()'),
       # no virtual cables on the main system
       ('            if (dev.Key == "" || dev.Key == Audio.CableSink)\n            {   // this', '            if (false)\n            {   // this'))
change("Core/Camera.cs",
       ('            if (cam.Key == "") { Error = "Pick a camera"; return; }',
        '            if (!Boxes.Used(this)) { Error = null; Info = Boxes.Idle; return; }\n'
        '            if (cam.Key == "") { Error = "Pick a camera"; return; }'))
change("Core/Screen.cs",
       ('            if (what.Key == "") { Error = UsePortal',
        '            if (!Boxes.Used(this)) { Error = null; Info = Boxes.Idle; return; }\n            if (what.Key == "") { Error = UsePortal'))
change("Platform/AppPaths.cs",
       ('Moved(Path.Combine(Xdg("XDG_CONFIG_HOME", ".config"), "AppToMic"), Path.Combine(Xdg("XDG_CONFIG_HOME", ".config"), "AudioNodes"))',
        'Path.Combine(Xdg("XDG_CONFIG_HOME", ".config"), "mcos-boxes-sound")'),
       ('Moved(Path.Combine(Xdg("XDG_DATA_HOME", Path.Combine(".local", "share")), "AppToMic"), Path.Combine(Xdg("XDG_DATA_HOME", Path.Combine(".local", "share")), "AudioNodes"))',
        'Path.Combine(Xdg("XDG_DATA_HOME", Path.Combine(".local", "share")), "mcos-boxes-sound")'))
change("Ui/NodeEditor.cs",
       # the two inputs of a box say what they are
       ('            if (n.In2) { PortLabel(g, "A", InPort(n, 0), true); PortLabel(g, "B", InPort(n, 2), true); }',
        '            if (n.In2 && !(n is BoxNode)) { PortLabel(g, "A", InPort(n, 0), true); PortLabel(g, "B", InPort(n, 2), true); }'),
       (': n.LangIn ? "language" : "B", Small', ': n.LangIn ? "language" : n is BoxNode ? "camera  (microphone above)" : "B", Small'))
change("Ui/MainWindow.cs",
       ('Title = "Audio Nodes";', 'Title = "Box sound and cameras";'),
       ('"Right-click: add node.   Drag right dot → node: connect.',
        '"Drag a wire from your microphone or camera to a box: from then on it hears or sees you.   Right-click: add node, or disconnect.'),
       ('bar.Children.Add(cablesBtn); bar.Children.Add(speechBtn); bar.Children.Add(modulesBtn); ', ''),
       ('            cablesOk = Audio.EnsureCables();', '            cablesOk = true;'),
       ('            Audio.KeepCables();', '            Boxes.Attach(() => graph, () => { saveSoon.Stop(); saveSoon.Start(); editor.InvalidateVisual(); });'),
       ('            editor.Changed += delegate { saveSoon.Stop(); saveSoon.Start();', '            editor.Changed += delegate { Boxes.Rewire(); saveSoon.Stop(); saveSoon.Start();'),
       ('                foreach (var n in Snapshot()) try { n.Watch(); }', '                Boxes.Rewire();\n                foreach (var n in Snapshot()) try { n.Watch(); }'),
       ('            Closing += delegate { editor', '            Closed += delegate { Boxes.Quit(); };\n            Closing += (s, e) => { if (Boxes.StayOpen(this, e)) { Save(); return; } Boxes.Leaving(); editor'),
       ('File.Exists(GraphPath) ? Graph.Load(GraphPath) : DefaultGraph();', 'File.Exists(GraphPath) ? Graph.Load(GraphPath) : Boxes.NewGraph();'),
       ('static readonly string GraphPath', 'public static readonly string GraphPath'))
change("Ui/App.cs",
       ('                desktop.MainWindow = w;\n',
        '                desktop.ShutdownMode = ShutdownMode.OnExplicitShutdown;\n                Boxes.Listen(w);\n                if (!Background) desktop.MainWindow = w;\n'),
       ('ScreenshotPath, ScreenshotPage;', 'ScreenshotPath, ScreenshotPage;\n        public static bool Background;'))
change("Program.cs",
       ('            AppPaths.AddToolFolders();\n', '            AppPaths.AddToolFolders();\n            Boxes.Trim();\n'),
       ('            return Avalonia.ClassicDesktop',
        '            App.Background = args.Contains("--background");\n            if (Boxes.Elsewhere(App.Background, MainWindow.GraphPath)) return 0;\n            return Avalonia.ClassicDesktop'))
