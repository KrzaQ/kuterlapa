// UseWPF (for UI Automation) drops System.IO from the implicit usings,
// because WPF has a Path type of its own. This app needs only the files' Path.
global using System.IO;
