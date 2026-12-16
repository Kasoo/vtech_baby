//! Route P: return the camera to plain through pairing mode (kit `09-enhanced-activation.md` §5). In
//! pairing mode the camera accepts a keyless login with the factory default password, and a
//! SETPASSWORD there sets the password and clears enhanced mode. With the camera's own password as the
//! new one nothing else changes. Nothing but that one SETPASSWORD is sent, and only in pairing mode.

use std::time::Duration;

use crate::probe::{self, State};
use crate::{Camera, Env, FACTORY_PASSWORD, Mode, Refusal, refusal, secs, set_password};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Outcome {
    /// It was plain with the password already; nothing was sent.
    AlreadyPlain,
    /// The camera refuses the password, which was meant to be its current one; nothing was sent.
    NotCurrent,
    /// It is now plain with the password.
    Plain,
    /// No pairing mode within the wait; nothing was changed.
    NoPairingMode,
    /// The camera refused SETPASSWORD with this result; nothing was changed.
    Refused(i32),
    /// SETPASSWORD went out but the camera doesn't accept the password since.
    Unconfirmed(State),
    Cancelled,
}

pub struct Options {
    /// The password to give the camera: its current one, to change nothing else.
    pub password: String,
    /// The password is a new one, not the camera's current one.
    pub new_password: bool,
    /// How long to wait for pairing mode.
    pub wait: Duration,
    pub poll: Duration,
    /// How long to try the new password afterwards.
    pub verify: Duration,
}

impl Options {
    pub fn new(password: &str) -> Self {
        Self {
            password: password.to_string(),
            new_password: false,
            wait: Duration::from_secs(300),
            poll: Duration::from_secs(2),
            verify: Duration::from_secs(30),
        }
    }
}

pub fn run(cam: &dyn Camera, env: &dyn Env, opts: &Options) -> Outcome {
    let start = probe::classify(cam, Some(&opts.password));
    env.say(&format!("The camera is {start}."));
    match start {
        State::Plain(Some(true)) => {
            env.say("It is plain with this password already. Nothing to do.");
            return Outcome::AlreadyPlain;
        }
        State::PairingMode => {}
        State::Enhanced(Some(false)) | State::Plain(Some(false)) | State::EnhancedOnDefault
            if !opts.new_password =>
        {
            env.say(
                "The camera refuses this password, so it isn't the camera's current one. Check it, or use",
            );
            env.say("--new-password to give the camera a new one. Nothing was changed.");
            return Outcome::NotCurrent;
        }
        _ => {
            env.say("Now:");
            env.say("  1. Switch the parent handset off, and leave it off until this finishes. A handset");
            env.say("     that connects while the camera is in pairing mode sends a password of its own.");
            env.say(
                "  2. Put the camera into pairing mode: hold its pair button while powering it on, until",
            );
            env.say("     it says \"Ready to start pairing\" (the light blinks green and orange).");
            env.say(&format!(
                "Waiting up to {} for pairing mode (Ctrl-C to stop)...",
                secs(opts.wait)
            ));
        }
    }
    let deadline = env.elapsed() + opts.wait;
    let mut last: Option<Refusal> = None;
    while env.elapsed() < deadline {
        if env.cancelled() {
            env.say("Stopped. Nothing was changed.");
            return Outcome::Cancelled;
        }
        match cam.open(Mode::Plain, FACTORY_PASSWORD) {
            Ok(session) => {
                env.say(&format!(
                    "[{:6.1} s] Pairing mode. Setting the password...",
                    env.elapsed().as_secs_f64()
                ));
                match set_password(session.as_ref(), FACTORY_PASSWORD, &opts.password) {
                    Ok(0) => {}
                    Ok(n) => {
                        env.say(&format!(
                            "The camera refused the password (result {n}). Nothing was changed; it leaves pairing mode by itself."
                        ));
                        return Outcome::Refused(n);
                    }
                    Err(e) => env.say(&format!(
                        "No reply to the password change ({e}); checking the camera..."
                    )),
                }
                drop(session);
                return verify(cam, env, opts);
            }
            Err(e) => {
                let r = refusal(&e);
                // Refused the default: plain and not in pairing mode. Someone else (a handset) may
                // have set the password already.
                if r == Refusal::WrongPassword && cam.open(Mode::Plain, &opts.password).is_ok() {
                    env.say("The camera is plain with this password already (another client, such as the handset, set it).");
                    return Outcome::Plain;
                }
                if last.as_ref() != Some(&r) {
                    let what = match &r {
                        Refusal::Unreachable => "not answering (starting up?)".to_string(),
                        Refusal::WrongKey => "enhanced, not in pairing mode yet".to_string(),
                        Refusal::WrongPassword => "plain, not in pairing mode yet".to_string(),
                        Refusal::NoKeyAuth | Refusal::Silent => {
                            "answering, not in pairing mode yet".to_string()
                        }
                        Refusal::Closed => "closed the connection (restarting?)".to_string(),
                        Refusal::Other(what) => what.clone(),
                    };
                    env.say(&format!("[{:6.1} s] camera: {what}", env.elapsed().as_secs_f64()));
                    last = Some(r);
                }
            }
        }
        if !env.sleep(opts.poll) {
            env.say("Stopped. Nothing was changed.");
            return Outcome::Cancelled;
        }
    }
    env.say(&format!(
        "No pairing mode seen in {}. Nothing was changed.",
        secs(opts.wait)
    ));
    Outcome::NoPairingMode
}

/// Log in keyless with the new password until it works.
fn verify(cam: &dyn Camera, env: &dyn Env, opts: &Options) -> Outcome {
    let deadline = env.elapsed() + opts.verify;
    loop {
        if cam.open(Mode::Plain, &opts.password).is_ok() {
            env.say(
                "Done: the camera is plain, with the password you gave. Home Assistant and a handset that",
            );
            env.say("hold this password reconnect by themselves.");
            return Outcome::Plain;
        }
        if env.elapsed() >= deadline || !env.sleep(opts.poll) {
            break;
        }
    }
    let state = probe::classify(cam, Some(&opts.password));
    env.say(&format!(
        "The camera doesn't accept the password since the change: it is {state}."
    ));
    Outcome::Unconfirmed(state)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fake::{Cam, FakeCamera, FakeEnv, Handset};

    fn gesture_at(mut c: Cam, at: u64, rejoin: u64) -> Cam {
        c.down = Some((Duration::from_secs(at), Duration::from_secs(at + rejoin)));
        c.pairing_from = Some(Duration::from_secs(at));
        c.pairing_until = Some(Duration::from_secs(at + 180));
        c
    }

    #[test]
    fn returns_an_enhanced_camera_to_plain() {
        let env = FakeEnv::new();
        let cam = FakeCamera::new(&env, gesture_at(Cam::enhanced("K1"), 20, 40));
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::Plain);
        let c = cam.cam();
        assert!(!c.enhanced);
        assert_eq!(c.password, "K1");
        assert_eq!(cam.requests(), [(FACTORY_PASSWORD.to_string(), "K1".to_string())]);
    }

    #[test]
    fn already_plain_sends_nothing() {
        let env = FakeEnv::new();
        let cam = FakeCamera::new(&env, Cam::plain("K1"));
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::AlreadyPlain);
        assert!(cam.requests().is_empty());
    }

    #[test]
    fn sets_a_new_password_when_the_old_one_is_unknown() {
        let env = FakeEnv::new();
        let cam = FakeCamera::new(&env, gesture_at(Cam::enhanced("lost"), 5, 30));
        let mut opts = Options::new("K9");
        opts.new_password = true;
        assert_eq!(run(&cam, &env, &opts), Outcome::Plain);
        assert_eq!(cam.cam().password, "K9");
    }

    #[test]
    fn a_mistyped_password_changes_nothing() {
        let env = FakeEnv::new();
        let cam = FakeCamera::new(&env, gesture_at(Cam::enhanced("K1"), 60, 30));
        assert_eq!(run(&cam, &env, &Options::new("K1-typo")), Outcome::NotCurrent);
        assert!(cam.requests().is_empty());
    }

    #[test]
    fn no_gesture_changes_nothing() {
        let env = FakeEnv::new();
        let cam = FakeCamera::new(&env, Cam::enhanced("K1"));
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::NoPairingMode);
        assert!(cam.requests().is_empty());
        assert!(cam.cam().enhanced);
    }

    #[test]
    fn a_refusal_is_reported() {
        let env = FakeEnv::new();
        let mut c = gesture_at(Cam::enhanced("K1"), 5, 10);
        c.refuse_setpassword = true;
        let cam = FakeCamera::new(&env, c);
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::Refused(-1));
        assert!(cam.cam().enhanced);
    }

    #[test]
    fn a_silent_camera_is_checked() {
        let env = FakeEnv::new();
        let mut c = gesture_at(Cam::enhanced("K1"), 5, 10);
        c.silent_setpassword = true;
        let cam = FakeCamera::new(&env, c);
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::Plain);
    }

    #[test]
    fn a_handset_that_gets_there_first() {
        // A handset in step with the camera, left on: it logs in by the factory default in pairing
        // mode and sends its own password, the camera's.
        let env = FakeEnv::new();
        let mut c = gesture_at(Cam::enhanced("K1"), 5, 10);
        c.handset = Some(Handset {
            keys: vec!["K1".into()],
            pending: None,
            on_from: Duration::ZERO,
        });
        let cam = FakeCamera::new(&env, c);
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::Plain);
        assert!(cam.requests().is_empty());
        assert!(!cam.cam().enhanced);
    }

    #[test]
    fn ctrl_c_changes_nothing() {
        let env = FakeEnv::new();
        env.cancel_at.set(Some(Duration::from_secs(30)));
        let cam = FakeCamera::new(&env, Cam::enhanced("K1"));
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::Cancelled);
        assert!(cam.requests().is_empty());
    }
}
