using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;

namespace Kuterlapa;

/// One-line requests over local sockets, as docs/protocol.md describes for
/// Windows: the server listens on TCP at 127.0.0.1 and writes
/// "<port> <token>" to the socket's path. A client reads that file, sends
/// the token as its first line, then the request, and reads one answer.
static class LocalSocket
{
    static readonly UTF8Encoding Utf8 = new(encoderShouldEmitUTF8Identifier: false);

    /// Answers each request on `path` with `handler`, one thread per
    /// connection, so that a slow request does not hold up the others.
    public static void Serve(string path, Func<string, string> handler)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        var token = Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        var port = ((IPEndPoint)listener.LocalEndpoint).Port;
        // Written whole and then renamed, so that a client never reads half
        // of it.
        var partial = path + ".partial";
        File.WriteAllText(partial, $"{port} {token}\n", Utf8);
        File.Move(partial, path, overwrite: true);
        Log.Write($"listening on {path}");
        var thread = new Thread(() =>
        {
            while (true)
            {
                var client = listener.AcceptTcpClient();
                ThreadPool.QueueUserWorkItem(_ => Answer(client, token, handler));
            }
        })
        { IsBackground = true, Name = "shell socket" };
        thread.Start();
    }

    static void Answer(TcpClient client, string token, Func<string, string> handler)
    {
        using (client)
        {
            try
            {
                var stream = client.GetStream();
                using var reader = new StreamReader(stream, Utf8, leaveOpen: true);
                if (reader.ReadLine() != token)
                {
                    return;
                }
                var line = reader.ReadLine() ?? "";
                string answer;
                try
                {
                    answer = handler(line);
                }
                catch (Exception e)
                {
                    answer = $"error: {e.Message}";
                }
                var bytes = Utf8.GetBytes(answer.Replace('\n', ' ') + "\n");
                stream.Write(bytes);
            }
            catch (IOException)
            {
                // The client went away: nobody waits for the answer.
            }
        }
    }

    /// Sends one line to the server at `path` and returns its answer, or
    /// null if there is no server.
    public static string? Request(string path, string line, TimeSpan? wait = null)
    {
        try
        {
            var parts = File.ReadAllText(path).Split(' ', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
            if (parts.Length != 2 || !int.TryParse(parts[0], out var port))
            {
                return null;
            }
            using var client = new TcpClient();
            client.Connect(IPAddress.Loopback, port);
            client.ReceiveTimeout = (int)(wait ?? TimeSpan.FromSeconds(30)).TotalMilliseconds;
            var stream = client.GetStream();
            stream.Write(Utf8.GetBytes($"{parts[1]}\n{line.Replace('\n', ' ')}\n"));
            using var reader = new StreamReader(stream, Utf8);
            return reader.ReadToEnd().TrimEnd();
        }
        catch (Exception e) when (e is IOException or SocketException or UnauthorizedAccessException)
        {
            return null;
        }
    }
}
