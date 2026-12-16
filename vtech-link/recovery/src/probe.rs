//! Which mode the camera is in, by connecting and logging in only: nothing is sent once logged in.

use std::fmt;
use std::time::Duration;

use crate::{Camera, Env, FACTORY_PASSWORD, Mode, Refusal, refusal};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum State {
    /// No answer.
    Unreachable,
    /// Enhanced, on the factory default password (left by a `bridge` that didn't finish).
    EnhancedOnDefault,
    /// Enhanced. `Some(true)`: the password's authKey and login are accepted; `Some(false)`: the authKey
    /// is refused (the camera is keyed to another password); `None`: no password was given.
    Enhanced(Option<bool>),
    /// Plain. `Some(true)`: the password is accepted; `Some(false)`: refused; `None`: no password given.
    Plain(Option<bool>),
    /// Accepts a keyless login with the factory default password: pairing mode, or a camera whose
    /// password is still the factory default.
    PairingMode,
    /// The camera ended the session: it is leaving pairing mode or restarting.
    Closing,
    /// An answer that fits none of these.
    Other(String),
}

impl fmt::Display for State {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let password = |ok: &Option<bool>| match ok {
            Some(true) => ", password accepted",
            Some(false) => ", password refused",
            None => "",
        };
        match self {
            Self::Unreachable => write!(f, "unreachable"),
            Self::EnhancedOnDefault => write!(f, "enhanced, on the factory default password"),
            Self::Enhanced(ok) => write!(f, "enhanced{}", password(ok)),
            Self::Plain(ok) => write!(f, "plain{}", password(ok)),
            Self::PairingMode => write!(f, "in pairing mode (or still on the factory default password)"),
            Self::Closing => write!(f, "closing the connection (leaving pairing mode, or restarting)"),
            Self::Other(what) => write!(f, "unexpected answer: {what}"),
        }
    }
}

/// Classify the camera. With `password`, up to three connects: with its authKey, keyless with it, and
/// keyless with the factory default. Without, one keyless connect with the factory default.
pub fn classify(cam: &dyn Camera, password: Option<&str>) -> State {
    let password = password.filter(|p| *p != FACTORY_PASSWORD);
    let Some(password) = password else {
        return match cam.open(Mode::Plain, FACTORY_PASSWORD).map_err(|e| refusal(&e)) {
            Ok(_) => State::PairingMode,
            Err(Refusal::WrongKey) => State::Enhanced(None),
            Err(Refusal::WrongPassword) => State::Plain(None),
            Err(r) => from_refusal(r),
        };
    };
    match cam.open(Mode::Enhanced, password).map_err(|e| refusal(&e)) {
        Ok(_) => return State::Enhanced(Some(true)),
        Err(Refusal::WrongKey) => {
            return match cam.open(Mode::Enhanced, FACTORY_PASSWORD) {
                Ok(_) => State::EnhancedOnDefault,
                Err(_) => State::Enhanced(Some(false)),
            };
        }
        Err(Refusal::NoKeyAuth) => {}
        Err(r) => return from_refusal(r),
    }
    match cam.open(Mode::Plain, password).map_err(|e| refusal(&e)) {
        Ok(_) => return State::Plain(Some(true)),
        Err(Refusal::WrongPassword) => {}
        Err(r) => return from_refusal(r),
    }
    match cam.open(Mode::Plain, FACTORY_PASSWORD).map_err(|e| refusal(&e)) {
        Ok(_) => State::PairingMode,
        Err(Refusal::WrongPassword) => State::Plain(Some(false)),
        Err(r) => from_refusal(r),
    }
}

fn from_refusal(r: Refusal) -> State {
    match r {
        Refusal::Unreachable => State::Unreachable,
        Refusal::WrongKey => State::Other("authKey refused on a keyless connect".into()),
        Refusal::NoKeyAuth => State::Other("no key authentication on a keyless connect".into()),
        Refusal::WrongPassword => State::Other("login refused".into()),
        Refusal::Silent => State::Other("no answer to the login".into()),
        Refusal::Closed => State::Closing,
        Refusal::Other(what) => State::Other(what),
    }
}

/// Classify every `interval` and print each change with the time since the start, until cancelled
/// or `limit` has passed.
pub fn watch(
    cam: &dyn Camera,
    env: &dyn Env,
    password: Option<&str>,
    interval: Duration,
    limit: Option<Duration>,
) {
    let mut last = None;
    loop {
        let state = classify(cam, password);
        if last.as_ref() != Some(&state) {
            env.say(&format!("[{:7.1} s] {state}", env.elapsed().as_secs_f64()));
            last = Some(state);
        }
        if limit.is_some_and(|l| env.elapsed() >= l) || !env.sleep(interval) {
            return;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fake::{Cam, FakeCamera, FakeEnv};

    #[test]
    fn classifies_each_state() {
        let env = FakeEnv::new();
        let cam = FakeCamera::new(&env, Cam::enhanced("K1"));
        assert_eq!(classify(&cam, Some("K1")), State::Enhanced(Some(true)));
        assert_eq!(classify(&cam, Some("K2")), State::Enhanced(Some(false)));
        assert_eq!(classify(&cam, None), State::Enhanced(None));
        let cam = FakeCamera::new(&env, Cam::enhanced(FACTORY_PASSWORD));
        assert_eq!(classify(&cam, Some("K1")), State::EnhancedOnDefault);

        let cam = FakeCamera::new(&env, Cam::plain("K1"));
        assert_eq!(classify(&cam, Some("K1")), State::Plain(Some(true)));
        assert_eq!(classify(&cam, Some("K2")), State::Plain(Some(false)));
        assert_eq!(classify(&cam, None), State::Plain(None));

        let mut c = Cam::enhanced("K1");
        c.pairing_until = Some(Duration::from_secs(180));
        let cam = FakeCamera::new(&env, c);
        assert_eq!(classify(&cam, Some("K1")), State::PairingMode);
        assert_eq!(classify(&cam, None), State::PairingMode);

        let mut c = Cam::enhanced("K1");
        c.reachable = false;
        let cam = FakeCamera::new(&env, c);
        assert_eq!(classify(&cam, Some("K1")), State::Unreachable);
    }

    #[test]
    fn probing_sends_nothing() {
        let env = FakeEnv::new();
        let mut c = Cam::enhanced("K1");
        c.pairing_until = Some(Duration::from_secs(180));
        let cam = FakeCamera::new(&env, c);
        classify(&cam, Some("K1"));
        assert!(cam.requests().is_empty());
    }

    #[test]
    fn watch_prints_changes_only() {
        let env = FakeEnv::new();
        let mut c = Cam::enhanced("K1");
        c.down = Some((Duration::from_secs(10), Duration::from_secs(40)));
        c.pairing_from = Some(Duration::from_secs(40));
        c.pairing_until = Some(Duration::from_secs(190));
        let cam = FakeCamera::new(&env, c);
        watch(
            &cam,
            &env,
            Some("K1"),
            Duration::from_secs(2),
            Some(Duration::from_secs(250)),
        );
        let out = env.output();
        let states: Vec<&str> = out.iter().map(|l| l.split("] ").nth(1).unwrap_or("")).collect();
        assert_eq!(
            states,
            [
                "enhanced, password accepted",
                "unreachable",
                "in pairing mode (or still on the factory default password)",
                "enhanced, password accepted"
            ]
        );
    }
}
