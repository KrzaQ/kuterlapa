using System.Runtime.InteropServices;
using System.Text;

namespace Kuterlapa;

/// Windows API calls for windows: listing them, raising them, and the
/// virtual desktops they are on.
static partial class Native
{
    public delegate bool EnumWindowsProc(nint window, nint data);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool EnumWindows(EnumWindowsProc callback, nint data);

    [LibraryImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static partial bool IsWindowVisible(nint window);

    [LibraryImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static partial bool IsIconic(nint window);

    public const uint GW_OWNER = 4;

    [LibraryImport("user32.dll")]
    public static partial nint GetWindow(nint window, uint command);

    public const int GWL_EXSTYLE = -20;

    [LibraryImport("user32.dll", EntryPoint = "GetWindowLongPtrW")]
    public static partial nint GetWindowLongPtr(nint window, int index);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT
    {
        public int Left, Top, Right, Bottom;
    }

    [LibraryImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static partial bool GetWindowRect(nint window, out RECT rect);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetClassName(nint window, StringBuilder name, int max);

    public static string ClassName(nint window)
    {
        var name = new StringBuilder(256);
        GetClassName(window, name, name.Capacity);
        return name.ToString();
    }

    public const int DWMWA_CLOAKED = 14;
    /// Cloaked by the shell: the window is on another virtual desktop.
    public const int DWM_CLOAKED_SHELL = 2;

    [LibraryImport("dwmapi.dll")]
    public static partial int DwmGetWindowAttribute(nint window, int attribute, out int value, int size);

    public static int Cloaked(nint window) =>
        DwmGetWindowAttribute(window, DWMWA_CLOAKED, out var value, sizeof(int)) == 0 ? value : 0;

    public const int SW_RESTORE = 9;

    [LibraryImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static partial bool SetForegroundWindow(nint window);

    [LibraryImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static partial bool BringWindowToTop(nint window);

    [LibraryImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static partial bool AttachThreadInput(uint thread, uint to, [MarshalAs(UnmanagedType.Bool)] bool attach);

    [LibraryImport("kernel32.dll")]
    public static partial uint GetCurrentThreadId();

    /// Windows' public interface for virtual desktops: which desktop a
    /// window is on. It cannot list or switch desktops.
    [ComImport]
    [Guid("a5cd92ff-29be-454c-8d04-d82879fb3f1b")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IVirtualDesktopManager
    {
        [PreserveSig]
        int IsWindowOnCurrentVirtualDesktop(nint window, out int onCurrent);

        [PreserveSig]
        int GetWindowDesktopId(nint window, out Guid desktop);

        [PreserveSig]
        int MoveWindowToDesktop(nint window, ref Guid desktop);
    }

    public static IVirtualDesktopManager? VirtualDesktops()
    {
        try
        {
            var type = Type.GetTypeFromCLSID(new Guid("aa509086-5ca9-4c25-8f95-589d3c07b48a"));
            return type is null ? null : (IVirtualDesktopManager?)Activator.CreateInstance(type);
        }
        catch (COMException)
        {
            return null;
        }
    }
}
