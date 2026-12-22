// Profound: reading Open Dental's newer windows (WPF, e.g. "Select Patient") with Windows UI Automation, the same way
// screen readers read them. These windows have no separate Windows parts (one HwndWrapper), so the older listing sees
// nothing. Read only: nothing is pressed or typed here.
//
// Patient lists are NOT read: for a list, grid, table or tree only its number of rows is written down, never the rows.
//
// C# 5, .NET 4.x, x86: built by build.cmd with Windows' own compiler (UIAutomationClient, UIAutomationTypes, WindowsBase).
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Threading;
using System.Windows.Automation;

namespace Profound
{
    public static class Uia
    {
        public class Part
        {
            public string Kind, Name, Id;
            public bool Enabled;
            public int X, Y, W, H, Depth, Rows = -1;
        }

        static bool IsList(ControlType t)
        {
            return t == ControlType.DataGrid || t == ControlType.List || t == ControlType.Table || t == ControlType.Tree;
        }

        static int CountChildren(AutomationElement e)
        {
            int n = 0;
            AutomationElement c = TreeWalker.ControlViewWalker.GetFirstChild(e);
            while (c != null && n < 5000) { n++; c = TreeWalker.ControlViewWalker.GetNextSibling(c); }
            return n;
        }

        static void Walk(AutomationElement e, int depth, List<Part> parts)
        {
            if (parts.Count >= 300 || depth > 14) return;
            var i = e.Current;   // AutomationElement.AutomationElementInformation
            var p = new Part();
            p.Kind = i.ControlType == null ? "?" : i.ControlType.ProgrammaticName.Replace("ControlType.", "");
            p.Name = i.Name ?? "";
            p.Id = i.AutomationId ?? "";
            p.Enabled = i.IsEnabled;
            System.Windows.Rect r = i.BoundingRectangle;
            if (!r.IsEmpty) { p.X = (int)r.X; p.Y = (int)r.Y; p.W = (int)r.Width; p.H = (int)r.Height; }
            p.Depth = depth;
            parts.Add(p);
            if (IsList(i.ControlType)) { p.Rows = CountChildren(e); return; }    // never the rows themselves
            AutomationElement c = TreeWalker.ControlViewWalker.GetFirstChild(e);
            while (c != null && parts.Count < 300)
            {
                Walk(c, depth + 1, parts);
                c = TreeWalker.ControlViewWalker.GetNextSibling(c);
            }
        }

        // On its own thread with a time limit, so a busy window can't hang the helper.
        public static List<Part> Read(IntPtr hwnd, int seconds, out string error)
        {
            var parts = new List<Part>();
            string err = null;
            var t = new Thread(delegate ()
            {
                try { Walk(AutomationElement.FromHandle(hwnd), 0, parts); }
                catch (Exception e) { err = e.GetType().Name + ": " + e.Message; }
            });
            t.SetApartmentState(ApartmentState.MTA);
            t.IsBackground = true;
            t.Start();
            if (!t.Join(seconds * 1000)) { error = "no answer within " + seconds + " s"; return new List<Part>(); }
            error = err;
            return parts;
        }

        // ── Finding, typing and pressing (step 5) ─────────────────────────────
        public delegate T Work<T>();

        // Runs one UI Automation call on its own thread, with a time limit.
        public static T Timed<T>(Work<T> f, int seconds, out string error)
        {
            T result = default(T);
            string err = null;
            var t = new Thread(delegate ()
            {
                try { result = f(); }
                catch (Exception e) { err = e.GetType().Name + ": " + e.Message; }
            });
            t.SetApartmentState(ApartmentState.MTA);
            t.IsBackground = true;
            t.Start();
            if (!t.Join(seconds * 1000)) { error = "no answer within " + seconds + " s"; return default(T); }
            error = err;
            return result;
        }

        public static AutomationElement Find(AutomationElement within, string id)
        {
            return within.FindFirst(TreeScope.Descendants, new PropertyCondition(AutomationElement.AutomationIdProperty, id));
        }

        public static string Patterns(AutomationElement e)
        {
            var names = new List<string>();
            foreach (AutomationPattern p in e.GetSupportedPatterns()) names.Add(p.ProgrammaticName.Replace("PatternIdentifiers.Pattern", ""));
            return names.Count == 0 ? "none" : string.Join(", ", names.ToArray());
        }

        // Types into a box the way a screen reader can (its Value). False when the box doesn't take it.
        public static bool SetText(AutomationElement box, string text)
        {
            object v;
            if (!box.TryGetCurrentPattern(ValuePattern.Pattern, out v)) return false;
            ((ValuePattern)v).SetValue(text);
            return true;
        }

        public static string GetText(AutomationElement box)
        {
            object v;
            if (!box.TryGetCurrentPattern(ValuePattern.Pattern, out v)) return null;
            return ((ValuePattern)v).Current.Value;
        }

        // Presses a button the way a screen reader does (Invoke). False when the button doesn't offer it.
        public static bool Invoke(AutomationElement button)
        {
            object v;
            if (!button.TryGetCurrentPattern(InvokePattern.Pattern, out v)) return false;
            ((InvokePattern)v).Invoke();
            return true;
        }

        // The middle of a part, in screen pixels
        public static int[] Middle(AutomationElement e)
        {
            var r = e.Current.BoundingRectangle;
            if (r.IsEmpty) return null;
            return new[] { (int)(r.X + r.Width / 2), (int)(r.Y + r.Height / 2) };
        }

        // All the text shown inside a part (e.g. a label's words)
        public static string AllText(AutomationElement e)
        {
            var sb = new System.Text.StringBuilder();
            var parts = new List<Part>();
            Walk(e, 0, parts);
            foreach (Part p in parts) if (p.Kind == "Text" && p.Name != "") sb.Append((sb.Length > 0 ? " " : "") + p.Name);
            return sb.ToString();
        }

        public static string Line(Part p, int left, int top)
        {
            string name = p.Name.Replace("\r", " ").Replace("\n", " ");
            if (name.Length > 60) name = name.Substring(0, 60) + "...";
            return new string(' ', 3 + p.Depth * 2) + "- " + p.Kind + (name != "" ? " \"" + name + "\"" : "")
                   + (p.Id != "" ? " id=" + p.Id : "") + (p.Enabled ? "" : " (greyed out)")
                   + (p.W > 0 ? " at " + (p.X - left) + "," + (p.Y - top) + " " + p.W + "x" + p.H : "")
                   + (p.Rows >= 0 ? " [" + p.Rows + " row(s), not read]" : "");
        }
    }
}
