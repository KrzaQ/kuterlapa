//! One-line requests over local sockets: each connection sends one line and
//! gets one line back. docs/protocol.md lists the requests.
//!
//! On Unix a socket is a Unix domain socket at its path, which only its
//! owner may open (0600). Python on Windows has no Unix sockets, and the
//! providers are Python, so on Windows a server listens on TCP at
//! 127.0.0.1 and writes `<port> <token>` to the path instead. A client
//! reads that file and sends the token as its first line. The token takes
//! the place of the 0600 permission: only the user can read the file in
//! their profile folder.

use anyhow::{Context, Result};
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::Path;
use std::thread;
use std::time::Duration;

/// Sends one line and returns the answer.
pub fn request(path: &Path, line: &str) -> Result<String> {
    request_waiting(path, line, Duration::from_secs(30))
}

/// Like `request`, for a request whose answer may take long, such as a
/// question to the user.
pub fn request_waiting(path: &Path, line: &str, wait: Duration) -> Result<String> {
    let mut stream = connect(path).with_context(|| format!("connecting to {}", path.display()))?;
    stream.set_read_timeout(Some(wait))?;
    stream.write_all(line.replace('\n', " ").as_bytes())?;
    stream.write_all(b"\n")?;
    let mut answer = String::new();
    stream.read_to_string(&mut answer)?;
    Ok(answer.trim_end().to_string())
}

/// Listens on `path` and answers each request with `handler`, one thread
/// per connection.
pub fn serve<F>(path: &Path, handler: F) -> Result<()>
where
    F: Fn(&str) -> String + Send + Sync + 'static,
{
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir)?;
    }
    let _ = fs::remove_file(path);
    let listener = Listener::bind(path).with_context(|| format!("listening on {}", path.display()))?;
    eprintln!("listening on {}", path.display());
    let handler = std::sync::Arc::new(handler);
    for stream in listener.incoming() {
        let Ok(stream) = stream else { continue };
        let handler = handler.clone();
        let listener = listener.clone_check();
        thread::spawn(move || {
            let mut reader = BufReader::new(&stream);
            if !listener.admits(&mut reader) {
                return;
            }
            let mut line = String::new();
            if reader.read_line(&mut line).is_err() {
                return;
            }
            let answer = handler(line.trim_end_matches('\n'));
            let _ = (&stream).write_all(format!("{answer}\n").as_bytes());
        });
    }
    Ok(())
}

#[cfg(unix)]
use unix::{connect, Listener};

#[cfg(windows)]
use windows::{connect, Listener};

#[cfg(unix)]
mod unix {
    use anyhow::Result;
    use std::fs;
    use std::io::{self, BufRead};
    use std::os::unix::fs::PermissionsExt;
    use std::os::unix::net::{UnixListener, UnixStream};
    use std::path::Path;

    pub fn connect(path: &Path) -> io::Result<UnixStream> {
        UnixStream::connect(path)
    }

    pub struct Listener(UnixListener);

    /// Unix sockets need no check: the file's permission already keeps
    /// other users out.
    pub struct Check;

    impl Listener {
        pub fn bind(path: &Path) -> Result<Listener> {
            let listener = UnixListener::bind(path)?;
            fs::set_permissions(path, fs::Permissions::from_mode(0o600))?;
            Ok(Listener(listener))
        }

        pub fn incoming(&self) -> std::os::unix::net::Incoming<'_> {
            self.0.incoming()
        }

        pub fn clone_check(&self) -> Check {
            Check
        }
    }

    impl Check {
        pub fn admits(&self, _reader: &mut impl BufRead) -> bool {
            true
        }
    }
}

#[cfg(windows)]
mod windows {
    use anyhow::{bail, Context, Result};
    use std::fs;
    use std::io::{BufRead, Write};
    use std::net::{Ipv4Addr, TcpListener, TcpStream};
    use std::path::Path;
    use std::sync::Arc;

    pub fn connect(path: &Path) -> Result<TcpStream> {
        let text = fs::read_to_string(path)?;
        let (port, token) = text.trim().split_once(' ').context("the socket file holds no port and token")?;
        let port: u16 = port.parse().context("the socket file holds no port")?;
        let mut stream = TcpStream::connect((Ipv4Addr::LOCALHOST, port))?;
        stream.write_all(format!("{token}\n").as_bytes())?;
        Ok(stream)
    }

    pub struct Listener {
        listener: TcpListener,
        token: Arc<String>,
    }

    /// The token that each connection must send first.
    pub struct Check(Arc<String>);

    impl Listener {
        pub fn bind(path: &Path) -> Result<Listener> {
            let mut bytes = [0u8; 16];
            lejce::random::fill(&mut bytes);
            if bytes.iter().all(|&b| b == 0) {
                bail!("the system gave no random bytes for the socket's token");
            }
            let token: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
            let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
            let port = listener.local_addr()?.port();
            // Written whole and then renamed, so that a client never reads
            // half of it.
            let partial = path.with_extension("partial");
            fs::write(&partial, format!("{port} {token}\n"))?;
            fs::rename(&partial, path)?;
            Ok(Listener {
                listener,
                token: Arc::new(token),
            })
        }

        pub fn incoming(&self) -> std::net::Incoming<'_> {
            self.listener.incoming()
        }

        pub fn clone_check(&self) -> Check {
            Check(self.token.clone())
        }
    }

    impl Check {
        pub fn admits(&self, reader: &mut impl BufRead) -> bool {
            let mut line = String::new();
            match reader.read_line(&mut line) {
                Ok(_) => line.trim_end() == self.0.as_str(),
                Err(_) => false,
            }
        }
    }
}
