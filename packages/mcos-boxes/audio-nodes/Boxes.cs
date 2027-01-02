// SPDX-License-Identifier: GPL-3.0-or-later
// What MC-OS Boxes adds to Audio Nodes: one node per box. Sound wired into it is what the box's microphone hears,
// video what its camera sees, and its output is the sound the box plays. Without a wire nothing is sent at all
// (host/senses.py is the other end), and microphones, cameras and the screen are only opened while a wire leads
// from them to somewhere.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Threading;

namespace AppToMic
{
    class BoxInfo { public string Id, Label; public bool Running, Old; }

    static class Boxes
    {
        static string Runtime { get { return Environment.GetEnvironmentVariable("XDG_RUNTIME_DIR") ?? "/tmp"; } }
        static string HubPath { get { return Path.Combine(Runtime, "mcos-boxes.sock"); } }
        static string OwnPath { get { return Path.Combine(Runtime, "mcos-boxes-sound.sock"); } }
        static string KnownFile { get { return Path.Combine(AppPaths.Config, "known-boxes"); } }
        public static volatile List<BoxInfo> All;   // null while MC-OS Boxes doesn't answer

        // the nodes that make sense here: nothing that downloads something or that's only about other programs
        static readonly HashSet<string> Left = new HashSet<string> { "app", "appout", "midi", "textin", "textout", "stt", "tts", "language",
            "translate", "langdetect", "langcheck", "youtube", "imgstream", "windowout", "vcam", "subtitles", "textpass" };
        public static void Trim()
        {
            NodeTypes.All.RemoveAll(e => Left.Contains(e.Type));
            NodeTypes.All.Insert(0, new NodeTypes.Entry { Type = "box", Name = "Box (what it hears, sees and plays)", Category = "Boxes", Make = () => new BoxNode() });
        }

        // ---- the line to session.py
        public static Socket Open(string what, string box)
        {
            var s = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
            try
            {
                s.Connect(new UnixDomainSocketEndPoint(HubPath));
                s.Send(Encoding.UTF8.GetBytes(JsonSerializer.Serialize(new Dictionary<string, string> { { "do", what }, { "box", box } }) + "\n"));
                return s;
            }
            catch { s.Dispose(); throw; }
        }

        static List<BoxInfo> Ask()
        {
            try
            {
                using (var s = Open("boxes", ""))
                using (var r = new StreamReader(new NetworkStream(s)))
                using (var doc = JsonDocument.Parse(r.ReadToEnd()))
                    return doc.RootElement.EnumerateArray().Select(b => new BoxInfo { Id = b.GetProperty("id").GetString(), Label = b.GetProperty("label").GetString(),
                        Running = b.GetProperty("running").GetBoolean(), Old = b.GetProperty("old").GetBoolean() }).ToList();
            }
            catch { return null; }
        }

        public static BoxInfo Find(string id) { var all = All; return all == null ? null : all.FirstOrDefault(b => b.Id == id); }

        // ---- the window: looks for boxes that were made or deleted, and which nodes are wired
        static Func<Graph> graph; static Action changed;
        public static void Attach(Func<Graph> getGraph, Action onChanged)
        {
            graph = getGraph; changed = onChanged;
            All = Ask(); Follow();
            var t = new Thread(() => { while (true) { Thread.Sleep(3000); var now = Ask(); Dispatcher.UIThread.Post(() => { All = now; Follow(); Rewire(); }); } }) { IsBackground = true, Name = "boxes" };
            t.Start();
        }

        static void Follow()
        {
            var all = All; if (all == null) return;
            var known = new HashSet<string>();
            try { if (File.Exists(KnownFile)) known.UnionWith(File.ReadAllLines(KnownFile)); } catch { }
            var g = graph(); List<Node> nodes; lock (g.Lock) nodes = g.Nodes.ToList();
            var mine = nodes.OfType<BoxNode>().ToList();
            bool any = false;
            foreach (var n in mine.Where(n => n.Box.Key != "" && known.Contains(n.Box.Key) && all.All(b => b.Id != n.Box.Key))) { g.Remove(n); any = true; }
            foreach (var b in all.Where(b => !known.Contains(b.Id)))
            {
                if (mine.Any(n => n.Box.Key == b.Id)) continue;
                var n2 = (BoxNode)NodeTypes.Create("box"); n2.Pick(b);
                n2.X = 620; n2.Y = nodes.OfType<BoxNode>().Select(n => n.Y + 130).DefaultIfEmpty(0).Max();
                g.Add(n2); nodes.Add(n2); any = true;
            }
            if (!known.SetEquals(all.Select(b => b.Id)))
                try { Directory.CreateDirectory(AppPaths.Config); File.WriteAllLines(KnownFile, all.Select(b => b.Id)); } catch { }
            if (any) changed();
        }

        // the layout a new user starts with: microphone and camera, and a node for every box, with no wires
        public static Graph NewGraph()
        {
            try { File.Delete(KnownFile); } catch { }
            var g = new Graph();
            var mic = NodeTypes.Create("mic"); g.Add(mic);
            var cam = NodeTypes.Create("camera"); cam.Y = 170; g.Add(cam);
            var first = Cameras.List().FirstOrDefault();
            if (first != null) { cam.Params[0].Key = first.Name; cam.Params[0].Label = first.Name; }
            return g;
        }

        // ---- only what's wired is opened
        public const string Idle = "Off: no wire leads from here to a box";
        public static bool Used(Node n)
        {
            var g = n.Owner; if (g == null) return false;
            lock (g.Lock)
            {
                var seen = new HashSet<Node>(); var todo = new Stack<Node>(); todo.Push(n);
                while (todo.Count > 0)
                {
                    var at = todo.Pop();
                    if (!seen.Add(at)) continue;
                    if (at != n && (!at.HasOutput || at is BoxNode)) return true;
                    foreach (var l in g.Links) if (l.From == at) todo.Push(l.To);
                }
            }
            return false;
        }

        static readonly Dictionary<Node, bool> was = new Dictionary<Node, bool>();
        public static void Rewire()
        {
            if (graph == null || !Engine.Running) return;
            var g = graph(); List<Node> nodes; lock (g.Lock) nodes = g.Nodes.ToList();
            foreach (var n in nodes.Where(n => n is MicNode || n is CameraNode || n is ScreenNode))
            {
                bool now = Used(n), before; was.TryGetValue(n, out before);
                was[n] = now;
                if (now != before) n.Start();
            }
            foreach (var n in nodes.OfType<BoxNode>()) n.Look();
            foreach (var gone in was.Keys.Where(n => !nodes.Contains(n)).ToList()) was.Remove(gone);
        }

        static bool AnyWire(Graph g) { lock (g.Lock) return g.Links.Any(l => l.To is BoxNode || l.From is BoxNode); }

        // ---- one copy of the program, which stays when its window is closed while it has something to do
        // true: another copy has shown its window, or there's nothing to do in the background
        public static bool Elsewhere(bool background, string layout)
        {
            try
            {
                using (var s = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified))
                {
                    s.Connect(new UnixDomainSocketEndPoint(OwnPath));
                    if (!background) s.Send(Encoding.ASCII.GetBytes("show"));
                    return true;
                }
            }
            catch { }
            if (background) try { if (!File.Exists(layout) || !AnyWire(Graph.Load(layout))) return true; } catch { return true; }
            try { File.Delete(OwnPath); } catch { }
            return false;
        }

        public static void Listen(Window w)
        {
            var s = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
            s.Bind(new UnixDomainSocketEndPoint(OwnPath)); s.Listen(4);
            new Thread(() =>
            {
                var b = new byte[16];
                while (true)
                    using (var c = s.Accept())
                        try { if (c.Receive(b) > 0) Dispatcher.UIThread.Post(() => { w.Show(); w.WindowState = WindowState.Normal; w.Activate(); }); } catch { }
            }) { IsBackground = true, Name = "single" }.Start();
        }

        static bool leaving;
        public static void Leaving() { leaving = true; }
        public static bool StayOpen(Window w, WindowClosingEventArgs e)
        {
            if (leaving || e.CloseReason != WindowCloseReason.WindowClosing || graph == null || !AnyWire(graph())) return false;
            e.Cancel = true; w.Hide();
            return true;
        }
        public static void Quit() { var d = Avalonia.Application.Current.ApplicationLifetime as IClassicDesktopStyleApplicationLifetime; if (d != null) d.Shutdown(); }
    }

    class BoxNode : Node
    {
        public readonly Param Box;
        volatile bool hears, sees, heard;        // what's wired
        volatile int run;                        // goes up when the threads have to end
        volatile VideoFrame latest;
        readonly AutoResetEvent sound = new AutoResetEvent(false), picture = new AutoResetEvent(false);
        readonly Ring toBox = new Ring(SR), fromBox = new Ring(SR);
        bool primed; volatile bool micOn, camOn, soundOn;

        public BoxNode()
        {
            InKind = PortKind.Audio; In2 = true; In2Kind = PortKind.Video; OutKind = PortKind.Audio;
            Box = Choice("Box", () => (Boxes.All ?? new List<BoxInfo>()).Select(b => new Option(b.Id, b.Label)).ToList(), "", "(click to pick a box)");
            Box.OnChanged = () => { Loaded(); if (Engine.Running) Start(); };
        }

        public void Pick(BoxInfo b) { Box.Key = b.Id; Box.Label = b.Label; Loaded(); }
        public override void Loaded() { if (!TitleCustom && Box.Key != "") Title = Box.Label; }
        public override string SourceMeta { get { return "Box: " + Box.Label; } }
        public override bool BypassWhenOff { get { return false; } }
        public override void Reset() { primed = false; }

        public override void Start()
        {
            Stop();
            int me = run; string id = Box.Key;
            Look();
            if (id == "") return;
            new Thread(() => Keep(me, id, "mic", () => hears, SendSound)) { IsBackground = true, Name = "box-mic" }.Start();
            new Thread(() => Keep(me, id, "camera", () => sees, SendPictures)) { IsBackground = true, Name = "box-camera" }.Start();
            new Thread(() => Keep(me, id, "sound", () => heard, GetSound)) { IsBackground = true, Name = "box-sound" }.Start();
        }
        public override void Stop() { run++; sound.Set(); picture.Set(); latest = null; }
        public override void Watch() { Look(); }

        public void Look()
        {
            var g = Owner; if (g == null) return;
            lock (g.Lock)
            {
                hears = Enabled && g.Links.Any(l => l.To == this && l.Port == 0);
                sees = Enabled && g.Links.Any(l => l.To == this && l.Port == 2);
                heard = Enabled && g.Links.Any(l => l.From == this);
            }
            if (!sees) latest = null;
            var b = Boxes.Find(Box.Key);
            Error = Boxes.All == null ? "MC-OS Boxes isn't running" : Box.Key == "" ? "Pick a box" : b == null ? "This box doesn't exist any more"
                : b.Old && (hears || sees) ? "Too old for this: reset this box (its files stay)" : null;
            Info = b == null ? null : !b.Running ? "This box is off" + (hears || sees ? " (it can " + Can(hears, sees) + " when it's on)" : "")
                : micOn || camOn ? "Can " + Can(micOn, camOn) : "Can't hear or see you";
        }
        static string Can(bool h, bool s) { return h && s ? "hear and see you" : h ? "hear you" : "see you"; }
        public override void OnEnableChanged(bool on) { Ui.Post(Look); }

        // Opens the line while it's wanted and the box is on; a broken one is opened again.
        void Keep(int me, string id, string what, Func<bool> wanted, Action<Socket, Func<bool>> work)
        {
            while (run == me)
            {
                var b = Boxes.Find(id);
                if (wanted() && b != null && b.Running)
                    try { using (var s = Boxes.Open(what, id)) work(s, () => run == me && wanted()); }
                    catch (SocketException) { }
                    catch (ObjectDisposedException) { }
                for (int i = 0; i < 3 && run == me; i++) Thread.Sleep(100);
            }
        }

        static void All(Socket s, byte[] b) { for (int at = 0; at < b.Length;) at += s.Send(b, at, b.Length - at, SocketFlags.None); }

        void SendSound(Socket s, Func<bool> go)
        {
            s.SendBufferSize = 16384; s.SendTimeout = 3000;
            var f = new float[B * 2]; var b = new byte[B * 4];
            toBox.Skip(int.MaxValue / 4); micOn = true;
            try
            {
                while (go())
                {
                    sound.WaitOne(100);
                    if (toBox.Count > SR / 10) toBox.Skip(toBox.Count - B * 2);   // never more than 0.1 s behind
                    while (toBox.Count >= B && go())
                    {
                        toBox.Read(f, B);
                        for (int i = 0; i < f.Length; i++)
                        {
                            int v = (int)Math.Round(Math.Max(-1f, Math.Min(1f, f[i])) * 32767);
                            b[2 * i] = (byte)v; b[2 * i + 1] = (byte)(v >> 8);
                        }
                        All(s, b);
                    }
                }
            }
            finally { micOn = false; }
        }

        const int W = 1280, H = 720;
        void SendPictures(Socket s, Func<bool> go)
        {
            s.SendTimeout = 3000;
            var canvas = new VideoFrame(W, H); var nv12 = new byte[W * H * 3 / 2]; var i420 = new byte[W * H * 3 / 2];
            VideoFrame shown = null; int still = 0;
            camOn = true;
            try
            {
                while (go())
                {
                    picture.WaitOne(200);
                    var f = latest;
                    if (f == null) { shown = null; continue; }
                    if (f == shown && ++still < 2) continue;   // a still picture is sent now and then, or the box would show black
                    if (f != shown)
                    {
                        Frames.Fit(f, canvas); Frames.ToNv12(canvas, nv12);
                        Buffer.BlockCopy(nv12, 0, i420, 0, W * H);
                        for (int i = 0, u = W * H, v = W * H * 5 / 4; i < W * H / 2; i += 2) { i420[u++] = nv12[W * H + i]; i420[v++] = nv12[W * H + i + 1]; }
                    }
                    shown = f; still = 0;
                    All(s, i420);
                }
            }
            finally { camOn = false; }
        }

        void GetSound(Socket s, Func<bool> go)
        {
            s.ReceiveTimeout = 500;
            var b = new byte[B * 4]; var f = new float[B * 2]; int have = 0;
            soundOn = true;
            try
            {
                while (go())
                {
                    int n;
                    try { n = s.Receive(b, have, b.Length - have, SocketFlags.None); }
                    catch (SocketException e) when (e.SocketErrorCode == SocketError.TimedOut || e.SocketErrorCode == SocketError.WouldBlock) { continue; }
                    if (n <= 0) return;
                    have += n;
                    if (have < b.Length) continue;
                    for (int i = 0; i < f.Length; i++) f[i] = (short)(b[2 * i] | b[2 * i + 1] << 8) / 32768f;
                    fromBox.Write(f, B); have = 0;
                }
            }
            finally { soundOn = false; }
        }

        public override void OnFrameFrom(Node from, VideoFrame frame, string meta, int port) { if (port == 2 && sees) { latest = frame; picture.Set(); } }

        public override void Process(float[] input, float[] output)
        {
            if (hears && Enabled) { toBox.Write(input, B); sound.Set(); }
            if (soundOn && Enabled) SourceHelper.Read(fromBox, output, ref primed); else Array.Clear(output, 0, output.Length);
        }
    }
}
