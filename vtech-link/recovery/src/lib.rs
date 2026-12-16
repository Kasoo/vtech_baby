//! Recovery tools for a camera in enhanced mode, and the checks around them: `probe` (which mode the
//! camera is in), `recover` (back to plain through pairing mode), `bridge` (let a parent handset that
//! lost the camera's password take it over) and `search` (find cameras by LAN search). The flows run
//! over the `Camera` and `Env` traits, so they can be tested against a model of the camera.
//! Plan: `docs/enhanced-recovery-plan.md`; protocol: kit `07-wifi-pairing.md`, `09-enhanced-activation.md`.

#![forbid(unsafe_code)]

pub mod bridge;
pub mod cli;
mod constants;
#[cfg(test)]
mod fake;
pub mod keys;
pub mod probe;
pub mod recover;
pub mod search;

use std::net::Ipv4Addr;
use std::time::Duration;

use vtech_link_core::error::{AvAuthStage, CloseReason, IotcReject};
use vtech_link_core::{Link, LinkConfig, LinkError};

pub use constants::FACTORY_PASSWORD;

/// SETPASSWORD and its reply (kit `07-wifi-pairing.md` §4.3).
pub const OP_SETPASSWORD: u32 = 0x332;
pub const OP_SETPASSWORD_REPLY: u32 = 0x333;
/// How long to wait for a SETPASSWORD reply.
pub const REPLY_WAIT: Duration = Duration::from_secs(5);

/// How to connect: with the authKey derived from the password, or keyless.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Enhanced,
    Plain,
}

/// A logged-in session with the camera.
pub trait Session {
    fn request(&self, typ: u32, payload: &[u8], reply: u32, timeout: Duration) -> Result<Vec<u8>, LinkError>;
}

/// A camera to connect to. A session ends when it is dropped.
pub trait Camera {
    fn open(&self, mode: Mode, password: &str) -> Result<Box<dyn Session + '_>, LinkError>;
}

/// The clock, the output and cancellation (Ctrl-C).
pub trait Env {
    /// Time since the tool started.
    fn elapsed(&self) -> Duration;
    /// Sleep; false if cancelled meanwhile (it may return early then).
    fn sleep(&self, d: Duration) -> bool;
    /// Whether `cancelled` can ever be true (the development CLI has no Ctrl-C handler).
    fn can_cancel(&self) -> bool {
        true
    }
    /// Sleep the whole time, cancelled or not.
    fn hold(&self, d: Duration);
    fn say(&self, line: &str);
    fn cancelled(&self) -> bool;
}

/// A real camera, reached by vtech-link.
pub struct LinkCamera {
    pub uid: String,
    /// The camera's address, to send to directly as well as by broadcast.
    pub peer: Option<Ipv4Addr>,
    /// Search only on this network interface.
    pub interface: Option<String>,
    pub search_port: u16,
    pub connect_timeout: Duration,
}

impl LinkCamera {
    pub fn new(uid: &str) -> Self {
        Self {
            uid: uid.to_string(),
            peer: None,
            interface: None,
            search_port: 32762,
            connect_timeout: Duration::from_secs(3),
        }
    }
}

struct LinkSession(Link);

impl Session for LinkSession {
    fn request(&self, typ: u32, payload: &[u8], reply: u32, timeout: Duration) -> Result<Vec<u8>, LinkError> {
        self.0.request(typ, payload, reply, timeout)
    }
}

impl Drop for LinkSession {
    fn drop(&mut self) {
        self.0.close();
    }
}

impl Camera for LinkCamera {
    fn open(&self, mode: Mode, password: &str) -> Result<Box<dyn Session + '_>, LinkError> {
        let authkey = match mode {
            Mode::Enhanced => keys::derive_authkey(password),
            Mode::Plain => String::new(),
        };
        let mut c = LinkConfig::new(&self.uid, &authkey, password);
        c.plain = mode == Mode::Plain;
        c.connect_timeout = self.connect_timeout;
        c.av_timeout = Duration::from_secs(10);
        c.search_port = self.search_port;
        c.peer_hint = self.peer;
        c.interface.clone_from(&self.interface);
        Ok(Box::new(LinkSession(Link::connect(c)?)))
    }
}

/// How a connect attempt failed, as far as the flows care.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum Refusal {
    /// No answer.
    Unreachable,
    /// The authKey was refused: enhanced, keyed to another password (`-68`).
    WrongKey,
    /// An authKey connect to a camera that takes none: plain, or in pairing mode (`-69`).
    NoKeyAuth,
    /// The AV login refused the password (plain mode: the login reply says so).
    WrongPassword,
    /// No answer to the DTLS login. A wrong password over DTLS looks like this, but so does packet loss, so
    /// it decides nothing.
    Silent,
    /// The camera ended the session: it is leaving pairing mode or restarting.
    Closed,
    Other(String),
}

pub(crate) fn refusal(e: &LinkError) -> Refusal {
    match e {
        LinkError::Unreachable | LinkError::Timeout => Refusal::Unreachable,
        LinkError::IotcRejected(IotcReject::AuthKey) => Refusal::WrongKey,
        LinkError::IotcRejected(IotcReject::NoKeyAuth) => Refusal::NoKeyAuth,
        LinkError::AvAuthFailed(AvAuthStage::LoginRejected(_)) => Refusal::WrongPassword,
        LinkError::AvAuthFailed(AvAuthStage::Dtls(_)) => Refusal::Silent,
        LinkError::Closed(CloseReason::RemoteClose) => Refusal::Closed,
        LinkError::IotcRejected(IotcReject::MaxSessions) => {
            Refusal::Other("the camera has no free session".into())
        }
        e => Refusal::Other(e.to_string()),
    }
}

/// Send SETPASSWORD; `Ok(result)` with the camera's result (0 is success).
pub(crate) fn set_password(session: &dyn Session, old: &str, new: &str) -> Result<i32, LinkError> {
    let reply = session.request(
        OP_SETPASSWORD,
        &keys::setpassword(old, new),
        OP_SETPASSWORD_REPLY,
        REPLY_WAIT,
    )?;
    let result = reply
        .get(..4)
        .and_then(|b| b.try_into().ok())
        .map(i32::from_le_bytes)
        .ok_or(LinkError::Protocol("short SETPASSWORD reply"))?;
    Ok(result)
}

/// Seconds, for messages.
pub(crate) fn secs(d: Duration) -> String {
    format!("{:.0} s", d.as_secs_f64())
}
