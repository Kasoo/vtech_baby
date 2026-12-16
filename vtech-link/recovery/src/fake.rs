//! A model of the camera (and, optionally, a parent handset) for the flows' tests, on a fake clock.

use std::cell::{Cell, RefCell};
use std::time::Duration;

use vtech_link_core::LinkError;
use vtech_link_core::error::{AvAuthStage, IotcReject};

use crate::{Camera, Env, FACTORY_PASSWORD, Mode, OP_SETPASSWORD, OP_SETPASSWORD_REPLY, Session};

pub struct FakeEnv {
    now: Cell<Duration>,
    out: RefCell<Vec<String>>,
    pub cancel_at: Cell<Option<Duration>>,
}

impl FakeEnv {
    pub fn new() -> Self {
        Self {
            now: Cell::new(Duration::ZERO),
            out: RefCell::new(Vec::new()),
            cancel_at: Cell::new(None),
        }
    }

    pub fn advance(&self, d: Duration) {
        self.now.set(self.now.get() + d);
    }

    pub fn output(&self) -> Vec<String> {
        self.out.borrow().clone()
    }
}

impl Env for FakeEnv {
    fn elapsed(&self) -> Duration {
        self.now.get()
    }
    fn sleep(&self, d: Duration) -> bool {
        self.advance(d);
        !self.cancelled()
    }
    fn hold(&self, d: Duration) {
        self.advance(d);
    }
    fn say(&self, line: &str) {
        self.out.borrow_mut().push(line.to_string());
    }
    fn cancelled(&self) -> bool {
        self.cancel_at.get().is_some_and(|t| self.now.get() >= t)
    }
}

/// A parent handset: its stored passwords (tried in order, then the factory default) and a pending
/// new one, switched on at `on_from`. Once logged in by a password other than its first, or with a
/// pending one, it sends SETPASSWORD with the pending password (else its first) and then holds it.
#[derive(Clone)]
pub struct Handset {
    pub keys: Vec<String>,
    pub pending: Option<String>,
    pub on_from: Duration,
}

#[derive(Clone)]
pub struct Cam {
    pub password: String,
    pub enhanced: bool,
    pub reachable: bool,
    /// Unreachable from..until.
    pub down: Option<(Duration, Duration)>,
    pub pairing_from: Option<Duration>,
    pub pairing_until: Option<Duration>,
    /// Apply SETPASSWORD but send no reply.
    pub silent_setpassword: bool,
    /// Logins with an authKey get no DTLS answer from..until (packet loss).
    pub silent_logins: Option<(Duration, Duration)>,
    /// Refuse every SETPASSWORD.
    pub refuse_setpassword: bool,
    pub handset: Option<Handset>,
}

impl Cam {
    pub fn enhanced(password: &str) -> Self {
        Self {
            password: password.into(),
            enhanced: true,
            reachable: true,
            down: None,
            pairing_from: None,
            pairing_until: None,
            silent_setpassword: false,
            refuse_setpassword: false,
            silent_logins: None,
            handset: None,
        }
    }

    pub fn plain(password: &str) -> Self {
        Self {
            enhanced: false,
            ..Self::enhanced(password)
        }
    }

    fn in_pairing(&self, now: Duration) -> bool {
        self.pairing_until
            .is_some_and(|until| now >= self.pairing_from.unwrap_or_default() && now < until)
    }

    fn reachable_at(&self, now: Duration) -> bool {
        self.reachable && !self.down.is_some_and(|(a, b)| now >= a && now < b)
    }

    /// Whether a login with `password` in `mode` is accepted now.
    fn login(&self, now: Duration, mode: Mode, password: &str) -> Result<(), LinkError> {
        if !self.reachable_at(now) {
            return Err(LinkError::Unreachable);
        }
        let pairing = self.in_pairing(now);
        if mode == Mode::Enhanced && self.silent_logins.is_some_and(|(a, b)| now >= a && now < b) {
            return Err(LinkError::AvAuthFailed(AvAuthStage::Dtls(None)));
        }
        match mode {
            Mode::Enhanced if pairing || !self.enhanced => {
                Err(LinkError::IotcRejected(IotcReject::NoKeyAuth))
            }
            Mode::Enhanced if password != self.password => Err(LinkError::IotcRejected(IotcReject::AuthKey)),
            Mode::Plain if !pairing && self.enhanced => Err(LinkError::IotcRejected(IotcReject::AuthKey)),
            Mode::Plain if pairing && password != FACTORY_PASSWORD => {
                Err(LinkError::AvAuthFailed(AvAuthStage::LoginRejected(3)))
            }
            Mode::Plain if !pairing && password != self.password => {
                Err(LinkError::AvAuthFailed(AvAuthStage::LoginRejected(3)))
            }
            _ => Ok(()),
        }
    }

    /// SETPASSWORD on a session opened at `opened_in_pairing`: 0 on success.
    fn set_password(&mut self, now: Duration, opened_in_pairing: bool, old: &str, new: &str) -> i32 {
        if self.refuse_setpassword {
            -1
        } else if opened_in_pairing && self.in_pairing(now) {
            self.password = new.into();
            self.enhanced = false;
            self.pairing_until = Some(now);
            0
        } else if old == self.password {
            self.password = new.into();
            0
        } else {
            -1
        }
    }
}

pub struct FakeCamera<'a> {
    env: &'a FakeEnv,
    state: RefCell<Cam>,
    requests: RefCell<Vec<(String, String)>>,
}

impl<'a> FakeCamera<'a> {
    pub fn new(env: &'a FakeEnv, cam: Cam) -> Self {
        Self {
            env,
            state: RefCell::new(cam),
            requests: RefCell::new(Vec::new()),
        }
    }

    /// Every SETPASSWORD we sent, as (old, new).
    pub fn requests(&self) -> Vec<(String, String)> {
        self.requests.borrow().clone()
    }

    pub fn cam(&self) -> Cam {
        self.state.borrow().clone()
    }

    /// Let the handset try once, if it is on.
    fn handset_tick(&self) {
        let now = self.env.elapsed();
        let mut cam = self.state.borrow_mut();
        let Some(mut h) = cam.handset.clone() else { return };
        if now < h.on_from {
            return;
        }
        let mut ladder = h.keys.clone();
        if let Some(p) = &h.pending {
            ladder.insert(0, p.clone());
        }
        ladder.push(FACTORY_PASSWORD.into());
        let first = h.keys.first().cloned();
        for key in ladder {
            let mode = if cam.enhanced && !cam.in_pairing(now) {
                Mode::Enhanced
            } else {
                Mode::Plain
            };
            if cam.login(now, mode, &key).is_err() {
                continue;
            }
            if h.pending.is_none() && Some(&key) == first.as_ref() {
                return;
            }
            let new = h.pending.take().or(first.clone()).unwrap_or_default();
            let pairing = cam.in_pairing(now);
            if cam.set_password(now, pairing, &key, &new) == 0 {
                h.keys.insert(0, new);
            }
            cam.handset = Some(h);
            return;
        }
    }
}

impl Camera for FakeCamera<'_> {
    fn open(&self, mode: Mode, password: &str) -> Result<Box<dyn Session + '_>, LinkError> {
        self.handset_tick();
        let now = self.env.elapsed();
        let result = self.state.borrow().login(now, mode, password);
        match result {
            Ok(()) => {
                self.env.advance(Duration::from_millis(500));
                Ok(Box::new(FakeSession {
                    cam: self,
                    pairing: self.state.borrow().in_pairing(now),
                }))
            }
            Err(LinkError::Unreachable) => {
                self.env.advance(Duration::from_secs(3));
                Err(LinkError::Unreachable)
            }
            Err(e) => {
                self.env.advance(Duration::from_millis(300));
                Err(e)
            }
        }
    }
}

struct FakeSession<'a> {
    cam: &'a FakeCamera<'a>,
    pairing: bool,
}

fn field(b: &[u8]) -> String {
    String::from_utf8_lossy(b.split(|c| *c == 0).next().unwrap_or_default()).into_owned()
}

impl Session for FakeSession<'_> {
    fn request(
        &self,
        typ: u32,
        payload: &[u8],
        reply: u32,
        _timeout: Duration,
    ) -> Result<Vec<u8>, LinkError> {
        assert_eq!(
            (typ, reply),
            (OP_SETPASSWORD, OP_SETPASSWORD_REPLY),
            "only SETPASSWORD is expected"
        );
        let (old, new) = (field(&payload[..32]), field(&payload[32..]));
        self.cam.requests.borrow_mut().push((old.clone(), new.clone()));
        let now = self.cam.env.elapsed();
        let mut cam = self.cam.state.borrow_mut();
        let result = cam.set_password(now, self.pairing, &old, &new);
        if cam.silent_setpassword {
            return Err(LinkError::Timeout);
        }
        let mut r = result.to_le_bytes().to_vec();
        r.extend([0; 4]);
        Ok(r)
    }
}
