// Pressing and typing without waiting for Windows' screen-reader service (Dec 23). Its actions (Invoke, SetValue, SetFocus) each
// took about 2 seconds on the hidden desktop, ten times in one booking (34 s); reading with it is quick.
//   PressButton   a standard button gets Windows' own "click" message (WinForms' Button does its Click for it)
//   Put           a standard edit box gets its text straight from Windows (WM_SETTEXT)
//   Begin / Done  what only the screen-reader way can do (Open Dental's newer WPF windows): several at the same time, and
//                 going on as soon as the window shows it, not when the call comes back
// Every caller still checks what really happened, as before: the text read back, the window opened or closed, the database.
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Automation;

namespace Profound
{
    public static partial class HiddenDesktop
    {
        [DllImport("user32.dll", EntryPoint = "SendMessageTimeoutW", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr SendText(IntPtr h, uint msg, IntPtr w, string text, uint flags, uint ms, out IntPtr result);

        static void PressButton(IntPtr button) { PostMessage(button, BM_CLICK, IntPtr.Zero, IntPtr.Zero); }

        // The Windows handle of a part (zero for a part of a WPF window)
        static IntPtr HandleOf(AutomationElement e)
        {
            string err;
            return Uia.Timed(delegate () { return new IntPtr(e.Current.NativeWindowHandle); }, 10, out err);
        }

        // Text into a box of one of the older (WinForms) windows. The caller reads it back.
        static void Put(AutomationElement box, string text)
        {
            IntPtr h = HandleOf(box), r;
            if (h != IntPtr.Zero && ClassOf(h).IndexOf("EDIT", StringComparison.OrdinalIgnoreCase) >= 0
                && SendText(h, 0x000C /* WM_SETTEXT */, IntPtr.Zero, text, 0x0002, 5000, out r) != IntPtr.Zero) return;
            string err;
            Uia.Timed(delegate () { return Uia.SetText(box, text); }, 10, out err);
        }

        sealed class Doing { public volatile bool Done; public string Error; }

        static Doing Begin(Action what)
        {
            var d = new Doing();
            var t = new Thread(delegate () { try { what(); } catch (Exception e) { d.Error = e.GetType().Name + ": " + e.Message; } d.Done = true; });
            t.SetApartmentState(ApartmentState.MTA);
            t.IsBackground = true;
            t.Start();
            return d;
        }

        // Texts into boxes of a WPF window, all at the same time; true once every box shows its text
        static bool PutAll(List<AutomationElement> boxes, List<string> texts)
        {
            for (int i = 0; i < boxes.Count; i++) { AutomationElement b = boxes[i]; string t = texts[i]; Begin(delegate () { Uia.SetText(b, t); }); }
            return Until(10, delegate ()
            {
                for (int i = 0; i < boxes.Count; i++) { AutomationElement b = boxes[i]; string err; if (Uia.Timed(delegate () { return Uia.GetText(b); }, 10, out err) != texts[i]) return false; }
                return true;
            });
        }

        // The cursor into a box: goes on as soon as the box has it. Null, or what went wrong
        static string Cursor(AutomationElement box)
        {
            Doing d = Begin(delegate () { box.SetFocus(); });
            Until(10, delegate () { string err; return d.Done || Uia.Timed(delegate () { return box.Current.HasKeyboardFocus; }, 10, out err); });
            return d.Error;
        }

        // Is the cursor in one of these boxes? (Typing into a box the screen-reader way puts it there by itself.)
        static bool CursorIn(List<AutomationElement> boxes)
        {
            string err;
            return Uia.Timed(delegate () { foreach (AutomationElement b in boxes) if (b.Current.HasKeyboardFocus) return true; return false; }, 10, out err);
        }

        // The text boxes inside these named parts of a WPF window (its other parts as they are), in one look; null where missing
        static Dictionary<string, AutomationElement> PartsWithBoxes(AutomationElement root, params string[] ids)
        {
            Dictionary<string, AutomationElement> d = Parts(root, ids);
            string err;
            Uia.Timed(delegate ()
            {
                foreach (string id in ids)
                {
                    if (!d.ContainsKey(id)) d[id] = null;
                    else if (id.StartsWith("text")) d[id] = Uia.Find(d[id], "textBox");
                }
                return true;
            }, 15, out err);
            return d;
        }

        // Several parts of a window in one look through it
        static Dictionary<string, AutomationElement> Parts(AutomationElement root, params string[] ids)
        {
            var any = new Condition[ids.Length];
            for (int i = 0; i < ids.Length; i++) any[i] = new PropertyCondition(AutomationElement.AutomationIdProperty, ids[i]);
            string err;
            var found = Uia.Timed(delegate ()
            {
                var d = new Dictionary<string, AutomationElement>();
                foreach (AutomationElement e in root.FindAll(TreeScope.Descendants, new OrCondition(any)))
                    if (!d.ContainsKey(e.Current.AutomationId)) d[e.Current.AutomationId] = e;
                return d;
            }, 15, out err);
            return found ?? new Dictionary<string, AutomationElement>();
        }
    }
}
